"""
Préstamos de cada tienda (Radiografía Fase 0c, docs/PLAN_RADIOGRAFIA.md):
cálculos de cuota, tasa, tabla de pagos y saldo, y el enlace con Cuentas →
Gastos. Modelos en app/models/loan.py.

Reglas del usuario (2026-11-06):
- Cuota "francesa" (fija): cuota = P·r / (1 − (1 + r)^−n). La tasa que no se
  conoce sale de la cuota y el plazo (ESTIMADO) hasta que se escriba la real.
- Mientras un préstamo no tenga tasa, todo el pago baja la deuda. Con tasa,
  cada pago se parte: interés = saldo × tasa (una vez por mes) y el resto baja
  la deuda. El interés es gasto financiero (baja la ganancia); la parte de
  capital es "cuota de crédito" (no baja la utilidad neta, sí lo que quedó).
- Solo se resta lo que se registra a mano. Lo pendiente del mes es un aviso.
- Si se cambia el plazo o la tasa se recalcula la cuota; si se cambia la cuota
  se recalcula la tasa. Todo se recalcula de nuevo, incluso los pagos hechos.
- Seguro (2026-12-09): la cuota del banco trae un seguro fijo al mes que no es
  interés ni baja la deuda. cuota = cuota francesa + seguro; cada mes el pago
  cubre primero el interés, luego el seguro y el resto baja la deuda. Interés
  y seguro son gasto financiero (interest_by_expense devuelve los dos).
"""
import json
import math
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

import pytz

from app.models.loan import PAYMENT_KINDS, Loan, LoanGroupNote, LoanPayment
from app.models.user import db


class LoanError(ValueError):
    """Dato inválido: se responde 400."""


# ─────────────────────────────────────────────
#  Fórmulas
# ─────────────────────────────────────────────

def annuity_payment(principal: float, rate_pct: Optional[float], months: Optional[int]) -> Optional[float]:
    """Cuota fija. None si falta el plazo."""
    if not months or months <= 0 or principal <= 0:
        return None
    r = (rate_pct or 0) / 100
    if r == 0:
        return principal / months
    return principal * r / (1 - (1 + r) ** -months)


def rate_from_payment(principal: float, months: Optional[int], payment: Optional[float]) -> Optional[float]:
    """Tasa mensual % que da esa cuota con ese plazo (búsqueda por mitades).
    None si con esa cuota el préstamo no se paga en ese plazo ni sin intereses."""
    if not months or not payment or principal <= 0 or payment * months < principal:
        return None
    lo, hi = 0.0, 0.5
    for _ in range(200):
        mid = (lo + hi) / 2
        if annuity_payment(principal, mid * 100, months) > payment:
            hi = mid
        else:
            lo = mid
    return round(lo * 100, 4)


def installments_left(balance: float, rate_pct: Optional[float], payment: Optional[float]) -> Optional[int]:
    """Cuántas cuotas faltan con la cuota y la tasa de hoy (ESTIMADO)."""
    if balance <= 0:
        return 0
    if not payment or payment <= 0:
        return None
    r = (rate_pct or 0) / 100
    if r == 0:
        return math.ceil(balance / payment - 1e-9)
    if payment <= balance * r:
        return None  # con esa cuota no alcanza ni para el interés
    return math.ceil(-math.log(1 - balance * r / payment) / math.log(1 + r) - 1e-9)


def _ordered(payments: Iterable[LoanPayment]) -> List[LoanPayment]:
    return sorted(payments, key=lambda p: (p.date, p.id or 0))


def insurance_of(loan: Loan) -> float:
    return loan.monthly_insurance or 0.0


def schedule(loan: Loan, payments: Iterable[LoanPayment]) -> Dict[str, Any]:
    """Tabla de pagos con interés, seguro y capital de cada uno y el saldo después."""
    balance = loan.principal
    r = (loan.monthly_rate_pct or 0) / 100
    ins = insurance_of(loan)
    # Interés del mes (saldo × tasa, con el saldo del primer pago del mes) que
    # falta cubrir: si la cuota se paga en partes, cada parte cubre primero lo
    # que quede de interés de ese mes y el resto baja la deuda.
    month_interest_left: Dict[tuple, float] = {}
    month_insurance_left: Dict[tuple, float] = {}
    rows, interest_total, insurance_total, capital_total, paid_total = [], 0.0, 0.0, 0.0, 0.0
    for p in _ordered(payments):
        interest = insurance = 0.0
        if p.kind == 'ajuste':
            capital = p.amount
        else:
            ym = (p.date.year, p.date.month)
            if r and ym not in month_interest_left:
                month_interest_left[ym] = round(max(balance, 0) * r)
            if r:
                interest = min(month_interest_left[ym], p.amount)
                month_interest_left[ym] -= interest
            if ins:
                month_insurance_left.setdefault(ym, round(ins, 2))
                insurance = min(month_insurance_left[ym], p.amount - interest)
                month_insurance_left[ym] -= insurance
            capital = p.amount - interest - insurance
            interest_total += interest
            insurance_total += insurance
            paid_total += p.amount
        capital_total += capital if p.kind != 'ajuste' else 0
        balance -= capital
        rows.append({
            'id': p.id, 'date': p.date.isoformat(), 'kind': p.kind, 'amount': p.amount,
            'interest': interest, 'insurance': insurance, 'capital': capital, 'balance_after': balance,
            'expense_id': p.expense_id, 'note': p.note,
        })
    return {'rows': rows, 'balance': balance, 'interest_total': interest_total,
            'insurance_total': insurance_total, 'capital_total': capital_total, 'paid_total': paid_total}


def _payments_of(loan_ids: Iterable[int]) -> Dict[int, List[LoanPayment]]:
    out = defaultdict(list)
    ids = list(loan_ids)
    if ids:
        for p in LoanPayment.query.filter(LoanPayment.loan_id.in_(ids)).all():
            out[p.loan_id].append(p)
    return out


def interest_by_expense(expenses: Iterable[Any]) -> Dict[int, float]:
    """Parte de interés + seguro de cada gasto de cuota ligado a un préstamo
    (lo usan Cuentas → Año, el comparativo y la Radiografía para pasarla a
    gasto financiero; el resto de la cuota baja la deuda)."""
    return {k: v['interest'] + v['insurance'] for k, v in finance_cost_by_expense(expenses).items()}


def finance_cost_by_expense(expenses: Iterable[Any]) -> Dict[int, Dict[str, float]]:
    """Interés y seguro, por separado, de cada gasto de cuota con préstamo."""
    loan_ids = {e.loan_id for e in expenses if getattr(e, 'loan_id', None)}
    if not loan_ids:
        return {}
    loans = {l.id: l for l in Loan.query.filter(Loan.id.in_(loan_ids)).all()}
    payments = _payments_of(loan_ids)
    out = {}
    for lid, loan in loans.items():
        if not loan.monthly_rate_pct and not insurance_of(loan):
            continue
        for row in schedule(loan, payments.get(lid, []))['rows']:
            if row['expense_id'] and (row['interest'] or row['insurance']):
                out[row['expense_id']] = {'interest': row['interest'], 'insurance': row['insurance']}
    return out


# ─────────────────────────────────────────────
#  Vista de las tarjetas
# ─────────────────────────────────────────────

def loan_view(loan: Loan, payments: List[LoanPayment], today: date) -> Dict[str, Any]:
    sch = schedule(loan, payments)
    month_payments = [p for p in payments if p.kind != 'ajuste'
                      and (p.date.year, p.date.month) == (today.year, today.month)]
    return {
        'id': loan.id, 'group_name': loan.group_name, 'name': loan.name,
        'principal': loan.principal, 'start_date': loan.start_date.isoformat(),
        'term_months': loan.term_months, 'monthly_rate_pct': loan.monthly_rate_pct,
        'rate_estimated': bool(loan.rate_estimated), 'installment': loan.installment,
        'monthly_insurance': loan.monthly_insurance,
        'due_day': loan.due_day, 'fixed_expense_id': loan.fixed_expense_id, 'active': bool(loan.active),
        'notes': loan.notes, 'history': json.loads(loan.history) if loan.history else [],
        'payments': sch['rows'], 'paid_total': sch['paid_total'], 'interest_total': sch['interest_total'],
        'insurance_total': sch['insurance_total'],
        'capital_total': sch['capital_total'], 'balance': sch['balance'],
        'installments_left': installments_left(sch['balance'], loan.monthly_rate_pct,
                                               (loan.installment - insurance_of(loan)) if loan.installment else None),
        'paid_this_month': sum(p.amount for p in month_payments),
        'pending_this_month': bool(loan.active and sch['balance'] > 0 and not month_payments),
    }


def _notes_from_expenses(cards: Iterable[Dict[str, Any]]) -> None:
    """Los pagos con plata muestran la nota escrita en su gasto (Observaciones),
    también los registrados antes del 2026-12-05 (guardaban solo el concepto)."""
    from app.models.expense import Expense
    rows = [r for g in cards for l in g['loans'] for r in l['payments'] if r['expense_id']]
    if not rows:
        return
    notes = dict(db.session.query(Expense.id, Expense.notes)
                 .filter(Expense.id.in_({r['expense_id'] for r in rows})).all())
    for r in rows:
        text = (notes.get(r['expense_id']) or '').strip()
        if text:
            r['note'] = text


def _colombia_iso(utc_naive: Optional[datetime]) -> Optional[str]:
    """updated_at se guarda en UTC sin zona; se muestra en hora Colombia."""
    if not utc_naive:
        return None
    from app.utils.timezone import COLOMBIA_TZ
    return pytz.utc.localize(utc_naive).astimezone(COLOMBIA_TZ).replace(tzinfo=None).isoformat(timespec='seconds')


def groups(store: str, today: date) -> List[Dict[str, Any]]:
    loans = Loan.for_store(store).order_by(Loan.sort_order.asc(), Loan.id.asc()).all()
    payments = _payments_of(l.id for l in loans)
    cards = {}
    for loan in loans:
        v = loan_view(loan, payments.get(loan.id, []), today)
        g = cards.setdefault(loan.group_name, {'group_name': loan.group_name, 'loans': []})
        g['loans'].append(v)
    _notes_from_expenses(cards.values())
    notes = {n.group_name: n for n in LoanGroupNote.for_store(store).all()}
    out = []
    for g in cards.values():
        note = notes.get(g['group_name'])
        active = [l for l in g['loans'] if l['active']]
        g.update({
            'principal': sum(l['principal'] for l in g['loans']),
            'balance': sum(l['balance'] for l in g['loans']),
            'paid_total': sum(l['paid_total'] for l in g['loans']),
            'interest_total': sum(l['interest_total'] for l in g['loans']),
            'insurance_total': sum(l['insurance_total'] for l in g['loans']),
            'installment': sum(l['installment'] or 0 for l in active) or None,
            'pending_this_month': [l['name'] for l in active if l['pending_this_month']],
            'due_day': min((l['due_day'] for l in active), default=25),
            'notes': note.notes if note else None,
            'notes_updated_at': _colombia_iso(note.updated_at) if note else None,
            'notes_updated_by': note.updated_by if note else None,
        })
        out.append(g)
    return out


# ─────────────────────────────────────────────
#  Crear y editar (con recálculo y rastro)
# ─────────────────────────────────────────────

EDITABLE = ('group_name', 'name', 'principal', 'start_date', 'term_months', 'monthly_rate_pct',
            'installment', 'monthly_insurance', 'due_day', 'fixed_expense_id', 'active', 'notes', 'sort_order')


def _num(value, field, integer=False, allow_none=True):
    if value in (None, ''):
        if allow_none:
            return None
        raise LoanError(f'Falta {field}')
    try:
        n = int(value) if integer else float(value)
    except (TypeError, ValueError):
        raise LoanError(f'Valor inválido en {field}')
    if n < 0:
        raise LoanError(f'{field} no puede ser negativo')
    return n


def apply_changes(loan: Loan, data: Dict[str, Any], user: Dict[str, Any], creating: bool = False) -> None:
    before = {k: getattr(loan, k) for k in EDITABLE}
    for key in ('group_name', 'name', 'notes'):
        if creating or key in data:
            setattr(loan, key, (data.get(key) or '').strip() or None)
    if not loan.group_name or not loan.name:
        raise LoanError('Escribe el nombre de la tarjeta y del préstamo')
    if creating or 'principal' in data:
        loan.principal = _num(data.get('principal'), 'valor prestado', allow_none=False)
    if creating or 'start_date' in data:
        try:
            loan.start_date = datetime.strptime(str(data.get('start_date')), '%Y-%m-%d').date()
        except ValueError:
            raise LoanError('Fecha inválida (AAAA-MM-DD)')
    if creating or 'due_day' in data:
        loan.due_day = _num(data.get('due_day'), 'día', integer=True) or 25
        if not 1 <= loan.due_day <= 31:
            raise LoanError('El día debe estar entre 1 y 31')
    if creating or 'fixed_expense_id' in data:
        loan.fixed_expense_id = _num(data.get('fixed_expense_id'), 'gasto fijo', integer=True)
    if creating or 'active' in data:
        loan.active = bool(data.get('active', True))
    if 'sort_order' in data:
        loan.sort_order = _num(data.get('sort_order'), 'orden', integer=True) or 0

    # Plazo, tasa y cuota: el último que se cambia manda y se recalcula el otro
    if creating or 'term_months' in data:
        loan.term_months = _num(data.get('term_months'), 'plazo', integer=True)
    if creating or 'monthly_insurance' in data:
        loan.monthly_insurance = _num(data.get('monthly_insurance'), 'seguro') or None
    ins = insurance_of(loan)
    rate_given = 'monthly_rate_pct' in data and data.get('monthly_rate_pct') not in (None, '')
    inst_given = 'installment' in data and data.get('installment') not in (None, '')
    if rate_given:
        loan.monthly_rate_pct = _num(data.get('monthly_rate_pct'), 'interés')
        loan.rate_estimated = bool(data.get('rate_estimated', False))
    elif 'monthly_rate_pct' in data:
        loan.monthly_rate_pct = None
    if inst_given:
        loan.installment = _num(data.get('installment'), 'cuota')
    elif 'installment' in data:
        loan.installment = None

    if inst_given and loan.installment <= ins:
        raise LoanError('La cuota debe ser mayor que el seguro')
    term_changed = creating or loan.term_months != before['term_months']
    ins_changed = not creating and (loan.monthly_insurance or None) != (before['monthly_insurance'] or None)
    if inst_given and not rate_given and loan.term_months:
        # Cambió la cuota (o se creó con cuota y plazo): la tasa sale de ahí, sin el seguro (ESTIMADO)
        loan.monthly_rate_pct = rate_from_payment(loan.principal, loan.term_months, loan.installment - ins)
        loan.rate_estimated = True
    elif (rate_given or term_changed or ins_changed or 'principal' in data) and loan.term_months \
            and loan.monthly_rate_pct is not None and not inst_given:
        loan.installment = round(annuity_payment(loan.principal, loan.monthly_rate_pct, loan.term_months) + ins)

    if not creating:
        changes = {k: [before[k].isoformat() if isinstance(before[k], date) else before[k],
                       getattr(loan, k).isoformat() if isinstance(getattr(loan, k), date) else getattr(loan, k)]
                   for k in EDITABLE if before[k] != getattr(loan, k)}
        if changes:
            hist = json.loads(loan.history) if loan.history else []
            hist.append({'at': datetime.utcnow().isoformat(timespec='seconds'), 'by': user.get('email'),
                         'changes': changes, 'note': (data.get('change_note') or '').strip()[:300] or None})
            loan.history = json.dumps(hist, ensure_ascii=False)


NOTES_MAX = 20000


def save_group_notes(store: str, data: Dict[str, Any], user: Dict[str, Any]) -> None:
    """Anotaciones de una tarjeta (texto libre, una por tarjeta). No hace commit."""
    group_name = (data.get('group_name') or '').strip()
    if not group_name or not Loan.for_store(store).filter_by(group_name=group_name).first():
        raise LoanError('Esa tarjeta no existe en esta tienda')
    text = (data.get('notes') or '').strip()
    if len(text) > NOTES_MAX:
        raise LoanError(f'Las anotaciones son muy largas (máximo {NOTES_MAX:,} letras)'.replace(',', '.'))
    note = LoanGroupNote.for_store(store).filter_by(group_name=group_name).first()
    if note is None:
        note = LoanGroupNote(store_code=store, group_name=group_name)
        db.session.add(note)
    note.notes = text or None
    note.updated_by = user.get('email')
    note.updated_at = datetime.utcnow()


def add_manual_payment(loan: Loan, data: Dict[str, Any], user: Dict[str, Any], today: date) -> LoanPayment:
    """Cuota descontada del préstamo o ajuste de saldo (los pagos con plata se
    registran como gasto, ver sync_from_expense)."""
    kind = data.get('kind')
    if kind not in ('descontado', 'ajuste'):
        raise LoanError('Los pagos que salen de las cuentas se registran en Cuentas → Gastos')
    try:
        day = datetime.strptime(str(data.get('date') or today.isoformat()), '%Y-%m-%d').date()
    except ValueError:
        raise LoanError('Fecha inválida (AAAA-MM-DD)')
    note = (data.get('note') or '').strip()
    if kind == 'ajuste':
        if not note:
            raise LoanError('Escribe por qué se ajusta el saldo')
        new_balance = _num(data.get('new_balance'), 'saldo nuevo', allow_none=False)
        current = schedule(loan, LoanPayment.query.filter_by(loan_id=loan.id).all())['balance']
        amount = current - new_balance
        if amount == 0:
            raise LoanError('El saldo ya es ese')
    else:
        amount = _num(data.get('amount'), 'valor', allow_none=False)
        if amount <= 0:
            raise LoanError('El valor debe ser mayor que 0')
    p = LoanPayment(store_code=loan.store_code, loan_id=loan.id, date=day, kind=kind, amount=amount,
                    note=note or None, created_by=user.get('userId'))
    db.session.add(p)
    return p


def sync_from_expense(expense: Any, is_delete: bool = False) -> None:
    """Un gasto de cuota con préstamo = un pago del préstamo (kind 'pago').
    Se crea, actualiza o borra con el gasto. No hace commit."""
    existing = LoanPayment.query.filter_by(expense_id=expense.id).first() if expense.id else None
    wants = (not is_delete and expense.loan_id and expense.category == 'cuota_credito'
             and expense.direction == 'out')
    if not wants:
        if existing:
            db.session.delete(existing)
        if not is_delete and expense.category != 'cuota_credito':
            expense.loan_id = None
        return
    loan = Loan.for_store(expense.store_code).filter_by(id=expense.loan_id).first()
    if loan is None:
        raise LoanError('Ese préstamo no existe en esta tienda')
    if not expense.fixed_expense_id and loan.fixed_expense_id:
        expense.fixed_expense_id = loan.fixed_expense_id
    p = existing or LoanPayment(store_code=expense.store_code, expense_id=expense.id, created_by=expense.created_by)
    p.loan_id = loan.id
    p.date = expense.date
    p.kind = 'pago'
    p.amount = expense.total
    # Lo que se escribió en la nota del pago (Observaciones del gasto); si no
    # hay nada, el concepto del gasto (2026-12-05: antes siempre el concepto y
    # la nota escrita no se veía en la tabla del préstamo).
    p.note = (expense.notes or '').strip() or expense.concept
    if existing is None:
        db.session.add(p)


def payment_kinds() -> tuple:
    return PAYMENT_KINDS
