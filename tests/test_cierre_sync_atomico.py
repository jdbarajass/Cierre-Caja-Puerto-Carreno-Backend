"""
Pasar un cierre a Cuentas en una sola transacción y "Ese día no se abrió"
(2026-12-28).

Bug real (26-dic-2026, Carreño): el cierre se marcaba como sincronizado en un
commit y los movimientos iban en otro; el segundo falló y el cierre quedó
"pasado" sin sumar nada (faltaron 3.011.200 en EFECTIVO y el QR del día).

- Si algo falla al sumar, no queda nada guardado y el cierre sigue pendiente.
- Si la base cancela la transacción (bloqueo entre cuentas), se reintenta.
- Un cierre pasado sin movimientos aparece en sync-status (`orphaned`) y se
  vuelve a pasar con la fecha puntual, una sola vez.
- El admin marca un día sin cierre como "no se abrió" y el aviso deja de pedirlo.

Base SQLite temporal y Alegra simulado (sin red).
"""
from datetime import datetime

import pytest

from app.config import TestingConfig
from app.services.alegra_client import AlegraClient

DAY = '2026-12-26'


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('ALEGRA_USER_CARRENO', 'carreno@test.com')
    monkeypatch.setenv('ALEGRA_PASS_CARRENO', 'tok-carreno')
    alegra = {'cash': 50000, 'transfer': 100000}

    def fake_invoices(self, date):
        payments = [{'amount': v, 'paymentMethod': k} for k, v in alegra.items() if v]
        return [{'id': '1', 'status': 'open', 'total': sum(alegra.values()), 'payments': payments}]

    monkeypatch.setattr(AlegraClient, 'get_invoices_by_date', fake_invoices)

    class Cfg(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'sync_atomico.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    from app import create_app
    return create_app(Cfg)


def _headers(app, role='admin'):
    from app.services.jwt_service import JWTService
    with app.app_context():
        token = JWTService.generate_token(1, f'{role}@test.com', role, None)
    return {'Authorization': f'Bearer {token}'}


@pytest.fixture
def h(app):
    return _headers(app)


def _close(client, h, date=DAY):
    # 10 x 50.000 + 3 x 200 = 500.600; base 450.000 -> 50.600 a consignar (600 de excedente)
    r = client.post('/api/sum_payments', headers=h, json={
        'date': date,
        'coins': {'50': 0, '100': 0, '200': 3, '500': 0, '1000': 0},
        'bills': {'2000': 0, '5000': 0, '10000': 0, '20000': 0, '50000': 10, '100000': 0},
        'metodos_pago': {'qr_julieth': 100000},
        'excedentes': [{'tipo': 'efectivo', 'valor': 600}],
    })
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['validation']['validation_status'] == 'success'


def _balances(client, h):
    return {a['payment_key']: a['balance'] for a in client.get('/api/accounts', headers=h).get_json()['accounts']}


def _closing(app):
    from app.models.cash_closing import CashClosing
    with app.app_context():
        c = CashClosing.query.one()
        return c.synced_to_accounts


def test_si_falla_al_sumar_el_cierre_sigue_pendiente_y_se_reintenta(app, client, h, monkeypatch):
    _close(client, h)
    from app.routes import accounts

    real_movement = accounts.AccountMovement

    def broken(**kw):
        raise RuntimeError('se cayó a mitad de la sincronización')

    monkeypatch.setattr(accounts, 'AccountMovement', broken)
    r = client.post('/api/accounts/sync-daily', headers=h)
    assert r.status_code == 500
    # Nada guardado: ni marca de sincronizado ni saldo
    assert _closing(app) is False
    assert _balances(client, h)['cash'] == 0 and _balances(client, h)['qr'] == 0

    # La siguiente corrida lo pasa completo
    monkeypatch.setattr(accounts, 'AccountMovement', real_movement)
    status = client.get('/api/accounts/sync-status', headers=h).get_json()
    assert status['pending_count'] == 1 and status['orphaned'] == []
    sync = client.post('/api/accounts/sync-daily', headers=h).get_json()
    assert sync['synced_dates'] == [DAY]
    assert _balances(client, h)['cash'] == 50600 and _balances(client, h)['qr'] == 100000
    assert _closing(app) is True


def test_si_la_base_cancela_por_bloqueo_se_reintenta_sola(app, client, h, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from app.routes import accounts

    _close(client, h)
    real_once = accounts._credit_closing_once
    calls = {'n': 0}

    def flaky(*args, **kwargs):
        calls['n'] += 1
        if calls['n'] == 1:
            raise OperationalError('UPDATE accounts', {}, Exception('deadlock detected'))
        return real_once(*args, **kwargs)

    monkeypatch.setattr(accounts, '_credit_closing_once', flaky)
    sync = client.post('/api/accounts/sync-daily', headers=h).get_json()
    assert sync['success'] and sync['synced_dates'] == [DAY] and calls['n'] == 2
    assert _balances(client, h)['cash'] == 50600


def _simulate_old_bug(app):
    """Como el 26-dic: marcado como sincronizado y sin ningún movimiento."""
    from app.models.cash_closing import CashClosing
    from app.models.user import db
    with app.app_context():
        c = CashClosing.query.one()
        c.synced_to_accounts = True
        c.synced_at = datetime.utcnow()
        db.session.commit()


def test_cierre_pasado_sin_movimientos_se_avisa_y_se_vuelve_a_pasar_una_vez(app, client, h):
    _close(client, h)
    _simulate_old_bug(app)

    status = client.get('/api/accounts/sync-status', headers=h).get_json()
    assert status['pending_count'] == 0
    assert [o['date'] for o in status['orphaned']] == [DAY]
    missing = {(m['payment_key'], m['kind']): m['amount'] for m in status['orphaned'][0]['missing']}
    assert missing == {('cash', 'venta'): 50000, ('qr', 'venta'): 100000, ('cash', 'excedente'): 600}

    # Sin fecha no lo toca (solo pendientes)
    sync = client.post('/api/accounts/sync-daily', headers=h).get_json()
    assert sync['credited'] == []
    assert _balances(client, h)['cash'] == 0

    # Con la fecha puntual sí: queda con su nombre de cierre
    sync = client.post('/api/accounts/sync-daily', headers=h, json={'date': DAY}).get_json()
    assert sync['success'] and sync['synced_dates'] == [DAY]
    assert _balances(client, h)['cash'] == 50600
    assert _balances(client, h)['qr'] == 100000
    movs = client.get('/api/accounts/movements', headers=h).get_json()['movements']
    assert sorted(m['description'] for m in movs) == [
        f'Cierre de caja {DAY}', f'Cierre de caja {DAY}', f'Excedente cierre de caja {DAY}']
    assert client.get('/api/accounts/sync-status', headers=h).get_json()['orphaned'] == []

    # Otra vez: no suma dos veces
    sync = client.post('/api/accounts/sync-daily', headers=h, json={'date': DAY}).get_json()
    assert sync['credited'] == [] and _balances(client, h)['cash'] == 50600


def test_cierre_sincronizado_normal_no_cuenta_como_sin_movimientos(app, client, h):
    _close(client, h)
    client.post('/api/accounts/sync-daily', headers=h)
    assert client.get('/api/accounts/sync-status', headers=h).get_json()['orphaned'] == []
    sync = client.post('/api/accounts/sync-daily', headers=h, json={'date': DAY}).get_json()
    assert sync['credited'] == [] and _balances(client, h)['cash'] == 50600


def test_el_bloqueo_del_cierre_sirve_en_postgres(app):
    # Producción 2026-12-28: "FOR UPDATE cannot be applied to the nullable side
    # of an outer join" (el creador se cargaba con LEFT OUTER JOIN). SQLite
    # ignora FOR UPDATE, así que se revisa la consulta como la arma Postgres.
    from sqlalchemy.dialects import postgresql
    from app.routes.accounts import _locked_closing_query
    with app.app_context():
        sql = str(_locked_closing_query(1).statement.compile(dialect=postgresql.dialect())).upper()
    assert 'FOR UPDATE' in sql and 'JOIN' not in sql


# ─── "Ese día no se abrió" ───────────────────────────────────────────────────

@pytest.fixture
def pending(app, client, h, monkeypatch):
    from app.models.app_setting import AppSetting
    from app.models.user import db
    from app.routes import cash_closing
    from app.routes.cash_closing import PENDING_CLOSINGS_TRACKING_SETTING_KEY as KEY
    monkeypatch.setattr(cash_closing, 'get_colombia_now', lambda: datetime(2026, 12, 28, 10, 0))
    with app.app_context():
        db.session.merge(AppSetting(key=KEY, value='2026-12-24', updated_at=datetime.utcnow()))
        db.session.commit()
    return lambda: client.get('/api/cash_closing/pending-dates', headers=h).get_json()['missing_dates']


def test_dia_no_abierto_quita_el_aviso_y_se_puede_deshacer(app, client, h, pending):
    assert pending() == ['2026-12-24', '2026-12-25', '2026-12-26', '2026-12-27']

    r = client.post('/api/cash_closing/closed-days', headers=h, json={'date': '2026-12-25'})
    assert r.status_code == 200 and r.get_json()['closed'] is True
    # doble clic: no falla ni duplica
    assert client.post('/api/cash_closing/closed-days', headers=h, json={'date': '2026-12-25'}).status_code == 200
    assert pending() == ['2026-12-24', '2026-12-26', '2026-12-27']

    # Por error: se quita la marca y vuelve a pedirse
    r = client.delete('/api/cash_closing/closed-days', headers=h, json={'date': '2026-12-25'})
    assert r.status_code == 200 and r.get_json()['closed'] is False
    assert '2026-12-25' in pending()


def test_dia_no_abierto_reglas(app, client, h, pending):
    # Hoy o futuro: no
    assert client.post('/api/cash_closing/closed-days', headers=h, json={'date': '2026-12-28'}).status_code == 400
    assert client.post('/api/cash_closing/closed-days', headers=h, json={'date': 'x'}).status_code == 400
    # Un día con cierre: no
    _close(client, h)
    assert client.post('/api/cash_closing/closed-days', headers=h, json={'date': DAY}).status_code == 409
    # Solo el admin
    sales = _headers(app, 'sales')
    assert client.post('/api/cash_closing/closed-days', headers=sales, json={'date': '2026-12-25'}).status_code == 403
    assert '2026-12-25' in pending()
