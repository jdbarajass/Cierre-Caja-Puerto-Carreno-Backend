"""
Sincronización de último recurso (2026-12-03, app/services/closing_auto_sync.py):
si el cron de GitHub no corrió, al entrar cualquiera a la plataforma se pasan a
Cuentas los cierres exitosos de días anteriores que sigan pendientes.

Caso real: el cierre del 2-dic de las dos tiendas seguía sin sincronizar el
3-dic a las 9 am porque GitHub corrió el cron de las 9 pm a las 6:40 pm del
día siguiente (antes de que se enviaran los cierres).

Base SQLite temporal y Alegra simulado (sin red).
"""
from datetime import datetime

import pytest

from app.config import TestingConfig
from app.services import closing_auto_sync
from app.services.alegra_client import AlegraClient

DAY = '2026-12-02'


@pytest.fixture
def alegra():
    """Lo que 'Alegra' reporta ese día: igual al cierre de _payload (Cierre exitoso)."""
    return {'cash': 50000, 'transfer': 20000}


@pytest.fixture
def app(tmp_path, monkeypatch, alegra):
    monkeypatch.setenv('ALEGRA_USER_CARRENO', 'carreno@test.com')
    monkeypatch.setenv('ALEGRA_PASS_CARRENO', 'tok-carreno')
    monkeypatch.setenv('ALEGRA_USER_PRIMAVERA', 'primavera@test.com')
    monkeypatch.setenv('ALEGRA_PASS_PRIMAVERA', 'tok-primavera')

    def fake_invoices(self, date):
        payments = [{'amount': v, 'paymentMethod': k} for k, v in alegra.items() if v]
        return [{'id': '1', 'status': 'open', 'total': sum(alegra.values()), 'payments': payments}]

    monkeypatch.setattr(AlegraClient, 'get_invoices_by_date', fake_invoices)

    class AutoSyncTestConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'auto_sync.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}
        AUTO_SYNC_CLOSINGS = True

    from app import create_app
    return create_app(AutoSyncTestConfig)


@pytest.fixture
def now(monkeypatch):
    """Hora Colombia que ve el último recurso (se cambia dentro del test)."""
    state = {'value': datetime(2026, 12, 3, 9, 0)}
    monkeypatch.setattr(closing_auto_sync, 'get_colombia_now', lambda: state['value'])
    # Aquí solo se prueban los cierres; la corrida completa (copia de
    # facturas + alertas) se prueba en tests/test_nightly_run.py.
    monkeypatch.setattr(closing_auto_sync, 'start_pending_full_runs', lambda now=None: [])
    closing_auto_sync.reset_throttle()
    yield state
    closing_auto_sync.reset_throttle()


def _headers(app, store=None, role='admin', user_id=1):
    from app.services.jwt_service import JWTService
    with app.app_context():
        token = JWTService.generate_token(user_id, f'{role}{user_id}@test.com', role, None)
    return {'Authorization': f'Bearer {token}', **({'X-Store': store} if store else {})}


def _payload(date=DAY):
    # 10 x 50.000 = 500.000; base 450.000 -> 50.000 a consignar; Nequi 20.000
    return {
        'date': date,
        'coins': {'50': 0, '100': 0, '200': 0, '500': 0, '1000': 0},
        'bills': {'2000': 0, '5000': 0, '10000': 0, '20000': 0, '50000': 10, '100000': 0},
        'metodos_pago': {'nequi_luz_helena': 20000},
    }


def _close(app, client, store=None, date=DAY):
    """Envía el cierre sin que el último recurso se adelante (no ha pasado su turno)."""
    app.config['AUTO_SYNC_CLOSINGS'] = False
    r = client.post('/api/sum_payments', headers=_headers(app, store), json=_payload(date))
    app.config['AUTO_SYNC_CLOSINGS'] = True
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _status(app, client, store=None):
    app.config['AUTO_SYNC_CLOSINGS'] = False
    body = client.get('/api/accounts/sync-status', headers=_headers(app, store)).get_json()
    app.config['AUTO_SYNC_CLOSINGS'] = True
    return body


def _balances(app, client, store=None):
    app.config['AUTO_SYNC_CLOSINGS'] = False
    accounts = client.get('/api/accounts', headers=_headers(app, store)).get_json()['accounts']
    app.config['AUTO_SYNC_CLOSINGS'] = True
    return {a['payment_key']: a['balance'] for a in accounts}


def _enter(app, client, store=None):
    """Alguien entra a la plataforma (cualquier petición)."""
    closing_auto_sync.reset_throttle()
    return client.get('/api/stores', headers=_headers(app, store))


def test_al_entrar_pasa_el_cierre_de_ayer_que_el_cron_no_paso(app, client, now):
    body = _close(app, client)
    assert body['validation']['validation_status'] == 'success'
    assert _status(app, client)['pending_count'] == 1

    assert _enter(app, client).status_code == 200

    assert _status(app, client)['pending_count'] == 0
    bal = _balances(app, client)
    assert bal['cash'] == 50000 and bal['nequi'] == 20000

    # Volver a entrar no suma dos veces
    _enter(app, client)
    bal = _balances(app, client)
    assert bal['cash'] == 50000 and bal['nequi'] == 20000


def test_las_dos_tiendas_aunque_quien_entra_este_en_otra(app, client, now):
    _close(app, client)                      # Carreño
    _close(app, client, store='primavera')

    _enter(app, client)                      # entra alguien en Carreño (sin X-Store)

    assert _status(app, client)['pending_count'] == 0
    assert _status(app, client, 'primavera')['pending_count'] == 0
    assert _balances(app, client, 'primavera')['nequi'] == 20000
    assert _balances(app, client)['nequi'] == 20000


def test_la_vendedora_tambien_dispara_el_ultimo_recurso(app, client, now):
    _close(app, client)
    closing_auto_sync.reset_throttle()
    client.get('/api/stores', headers=_headers(app, role='sales', user_id=2))
    assert _status(app, client)['pending_count'] == 0


def test_el_cierre_de_hoy_lo_deja_para_el_cron(app, client, now):
    now['value'] = datetime(2026, 12, 2, 23, 0)   # mismo día del cierre
    _close(app, client)
    _enter(app, client)
    assert _status(app, client)['pending_count'] == 1


def test_antes_de_las_6_am_le_deja_el_turno_al_cron_de_las_5(app, client, now):
    now['value'] = datetime(2026, 12, 3, 5, 30)
    _close(app, client)
    _enter(app, client)
    assert _status(app, client)['pending_count'] == 1

    now['value'] = datetime(2026, 12, 3, 6, 0)
    _enter(app, client)
    assert _status(app, client)['pending_count'] == 0


def test_un_cierre_no_exitoso_sigue_bloqueado(app, client, now, alegra):
    alegra['cash'] = 90000                   # Alegra dice otra cosa: no sale exitoso
    body = _close(app, client)
    assert body['validation']['validation_status'] != 'success'

    _enter(app, client)

    status = _status(app, client)
    assert status['pending_count'] == 1 and [b['date'] for b in status['blocked']] == [DAY]
    assert _balances(app, client)['cash'] == 0


def test_revisa_como_mucho_una_vez_cada_5_minutos(app, client, now):
    closing_auto_sync.reset_throttle()
    client.get('/api/stores', headers=_headers(app))   # revisa: no hay nada
    _close(app, client)
    client.get('/api/stores', headers=_headers(app))   # dentro de los 5 min: no revisa
    assert _status(app, client)['pending_count'] == 1

    _enter(app, client)                                # pasó el tiempo
    assert _status(app, client)['pending_count'] == 0


def test_apagado_en_la_configuracion_no_hace_nada(app, client, now):
    _close(app, client)
    app.config['AUTO_SYNC_CLOSINGS'] = False
    closing_auto_sync.reset_throttle()
    client.get('/api/stores', headers=_headers(app))
    assert _status(app, client)['pending_count'] == 1


def test_si_falla_no_tumba_la_peticion(app, client, now, monkeypatch):
    _close(app, client)

    def boom(today):
        raise RuntimeError('base caída')

    monkeypatch.setattr(closing_auto_sync, 'pending_from_previous_days', boom)
    assert _enter(app, client).status_code == 200
    assert _status(app, client)['pending_count'] == 1
