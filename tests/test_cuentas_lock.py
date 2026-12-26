"""Contraseña de Cuentas para el admin de solo lectura (app/services/cuentas_lock.py)."""
import pytest

from tests.test_multi_store import app, _token, _headers  # noqa: F401  (fixture app)

CLAVE = 'Prueba#Clave$1'
CUENTAS = ['/api/accounts', '/api/accounts/movements', '/api/accounts/important-notes', '/api/accounts/sync-status',
           '/api/expenses?year=2026&month=10', '/api/expenses/fixed?year=2026&month=10', '/api/inter-store-debt',
           '/api/month-sheet?year=2026&month=10', '/api/monthly-summary?year=2026', '/api/loans',
           '/api/radiografia/month?year=2026&month=10', '/api/radiografia/year?year=2026',
           '/api/repurchase', '/api/repurchase/purchases', '/api/repurchase-bills/batches']


@pytest.fixture(autouse=True)
def _lock(app):  # noqa: F811
    app.config.update(CUENTAS_LOCK=True, CUENTAS_PASSWORD=CLAVE)


def _unlock(client, headers, password=CLAVE):
    return client.post('/auth/cuentas-unlock', json={'password': password}, headers=headers)


def _with_pass(client, headers):
    return {**headers, 'X-Cuentas-Token': _unlock(client, headers).get_json()['token']}


@pytest.mark.parametrize('path', CUENTAS)
def test_sin_contrasena_no_ve_ningun_dato_de_cuentas(app, client, path):  # noqa: F811
    h = _headers(_token(app, 7, 'viewer'), 'primavera')
    r = client.get(path, headers=h)
    assert r.status_code == 423
    assert set(r.get_json()) == {'success', 'cuentas_locked', 'message'}
    assert client.get(path, headers=_with_pass(client, h)).status_code == 200
    # El admin normal nunca la necesita
    assert client.get(path, headers=_headers(_token(app, 1, 'admin'), 'primavera')).status_code == 200


def test_todas_las_rutas_get_de_cuentas_estan_protegidas(app, client):  # noqa: F811
    from app.services.cuentas_lock import PROTECTED_BLUEPRINTS
    h = _headers(_token(app, 7, 'viewer'))
    rules = [r for r in app.url_map.iter_rules()
             if r.endpoint.split('.')[0] in PROTECTED_BLUEPRINTS and 'GET' in r.methods]
    assert {r.endpoint.split('.')[0] for r in rules} == PROTECTED_BLUEPRINTS
    for rule in rules:
        assert '<' not in rule.rule
        assert client.get(rule.rule, headers=h).status_code == 423, rule.rule


def test_lo_demas_sigue_abierto_y_sigue_sin_poder_modificar(app, client):  # noqa: F811
    h = _headers(_token(app, 7, 'viewer'))
    for path in ('/api/stores', '/api/users', '/api/employee-records/summary', '/api/notes-tasks/operational'):
        assert client.get(path, headers=h).status_code == 200, path
    h = _with_pass(client, h)
    assert client.post('/api/expenses', json={}, headers=h).status_code == 403


def test_contrasena_incorrecta_y_bloqueo(app, client):  # noqa: F811
    h = _headers(_token(app, 7, 'viewer'))
    for left in (4, 3, 2, 1):
        r = _unlock(client, h, 'otra')
        assert r.status_code == 400 and str(left) in r.get_json()['message'] and 'token' not in r.get_json()
    assert _unlock(client, h, 'otra').status_code == 429
    assert _unlock(client, h).status_code == 429  # ni con la correcta mientras espera
    # Otro usuario de solo lectura no queda bloqueado
    assert _unlock(client, _headers(_token(app, 8, 'viewer'))).status_code == 200
    # Pasada la espera se empieza de cero
    from app.models.app_setting import AppSetting
    from app.models.user import db
    with app.app_context():
        db.session.get(AppSetting, 'cuentas_unlock_7').value = '{"until": "2020-01-01T00:00:00"}'
        db.session.commit()
    assert '4' in _unlock(client, h, 'otra').get_json()['message']
    assert _unlock(client, h).status_code == 200


@pytest.mark.parametrize('body', [None, [], 'x', {}, {'password': ''}, {'password': 5}, {'password': None}])
def test_datos_raros_no_abren(app, client, body):  # noqa: F811
    assert client.post('/auth/cuentas-unlock', json=body,
                       headers=_headers(_token(app, 7, 'viewer'))).status_code == 400


def test_el_pase_es_de_un_usuario_y_se_anula_al_cambiar_o_vencer(app, client):  # noqa: F811
    h = _headers(_token(app, 7, 'viewer'))
    ok = _with_pass(client, h)
    otro = {**_headers(_token(app, 8, 'viewer')), 'X-Cuentas-Token': ok['X-Cuentas-Token']}
    assert client.get('/api/accounts', headers=otro).status_code == 423
    assert client.get('/api/accounts', headers={**h, 'X-Cuentas-Token': 'inventado'}).status_code == 423
    # El pase no sirve como sesión, ni la sesión como pase
    assert client.get('/api/stores', headers=_headers(ok['X-Cuentas-Token'])).status_code == 401
    assert client.get('/api/accounts', headers={**h, 'X-Cuentas-Token': h['Authorization'][7:]}).status_code == 423
    app.config['CUENTAS_PASSWORD'] = 'Nueva#1'
    assert client.get('/api/accounts', headers=ok).status_code == 423
    app.config['CUENTAS_PASSWORD'] = CLAVE
    assert client.get('/api/accounts', headers=ok).status_code == 200
    app.config['JWT_EXPIRATION_HOURS'] = -1
    from app.services import cuentas_lock
    with app.test_request_context(headers={'X-Cuentas-Token': ok['X-Cuentas-Token']}):
        assert cuentas_lock.is_locked_for({'userId': 7, 'read_only': True})


def test_sin_configurar_queda_cerrado(app, client):  # noqa: F811
    app.config['CUENTAS_PASSWORD'] = ''
    h = _headers(_token(app, 7, 'viewer'))
    assert _unlock(client, h, '').status_code == 503
    assert client.get('/api/accounts', headers=h).status_code == 423


def test_admin_y_vendedora_no_reciben_pase(app, client):  # noqa: F811
    assert _unlock(client, _headers(_token(app, 1, 'admin'))).status_code == 400
    assert _unlock(client, _headers(_token(app, 2, 'sales'))).status_code == 400
    assert _unlock(client, {}).status_code == 401


def test_comparativo_no_filtra_datos_de_cuentas(app, client, monkeypatch):  # noqa: F811
    import app.routes.stores as stores
    monkeypatch.setattr(stores, '_sales_metrics', lambda *a, **k: {'total': 1})
    url = '/api/stores/comparison?start_date=2026-10-01&end_date=2026-10-02'
    h = _headers(_token(app, 7, 'viewer'))
    r = client.get(url, headers=h).get_json()
    assert r['cuentas_locked'] is True
    for s in r['stores']:
        assert set(s['operations']) == {'closings_registered', 'period_days', 'closings_with_difference',
                                        'alegra_difference_total'}
    for headers in (_with_pass(client, h), _headers(_token(app, 1, 'admin'))):
        r = client.get(url, headers=headers).get_json()
        assert r['cuentas_locked'] is False
        assert all('accounts_balance' in s['operations'] for s in r['stores'])


def test_el_navegador_puede_mandar_el_pase(client):
    r = client.options('/api/accounts', headers={
        'Origin': 'http://localhost:5173', 'Access-Control-Request-Method': 'GET',
        'Access-Control-Request-Headers': 'authorization,x-cuentas-token,x-store'})
    assert 'x-cuentas-token' in r.headers['Access-Control-Allow-Headers'].lower()
