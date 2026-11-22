"""
Facturas de recompra (Cuentas Recompras → "Facturas por pagar"), por tienda
(X-Store). Solo admin; el admin de solo lectura puede ver pero no pagar
(lo bloquea token_required). Lógica en app/services/repurchase_bills.py.

  GET  /api/repurchase-bills/open?start&end   facturas pendientes del periodo + suma
  POST /api/repurchase-bills/pay              paga en Alegra las que se vieron (un egreso por factura)
  GET  /api/repurchase-bills/batches?year&month   registro de pagos hechos
  PUT  /api/repurchase-bills/batches/<id>     prendas contadas en la tienda y nota
"""
import logging
from datetime import date, datetime

from flask import Blueprint, jsonify, request

from app.exceptions import CierreCajaException, ConfigurationError
from app.middlewares.auth import get_current_user, token_required
from app.models.repurchase_bill import RepurchaseBillBatch
from app.models.user import db
from app.services import repurchase_bills as svc
from app.stores import get_alegra_client, get_bill_payment_account, get_current_store
from app.utils.timezone import get_colombia_now

logger = logging.getLogger(__name__)
bp = Blueprint('repurchase_bills', __name__)

HISTORY_LIMIT = 100


def _error(message, status):
    return jsonify({'success': False, 'message': message, 'error': message}), status


def _require_admin():
    if get_current_user().get('role') != 'admin':
        return _error('Solo el administrador puede acceder', 403)
    return None


def _today():
    return get_colombia_now().date()


def _parse_day(value, default):
    if not value:
        return default
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


def _period(source):
    """(inicio, fin) del periodo: por defecto del 1 del mes en curso a hoy (como el reporte de Alegra)."""
    today = _today()
    start = _parse_day(source.get('start'), today.replace(day=1))
    end = _parse_day(source.get('end'), today)
    if start > end:
        raise svc.RepurchaseBillError('La fecha inicial es mayor que la final')
    return start, end


def _counted(value):
    if value in (None, ''):
        return None
    n = int(value)
    if n < 0:
        raise svc.RepurchaseBillError('Las prendas contadas no pueden ser negativas')
    return n


def _alegra_error(e, what):
    if isinstance(e, ConfigurationError):
        return _error(e.message, 503)
    logger.error(f'[{get_current_store()}] Facturas de recompra ({what}): {e}', exc_info=True)
    return _error('No se pudo consultar Alegra. Intenta de nuevo en un momento.', 502)


@bp.route('/api/repurchase-bills/open', methods=['GET', 'OPTIONS'])
@token_required
def list_open():
    if request.method == 'OPTIONS':
        return '', 204
    err = _require_admin()
    if err:
        return err
    try:
        start, end = _period(request.args)
    except (ValueError, svc.RepurchaseBillError) as e:
        return _error(str(e) if isinstance(e, svc.RepurchaseBillError) else 'Fecha inválida (YYYY-MM-DD)', 400)
    store = get_current_store()
    try:
        client = get_alegra_client(store)
        data = svc.open_bills(client, start, end)
    except CierreCajaException as e:
        return _alegra_error(e, 'listar')
    except Exception as e:
        return _alegra_error(e, 'listar')
    return jsonify({
        'success': True,
        'period': {'start': start.isoformat(), 'end': end.isoformat()},
        'payment_account': get_bill_payment_account(store),
        **data,
    }), 200


@bp.route('/api/repurchase-bills/pay', methods=['POST', 'OPTIONS'])
@token_required
def pay():
    if request.method == 'OPTIONS':
        return '', 204
    err = _require_admin()
    if err:
        return err
    data = request.get_json() or {}
    try:
        start, end = _period(data)
        counted = _counted(data.get('counted_units'))
    except svc.RepurchaseBillError as e:
        return _error(str(e), 400)
    except (ValueError, TypeError):
        return _error('Dato inválido', 400)

    store = get_current_store()
    with svc.store_pay_lock(store) as acquired:
        if not acquired:
            return _error('Ya se están pagando facturas de esta tienda. Espera a que termine.', 409)
        try:
            client = get_alegra_client(store)
            batch = svc.pay_bills(
                client, store, data.get('bill_ids') or [], start, end,
                account_name=get_bill_payment_account(store), payment_date=_today(),
                user_id=get_current_user().get('userId'), notes=data.get('notes'), counted_units=counted,
            )
        except svc.RepurchaseBillError as e:
            return _error(str(e), 400)
        except CierreCajaException as e:
            db.session.rollback()
            return _alegra_error(e, 'pagar')
        except Exception as e:
            db.session.rollback()
            return _alegra_error(e, 'pagar')
    return jsonify({'success': batch.status == 'pagado', 'batch': batch.to_dict()}), 200


@bp.route('/api/repurchase-bills/batches', methods=['GET', 'OPTIONS'])
@token_required
def list_batches():
    if request.method == 'OPTIONS':
        return '', 204
    err = _require_admin()
    if err:
        return err
    q = RepurchaseBillBatch.for_current_store()
    year = request.args.get('year', type=int)
    month = request.args.get('month', type=int)
    if year and month:
        first = date(year, month, 1)
        nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        q = q.filter(RepurchaseBillBatch.payment_date >= first, RepurchaseBillBatch.payment_date < nxt)
    batches = q.order_by(RepurchaseBillBatch.id.desc()).limit(HISTORY_LIMIT).all()
    done = [b for b in batches if b.paid_bills]
    return jsonify({
        'success': True,
        'batches': [b.to_dict() for b in batches],
        'totals': {'bills': sum(b.paid_bills for b in done), 'units': sum(b.total_units for b in done),
                   'amount': sum(b.total_amount for b in done)},
    }), 200


@bp.route('/api/repurchase-bills/batches/<int:batch_id>', methods=['PUT', 'OPTIONS'])
@token_required
def update_batch(batch_id):
    if request.method == 'OPTIONS':
        return '', 204
    err = _require_admin()
    if err:
        return err
    batch = RepurchaseBillBatch.get_for_current_store_or_404(batch_id)
    data = request.get_json() or {}
    try:
        if 'counted_units' in data:
            batch.counted_units = _counted(data.get('counted_units'))
        if 'notes' in data:
            batch.notes = (data.get('notes') or '').strip() or None
    except svc.RepurchaseBillError as e:
        return _error(str(e), 400)
    except (ValueError, TypeError):
        return _error('Prendas contadas inválidas', 400)
    db.session.commit()
    return jsonify({'success': True, 'batch': batch.to_dict()}), 200
