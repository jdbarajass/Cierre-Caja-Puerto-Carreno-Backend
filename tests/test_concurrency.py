"""
Varias consultas a la vez (gunicorn.conf.py): la configuración del servidor y
los saldos. SQLite no bloquea filas, así que aquí se revisa que toda lectura de
cuentas que se bloquea para cambiar el saldo también lo relea (FOR UPDATE sin
populate_existing deja el saldo viejo si la cuenta ya estaba en la sesión). La
prueba con registros simultáneos de verdad se hizo en Postgres (CHANGELOG).
"""
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _conf(monkeypatch, value=None):
    if value is None:
        monkeypatch.delenv('GUNICORN_THREADS', raising=False)
    else:
        monkeypatch.setenv('GUNICORN_THREADS', value)
    return runpy.run_path(str(ROOT / 'gunicorn.conf.py'))


def test_cuatro_hilos_por_proceso(monkeypatch):
    conf = _conf(monkeypatch)
    assert conf['threads'] == 4
    assert conf['worker_class'] == 'gunicorn_worker.BalancedThreadWorker'
    # Igualarlo a los hilos dejaba consultas atascadas (ver gunicorn_worker.py)
    assert 'worker_connections' not in conf


def test_un_hilo_vuelve_al_comportamiento_anterior(monkeypatch):
    conf = _conf(monkeypatch, '1')
    assert conf['threads'] == 1
    assert 'worker_class' not in conf and 'keepalive' not in conf


def test_todo_bloqueo_de_cuentas_relee_el_saldo():
    found = 0
    for path in (ROOT / 'app').rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        found += text.count('.with_for_update()')
        assert not re.search(r'(?<!\.populate_existing\(\))\.with_for_update\(\)', text), path.name
    assert found >= 7


def test_sincronizar_un_cierre_bloquea_las_cuentas():
    # Desde 2026-12-28 el cierre y sus cuentas se bloquean en _credit_closing_once
    # (una sola transacción, ver tests/test_cierre_sync_atomico.py)
    text = (ROOT / 'app/routes/accounts.py').read_text(encoding='utf-8')
    body = text.split('def _credit_closing_once', 1)[1].split('\ndef ', 1)[0]
    assert '_locked_closing_query(' in body                               # el cierre
    assert body.count('.populate_existing().with_for_update()') == 1   # las cuentas
    assert body.count('db.session.commit()') == 1                       # marca y movimientos juntos
