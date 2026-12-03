"""
Último recurso para pasar los cierres a Cuentas cuando el cron no corrió
(2026-12-03, pedido del usuario).

Caso real: el cierre del 2-dic de las dos tiendas seguía "sin sincronizar"
el 3-dic a las 9 am. GitHub Actions programa los cron "lo mejor que puede":
en nov-2026 la corrida de las 9 pm (02:00 UTC) llegaba entre las 2 y las 6
am, y en dic llegó a correr a la 1:25 pm y a las 6:40 pm del día siguiente
(antes de que se enviaran los cierres de ese día). La de las 5:30 am nunca
alcanzó a correr.

Orden pedido por el usuario:
  1. Cron de las 10 pm Colombia (completo).
  2. Cron de las 5 am Colombia (solo cierres).
  3. Si ninguno corrió: cuando cualquiera entra a la plataforma, ella misma
     pasa a Cuentas los cierres exitosos de días ANTERIORES a hoy que sigan
     pendientes. Este módulo.

Reglas:
  - Solo días anteriores a hoy (hora Colombia) y solo desde las
    AUTO_SYNC_FROM_HOUR (6 am): el cierre de hoy lo sigue pasando el cron
    de las 10 pm, y el de las 5 am tiene su turno primero.
  - Solo cierres que se pueden sincronizar (`can_sync`: exitoso, corregido
    o viejo sin estado). Un cierre no exitoso sigue bloqueado.
  - Las dos tiendas, sin importar en qué tienda esté quien entró.
  - Mismo acreditado que el botón y el cron (`_claim_and_credit_closing`,
    con el UPDATE atómico): nunca se suma dos veces.
  - Revisa como mucho una vez cada CHECK_EVERY_SECONDS por proceso: el
    costo para la petición es una consulta pequeña.
  - Nunca tumba la petición de quien entró: si falla, solo se loguea.

Además (2026-12-03, segundo pedido): si la corrida completa de ayer (copia
de facturas + alertas, app/services/nightly_run.py) no la hizo ningún cron,
la arranca en segundo plano (ver start_pending_full_runs más abajo).
"""
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from flask import current_app, g, has_request_context

from app.models.cash_closing import CashClosing
from app.models.user import db
from app.utils.timezone import get_colombia_now

logger = logging.getLogger(__name__)

AUTO_SYNC_FROM_HOUR = 6
CHECK_EVERY_SECONDS = 300

_lock = threading.Lock()
_last_check: Optional[float] = None


def pending_from_previous_days(today) -> List[CashClosing]:
    """Cierres de días anteriores a `today`, de todas las tiendas, sin pasar a Cuentas y que se pueden pasar."""
    rows = CashClosing.query.filter(
        CashClosing.synced_to_accounts.is_(False),
        CashClosing.closing_date < today,
    ).order_by(CashClosing.closing_date.asc(), CashClosing.store_code.asc()).all()
    return [c for c in rows if c.can_sync]


def catch_up(now: Optional[datetime] = None) -> List[Dict]:
    """Pasa a Cuentas los cierres pendientes de días anteriores. Devuelve los que pasó."""
    now = now or get_colombia_now()
    if now.hour < AUTO_SYNC_FROM_HOUR:
        return []

    # Import tardío: app.routes.accounts importa servicios al cargarse.
    from app.routes.accounts import _claim_and_credit_closing

    synced = []
    for closing in pending_from_previous_days(now.date()):
        store, date_str = closing.store_code, closing.closing_date.isoformat()
        # Lo que se cree mientras se acredita queda en la tienda del cierre,
        # no en la de quien entró (seguro: hoy los movimientos cuelgan de la
        # cuenta, que ya se elige por la tienda del cierre).
        previous_store = getattr(g, 'store_code', None) if has_request_context() else None
        if has_request_context():
            g.store_code = store
        try:
            result = _claim_and_credit_closing(closing, None)
        finally:
            if has_request_context():
                g.store_code = previous_store
        if not result.get('already_synced'):
            logger.warning(f"Sincronización de último recurso: el cierre {date_str} de {store} "
                           f"no lo pasó el cron y se pasó a Cuentas al entrar alguien a la plataforma.")
            synced.append({'store': store, 'date': date_str, 'credited': result.get('credited', [])})
    return synced


def maybe_catch_up() -> List[Dict]:
    """Llamada en cada petición: revisa como mucho una vez cada CHECK_EVERY_SECONDS y nunca lanza error."""
    global _last_check
    if not current_app.config.get('AUTO_SYNC_CLOSINGS', True):
        return []
    with _lock:
        now = time.monotonic()
        if _last_check is not None and now - _last_check < CHECK_EVERY_SECONDS:
            return []
        _last_check = now
    synced = []
    try:
        synced = catch_up()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Sincronización de último recurso falló (se reintenta en la próxima revisión): {e}",
                     exc_info=True)
    try:
        start_pending_full_runs()
    except Exception as e:  # noqa: BLE001 - nunca tumbar la petición
        db.session.rollback()
        logger.error(f"Corrida completa de último recurso no arrancó: {e}", exc_info=True)
    return synced


# ─────────────────────────────────────────────
#  Corrida completa de último recurso (copia de facturas + alertas)
# ─────────────────────────────────────────────
# Si ni el cron de las 10 pm ni el de las 5 am hicieron la corrida completa
# de AYER (app/services/nightly_run.py), la hace quien entre desde las 6 am,
# en segundo plano (tarda hasta un par de minutos: nadie espera). Solo ayer:
# la de hoy le toca al cron de las 10 pm. Si falla (ej. Alegra caído), se
# vuelve a intentar a los FULL_RETRY_SECONDS, no en cada revisión.

FULL_RETRY_SECONDS = 1800

_full_lock = threading.Lock()
_full_running: set = set()
_full_last_attempt: Dict[str, float] = {}


def start_pending_full_runs(now: Optional[datetime] = None) -> List[str]:
    """Arranca la corrida completa de ayer en cada tienda que la tenga pendiente. Devuelve las tiendas."""
    from app.services import nightly_run
    from app.stores import STORES, get_alegra_credentials

    now = now or get_colombia_now()
    if now.hour < AUTO_SYNC_FROM_HOUR:
        return []
    day = now.date() - timedelta(days=1)
    background = current_app.config.get('AUTO_SYNC_BACKGROUND', True)
    app = current_app._get_current_object()

    started = []
    for store in STORES:
        user, password = get_alegra_credentials(store)
        if not user or not password or not nightly_run.full_run_pending(store, day):
            continue
        with _full_lock:
            last = _full_last_attempt.get(store)
            if store in _full_running or (last is not None and time.monotonic() - last < FULL_RETRY_SECONDS):
                continue
            _full_running.add(store)
            _full_last_attempt[store] = time.monotonic()
        started.append(store)
        logger.warning(f"Corrida completa de último recurso: {store} no tenía la del {day} "
                       f"(no la hizo el cron); se hace al entrar alguien a la plataforma.")
        if background:
            threading.Thread(target=_full_run_job, args=(app, store, day),
                             name=f'full-run-{store}', daemon=True).start()
        else:
            _full_run_job(app, store, day)
    return started


def _full_run_job(app, store: str, day) -> None:
    """Copia de facturas + alertas de `day` para la tienda, como el cron (mismo candado de la carga)."""
    from app.routes.daily_alerts import generate_for_day
    from app.routes.invoice_facts import MAX_DAYS_PER_CALL, run_facts_sync
    from app.services import nightly_run
    from app.services.invoice_facts import store_sync_lock
    from app.stores import get_alegra_client

    try:
        # Petición simulada de esa tienda: el código de la carga toma la
        # tienda de la petición en curso (get_current_store).
        with app.test_request_context('/', headers={'X-Store': store}):
            g.store_code = store
            try:
                with store_sync_lock(store) as acquired:
                    if not acquired:
                        logger.info(f'[{store}] Corrida completa de último recurso: otra carga en curso, no se repite.')
                        return
                    if nightly_run.is_pending(store, nightly_run.FACTS, day):
                        body, _ = run_facts_sync(get_alegra_client(store), store, MAX_DAYS_PER_CALL, 3)
                        logger.info(f"[{store}] Corrida completa de último recurso, facturas: success={body['success']} "
                                    f"recientes={body['recent']['synced_days']} error={body['message']}")
                    if nightly_run.is_pending(store, nightly_run.ALERTS, day):
                        generate_for_day(store, day)
            except Exception as e:  # noqa: BLE001
                db.session.rollback()
                logger.error(f'[{store}] Corrida completa de último recurso falló: {e}', exc_info=True)
    finally:
        with _full_lock:
            _full_running.discard(store)


def reset_throttle() -> None:
    """Para las pruebas: la próxima llamada revisa sin esperar."""
    global _last_check
    with _lock:
        _last_check = None
    with _full_lock:
        _full_running.clear()
        _full_last_attempt.clear()
