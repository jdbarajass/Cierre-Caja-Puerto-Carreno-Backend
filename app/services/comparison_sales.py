"""
Facturas para el Comparativo de tiendas y Ventas Mensuales: los días cerrados salen de la copia
propia (InvoiceFact + PaymentFact) y solo el resto se le pide a Alegra.

Antes se bajaban de Alegra todas las facturas del rango, día por día: el mes
completo de las dos tiendas pasaba de 170 s y la pantalla se rendía a los 180.

Un día se toma de la copia solo si da LO MISMO que Alegra; si no, ese día se
consulta en vivo:
  - está cargado y se cargó después de cerrar la tienda (DAY_CLOSED_HOUR);
  - si se cargó antes de la medianoche, además Alegra confirma que ese día
    sigue teniendo el mismo número de facturas (una consulta corta);
  - los recibos guardados de CADA factura activa suman lo pagado (`total_paid`).
    La copia no guarda `paymentForm`, así que sin recibos completos no se puede
    saber el medio de pago (también excluye todo lo anterior a PAYMENTS_START).

Las facturas de la copia se devuelven con el formato de /api/v1/invoices para
pasar por el mismo cálculo de siempre (AlegraClient.build_sales_summary).

Límite conocido (igual que Clientes, Prendas y Metas): la copia repasa cada
noche los últimos 3 días; una factura anulada en Alegra más tarde que eso se
sigue viendo como venta hasta que se vuelva a cargar su día.
"""
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Tuple

from app.models.invoice_fact import InvoiceFact, InvoiceSyncDay
from app.models.month_sheet import PaymentFact
from app.services.nightly_run import DAY_CLOSED_HOUR
from app.services.payment_facts import PAYMENTS_START

logger = logging.getLogger(__name__)

COLOMBIA_UTC_HOURS = 5   # synced_at se guarda en UTC sin zona


def stored_days(store: str, start: date, end: date, today: date) -> Dict[date, Dict[str, Any]]:
    """
    {día: {'invoices': [...], 'count': n, 'settled': bool}} de los días que se
    pueden tomar de la copia. settled=False: se cargó la misma noche y falta
    confirmar con Alegra que no entró otra factura. Usa la base de datos:
    llamar en el hilo del request.
    """
    start, end = max(start, PAYMENTS_START), min(end, today - timedelta(days=1))
    if start > end:
        return {}

    days: Dict[date, Dict[str, Any]] = {}
    for row in InvoiceSyncDay.query.filter(
            InvoiceSyncDay.store_code == store, InvoiceSyncDay.date >= start, InvoiceSyncDay.date <= end):
        midnight = datetime.combine(row.date + timedelta(days=1), datetime.min.time()) \
            + timedelta(hours=COLOMBIA_UTC_HOURS)
        closed = midnight - timedelta(hours=24 - DAY_CLOSED_HOUR)
        if row.synced_at and row.synced_at >= closed:
            days[row.date] = {'invoices': [], 'count': row.invoice_count or 0, 'settled': row.synced_at >= midnight}
    if not days:
        return {}

    payments: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in PaymentFact.query.filter(
            PaymentFact.store_code == store, PaymentFact.invoice_date >= start, PaymentFact.invoice_date <= end):
        payments[p.invoice_id].append({'amount': p.amount, 'paymentMethod': p.payment_method or ''})

    for f in InvoiceFact.query.filter(
            InvoiceFact.store_code == store, InvoiceFact.date >= start, InvoiceFact.date <= end):
        if f.date not in days:
            continue
        paid = [] if f.voided else payments.get(f.alegra_id, [])
        if not f.voided and (f.total_paid is None or abs(sum(p['amount'] for p in paid) - f.total_paid) > 1
                             or any(not p['paymentMethod'] for p in paid)):
            del days[f.date]   # pagos incompletos en la copia: ese día, en vivo
            continue
        days[f.date]['invoices'].append({
            'id': f.alegra_id, 'date': f.date.isoformat(), 'total': f.total,
            'status': 'void' if f.voided else 'closed', 'payments': paid,
            # Para el detalle de anuladas de Ventas Mensuales
            'numberTemplate': {'fullNumber': f.number or 'N/A'}, 'client': {'name': f.client_name or 'Desconocido'},
        })
    return {d: v for d, v in days.items() if len(v['invoices']) == v['count']}


def invoices_in_range(client, store: str, start: date, end: date, today: date) -> List[Dict[str, Any]]:
    """
    Todo junto para un request de UNA tienda (Ventas Mensuales). Los días que
    Alegra no entregó salen en el header X-Alegra-Failed-Days, como siempre.
    Si la copia falla, se le pide todo a Alegra.
    """
    from app.models.user import db
    from app.services.alegra_client import _report_failed_days
    try:
        stored = stored_days(store, start, end, today)
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.warning(f'Copia de facturas de {store}, se usa Alegra: {e}')
        stored = {}
    sales = sales_invoices(client, start, end, stored)
    if sales['failed_days']:
        _report_failed_days(sales['failed_days'])
    return sales['invoices']


def _segments(days: List[date]) -> List[Tuple[date, date]]:
    """Días sueltos → tramos seguidos."""
    out: List[Tuple[date, date]] = []
    for d in days:
        if out and out[-1][1] + timedelta(days=1) == d:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def _still_same(client, day: date, count: int) -> bool:
    try:
        return client.count_invoices(day.isoformat()) == count
    except Exception as e:  # noqa: BLE001 - sin confirmación, el día se pide completo
        logger.warning(f'Comparativo: no se pudo confirmar el {day} con Alegra: {e}')
        return False


def sales_invoices(client, start: date, end: date, stored: Dict[date, Dict[str, Any]]) -> Dict[str, Any]:
    """
    {'invoices', 'failed_days', 'copy_days'} del rango: copia + Alegra. Corre en
    un hilo por tienda (sin base de datos ni contexto de Flask).
    """
    invoices, live, copy_days = [], [], 0
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        saved = stored.get(day)
        if saved and (saved['settled'] or _still_same(client, day, saved['count'])):
            invoices += saved['invoices']
            copy_days += 1
        else:
            live.append(day)

    failed: List[str] = []
    for first, last in _segments(live):
        client.last_failed_days = []
        try:
            invoices += client.get_all_invoices_in_range(first.isoformat(), last.isoformat())
            failed += client.last_failed_days or []
        except Exception as e:
            # Un solo día lanza el error; si es todo lo pedido, la tienda queda "no disponible"
            if first == start and last == end:
                raise
            logger.error(f'Comparativo: Alegra no entregó {first} a {last}: {e}')
            failed += [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    return {'invoices': invoices, 'failed_days': failed, 'copy_days': copy_days}
