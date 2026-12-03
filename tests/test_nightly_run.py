"""
Corrida completa una sola vez por día y por tienda (2026-12-03,
app/services/nightly_run.py): cron de las 10 pm, cron de las 5 am o alguien
que entra a la plataforma; la que llegue primero hace la copia de facturas y
las alertas del día que le toca, las demás no repiten.

Alegra simulado: la carga de un día (`sync_day`), los pagos, las compras, el
inventario y el cálculo de alertas se reemplazan por contadores (sin red).
"""
from datetime import date, datetime

import pytest

from app.config import TestingConfig
from app.services import closing_auto_sync, nightly_run

TOKEN = 'token-cron'


@pytest.fixture
def calls():
    return {'facts_days': [], 'alerts': []}


@pytest.fixture
def now():
    return {'value': datetime(2026, 12, 2, 22, 0)}    # 10 pm del 2-dic


@pytest.fixture
def app(tmp_path, monkeypatch, calls, now):
    monkeypatch.setenv('ALEGRA_USER_CARRENO', 'carreno@test.com')
    monkeypatch.setenv('ALEGRA_PASS_CARRENO', 'tok-carreno')
    monkeypatch.setenv('ALEGRA_USER_PRIMAVERA', 'primavera@test.com')
    monkeypatch.setenv('ALEGRA_PASS_PRIMAVERA', 'tok-primavera')
    from app.config import Config
    monkeypatch.setattr(Config, 'DAILY_SYNC_TOKEN', TOKEN)

    from app.routes import daily_alerts as alerts_route
    from app.routes import invoice_facts as facts_route
    from app.services import daily_alerts as alerts_svc
    from app.services import invoice_facts as facts_svc

    clock = lambda: now['value']  # noqa: E731
    for module in (facts_route, alerts_route, closing_auto_sync):
        monkeypatch.setattr(module, 'get_colombia_now', clock)

    def fake_sync_day(client, store, day):
        calls['facts_days'].append((store, day.isoformat()))
        return 0

    monkeypatch.setattr(facts_svc, 'sync_day', fake_sync_day)
    monkeypatch.setattr(facts_svc, 'pending_days', lambda store, start, end: [])
    monkeypatch.setattr(facts_route, '_sync_purchases', lambda store: {'success': True})
    monkeypatch.setattr(facts_route, '_sync_payments', lambda store: {'success': True})
    monkeypatch.setattr(facts_route, '_sync_inventory', lambda store: {'success': True})

    def fake_generate(store, day, items_loader, goals_loader):
        calls['alerts'].append((store, day.isoformat()))
        return {'date': day.isoformat(), 'alerts': [], 'errors': {}}

    monkeypatch.setattr(alerts_svc, 'generate', fake_generate)

    class NightlyTestConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'nightly.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    from app import create_app
    application = create_app(NightlyTestConfig)
    closing_auto_sync.reset_throttle()
    yield application
    closing_auto_sync.reset_throttle()


def _cron(store='carreno'):
    return {'X-Sync-Token': TOKEN, 'X-Store': store}


def _cron_run(client, store='carreno'):
    """Los dos pasos pesados del cron programado (siempre con only_if_pending)."""
    facts = client.post('/api/analytics/invoice-facts/sync', headers=_cron(store),
                        json={'recent_days': 3, 'max_days': 31, 'only_if_pending': True})
    alerts = client.post('/api/analytics/alerts/generate', headers=_cron(store),
                         json={'only_if_pending': True})
    assert facts.status_code == 200, facts.get_json()
    assert alerts.status_code == 200, alerts.get_json()
    return facts.get_json(), alerts.get_json()


def _marks(app, store='carreno'):
    with app.app_context():
        return (nightly_run.done_day(store, nightly_run.FACTS), nightly_run.done_day(store, nightly_run.ALERTS))


def test_dia_que_le_toca():
    assert nightly_run.due_day(datetime(2026, 12, 2, 22, 0)) == date(2026, 12, 2)
    assert nightly_run.due_day(datetime(2026, 12, 2, 20, 0)) == date(2026, 12, 2)
    assert nightly_run.due_day(datetime(2026, 12, 3, 5, 0)) == date(2026, 12, 2)
    assert nightly_run.due_day(datetime(2026, 12, 3, 18, 40)) == date(2026, 12, 2)   # cron atrasado


def test_la_de_las_10_pm_la_hace_y_la_de_las_5_am_no_la_repite(app, client, calls, now):
    facts, alerts = _cron_run(client)
    assert not facts.get('skipped') and not alerts.get('skipped')
    assert ('carreno', '2026-12-02') in calls['facts_days']
    assert calls['alerts'] == [('carreno', '2026-12-02')]
    assert _marks(app) == (date(2026, 12, 2), date(2026, 12, 2))

    before = (list(calls['facts_days']), list(calls['alerts']))
    now['value'] = datetime(2026, 12, 3, 5, 0)
    facts, alerts = _cron_run(client)
    assert facts['skipped'] and alerts['skipped']
    assert (calls['facts_days'], calls['alerts']) == before


def test_si_la_de_las_10_pm_no_corrio_la_hace_la_de_las_5_am(app, client, calls, now):
    now['value'] = datetime(2026, 12, 3, 5, 0)
    facts, alerts = _cron_run(client)
    assert not facts.get('skipped') and not alerts.get('skipped')
    assert ('carreno', '2026-12-02') in calls['facts_days']
    assert calls['alerts'] == [('carreno', '2026-12-02')]


def test_cada_tienda_lleva_su_propia_marca(app, client, calls):
    _cron_run(client, 'carreno')
    assert _marks(app, 'primavera') == (None, None)
    facts, _ = _cron_run(client, 'primavera')
    assert not facts.get('skipped')
    assert _marks(app, 'primavera') == (date(2026, 12, 2), date(2026, 12, 2))


def test_corrida_manual_sin_only_if_pending_siempre_corre(app, client, calls):
    _cron_run(client)
    n = len(calls['facts_days'])
    r = client.post('/api/analytics/invoice-facts/sync', headers=_cron(), json={'recent_days': 3})
    assert r.status_code == 200 and not r.get_json().get('skipped')
    assert len(calls['facts_days']) > n


def test_alertas_sin_copia_del_dia_no_quedan_marcadas(app, client, calls):
    # Si la copia de facturas no se cargó, las alertas se calculan igual pero
    # se vuelven a calcular cuando la copia quede.
    r = client.post('/api/analytics/alerts/generate', headers=_cron(), json={'only_if_pending': True})
    assert r.status_code == 200 and len(calls['alerts']) == 1
    assert _marks(app) == (None, None)
    _cron_run(client)
    assert len(calls['alerts']) == 2 and _marks(app) == (date(2026, 12, 2), date(2026, 12, 2))


def test_si_ningun_cron_corrio_la_hace_quien_entra(app, client, calls, now):
    app.config['AUTO_SYNC_CLOSINGS'] = True
    now['value'] = datetime(2026, 12, 3, 9, 0)
    assert client.get('/health').status_code in (200, 404)

    for store in ('carreno', 'primavera'):
        assert (store, '2026-12-02') in calls['facts_days']
        assert (store, '2026-12-02') in calls['alerts']
        assert _marks(app, store) == (date(2026, 12, 2), date(2026, 12, 2))

    # Volver a entrar no repite nada, y el cron atrasado tampoco
    before = (list(calls['facts_days']), list(calls['alerts']))
    closing_auto_sync.reset_throttle()
    client.get('/health')
    facts, alerts = _cron_run(client)
    assert facts['skipped'] and alerts['skipped']
    assert (calls['facts_days'], calls['alerts']) == before


def test_al_entrar_no_hace_nada_si_el_cron_ya_la_hizo(app, client, calls, now):
    _cron_run(client, 'carreno')
    _cron_run(client, 'primavera')
    before = (list(calls['facts_days']), list(calls['alerts']))

    app.config['AUTO_SYNC_CLOSINGS'] = True
    now['value'] = datetime(2026, 12, 3, 9, 0)
    client.get('/health')
    assert (calls['facts_days'], calls['alerts']) == before


def test_al_entrar_antes_de_las_6_am_le_deja_el_turno_al_cron(app, client, calls, now):
    app.config['AUTO_SYNC_CLOSINGS'] = True
    now['value'] = datetime(2026, 12, 3, 5, 30)
    client.get('/health')
    assert calls['facts_days'] == [] and calls['alerts'] == []


def test_si_alegra_falla_al_entrar_no_tumba_la_peticion_y_reintenta_despues(app, client, calls, now, monkeypatch):
    from app.services import invoice_facts as facts_svc

    def boom(client_, store, day):
        raise RuntimeError('Alegra caído')

    monkeypatch.setattr(facts_svc, 'sync_day', boom)
    app.config['AUTO_SYNC_CLOSINGS'] = True
    now['value'] = datetime(2026, 12, 3, 9, 0)
    assert client.get('/health').status_code in (200, 404)
    assert _marks(app)[0] is None                       # no quedó marcada

    # Dentro de los 30 min no reintenta (aunque pasen las revisiones de 5 min)
    closing_auto_sync._last_check = None
    client.get('/health')
    assert _marks(app)[0] is None


def test_en_segundo_plano_quien_entra_no_espera_y_queda_hecha(app, client, calls, now):
    import threading
    app.config['AUTO_SYNC_CLOSINGS'] = True
    app.config['AUTO_SYNC_BACKGROUND'] = True
    now['value'] = datetime(2026, 12, 3, 9, 0)
    client.get('/health')
    for th in [t for t in threading.enumerate() if t.name.startswith('full-run-')]:
        th.join(timeout=30)
    assert _marks(app, 'carreno') == (date(2026, 12, 2), date(2026, 12, 2))
    assert _marks(app, 'primavera') == (date(2026, 12, 2), date(2026, 12, 2))