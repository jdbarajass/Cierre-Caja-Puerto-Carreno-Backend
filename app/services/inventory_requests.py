"""
Solicitudes de ajuste de inventario (docs/PLAN_AJUSTES_INVENTARIO.md).

- find_item: busca una prenda por el código que escriben las vendedoras. En
  Alegra el código va al final del nombre de la variante
  ("CAMISETA NIÑA 39900 / 1054399004"); la referencia suele estar vacía. Los
  ítems sin código (BOLSA PAPEL) usan su id de Alegra como código.
- search_items: buscar por código o por nombre (pantalla); si hay varias,
  devuelve la lista para elegir.
- build_lines: arma los renglones de una solicitud con lo que dice Alegra.
- apply_request: la crea en Alegra (solo admin), una sola vez.
"""
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

GIFT_CARD_KEYWORDS = ('TARJETA REGALO', 'BONO REGALO')
MAX_LINES = 60
MAX_QUANTITY = 999
MAX_CANDIDATES = 20
MARK = '[KOAJ-AJ-{id}]'
STALE_AFTER = timedelta(minutes=5)
NO_ANSWER = 'Alegra no respondió: puede que el ajuste sí se haya creado. Al aceptar de nuevo se revisa primero.'


class RequestError(ValueError):
    """La solicitud no es válida o no se puede aplicar (mensaje para la pantalla)."""


# ─── Buscar la prenda por código ─────────────────────────────────────────────

def normalize_code(code) -> str:
    return re.sub(r'\s+', '', str(code or '')).strip()


def item_code(item: Dict[str, Any]) -> Optional[str]:
    """Código de la prenda: lo que va después del último " / " del nombre (o la referencia)."""
    name = item.get('name') or ''
    if ' / ' in name:
        tail = normalize_code(name.rsplit(' / ', 1)[1])
        if tail:
            return tail
    ref = item.get('reference')
    if isinstance(ref, dict):
        ref = ref.get('reference')
    return normalize_code(ref) or None


def lookup_code(item: Dict[str, Any]) -> Optional[str]:
    """
    Código con el que se guarda la prenda en la solicitud: el suyo o, si no
    tiene (ej. BOLSA PAPEL), el id de Alegra, que es el "Código" que muestra la
    web de Alegra en la ficha del ítem (2026-11-30).
    """
    code = item_code(item)
    if code:
        return code
    return str(item['id']) if item.get('id') is not None else None


def _normalize_text(text) -> str:
    """Mayúsculas, sin tildes ni espacios de más ("niña" -> "NINA")."""
    plain = unicodedata.normalize('NFKD', str(text or ''))
    plain = ''.join(ch for ch in plain if not unicodedata.combining(ch))
    return ' '.join(plain.upper().split())


def _warehouse(item: Dict[str, Any]) -> Dict[str, Any]:
    inv = item.get('inventory') or {}
    warehouses = inv.get('warehouses') or []
    default = next((w for w in warehouses if w.get('isDefault')), None) or (warehouses[0] if warehouses else None)
    return default or {}


def item_summary(item: Dict[str, Any]) -> Dict[str, Any]:
    inv = item.get('inventory') or {}
    wh = _warehouse(item)
    qty = wh.get('availableQuantity', inv.get('availableQuantity'))
    price = None
    for p in item.get('price') or []:
        if isinstance(p, dict) and (p.get('main') or price is None):
            price = p.get('price')
    return {
        'item_id': str(item.get('id')), 'code': lookup_code(item), 'name': item.get('name') or '',
        'available': int(round(float(qty or 0))), 'unit_cost': float(inv.get('unitCost') or 0),
        'price': float(price or 0), 'warehouse_id': str(wh['id']) if wh.get('id') is not None else None,
        'inventoriable': bool(inv),
    }


def _adjustable(item: Dict[str, Any]) -> bool:
    """Se le puede hacer ajuste: no es el ítem padre de unas tallas y tiene bodega."""
    return item.get('type') != 'variantParent' and bool(_warehouse(item))


def _code_matches(items: List[Dict[str, Any]], wanted: str) -> List[Dict[str, Any]]:
    """Por su código; si ninguna lo tiene, por el id de las que no tienen código propio."""
    matches = [it for it in items if item_code(it) == wanted]
    if not matches:
        matches = [it for it in items
                   if not item_code(it) and str(it.get('id')) == wanted and _adjustable(it)]
    return matches


def find_item(items: List[Dict[str, Any]], code) -> Dict[str, Any]:
    wanted = normalize_code(code)
    if not wanted or not wanted.isdigit():
        raise RequestError('Escribe el código de la prenda (solo números).')
    matches = _code_matches(items, wanted)
    if not matches:
        raise RequestError(f'No hay ninguna prenda activa con el código {wanted} en Alegra. Revisa el código.')
    if len(matches) > 1:
        raise RequestError(f'Hay {len(matches)} prendas con el código {wanted} en Alegra: avísale al administrador.')
    summary = item_summary(matches[0])
    if not summary['inventoriable']:
        raise RequestError(f'{summary["name"]} no lleva inventario en Alegra.')
    return summary


def search_items(items: List[Dict[str, Any]], text) -> Dict[str, Any]:
    """
    Buscar por código o por nombre (2026-11-30, para ítems sin código como la
    BOLSA PAPEL). Devuelve {'item': ...} si hay una sola, o {'candidates': [...],
    'total': n} para que la vendedora elija. Solo números = primero el código.
    El nombre se busca por palabras, sin tildes ni mayúsculas ("bolsa papel").
    """
    raw = ' '.join(str(text or '').split())
    if not raw:
        raise RequestError('Escribe el código o el nombre de la prenda.')
    compact = normalize_code(raw)
    if compact.isdigit() and _code_matches(items, compact):
        return {'item': find_item(items, compact)}

    words = _normalize_text(raw).split()
    found = [it for it in items
             if _adjustable(it) and all(w in _normalize_text(it.get('name')) for w in words)]
    summaries = [s for s in (item_summary(it) for it in found) if s['inventoriable'] and s['code']]
    if not summaries:
        if found:
            raise RequestError(f'{found[0].get("name")} no lleva inventario en Alegra.')
        what = 'el código' if compact.isdigit() else 'el nombre'
        raise RequestError(f'No hay ninguna prenda activa con {what} "{raw}" en Alegra. Revisa lo que escribiste.')
    exact = [s for s in summaries if _normalize_text(s['name']) == ' '.join(words)]
    if len(summaries) == 1 or len(exact) == 1:
        return {'item': (exact or summaries)[0]}
    summaries.sort(key=lambda s: s['name'])
    return {'candidates': summaries[:MAX_CANDIDATES], 'total': len(summaries)}


def is_gift_card(name: str) -> bool:
    upper = (name or '').upper()
    return any(k in upper for k in GIFT_CARD_KEYWORDS)


# ─── Armar la solicitud ──────────────────────────────────────────────────────

def _int(value, field: str, minimum: int = 0) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise RequestError(f'{field}: escribe un número entero.')
    if number < minimum or number > MAX_QUANTITY:
        raise RequestError(f'{field}: debe estar entre {minimum} y {MAX_QUANTITY}.')
    return number


def build_lines(kind: str, data: Dict[str, Any], items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Renglones validados contra Alegra. El código, nombre, precio y existencia
    se toman de Alegra (nunca de lo que mande la pantalla).
    - conteo: [{code, physical_qty}] -> sube o baja la diferencia con el sistema.
    - tarjeta_regalo: gift_card_codes [códigos] (entra 1 de cada tarjeta; también
      acepta gift_card_code, uno solo) + lines [{code, quantity}] que salen.
    - cambio_prenda: in_lines [{code, quantity}] que devuelve el cliente + lines
      que se lleva.
    En los dos últimos NUNCA se devuelve plata (regla de la tienda, para todo):
    lo que sale vale igual o más que lo que entra.
    """
    lines: List[Dict[str, Any]] = []
    seen = set()

    def take(code):
        found = find_item(items, code)
        if found['item_id'] in seen:
            raise RequestError(f'El código {found["code"]} está repetido en la solicitud.')
        seen.add(found['item_id'])
        return found

    def line(found, type_, quantity, **extra):
        return {'code': found['code'], 'item_id': found['item_id'], 'name': found['name'], 'type': type_,
                'quantity': quantity, 'system_qty': found['available'], 'price': found['price'], **extra}

    def rows_of(key, empty_message):
        rows = data.get(key) or []
        if not rows:
            raise RequestError(empty_message)
        if len(rows) > MAX_LINES:
            raise RequestError(f'Máximo {MAX_LINES} prendas por solicitud.')
        return rows

    def quantity_of(row, found):
        return _int(row.get('quantity') or 1, f'Cantidad de {found["code"]}', minimum=1)

    def check_never_refund(what_in):
        if price_difference(lines) < 0:
            raise RequestError(
                f'Lo que se lleva ({_money(value_of(lines, "out"))}) vale menos que {what_in} '
                f'({_money(value_of(lines, "in"))}). Nunca se devuelve plata: debe llevar otra prenda '
                'hasta igualar o pasar el valor.')

    def add_out_lines():
        for row in rows_of('lines', 'Agrega la prenda que sale.'):
            found = take(row.get('code'))
            if is_gift_card(found['name']):
                raise RequestError(f'{found["code"]} es una tarjeta regalo: no puede ser la prenda que sale.')
            quantity = quantity_of(row, found)
            if quantity > found['available']:
                raise RequestError(f'{found["code"]}: en Alegra hay {found["available"]} y salen {quantity}. '
                                   'Revisa el código o pide primero un conteo.')
            lines.append(line(found, 'out', quantity))

    if kind == 'conteo':
        for row in rows_of('lines', 'Agrega al menos una prenda.'):
            found = take(row.get('code'))
            physical = _int(row.get('physical_qty'), f'Físico de {found["code"]}')
            diff = physical - found['available']
            if diff == 0:
                raise RequestError(f'{found["code"]}: el físico ({physical}) es igual al sistema, no hay nada que ajustar.')
            lines.append(line(found, 'in' if diff > 0 else 'out', abs(diff), physical_qty=physical))
        return lines

    if kind == 'tarjeta_regalo':
        # Varias tarjetas en una sola redención (ej. 4 de $50.000): cada código es una tarjeta
        codes = [c for c in (data.get('gift_card_codes') or [data.get('gift_card_code')]) if normalize_code(c)]
        if not codes:
            raise RequestError('Escribe el código de la tarjeta regalo.')
        if len(codes) > MAX_LINES:
            raise RequestError(f'Máximo {MAX_LINES} tarjetas por solicitud.')
        for code in codes:
            card = take(code)
            if not is_gift_card(card['name']):
                raise RequestError(f'El código {card["code"]} es {card["name"]}, no una tarjeta regalo.')
            lines.append(line(card, 'in', 1))
        add_out_lines()
        check_never_refund('la tarjeta')
        return lines

    if kind == 'cambio_prenda':
        for row in rows_of('in_lines', 'Agrega la prenda que devuelve el cliente.'):
            found = take(row.get('code'))
            if is_gift_card(found['name']):
                raise RequestError(f'{found["code"]} es una tarjeta regalo: usa "Redimir tarjeta regalo".')
            lines.append(line(found, 'in', quantity_of(row, found)))
        add_out_lines()
        check_never_refund('lo que devuelve')
        return lines

    raise RequestError('Tipo de ajuste no válido.')


def _money(value) -> str:
    return f'${value:,.0f}'.replace(',', '.')


def value_of(lines: List[Dict[str, Any]], type_: str) -> float:
    """Valor a precio de venta de lo que entra ('in') o sale ('out')."""
    return sum((l.get('price') or 0) * l['quantity'] for l in lines if l['type'] == type_)


def price_difference(lines: List[Dict[str, Any]]) -> float:
    """Lo que debe pagar de más el cliente: lo que sale menos lo que entra (precio de venta)."""
    return value_of(lines, 'out') - value_of(lines, 'in')


# ─── Aplicar en Alegra ───────────────────────────────────────────────────────

def observations(req) -> str:
    from app.models.inventory_request import KIND_LABELS
    text = f'{KIND_LABELS.get(req.kind, req.kind)} - pedido por {req.requested_by} desde la plataforma KOAJ'
    if req.excedente_valor:
        text += f'. Excedente {_money(req.excedente_valor)}'
        if req.excedente_medio:
            text += f' ({req.excedente_medio})'
    if req.notes:
        text += f'. {req.notes}'
    return f'{text[:400]} {MARK.format(id=req.id)}'


def _find_existing(client, req) -> Optional[Dict[str, Any]]:
    mark = MARK.format(id=req.id)
    for adj in client.get_inventory_adjustments(req.request_date.isoformat()):
        if mark in (adj.get('observations') or ''):
            return adj
    return None


def build_payload(req, fresh: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Payload de Alegra con existencia y costo del momento (`fresh`: item_id -> item_summary)."""
    warehouses = {fresh[l['item_id']]['warehouse_id'] for l in req.lines}
    if len(warehouses) != 1 or None in warehouses:
        raise RequestError('Las prendas no están en la misma bodega de Alegra: hazlo a mano en Alegra.')
    items = []
    for l in req.lines:
        f = fresh[l['item_id']]
        if l['type'] == 'out' and l['quantity'] > f['available']:
            raise RequestError(f'{l["code"]}: en Alegra hay {f["available"]} y el ajuste quita {l["quantity"]}; '
                               'quedaría en negativo. Pide que revisen o recházala.')
        cost = f['unit_cost'] or f['price']
        items.append({'id': l['item_id'], 'type': l['type'], 'quantity': int(l['quantity']), 'unitCost': round(cost, 2)})
    return {'date': req.request_date.isoformat(), 'observations': observations(req),
            'warehouse': {'id': warehouses.pop()}, 'items': items}


def warnings_for(req, fresh: Dict[str, Dict[str, Any]]) -> List[str]:
    """Avisos para el admin: la existencia cambió desde que la pidieron."""
    out = []
    for l in req.lines:
        f = fresh.get(l['item_id'])
        if f and f['available'] != l.get('system_qty'):
            out.append(f'{l["code"]}: cuando lo pidieron había {l.get("system_qty")} y ahora hay {f["available"]}.')
    return out


def fresh_items(client, req) -> Dict[str, Dict[str, Any]]:
    return {l['item_id']: item_summary(client.get_item(l['item_id'])) for l in req.lines}


def apply_request(client, req, user_id=None, check_existing=False) -> Dict[str, Any]:
    """
    Crea el ajuste en Alegra. Llamar con la solicitud YA marcada 'aplicando'
    (lo hace claim(), que dice si hay que buscar primero uno ya creado).
    Deja la solicitud en 'aplicada', 'pendiente' (Alegra la rechazó o no se
    puede: last_error) o 'revisar' (no se sabe si se creó).
    """
    from app.models.user import db
    from app.exceptions import AlegraConnectionError

    def finish(status, error=None, created=None):
        req.status = status
        req.last_error = error
        req.reviewed_by_user_id = user_id
        req.reviewed_at = datetime.utcnow()
        if created is not None:
            req.alegra_id = str(created.get('id')) if created.get('id') is not None else None
            req.alegra_number = str(created.get('fullNumeration') or created.get('number') or '') or None
        db.session.commit()

    try:
        existing = _find_existing(client, req) if check_existing else None
        if existing:
            finish('aplicada', created=existing)
            return req.to_dict()
        payload = build_payload(req, fresh_items(client, req))
    except RequestError as e:
        finish('revisar' if check_existing else 'pendiente', str(e))
        raise
    except Exception as e:
        # Si había que revisar si ya existía y no se pudo, sigue "por revisar"
        finish('revisar' if check_existing else 'pendiente', f'No se pudo leer Alegra: {getattr(e, "message", str(e))[:300]}')
        raise RequestError('No se pudo leer Alegra. Intenta de nuevo en un momento.') from e

    try:
        created = client.create_inventory_adjustment(payload)
    except AlegraConnectionError as e:
        details = (getattr(e, 'payload', None) or {}).get('details') or {}
        if details.get('status_code'):   # Alegra respondió que no: no se creó
            finish('pendiente', f'Alegra no aceptó el ajuste: {str(details.get("response"))[:300]}')
            raise RequestError('Alegra no aceptó el ajuste. Revisa el motivo en la solicitud.') from e
        finish('revisar', NO_ANSWER)
        raise RequestError('Alegra no respondió. Vuelve a tocar Aceptar: primero se revisa si ya quedó creado.') from e
    except Exception as e:
        finish('revisar', NO_ANSWER)
        raise RequestError('Alegra no respondió. Vuelve a tocar Aceptar: primero se revisa si ya quedó creado.') from e

    finish('aplicada', created=created)
    try:
        client.invalidate_items_cache()
    except Exception:
        pass
    logger.warning(f'[{req.store_code}] Ajuste de inventario {req.alegra_number} creado (solicitud {req.id})')
    return req.to_dict()


def is_stale(req, now: Optional[datetime] = None) -> bool:
    """'aplicando' hace rato: el proceso se cortó a mitad (ej. reinicio del servidor)."""
    now = now or datetime.utcnow()
    return req.status == 'aplicando' and (req.reviewed_at is None or now - req.reviewed_at > STALE_AFTER)


def claim(req, user_id=None) -> Optional[bool]:
    """
    Pasa la solicitud a 'aplicando' solo si sigue abierta (evita aplicarla dos
    veces a la vez). Devuelve None si no se pudo, o si hay que buscar primero
    en Alegra un ajuste ya creado (venía de 'revisar' o de un 'aplicando' viejo).
    """
    from app.models.inventory_request import InventoryRequest, OPEN_STATUSES
    from app.models.user import db
    now = datetime.utcnow()
    check_existing = req.status == 'revisar' or is_stale(req, now)
    allowed = list(OPEN_STATUSES) + (['aplicando'] if is_stale(req, now) else [])
    updated = (InventoryRequest.query
               .filter(InventoryRequest.id == req.id, InventoryRequest.store_code == req.store_code,
                       InventoryRequest.status.in_(allowed), InventoryRequest.status == req.status)
               .update({'status': 'aplicando', 'reviewed_at': now, 'reviewed_by_user_id': user_id},
                       synchronize_session=False))
    db.session.commit()
    if updated != 1:
        return None
    db.session.refresh(req)
    return check_existing
