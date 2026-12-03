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
"""
import logging
import threading
import time
from datetime import datetime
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
    try:
        return catch_up()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Sincronización de último recurso falló (se reintenta en la próxima revisión): {e}",
                     exc_info=True)
        return []


def reset_throttle() -> None:
    """Para las pruebas: la próxima llamada revisa sin esperar."""
    global _last_check
    with _lock:
        _last_check = None
