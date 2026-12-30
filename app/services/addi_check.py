"""
Venta de Addi que quedó en otra cuenta en Alegra (2026-12-30).

Caso real (Carreño, 29-dic-2026): la KPC5766 por $148.000 se vendió por Addi y
en Alegra quedó en QR. El cierre salió exitoso porque lo escrito se compara con
Alegra, y Alegra era lo que estaba mal. Hace falta un dato que NO salga de
Alegra: cuánto se vendió ese día según Addi. Se pide al confirmar el cierre y
se guarda en `cash_closings`:

- `addi_revisado_at`: cuándo se respondió la pregunta (NULL = cierre viejo o
  tienda que no usa Addi: no se avisa nada).
- `addi_reportado`: lo que dice Addi (NULL = "no puedo revisarlo ahora").
- `addi_alegra`: lo que Alegra tenía en ADDI en ese momento.

El aviso (`pending-dates.addi_checks`) se calcula en vivo y se quita solo al
corregir el medio de pago en Alegra o en Cuentas → Mes. Es solo un aviso: no
cambia el estado del cierre, los saldos ni impide pasarlo a Cuentas.
"""
from collections import defaultdict
from datetime import date
from typing import Any, Dict, List

from app.models.cash_closing import CashClosing
from app.models.month_sheet import PaymentFact
from app.services.payment_facts import TRANSFER_LABELS, classify_payment
from app.utils.formatters import normalize_payment_method, safe_number

TOLERANCE = 100  # igual que la validación del cierre
MEDIO_LABELS = {**TRANSFER_LABELS, 'efectivo': 'Efectivo', 'ahorro': 'Datáfono débito',
                'credito': 'Datáfono crédito', 'otro': 'Otro medio'}


def store_uses_addi(store: str) -> bool:
    """Solo se pregunta en una tienda que ya ha vendido por Addi."""
    return PaymentFact.for_store(store).filter(PaymentFact.medio == 'addi').first() is not None


def invoice_payments(invoices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Cada pago del día con su factura y su cuenta: [{'factura', 'key', 'label',
    'valor'}]. Usa la misma clasificación que `transfer_breakdown`.
    """
    out = []
    for inv in invoices or []:
        number = (inv.get('numberTemplate') or {}).get('fullNumber') or inv.get('number') or inv.get('id') or ''
        for p in inv.get('payments') or []:
            method = normalize_payment_method(p.get('paymentMethod') or '')
            bank = p.get('bankAccount') or ''
            name = bank.get('name') if isinstance(bank, dict) else bank
            key, review = classify_payment(method, name)
            if method == 'transfer' and (review or key not in TRANSFER_LABELS):
                key = 'sin_identificar'
            out.append({'factura': str(number), 'key': key, 'label': MEDIO_LABELS.get(key, 'Otro medio'),
                        'valor': int(safe_number(p.get('amount', 0)))})
    return out


def _addi_in_alegra(closing: CashClosing, facts: List[PaymentFact], corrections) -> float:
    """
    Addi del día con las correcciones de Cuentas → Mes. Los recibos guardados
    solo sirven si se trajeron DESPUÉS del cierre (antes pueden faltar ventas);
    si no, se usa lo que Alegra tenía al enviar el cierre.
    """
    fresh = facts and max(f.synced_at for f in facts) >= closing.addi_revisado_at
    base = sum(f.amount for f in facts if f.medio == 'addi') if fresh else float(closing.addi_alegra or 0)
    return base + sum((c.to_medio == 'addi') * c.amount - (c.from_medio == 'addi') * c.amount for c in corrections)


def pending_checks(store: str, start: date, end: date) -> List[Dict[str, Any]]:
    """Cierres (end incluido) donde Addi no coincide con Alegra o quedó sin revisar."""
    from app.services.month_sheet import corrections as month_corrections
    closings = CashClosing.for_store(store).filter(
        CashClosing.closing_date >= start, CashClosing.closing_date <= end,
        CashClosing.addi_revisado_at.isnot(None)).order_by(CashClosing.closing_date).all()
    if not closings:
        return []
    # Una sola consulta de recibos y una de correcciones para todos los días:
    # este aviso se pide en cada cambio de página.
    first, last = closings[0].closing_date, closings[-1].closing_date
    facts_by_day, corrections_by_day = defaultdict(list), defaultdict(list)
    for f in PaymentFact.for_store(store).filter(PaymentFact.invoice_date >= first, PaymentFact.invoice_date <= last):
        facts_by_day[f.invoice_date].append(f)
    for m in month_corrections(store, first, last):
        corrections_by_day[m.date].append(m)
    out = []
    for c in closings:
        day = c.closing_date
        if c.addi_reportado is None:
            out.append({'date': day.isoformat(), 'status': 'sin_revisar'})
            continue
        facts = facts_by_day[day]
        in_alegra = _addi_in_alegra(c, facts, corrections_by_day[day])
        diff = c.addi_reportado - in_alegra
        if abs(diff) < TOLERANCE:
            continue
        # Falta en Addi: la venta está en otro medio. Sobra: está en Addi sin serlo.
        candidates = [f for f in facts if (f.medio != 'addi') == (diff > 0)
                      and abs(f.amount - abs(diff)) < TOLERANCE]
        out.append({
            'date': day.isoformat(), 'status': 'no_coincide',
            'reportado': int(c.addi_reportado), 'alegra': int(in_alegra), 'diferencia': int(diff),
            'candidatas': [{'factura': f.invoice_number or f.invoice_id,
                            'label': MEDIO_LABELS.get(f.medio, 'Otro medio'), 'valor': f.amount}
                           for f in candidates],
        })
    return out
