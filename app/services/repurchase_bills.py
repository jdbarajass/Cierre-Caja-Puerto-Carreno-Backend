"""
Facturas de recompra: ver y pagar en Alegra las facturas de proveedor
pendientes (Cuentas Recompras → "Facturas por pagar"). Modelo y contexto en
app/models/repurchase_bill.py.

Flujo (un clic del admin):
  1. `open_bills`: facturas de proveedor ABIERTAS del periodo con las prendas
     y el total de cada una, y la suma de todas (lo que debe llegar a la tienda).
  2. `pay_bills`: paga las facturas que el admin vio, una por una, con un
     egreso en Alegra por factura (como se hacía a mano) desde la cuenta de
     efectivo de la tienda. Antes de pagar cada una se vuelve a leer de Alegra:
     si ya no tiene saldo (alguien la pagó, o un intento anterior sí alcanzó a
     crear el pago) NO se paga otra vez. Si Alegra no responde al crear el
     pago, se vuelve a leer la factura para saber si quedó pagada.

No toca las cuentas de la plataforma, el saldo de Jhonatan ni Llegadas (las
prendas de la factura no cambian al pagarla).
"""
import logging
import zlib
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import text

from app.exceptions import AlegraConnectionError, CierreCajaException
from app.models.repurchase_bill import RepurchaseBillBatch
from app.models.user import db
from app.utils.formatters import safe_number

logger = logging.getLogger(__name__)

MAX_BILLS_PER_BATCH = 60
PAYMENT_METHOD = 'cash'
MARK = '[KOAJ-RB-{batch}]'
# Base de las llaves de pg_advisory_lock del pago (una por tienda); distinta
# de la carga de facturas (invoice_facts.SYNC_LOCK_KEY_BASE).
PAY_LOCK_KEY_BASE = 7420261122_000_000


class RepurchaseBillError(ValueError):
    """Error de validación con mensaje para el usuario (400)."""


def _int(value) -> int:
    return int(round(safe_number(value)))


def bill_number(bill: Dict[str, Any]) -> str:
    template = bill.get('numberTemplate') or {}
    return str(template.get('fullNumber') or template.get('number') or bill.get('number') or bill.get('id'))


def bill_balance(bill: Dict[str, Any]) -> int:
    """Saldo por pagar de una factura de /api/v1/bills."""
    if bill.get('balance') is not None:
        return _int(bill.get('balance'))
    return _int(bill.get('total')) - _int(bill.get('totalPaid'))


def bill_summary(bill: Dict[str, Any]) -> Dict[str, Any]:
    """Una factura de proveedor con sus prendas contadas."""
    provider = bill.get('provider') or {}
    items = []
    for item in (bill.get('purchases') or {}).get('items') or []:
        quantity = _int(item.get('quantity'))
        if quantity <= 0:
            continue
        price = _int(item.get('price'))
        items.append({'name': str(item.get('name') or 'Sin nombre'), 'quantity': quantity, 'price': price,
                      'total': _int(item.get('total')) if item.get('total') is not None else quantity * price})
    return {
        'id': str(bill.get('id')),
        'number': bill_number(bill),
        'date': str(bill.get('date') or '')[:10],
        'provider_id': str(provider.get('id')) if provider.get('id') is not None else None,
        'provider_name': provider.get('name') or 'Sin proveedor',
        'units': sum(i['quantity'] for i in items),
        'total': _int(bill.get('total')),
        'paid': _int(bill.get('totalPaid')),
        'balance': bill_balance(bill),
        'items': items,
    }


def totals_of(bills: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    bills = list(bills)
    return {'bills': len(bills), 'units': sum(b['units'] for b in bills),
            'amount': sum(b['total'] for b in bills), 'balance': sum(b['balance'] for b in bills)}


def find_bank_account(client, name: str) -> Dict[str, Any]:
    """Cuenta de Alegra con ese nombre (sin importar mayúsculas). Error claro si no existe."""
    accounts = client.get_bank_accounts()
    wanted = name.strip().lower()
    for acc in accounts:
        if str(acc.get('name') or '').strip().lower() == wanted and str(acc.get('status') or 'active') == 'active':
            return {'id': str(acc.get('id')), 'name': acc.get('name')}
    names = ', '.join(str(a.get('name')) for a in accounts) or 'ninguna'
    raise RepurchaseBillError(f'No se encontró la cuenta "{name}" en Alegra para pagar. Cuentas: {names}.')


def open_bills(client, start: date, end: date) -> Dict[str, Any]:
    """Facturas de proveedor abiertas del periodo (más vieja primero) y su suma."""
    bills = [bill_summary(b) for b in client.get_open_bills(start.isoformat(), end.isoformat())]
    bills = [b for b in bills if b['balance'] > 0]
    bills.sort(key=lambda b: (b['date'], int(b['id']) if b['id'].isdigit() else 0))
    return {'bills': bills, 'totals': totals_of(bills)}


@contextmanager
def store_pay_lock(store_code: str):
    """Un solo pago a la vez por tienda (doble clic, dos pestañas). Fuera de Postgres no bloquea."""
    if db.engine.dialect.name != 'postgresql':
        yield True
        return
    key = PAY_LOCK_KEY_BASE + zlib.crc32(store_code.encode()) % 1_000_000
    conn = db.engine.connect()
    try:
        acquired = bool(conn.execute(text('SELECT pg_try_advisory_lock(:k)'), {'k': key}).scalar())
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text('SELECT pg_advisory_unlock(:k)'), {'k': key})
    finally:
        conn.close()


def _payment_ref(payment: Dict[str, Any]) -> Dict[str, Optional[str]]:
    template = payment.get('numberTemplate') or {}
    number = template.get('fullNumber') or template.get('number') or payment.get('number')
    return {'payment_id': str(payment.get('id')) if payment.get('id') is not None else None,
            'payment_number': str(number) if number is not None else None}


def _last_payment(bill: Dict[str, Any]) -> Dict[str, Any]:
    payments = [p for p in (bill.get('payments') or []) if str(p.get('status') or 'open') != 'void']
    return payments[-1] if payments else {}


def _message(e: Exception) -> str:
    msg = getattr(e, 'message', None) or str(e)
    details = (getattr(e, 'payload', None) or {}).get('details') or {}
    resp = details.get('response') if isinstance(details, dict) else None
    if isinstance(resp, dict) and resp.get('message'):
        msg = f"{msg}: {resp['message']}"
    return msg[:300]


def _pay_one(client, batch_id: int, account: Dict[str, Any], payment_date: date,
             start: date, end: date, bill_id: str) -> Dict[str, Any]:
    """Paga una factura. Devuelve su renglón del lote (nunca lanza por errores de Alegra)."""
    try:
        fresh = client.get_bill(bill_id)
    except CierreCajaException as e:
        return {'id': bill_id, 'number': bill_id, 'status': 'error', 'units': 0, 'total': 0, 'balance': 0,
                'error': f'No se pudo leer la factura en Alegra: {_message(e)}'}
    row = {k: v for k, v in bill_summary(fresh).items() if k != 'items'}
    row.update({'status': 'pendiente', 'payment_id': None, 'payment_number': None, 'error': None})

    if str(fresh.get('status') or '').lower() == 'void':
        return {**row, 'status': 'error', 'error': 'La factura está anulada en Alegra'}
    if not (start.isoformat() <= row['date'] <= end.isoformat()):
        return {**row, 'status': 'error', 'error': 'La factura no es del periodo consultado'}
    if row['balance'] <= 0:
        return {**row, 'status': 'ya_pagada', **_payment_ref(_last_payment(fresh))}
    if not row['provider_id']:
        return {**row, 'status': 'error', 'error': 'La factura no tiene proveedor en Alegra'}

    payload = {
        'date': payment_date.isoformat(),
        'type': 'out',
        'paymentMethod': PAYMENT_METHOD,
        'bankAccount': {'id': account['id']},
        'client': {'id': row['provider_id']},
        'bills': [{'id': row['id'], 'amount': row['balance']}],
        'observations': f"{MARK.format(batch=batch_id)} Recompra pagada desde la plataforma KOAJ",
    }
    try:
        payment = client.create_payment(payload)
        return {**row, 'status': 'pagada', 'paid_now': row['balance'], **_payment_ref(payment)}
    except AlegraConnectionError as e:
        # Alegra pudo haber creado el pago sin responder: se mira la factura otra vez.
        try:
            again = client.get_bill(bill_id)
            if bill_balance(again) <= 0:
                return {**row, 'status': 'pagada', 'paid_now': row['balance'], **_payment_ref(_last_payment(again))}
        except CierreCajaException:
            return {**row, 'status': 'error',
                    'error': f'{_message(e)}. Revisa en Alegra si quedó pagada antes de volver a intentar.'}
        return {**row, 'status': 'error', 'error': _message(e)}
    except CierreCajaException as e:
        return {**row, 'status': 'error', 'error': _message(e)}


def _finish(batch: RepurchaseBillBatch, rows: List[Dict[str, Any]]) -> None:
    paid = [r for r in rows if r['status'] == 'pagada']
    batch.bills = rows
    batch.paid_bills = len(paid)
    batch.total_units = sum(r['units'] for r in paid)
    batch.total_amount = sum(r['total'] for r in paid)
    batch.paid_amount = sum(r.get('paid_now', 0) for r in paid)
    pending = [r for r in rows if r['status'] == 'pendiente']
    errors = [r for r in rows if r['status'] == 'error']
    if pending:
        batch.status = 'pagando'
    elif not errors:
        batch.status = 'pagado'
    elif paid:
        batch.status = 'parcial'
    else:
        batch.status = 'fallido'


def pay_bills(client, store_code: str, bill_ids: List[str], start: date, end: date,
              account_name: str, payment_date: date, user_id=None, notes=None,
              counted_units=None) -> RepurchaseBillBatch:
    """
    Paga en Alegra las facturas `bill_ids` (las que el admin vio en la lista)
    y guarda el lote. Errores de validación → RepurchaseBillError. Si falla una
    factura las demás siguen; el lote queda guardado factura por factura.
    """
    ids = list(dict.fromkeys(str(i).strip() for i in (bill_ids or []) if str(i).strip()))
    if not ids:
        raise RepurchaseBillError('No hay facturas para pagar')
    if len(ids) > MAX_BILLS_PER_BATCH:
        raise RepurchaseBillError(f'Máximo {MAX_BILLS_PER_BATCH} facturas por pago')
    if start > end:
        raise RepurchaseBillError('La fecha inicial es mayor que la final')

    account = find_bank_account(client, account_name)
    batch = RepurchaseBillBatch(
        store_code=store_code, status='pagando', payment_date=payment_date,
        period_start=start, period_end=end, bank_account_id=account['id'],
        bank_account_name=account['name'], created_by=user_id,
        notes=(notes or '').strip() or None, counted_units=counted_units,
    )
    batch.bills = [{'id': i, 'number': i, 'status': 'pendiente', 'units': 0, 'total': 0, 'balance': 0} for i in ids]
    db.session.add(batch)
    db.session.commit()   # el lote existe antes de tocar Alegra (su id va en la marca del pago)

    rows = batch.bills
    for n, bill_id in enumerate(ids):
        try:
            rows[n] = _pay_one(client, batch.id, account, payment_date, start, end, bill_id)
        except Exception as e:  # error inesperado: se marca y se sigue con las demás
            logger.error(f"[{store_code}] Lote recompra {batch.id}, factura {bill_id}: {e}", exc_info=True)
            rows[n] = {**rows[n], 'status': 'error',
                       'error': 'Error inesperado. Revisa en Alegra si quedó pagada antes de volver a intentar.'}
        _finish(batch, rows)
        db.session.commit()   # avance guardado por factura
        logger.info(f"[{store_code}] Lote recompra {batch.id}: factura {bill_id} -> {rows[n]['status']}")
    return batch
