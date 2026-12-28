"""
Comisión de las vendedoras por venta del mes (pedido del usuario, 2026-12-28).

Si la venta del mes de la tienda SUPERA el tope (Carreño $120.000.000,
Primavera $85.000.000), ellas ganan `pct` % de la venta del mes (0,07 % al
empezar). El cálculo lo hace la pantalla con la venta del mes que ya muestra
(tarjeta "Venta del mes" de Cierre de Caja); aquí solo se guarda la
configuración por tienda en app_settings ('sales_commission', JSON). Todos la
ven; solo el admin (no el de solo lectura) cambia el porcentaje y el tope.
"""
import json
from datetime import datetime
from typing import Any, Dict

from app.models.app_setting import AppSetting
from app.models.user import db
from app.stores import store_setting_key

SETTING_KEY = 'sales_commission'

DEFAULT_PCT = 0.07
DEFAULT_THRESHOLDS = {'carreno': 120_000_000, 'primavera': 85_000_000}
PCT_LIMITS = (0, 100)
THRESHOLD_LIMITS = (1, 100_000_000_000)


def get_config(store: str) -> Dict[str, Any]:
    row = AppSetting.query.get(store_setting_key(SETTING_KEY, store))
    saved = {}
    if row and row.value:
        try:
            saved = json.loads(row.value)
        except ValueError:
            saved = {}
    return {
        'pct': saved.get('pct', DEFAULT_PCT),
        'threshold': saved.get('threshold', DEFAULT_THRESHOLDS.get(store, 0)),
    }


def save_config(store: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Guarda el % y/o el tope que vengan en data (lo que no venga, queda igual)."""
    current = get_config(store)
    if 'pct' in data:
        try:
            pct = float(data['pct'])
        except (TypeError, ValueError):
            raise ValueError('El porcentaje no es un número')
        low, high = PCT_LIMITS
        if not low <= pct <= high:
            raise ValueError(f'El porcentaje debe estar entre {low} y {high}')
        current['pct'] = round(pct, 4)
    if 'threshold' in data:
        try:
            threshold = float(data['threshold'])
        except (TypeError, ValueError):
            raise ValueError('El tope no es un número')
        low, high = THRESHOLD_LIMITS
        if not low <= threshold <= high:
            raise ValueError('El tope debe ser mayor que 0 y menor que 100.000 millones')
        current['threshold'] = int(round(threshold))
    if 'pct' not in data and 'threshold' not in data:
        raise ValueError('No hay nada para guardar')
    key = store_setting_key(SETTING_KEY, store)
    row = AppSetting.query.get(key)
    if row is None:
        row = AppSetting(key=key)
        db.session.add(row)
    row.value = json.dumps(current)
    row.updated_at = datetime.utcnow()
    db.session.commit()
    return current
