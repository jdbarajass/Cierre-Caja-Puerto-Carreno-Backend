"""
Interruptor "los excedentes de QR suman" (pedido del usuario, 2026-12-29).

Solo existe para Carreño y solo toca el excedente que llegó por QR: los de
efectivo, Nequi, Daviplata y datáfono, y todos los de Primavera, suman como
siempre. Empieza APAGADO: el excedente de QR se guarda como dato
(CashClosing.excedente_qr_no_sumado) pero no entra a ningún total ni a Cuentas.

La regla se aplica al ENVIAR el cierre (cash_closing.py) o al corregirlo el
admin (closing_corrections.py) y queda escrita en ese cierre. Por eso prender o
apagar el interruptor nunca cambia un cierre ya enviado ni el saldo de una
cuenta: lo demás (Cuentas, Mes, Año, reparación de cierres) solo lee
`excedente_qr`, que es lo que sí suma.
"""
from datetime import datetime
from typing import Any, Dict

from app.models.app_setting import AppSetting
from app.models.user import db
from app.stores import store_setting_key

SETTING_KEY = 'qr_surplus_counts'
STORES_WITH_SWITCH = ('carreno',)


def counts(store: str) -> bool:
    """¿El excedente de QR suma en los cierres que se envíen ahora?"""
    if store not in STORES_WITH_SWITCH:
        return True
    row = AppSetting.query.get(store_setting_key(SETTING_KEY, store))
    return bool(row and row.value == '1')


def get_config(store: str) -> Dict[str, Any]:
    return {'available': store in STORES_WITH_SWITCH, 'counts': counts(store)}


def save(store: str, value: Any) -> Dict[str, Any]:
    if store not in STORES_WITH_SWITCH:
        raise ValueError('Esta opción solo existe para KOAJ Puerto Carreño')
    if not isinstance(value, bool):
        raise ValueError('Falta decir si los excedentes de QR suman (true) o no (false)')
    key = store_setting_key(SETTING_KEY, store)
    row = AppSetting.query.get(key)
    if row is None:
        row = AppSetting(key=key)
        db.session.add(row)
    row.value = '1' if value else '0'
    row.updated_at = datetime.utcnow()
    db.session.commit()
    return get_config(store)
