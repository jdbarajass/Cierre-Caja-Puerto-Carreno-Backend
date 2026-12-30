"""
Tests de la corrección de cierres por el admin (Cuentas → Corrección de
cierres, 2026-11-09): el caso real del 6-nov de Carreño (una venta de $59.900
pagada en efectivo quedó como transferencia en Alegra), la regla del total de
Alegra, el reparto en Cuentas → Mes, el paso a Cuentas, el rastro, el aviso de
Cierre de Caja y que solo el admin pueda hacerlo.

Base SQLite temporal, sin red.
"""
from datetime import date, datetime

import pytest

from tests.test_radiografia_month import app, h  # noqa: F401  (fixtures)

DAY = date(2026, 11, 6)
# Alegra del 6-nov de Carreño (receipts reales): efectivo, QR, débito, crédito
ALEGRA = [('efectivo', 159800), ('qr', 1233715), ('ahorro', 703600), ('credito', 199800)]


@pytest.fixture
def today(monkeypatch):
    import app.routes.closing_corrections as routes
    import app.routes.cash_closing as cc
    fixed = lambda: datetime(2026, 11, 9, 12, 0)  # noqa: E731
    monkeypatch.setattr(routes, 'get_colombia_now', fixed)
    monkeypatch.setattr(cc, 'get_colombia_now', fixed)


def _seed(app, store='carreno', status='error'):
    from app.models.cash_closing import CashClosing
    from app.models.month_sheet import PaymentFact
    from app.models.user import db
    with app.app_context():
        for i, (medio, amount) in enumerate(ALEGRA):
            db.session.add(PaymentFact(store_code=store, payment_id=f'p{i}', invoice_id=f'i{i}', invoice_date=DAY,
                                       payment_date=DAY, medio=medio, amount=amount))
        # Lo que la vendedora envió: cuadró contra el Excel, no contra Alegra
        db.session.add(CashClosing(store_code=store, closing_date=DAY, efectivo=216000, qr=1173815,
                                   addi_datafono=903400, excedente_datafono=39800, validation_status=status,
                                   validation_message='Diferencias encontradas en: EFECTIVO (diferencia: $59.900)'))
        db.session.commit()


def _balances(client, headers):
    accounts = client.get('/api/accounts', headers=headers).get_json()
    accounts = accounts.get('accounts', accounts)
    return {a['payment_key']: a['balance'] for a in accounts}


REAL = {'efectivo': 219700, 'qr': 1173815, 'nequi': 0, 'daviplata': 0, 'datafono': 903400,
        'excedentes': {'datafono': 39800}, 'note': 'KPC4868 se pagó en efectivo y quedó como transferencia; '
                                                  'los 3.700 del préstamo a Rita ya se repusieron'}


def test_caso_real_del_6_de_noviembre(app, client, h, today):
    _seed(app)
    # Antes: no exitoso, bloqueado y con aviso en Cierre de Caja
    pend = client.get('/api/cash_closing/pending-dates', headers=h()).get_json()
    assert [u['date'] for u in pend['unsuccessful_closings']] == ['2026-11-06']
    listing = client.get('/api/closing-corrections', headers=h()).get_json()
    item = listing['pending'][0]
    assert item['alegra']['total'] == 2296915 and item['alegra']['efectivo'] == 159800 and item['alegra']['datafono'] == 903400

    resp = client.post('/api/closing-corrections/2026-11-06', headers=h(), json=REAL)
    assert resp.status_code == 200, resp.get_json()
    out = resp.get_json()
    assert out['efectivo_consignar'] == 219700                       # sin el préstamo de 3.700
    assert out['moves'] == [{'from': 'qr', 'to': 'efectivo', 'amount': 59900}]

    # Pasó a Cuentas: efectivo y QR reales; el datáfono llega solo (plata real del banco) o con el cierre
    bal = _balances(client, h())
    assert bal['cash'] == 219700 and bal['qr'] == 1173815
    assert bal['addi_datafono'] in (903400 + 39800, 39800)          # excedente aparte, nunca como venta

    # Cuentas → Mes ya muestra el reparto real ese día
    sheet = client.get('/api/month-sheet?year=2026&month=11', headers=h()).get_json()
    sheet = sheet.get('sheet', sheet)
    day = next(d for d in sheet['sales']['days'] if d['date'] == '2026-11-06')
    assert day['medios']['efectivo'] == 219700 and day['medios']['qr'] == 1173815 and day['total'] == 2296915

    # Rastro y el aviso desaparece
    listing = client.get('/api/closing-corrections', headers=h()).get_json()
    assert listing['pending'] == []
    hist = listing['corrected'][0]['history'][0]
    assert hist['before']['efectivo_consignar'] == 216000 and hist['after']['efectivo_consignar'] == 219700
    assert 'KPC4868' in hist['note'] and hist['by'] == 'admin1@test.com'
    assert client.get('/api/cash_closing/pending-dates', headers=h()).get_json()['unsuccessful_closings'] == []
    # Ya sincronizado: no se puede volver a corregir por aquí
    assert client.post('/api/closing-corrections/2026-11-06', headers=h(), json=REAL).status_code == 400


def test_el_total_debe_ser_el_de_alegra(app, client, h, today):
    _seed(app)
    bad = {**REAL, 'efectivo': 219700 + 1000}
    resp = client.post('/api/closing-corrections/2026-11-06', headers=h(), json=bad)
    assert resp.status_code == 400 and 'Alegra' in resp.get_json()['message']
    assert client.post('/api/closing-corrections/2026-11-06', headers=h(), json={**REAL, 'note': ''}).status_code == 400
    assert client.post('/api/closing-corrections/2026-11-07', headers=h(), json=REAL).status_code == 400   # no hay cierre
    # Nada cambió
    assert _balances(client, h())['cash'] == 0
    assert client.get('/api/closing-corrections', headers=h()).get_json()['pending'][0]['status'] == 'error'


def test_solo_el_admin_y_por_tienda(app, client, h, today):
    _seed(app)
    assert client.get('/api/closing-corrections', headers=h(role='viewer')).status_code == 403
    assert client.post('/api/closing-corrections/2026-11-06', headers=h(role='viewer'), json=REAL).status_code == 403
    # Primavera no ve el cierre de Carreño
    assert client.get('/api/closing-corrections', headers=h('primavera')).get_json()['pending'] == []
    assert client.post('/api/closing-corrections/2026-11-06', headers=h('primavera'), json=REAL).status_code == 400


def _seed_addi(app):
    """Caso KPC5766 (29-dic): una venta de Addi quedó en QR y el cierre no salió exitoso."""
    from app.models.cash_closing import CashClosing
    from app.models.month_sheet import PaymentFact
    from app.models.user import db
    with app.app_context():
        for i, (medio, amount) in enumerate([('qr', 248000), ('addi', 369500), ('ahorro', 50000)]):
            db.session.add(PaymentFact(store_code='carreno', payment_id=f'p{i}', invoice_id=f'i{i}', invoice_date=DAY,
                                       payment_date=DAY, medio=medio, amount=amount))
        db.session.add(CashClosing(store_code='carreno', closing_date=DAY, efectivo=0, qr=100000, addi_datafono=567500,
                                   validation_status='error', addi_reportado=517500, addi_alegra=369500,
                                   addi_revisado_at=datetime(2026, 11, 6, 20, 0)))
        db.session.commit()


ADDI_REAL = {'efectivo': 0, 'qr': 100000, 'nequi': 0, 'daviplata': 0, 'datafono': 567500, 'excedentes': {},
             'note': 'la venta fue por Addi'}


def _fix_addi(client, h, **extra):
    r = client.post('/api/closing-corrections/2026-11-06', headers=h(), json={**ADDI_REAL, **extra})
    return r.status_code, r.get_json()


def test_la_venta_de_addi_pasa_a_addi_y_no_a_debito(app, client, h, today):
    from app.services.payment_facts import arrival_date
    from app.services.card_arrivals import expected_arrivals
    _seed_addi(app)
    item = client.get('/api/closing-corrections', headers=h()).get_json()['pending'][0]
    assert (item['alegra']['addi'], item['alegra']['datafono'], item['alegra']['total']) == (369500, 419500, 667500)
    assert item['addi_reportado'] == 517500

    code, out = _fix_addi(client, h, addi=517500)
    assert code == 200 and out['moves'] == [{'from': 'qr', 'to': 'addi', 'amount': 148000}]
    # La plata se espera a los 30 días con el descuento de Addi; el débito no cambia
    with app.app_context():
        llega = arrival_date('addi', DAY)
        got = expected_arrivals('carreno', DAY, llega)
        assert got[(llega, 'addi')]['gross'] == 517500
        assert got[(arrival_date('ahorro', DAY), 'ahorro')]['gross'] == 50000
    assert client.get('/api/cash_closing/pending-dates', headers=h()).get_json()['addi_checks'] == []


def test_separar_addi_del_datafono_en_los_dos_sentidos(app, client, h, today):
    _seed_addi(app)
    # Lo de débito era Addi, y además la del QR
    assert _fix_addi(client, h, addi=567500)[1]['moves'] == [
        {'from': 'qr', 'to': 'addi', 'amount': 148000}, {'from': 'ahorro', 'to': 'addi', 'amount': 50000}]


def test_una_venta_en_addi_que_era_de_datafono(app, client, h, today):
    _seed_addi(app)
    assert _fix_addi(client, h, qr=248000, datafono=419500, addi=0)[1]['moves'] == [
        {'from': 'addi', 'to': 'ahorro', 'amount': 369500}]


def test_addi_invalido_y_frontend_viejo(app, client, h, today):
    _seed_addi(app)
    assert _fix_addi(client, h, addi=567501)[0] == 400
    assert _fix_addi(client, h, addi=-1)[0] == 400
    assert _fix_addi(client, h, addi='x')[0] == 400
    code, out = _fix_addi(client, h)          # sin `addi`: como antes
    assert code == 200 and out['moves'] == [{'from': 'qr', 'to': 'ahorro', 'amount': 148000}]
