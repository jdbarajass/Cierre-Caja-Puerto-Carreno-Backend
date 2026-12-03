"""
Corrida completa de la noche, una sola vez por día y por tienda (2026-12-03,
pedido del usuario).

La corrida completa (la que antes solo hacía el cron de las 9 pm) es:
  1. Pasar los cierres a Cuentas (lo mismo que "Sincronizar ahora").
  2. Cargar la copia de facturas: últimos 3 días + hasta 31 días que falten,
     y con ella los pagos por medio (Cuentas → Mes), las llegadas de
     datáfono/Addi, las compras (Llegadas) y el inventario de fin de mes.
  3. Calcular las alertas del día (Dashboard).

Pedido del usuario: cualquiera de las tres (cron de las 10 pm, cron de las
5 am o alguien que entra a la plataforma) hace la corrida completa SI
todavía no se hizo, sin duplicar nada. Por eso cada paso (2 y 3) deja una
marca por tienda con el día que ya quedó hecho (`app_settings`):
  - `nightly_facts_day`: día cuya copia de facturas ya se cargó después de
    que cerró la tienda (lo marca cualquier carga que traiga ese día, también
    el botón del admin).
  - `nightly_alerts_day`: día cuyas alertas ya se calcularon CON la copia de
    ese día cargada (si la copia falló, las alertas se vuelven a calcular
    cuando la copia quede).

El paso 1 siempre corre (cada cierre se pasa una sola vez: UPDATE atómico).
Además, todo lo de los pasos 2 y 3 se puede repetir sin duplicar (la copia
reemplaza el día completo, las llegadas dejan la cuenta con lo que llegó,
las alertas se recalculan): la marca es para no repetir trabajo pesado.

Día que le toca a la corrida (`due_day`): hoy si ya son las 8 pm
(DAY_CLOSED_HOUR, la tienda vende hasta ~8 pm), si no, ayer. Así la de las
10 pm hace hoy y la de las 5 am (o una corrida que GitHub atrasó hasta el
otro día) hace el día anterior.
"""
import logging
from datetime import date, datetime, timedelta
from typing import Optional

from app.models.app_setting import AppSetting
from app.models.user import db
from app.stores import store_setting_key

logger = logging.getLogger(__name__)

DAY_CLOSED_HOUR = 20
FACTS = 'nightly_facts_day'
ALERTS = 'nightly_alerts_day'


def due_day(now: datetime) -> date:
    return now.date() if now.hour >= DAY_CLOSED_HOUR else now.date() - timedelta(days=1)


def done_day(store: str, step: str) -> Optional[date]:
    row = AppSetting.query.get(store_setting_key(step, store))
    if not row or not row.value:
        return None
    try:
        return date.fromisoformat(row.value)
    except ValueError:
        return None


def is_pending(store: str, step: str, day: date) -> bool:
    done = done_day(store, step)
    return done is None or done < day


def mark_done(store: str, step: str, day: date) -> None:
    """Guarda el día como hecho (nunca retrocede la marca). Hace commit."""
    done = done_day(store, step)
    if done is not None and done >= day:
        return
    key = store_setting_key(step, store)
    row = AppSetting.query.get(key)
    if row is None:
        row = AppSetting(key=key, value=day.isoformat())
        db.session.add(row)
    else:
        row.value = day.isoformat()
        row.updated_at = datetime.utcnow()
    db.session.commit()
    logger.info(f'[{store}] Corrida completa: {step} hecho hasta {day}')


def full_run_pending(store: str, day: date) -> bool:
    return is_pending(store, FACTS, day) or is_pending(store, ALERTS, day)
