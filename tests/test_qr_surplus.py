"""
Interruptor "los excedentes de QR suman" de Carreño (app/services/qr_surplus.py,
2026-12-29): empieza apagado, solo lo cambia el admin, solo toca el QR de
Carreño y nunca cambia un cierre ya enviado ni un saldo.
"""
from datetime import date

import pytest

from tests.test_excedentes_cierre import app, alegra, h, DAY, _payload, _close, _balances, _movements  # noqa: F401

URL = '/api/qr-surplus'
EXC = [{'tipo': 'efectivo', 'valor': 600},
       {'tipo': 'qr_transferencias', 'subtipo': 'qr', 'valor': 5000},
       {'tipo': 'qr_transferencias', 'subtipo': 'nequi', 'valor': 700},
       {'tipo': 'qr_transferencias', 'subtipo': 'daviplata', 'valor': 300},
       {'tipo': 'datafono', 'valor': 400}]


@pytest.fixture(autouse=True)
def recien_desplegado(app, monkeypatch):  # noqa: F811
    """Como queda al desplegar: sin nada guardado en app_settings."""
    monkeypatch.setenv('ALEGRA_USER_PRIMAVERA', 'primavera@test.com')
    monkeypatch.setenv('ALEGRA_PASS_PRIMAVERA', 'tok-primavera')
    from app.models.app_setting import AppSetting
    from app.models.user import db
    with app.app_context():
        AppSetting.query.filter(AppSetting.key.like('%qr_surplus_counts%')).delete(synchronize_session=False)
        db.session.commit()


def _switch(client, h, value):  # noqa: F811
    r = client.put(URL, headers=h, json={'counts': value})
    assert r.status_code == 200, r.get_json()


def _closing(app):  # noqa: F811
    from app.models.cash_closing import CashClosing
    c = CashClosing.query.one()
    return c.excedentes(), c.excedente_qr_no_sumado


def test_empieza_apagado_y_solo_deja_por_fuera_el_qr(app, client, h):  # noqa: F811
    assert client.get(URL, headers=h).get_json()['qr_surplus'] == {'available': True, 'counts': False}

    body = _close(client, h, excedentes=EXC)
    assert body['validation']['validation_status'] == 'success'      # el cierre sale igual de exitoso
    adj = body['cash_count']['adjustments']
    assert (adj['excedente_qr'], adj['excedente_qr_no_sumado']) == (0, 5000)
    assert body['metodos_pago_registrados']['total_transferencias_con_excedente'] == 100000 + 700 + 300
    assert [d for d in body['excedentes_detalle'] if d.get('no_suma')] == [
        {'tipo': 'Transferencia', 'subtipo': 'QR', 'valor': 5000, 'no_suma': True}]
    with app.app_context():
        assert _closing(app) == ({'cash': 600, 'nequi': 700, 'daviplata': 300, 'qr': 0, 'addi_datafono': 400}, 5000)

    client.post('/api/accounts/sync-daily', headers=h)
    bal = _balances(client, h)
    assert (bal['cash'], bal['qr'], bal['nequi'], bal['daviplata'], bal['addi_datafono']) == (50600, 100000, 700, 300, 400)

    sheet = client.get('/api/month-sheet?year=2026&month=10', headers=h).get_json()
    qr = next(r for r in sheet['statement'] if r['payment_key'] == 'qr')
    assert (qr['ventas'], qr['excedentes'], qr['final']) == (100000, 0, 100000)
    year = client.get('/api/monthly-summary?year=2026', headers=h).get_json()
    assert next(m for m in year['months'] if m['month'] == 10)['excedentes'] == 600 + 700 + 300 + 400


def test_prendido_suma_y_cambiarlo_no_toca_cierres_ya_enviados(app, client, h):  # noqa: F811
    _switch(client, h, True)
    _close(client, h)
    _switch(client, h, False)                      # apagado antes de sincronizar: ese cierre ya decidió
    client.post('/api/accounts/sync-daily', headers=h)
    before, movs = _balances(client, h), _movements(client, h)
    assert before['qr'] == 105000

    for value in (True, False, True, False):
        _switch(client, h, value)
        client.post('/api/accounts/sync-daily', headers=h)
        client.post('/api/accounts/sync-daily', headers=h, json={'date': DAY})
    _close(client, h)                              # reenviar un cierre ya pasado tampoco mueve nada
    assert _balances(client, h) == before and _movements(client, h) == movs
    with app.app_context():
        assert _closing(app)[0]['qr'] == 5000


def test_reenviar_un_cierre_pendiente_usa_el_estado_del_momento(app, client, h):  # noqa: F811
    _close(client, h)
    _switch(client, h, True)
    _close(client, h)
    with app.app_context():
        exc, no_sumado = _closing(app)
        assert (exc['qr'], no_sumado) == (5000, 0)


def test_primavera_suma_siempre_y_no_tiene_interruptor(app, client, h):  # noqa: F811
    hp = {**h, 'X-Store': 'primavera'}
    assert client.get(URL, headers=hp).get_json()['qr_surplus'] == {'available': False, 'counts': True}
    assert client.put(URL, headers=hp, json={'counts': False}).status_code == 400
    _close(client, hp)
    client.post('/api/accounts/sync-daily', headers=hp)
    assert _balances(client, hp)['qr'] == 105000


def test_solo_el_admin_lo_cambia(app, client, h):  # noqa: F811
    from app.services.jwt_service import JWTService
    with app.app_context():
        tokens = [JWTService.generate_token(2, 's@test.com', 'sales', 'carreno'),
                  JWTService.generate_token(3, 'v@test.com', 'viewer', None)]
    for t in tokens:
        assert client.put(URL, headers={'Authorization': f'Bearer {t}'}, json={'counts': True}).status_code == 403
    assert client.get(URL, headers={'Authorization': f'Bearer {tokens[0]}'}).get_json()['qr_surplus']['counts'] is False
    for bad in ({}, {'counts': 'si'}, {'counts': 1}):
        assert client.put(URL, headers=h, json=bad).status_code == 400
    assert client.get(URL, headers=h).get_json()['qr_surplus']['counts'] is False


@pytest.mark.parametrize('suma, qr_final', [(False, 60000), (True, 65000)])
def test_correccion_del_admin_sigue_la_misma_regla(app, client, h, monkeypatch, suma, qr_final):  # noqa: F811
    from app.models.cash_closing import CashClosing
    from app.models.user import db
    monkeypatch.setattr('app.services.month_sheet.day_by_medio', lambda store, day: {'efectivo': 40000, 'qr': 60000})
    _switch(client, h, suma)
    with app.app_context():
        db.session.add(CashClosing(store_code='carreno', closing_date=date(2026, 10, 7), efectivo=30000, qr=70000,
                                   excedente_qr_no_sumado=5000, validation_status='error'))
        db.session.commit()
    listed = client.get('/api/closing-corrections', headers=h).get_json()
    assert listed['qr_surplus_counts'] is suma
    assert listed['pending'][0]['current']['excedente_qr_no_sumado'] == 5000
    r = client.post(f'/api/closing-corrections/{DAY}', headers=h, json={
        'efectivo': 40000, 'qr': 60000, 'excedentes': {'qr': 5000}, 'note': 'venta mal registrada'})
    assert r.status_code == 200, r.get_json()
    assert _balances(client, h)['qr'] == qr_final
    with app.app_context():
        assert _closing(app)[1] == (0 if suma else 5000)
