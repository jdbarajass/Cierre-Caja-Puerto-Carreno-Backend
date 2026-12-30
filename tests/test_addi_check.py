"""
Aviso de venta de Addi que quedó en otra cuenta en Alegra
(app/services/addi_check.py). Caso real: Carreño, 29-dic-2026, KPC5766.
"""
from datetime import datetime, timedelta

import pytest

from app.config import TestingConfig
from app.services.alegra_client import AlegraClient
from app.utils.timezone import get_colombia_now

PAGOS = [('KPC5766', 'QR', 148000), ('KPC5760', 'QR', 100000), ('KPC5761', 'ADDI', 369500)]


@pytest.fixture
def day():
    return get_colombia_now().date() - timedelta(days=1)


@pytest.fixture
def app(tmp_path, monkeypatch):
    for suffix in ('CARRENO', 'PRIMAVERA'):
        monkeypatch.setenv(f'ALEGRA_USER_{suffix}', f'{suffix.lower()}@test.com')
        monkeypatch.setenv(f'ALEGRA_PASS_{suffix}', 'tok')
    monkeypatch.setattr(AlegraClient, 'get_invoices_by_date', lambda self, d: [
        {'id': str(i), 'status': 'closed', 'total': v, 'numberTemplate': {'fullNumber': n},
         'payments': [{'amount': v, 'paymentMethod': 'transfer', 'bankAccount': bank}]}
        for i, (n, bank, v) in enumerate(PAGOS)])

    class Cfg(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'addi.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    from app import create_app
    return create_app(Cfg)


def _headers(app, role='admin', uid=1):
    from app.services.jwt_service import JWTService
    with app.app_context():
        store = 'carreno' if role == 'sales' else None
        return {'Authorization': f"Bearer {JWTService.generate_token(uid, f'{role}@test.com', role, store)}"}


@pytest.fixture
def h(app):
    return _headers(app)


def _close(client, h, day, qr=100000, addi=517500, **extra):
    r = client.post('/api/sum_payments', headers=h, json={
        'date': day.isoformat(), 'coins': {}, 'bills': {'50000': 9},
        'metodos_pago': {'qr_julieth': qr, 'addi_datafono': addi}, **extra})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _checks(client, h):
    r = client.get('/api/cash_closing/pending-dates', headers=h)
    assert r.status_code == 200
    return r.get_json()['addi_checks']


def _facts(app, day, synced_at, pagos=PAGOS):
    from app.models.month_sheet import PaymentFact
    from app.models.user import db
    with app.app_context():
        PaymentFact.query.delete()
        for i, (n, bank, v) in enumerate(pagos):
            db.session.add(PaymentFact(store_code='carreno', payment_id=str(i), invoice_id=str(i), invoice_number=n,
                                       invoice_date=day, payment_date=day, payment_method='transfer',
                                       bank_account=bank, medio=bank.lower(), amount=v, synced_at=synced_at))
        db.session.commit()


def test_preconsulta_manda_cada_pago_con_su_cuenta(app, client, h, day):
    body = client.get(f'/api/preconsulta?date={day}', headers=h).get_json()
    assert body['revisar_addi'] is True
    assert body['pagos_facturas'][0] == {'factura': 'KPC5766', 'key': 'qr', 'label': 'QR', 'valor': 148000}
    assert body['totales']['transferencia']['detalle'][0]['key'] == 'qr'


def test_solo_se_pregunta_en_la_tienda_que_usa_addi(app, day):
    from app.services.addi_check import store_uses_addi
    _facts(app, day, datetime.utcnow())
    with app.app_context():
        assert store_uses_addi('carreno') and not store_uses_addi('primavera')


def test_copiar_alegra_ya_no_pasa_en_silencio(app, client, h, day):
    # Lo que pasó el 29-dic: el cierre igual a Alegra sale exitoso
    body = _close(client, h, day, qr=248000, addi=369500, addi_reportado=517500)
    assert body['validation']['validation_status'] == 'success'
    [c] = _checks(client, h)
    assert (c['status'], c['reportado'], c['alegra'], c['diferencia']) == ('no_coincide', 517500, 369500, 148000)

    _facts(app, day, datetime.utcnow())
    assert _checks(client, h)[0]['candidatas'] == [{'factura': 'KPC5766', 'label': 'QR', 'valor': 148000}]


def test_se_quita_al_corregir_en_mes_o_en_alegra(app, client, h, day):
    from app.models.month_sheet import SaleMethodCorrection
    from app.models.user import db
    _close(client, h, day, addi_reportado=517500)
    with app.app_context():
        db.session.add(SaleMethodCorrection(store_code='carreno', date=day, from_medio='qr', to_medio='addi', amount=148000))
        db.session.commit()
    assert _checks(client, h) == []            # con lo guardado al cerrar
    _facts(app, day, datetime.utcnow())
    assert _checks(client, h) == []            # y con los recibos
    with app.app_context():
        SaleMethodCorrection.query.delete()
        db.session.commit()
    assert len(_checks(client, h)) == 1
    _facts(app, day, datetime.utcnow(), [('KPC5766', 'ADDI', 148000)] + PAGOS[1:])
    assert _checks(client, h) == []


def test_recibos_traidos_antes_del_cierre_no_dan_falsa_alarma(app, client, h, day):
    _facts(app, day, datetime.utcnow() - timedelta(hours=5), PAGOS[:1])   # faltaba la venta de Addi
    _close(client, h, day, qr=248000, addi=369500, addi_reportado=369500)
    assert _checks(client, h) == []


def test_venta_en_addi_que_no_era_de_addi(app, client, h, day):
    _close(client, h, day, addi_reportado=0)
    _facts(app, day, datetime.utcnow())
    [c] = _checks(client, h)
    assert c['diferencia'] == -369500 and [x['factura'] for x in c['candidatas']] == ['KPC5761']


def test_frontend_viejo_no_genera_avisos(app, client, h, day):
    _close(client, h, day)
    assert _checks(client, h) == []
    r = client.put('/api/cash_closing/addi-check', headers=h, json={'date': day.isoformat(), 'addi_reportado': 1})
    assert r.status_code == 404


def test_sin_revisar_se_completa_despues(app, client, h, day):
    url = '/api/cash_closing/addi-check'
    sales, viewer = _headers(app, 'sales', 2), _headers(app, 'viewer', 3)
    _close(client, sales, day, addi_sin_revisar=True)
    assert _checks(client, h) == [{'date': day.isoformat(), 'status': 'sin_revisar'}]
    put = lambda who, value: client.put(url, headers=who, json={'date': day.isoformat(), 'addi_reportado': value}).status_code  # noqa: E731
    assert [put(h, v) for v in (None, -1, 'x', True)] == [400] * 4
    assert put(viewer, 517500) == 403
    assert put(sales, 517500) == 200
    assert _checks(client, h)[0]['status'] == 'no_coincide'
    assert put(sales, 369500) == 403           # la vendedora no puede apagar el aviso cambiando el valor
    assert put(h, 369500) == 200               # el admin sí corrige un valor mal escrito
    assert _checks(client, h) == []


def test_muchos_dias_no_multiplican_las_consultas(app, client, h, day):
    from sqlalchemy import event
    from app.models.cash_closing import CashClosing
    from app.models.month_sheet import SaleMethodCorrection
    from app.models.user import db
    _facts(app, day, datetime.utcnow())
    with app.app_context():
        for i in range(40):
            db.session.add(CashClosing(store_code='carreno', closing_date=day - timedelta(days=i), addi_reportado=1000 * i,
                                       addi_alegra=0, addi_revisado_at=datetime.utcnow() - timedelta(hours=1)))
        # La corrección de un día no se mezcla con la de otro
        db.session.add(SaleMethodCorrection(store_code='carreno', date=day - timedelta(days=5), from_medio='qr',
                                            to_medio='addi', amount=5000))
        db.session.commit()
        queries = []
        event.listen(db.engine, 'before_cursor_execute', lambda *a: queries.append(a[2]))
    by_date = {c['date']: c['diferencia'] for c in _checks(client, h)}
    assert len(queries) < 15
    assert by_date[day.isoformat()] == -369500                      # con sus recibos
    assert (day - timedelta(days=5)).isoformat() not in by_date     # corregido
    assert by_date[(day - timedelta(days=6)).isoformat()] == 6000   # los demás, con lo guardado


def test_si_falla_la_revision_los_otros_avisos_salen(app, client, h, day, monkeypatch):
    from app.services import addi_check

    def boom(*a):
        raise RuntimeError('x')
    monkeypatch.setattr(addi_check, 'pending_checks', boom)
    assert _checks(client, h) == []
