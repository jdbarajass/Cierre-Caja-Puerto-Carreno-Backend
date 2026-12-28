"""
Rutas del módulo Cuentas: saldo por medio de pago, ajustes manuales,
transferencias entre cuentas y sincronización automática con el cierre de caja.
Acceso: solo admin (igual que Cuentas Recompras).
"""
import uuid
import hmac
import json
import logging
from functools import wraps
from datetime import datetime

from flask import Blueprint, request, jsonify, g

from app.middlewares.auth import token_required, role_required, get_current_user
from app.models.user import db
from app.models.account import Account, AccountMovement, _iso_utc
from app.models.cash_closing import CashClosing
from app.models.app_setting import AppSetting
from app.config import Config
from app.utils.timezone import get_colombia_now, parse_colombia_date
from app.routes.cash_closing import _get_or_init_pending_closings_tracking_start
from app.stores import STORES, get_current_store, store_setting_key
from app.services import card_arrivals

logger = logging.getLogger(__name__)
bp = Blueprint('accounts', __name__)

# Clave en app_settings donde queda registrada la última corrida fallida del
# cron de sincronización diaria (ver report_sync_failure / sync_status).
# Es por tienda: se guarda con store_setting_key().
SYNC_FAILURE_SETTING_KEY = 'last_sync_failure'

# Tarjeta "NOTAS IMPORTANTES" de Cuentas → Resumen (texto libre del admin, por
# tienda: se guarda con store_setting_key()).
IMPORTANT_NOTES_SETTING_KEY = 'accounts_important_notes'
NOTE_MAX_LENGTH = 2000
IMPORTANT_NOTES_MAX_LENGTH = 10000

# Cuentas por defecto (payment_key -> nombre/color), sembradas una sola vez si la
# tabla está vacía. El campo de cierre de caja que acredita cada una se resuelve
# en sync_daily().
#
# Orden pedido por el usuario (2026-10-08): EFECTIVO, QR, ADDI + DATÁFONO,
# NEQUI, (Jhonatan, que no es cuenta: lo pone el frontend después de NEQUI),
# DAVIPLATA, SisteCrédito, BBVA y AHORRO aparte. Las cuentas que ya existían
# se reordenan una sola vez con apply_account_order().
DEFAULT_ACCOUNTS = [
    {'payment_key': 'cash', 'name': 'EFECTIVO', 'color': 'green', 'sort_order': 1},
    {'payment_key': 'qr', 'name': 'QR BANCOLOMBIA', 'color': 'orange', 'sort_order': 2},
    {'payment_key': 'addi_datafono', 'name': 'ADDI + DATÁFONO (Tarjetas)', 'color': 'blue', 'sort_order': 3},
    {'payment_key': 'nequi', 'name': 'NEQUI', 'color': 'purple', 'sort_order': 4},
    {'payment_key': 'daviplata', 'name': 'DAVIPLATA', 'color': 'red', 'sort_order': 5},
    {'payment_key': 'sistecredito', 'name': 'SisteCrédito', 'color': 'teal', 'sort_order': 6},
    {'payment_key': 'bbva', 'name': 'BBVA', 'color': 'indigo', 'sort_order': 7},
    {'payment_key': 'ahorro', 'name': 'AHORRO', 'color': 'emerald', 'sort_order': 8},
]

ACCOUNT_ORDER_SETTING_KEY = 'accounts_order_2026_10_08_applied'

# Cuentas que NO cuentan para el total "disponible para recompras" (Resumen):
# el ahorro es plata aparte, no se toca para financiar recompras - mezclarla
# en el total hacía parecer que había más disponible de lo que realmente hay.
ACCOUNTS_EXCLUDED_FROM_RECOMPRA_TOTAL = {'ahorro'}


def seed_default_accounts():
    """
    Inserta, en CADA tienda, las cuentas por defecto que le falten. Idempotente
    y no destructivo: nunca borra ni modifica cuentas existentes (ni su saldo),
    solo agrega las que falten - así se pueden sumar cuentas nuevas (ej. BBVA)
    o tiendas nuevas en despliegues futuros sin afectar las que ya están en
    producción con saldo real.
    """
    created = []
    for store_code in STORES:
        existing_keys = {a.payment_key for a in Account.for_store(store_code).all()}
        for data in DEFAULT_ACCOUNTS:
            if data['payment_key'] not in existing_keys:
                db.session.add(Account(store_code=store_code, balance=0, active=True, **data))
                created.append(f"{store_code}:{data['name']}")
    if not created:
        return
    db.session.commit()
    logger.info(f"Cuentas por defecto creadas: {created}")


def apply_account_order():
    """
    Pone a las cuentas existentes (de todas las tiendas) el orden de
    DEFAULT_ACCOUNTS. Una sola vez (bandera en app_settings) y solo toca
    sort_order: nunca saldos, nombres ni movimientos.
    """
    if AppSetting.query.get(ACCOUNT_ORDER_SETTING_KEY):
        return
    order = {d['payment_key']: d['sort_order'] for d in DEFAULT_ACCOUNTS}
    changed = 0
    for account in Account.query.all():
        new = order.get(account.payment_key)
        if new is not None and account.sort_order != new:
            account.sort_order = new
            changed += 1
    db.session.add(AppSetting(key=ACCOUNT_ORDER_SETTING_KEY, value=f'reordered_{changed}', updated_at=datetime.utcnow()))
    db.session.commit()
    logger.info(f"Orden de cuentas actualizado ({changed} cuenta(s))")


def sync_token_or_admin_required(f):
    """
    Permite acceder si:
      - el header X-Sync-Token coincide con Config.DAILY_SYNC_TOKEN (no vacío), o
      - hay un JWT válido de un usuario con rol admin.
    Así GitHub Actions puede llamar el endpoint sin loguearse, y si el token
    no está configurado el endpoint sigue protegido por JWT admin.
    """
    admin_only = token_required(role_required('admin')(f))

    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method == 'OPTIONS':
            return '', 204

        sync_token = request.headers.get('X-Sync-Token')
        # hmac.compare_digest evita filtrar por timing cuánto del token coincide
        if Config.DAILY_SYNC_TOKEN and sync_token and hmac.compare_digest(sync_token, Config.DAILY_SYNC_TOKEN):
            g.current_user = {'userId': None, 'email': 'daily-sync-job', 'role': 'admin'}
            return f(*args, **kwargs)

        # Fallback: exigir JWT admin normal (mismo decorador que usan los demás módulos)
        return admin_only(*args, **kwargs)

    return decorated


# ─────────────────────────────────────────────
#  LISTAR CUENTAS
# ─────────────────────────────────────────────

@bp.route('/api/accounts', methods=['GET', 'OPTIONS'])
@token_required
@role_required('admin')
def list_accounts():
    if request.method == 'OPTIONS':
        return '', 204

    # ADDI + DATÁFONO = plata real del banco: antes de mostrar los saldos se
    # suman los pagos de datáfono/Addi que ya llegaron (ver card_arrivals).
    store = get_current_store()
    card_arrivals.credit_arrivals_safely(store, get_colombia_now().date())

    accounts = Account.for_current_store().filter_by(active=True).order_by(Account.sort_order.asc()).all()
    # No incluye cuentas como AHORRO - ver ACCOUNTS_EXCLUDED_FROM_RECOMPRA_TOTAL
    total_balance = sum(
        a.balance for a in accounts if a.payment_key not in ACCOUNTS_EXCLUDED_FROM_RECOMPRA_TOTAL
    )
    card_since = card_arrivals.since(store)

    return jsonify({
        'success': True,
        'accounts': [a.to_dict() for a in accounts],
        'total_balance': total_balance,
        'card_arrivals_since': card_since.isoformat() if card_since else None,
    }), 200


@bp.route('/api/accounts/card-arrivals/start', methods=['POST', 'OPTIONS'])
@token_required
@role_required('admin')
def start_card_arrivals():
    """
    Arranca "ADDI + DATÁFONO = plata real del banco" en la tienda activa
    (app/services/card_arrivals.py). Body: {"real_balance": <saldo del banco hoy>}.
    Deja la cuenta igual al banco con un ajuste, pasa la comisión del mes en
    curso a gasto informativo y, desde mañana, los pagos entran solos.
    """
    if request.method == 'OPTIONS':
        return '', 204
    from app.models.expense import Expense
    from app.routes.expenses import _sync_expense_account_movements
    from app.services.month_sheet import COMMISSION_MARKER

    store = get_current_store()
    if card_arrivals.is_active(store):
        return jsonify({'success': False, 'message': 'Ya está activo. Para corregir el saldo usa "Ajuste manual".'}), 409
    try:
        real = float((request.get_json() or {}).get('real_balance'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'message': 'Escribe el saldo real del banco'}), 400
    if real < 0:
        return jsonify({'success': False, 'message': 'El saldo no puede ser negativo'}), 400

    try:
        today = get_colombia_now().date()
        # La comisión del mes en curso ya no se descuenta de la cuenta (los
        # pagos llegarán sin comisión): se quita su movimiento ANTES de
        # calcular el ajuste, que deja la cuenta igual al banco de todas formas.
        commission = Expense.for_store(store).filter_by(
            notes=COMMISSION_MARKER.format(period=today.strftime('%Y-%m'))).first()
        if commission and commission.account_mode == 'cuentas':
            commission.account_mode = 'sin_mover'
            _sync_expense_account_movements(commission)

        account = (Account.for_store(store).filter_by(payment_key=card_arrivals.ACCOUNT_KEY)
                   .populate_existing().with_for_update().first())
        if not account:
            db.session.rollback()
            return jsonify({'success': False, 'message': 'Esta tienda no tiene la cuenta ADDI + DATÁFONO'}), 404
        diff = round(real - account.balance)
        if diff:
            db.session.add(AccountMovement(
                account_id=account.id, type='manual_adjustment', amount=diff,
                description='Saldo igual al banco: desde mañana el datáfono y Addi entran el día que llegan, ya sin comisión',
                created_by=get_current_user().get('userId')))
            account.balance += diff
        card_arrivals.set_since(store, today)
        db.session.commit()
        logger.info(f'[{store}] Llegadas datáfono/Addi activadas desde {today}: ajuste {diff}')
        return jsonify({'success': True, 'account': account.to_dict(), 'adjustment': diff,
                        'card_arrivals_since': today.isoformat()}), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f'Error activando llegadas datáfono/Addi: {e}', exc_info=True)
        return jsonify({'success': False, 'message': 'No se pudo activar. Intenta de nuevo.'}), 500


# ─────────────────────────────────────────────
#  MOVIMIENTOS
# ─────────────────────────────────────────────

@bp.route('/api/accounts/movements', methods=['GET', 'OPTIONS'])
@token_required
@role_required('admin')
def list_movements():
    if request.method == 'OPTIONS':
        return '', 204

    try:
        # Los movimientos no tienen tienda propia: pertenecen a la tienda de su cuenta.
        q = (AccountMovement.query
             .join(Account, AccountMovement.account_id == Account.id)
             .filter(Account.store_code == get_current_store()))

        account_id = request.args.get('account_id', type=int)
        if account_id:
            q = q.filter(AccountMovement.account_id == account_id)

        movement_type = request.args.get('type')
        if movement_type:
            q = q.filter(AccountMovement.type == movement_type)

        start_date = request.args.get('start_date')
        if start_date:
            q = q.filter(AccountMovement.created_at >= parse_colombia_date(start_date))

        end_date = request.args.get('end_date')
        if end_date:
            from datetime import timedelta
            end_dt = parse_colombia_date(end_date) + timedelta(days=1)
            q = q.filter(AccountMovement.created_at < end_dt)

        limit = request.args.get('limit', default=200, type=int)
        movements = q.order_by(AccountMovement.created_at.desc()).limit(limit).all()

        return jsonify({
            'success': True,
            'movements': [m.to_dict() for m in movements],
            'count': len(movements)
        }), 200

    except Exception as e:
        logger.error(f"Error listando movimientos: {e}")
        return jsonify({'success': False, 'message': 'Error al obtener movimientos'}), 500


# ─────────────────────────────────────────────
#  AJUSTE MANUAL
# ─────────────────────────────────────────────

@bp.route('/api/accounts/manual-adjustment', methods=['POST', 'OPTIONS'])
@token_required
@role_required('admin')
def manual_adjustment():
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json() or {}

        account_id = data.get('account_id')
        amount = data.get('amount')
        direction = data.get('direction')  # 'in' | 'out'
        description = (data.get('description') or '').strip() or None

        if not account_id or amount is None or direction not in ('in', 'out'):
            return jsonify({
                'success': False,
                'message': 'Campos requeridos: account_id, amount, direction ("in" o "out")'
            }), 400

        amount = float(amount)
        if amount <= 0:
            return jsonify({'success': False, 'message': 'El monto debe ser mayor a 0'}), 400

        # Día al que corresponde, si el ajuste se hace tarde (opcional)
        business_date = None
        if data.get('business_date'):
            business_date, msg = _parse_business_date(data['business_date'])
            if msg:
                return jsonify({'success': False, 'message': msg}), 400

        # Bloquea la fila para que un ajuste y una transferencia concurrentes
        # sobre la misma cuenta no lean el mismo balance antes de que ninguno
        # de los dos haga commit (evita corromper el saldo).
        account = Account.for_current_store().filter(Account.id == account_id).populate_existing().with_for_update().first()
        if not account:
            return jsonify({'success': False, 'message': 'Cuenta no encontrada'}), 404

        signed_amount = amount if direction == 'in' else -amount

        movement = AccountMovement(
            account_id=account.id,
            type='manual_adjustment',
            amount=signed_amount,
            description=description,
            created_by=get_current_user().get('userId'),
            business_date=business_date,
        )
        account.balance += signed_amount

        db.session.add(movement)
        db.session.commit()

        logger.info(f"Ajuste manual: cuenta={account.name} monto={signed_amount}")
        return jsonify({
            'success': True,
            'account': account.to_dict(),
            'movement': movement.to_dict()
        }), 201

    except ValueError as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Dato inválido: {e}'}), 400
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error en ajuste manual: {e}")
        return jsonify({'success': False, 'message': 'Error al registrar el ajuste'}), 500


def _closed_period(store, day):
    """El mes del día está cerrado en Cuentas → Mes (su foto ya se guardó)."""
    from app.models.month_sheet import MonthClose
    return MonthClose.for_store(store).filter_by(period=day.strftime('%Y-%m')).first() is not None


def _parse_business_date(value):
    """(fecha, mensaje de error). No puede ser futura."""
    try:
        day = datetime.strptime(str(value), '%Y-%m-%d').date()
    except ValueError:
        return None, 'Fecha inválida (AAAA-MM-DD)'
    if day > get_colombia_now().date():
        return None, 'La fecha no puede ser futura'
    if _closed_period(get_current_store(), day):
        return None, f'{day.strftime("%m/%Y")} ya está cerrado en Cuentas → Mes: reábrelo primero'
    return day, None


@bp.route('/api/accounts/movements/<int:movement_id>/business-date', methods=['PATCH', 'OPTIONS'])
@token_required
@role_required('admin')
def set_business_date(movement_id):
    """
    Día al que corresponde un ajuste manual hecho tarde (2026-11-12). No
    cambia el monto ni el saldo de la cuenta: solo en qué día aparece en el
    detalle diario (Cuentas → Mes, Flujo de caja). Deja rastro en la
    descripción. business_date null = volver al día en que se registró.
    """
    if request.method == 'OPTIONS':
        return '', 204
    from app.services.month_sheet import _effective_dates
    movement = (AccountMovement.query.join(Account, AccountMovement.account_id == Account.id)
                .filter(AccountMovement.id == movement_id, Account.store_code == get_current_store()).first())
    if not movement:
        return jsonify({'success': False, 'message': 'Movimiento no encontrado'}), 404
    if movement.type != 'manual_adjustment':
        return jsonify({'success': False, 'message': 'Solo los ajustes manuales llevan fecha puesta a mano; '
                        'los demás toman la fecha del cierre, gasto o envío'}), 400
    data = request.get_json() or {}
    new_day = None
    if data.get('business_date'):
        new_day, msg = _parse_business_date(data['business_date'])
        if msg:
            return jsonify({'success': False, 'message': msg}), 400
    old_day = _effective_dates([movement])[movement.id]
    if _closed_period(get_current_store(), old_day):
        return jsonify({'success': False, 'message': f'{old_day.strftime("%m/%Y")} ya está cerrado en Cuentas → Mes: '
                        'reábrelo primero'}), 400
    note = (data.get('note') or '').strip()[:200]
    movement.business_date = new_day
    shown = (new_day or _effective_dates([movement])[movement.id]).strftime('%d/%m/%Y')
    trail = f'[Fecha {shown} (antes {old_day.strftime("%d/%m/%Y")}), puesta el {get_colombia_now().strftime("%d/%m/%Y")}'
    trail += f': {note}]' if note else ']'
    movement.description = ((movement.description or '') + ' ' + trail).strip()
    db.session.commit()
    return jsonify({'success': True, 'movement': movement.to_dict()}), 200


# ─────────────────────────────────────────────
#  TRANSFERIR ENTRE CUENTAS
# ─────────────────────────────────────────────

@bp.route('/api/accounts/transfer', methods=['POST', 'OPTIONS'])
@token_required
@role_required('admin')
def transfer():
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json() or {}

        from_account_id = data.get('from_account_id')
        to_account_id = data.get('to_account_id')
        amount = data.get('amount')
        description = (data.get('description') or '').strip() or None

        if not from_account_id or not to_account_id or amount is None:
            return jsonify({
                'success': False,
                'message': 'Campos requeridos: from_account_id, to_account_id, amount'
            }), 400

        if from_account_id == to_account_id:
            return jsonify({'success': False, 'message': 'La cuenta origen y destino deben ser distintas'}), 400

        amount = float(amount)
        if amount <= 0:
            return jsonify({'success': False, 'message': 'El monto debe ser mayor a 0'}), 400

        # Bloquea ambas filas (siempre en el mismo orden por id, para que dos
        # transferencias concurrentes en direcciones opuestas no se bloqueen
        # mutuamente) antes de leer/mutar balance, para que dos transferencias
        # simultáneas desde la misma cuenta no puedan dejarla en negativo.
        first_id, second_id = sorted([int(from_account_id), int(to_account_id)])
        locked_by_id = {
            a.id: a for a in Account.for_current_store().filter(Account.id.in_([first_id, second_id]))
            .populate_existing().with_for_update().order_by(Account.id.asc()).all()
        }
        from_account = locked_by_id.get(int(from_account_id))
        to_account = locked_by_id.get(int(to_account_id))
        if not from_account or not to_account:
            return jsonify({'success': False, 'message': 'Cuenta no encontrada'}), 404

        if from_account.balance < amount:
            return jsonify({'success': False, 'message': 'Saldo insuficiente en la cuenta origen'}), 400

        reference_id = uuid.uuid4().hex
        user_id = get_current_user().get('userId')

        from_account.balance -= amount
        to_account.balance += amount

        movement_out = AccountMovement(
            account_id=from_account.id,
            type='transfer_out',
            amount=-amount,
            description=description,
            reference_id=reference_id,
            created_by=user_id
        )
        movement_in = AccountMovement(
            account_id=to_account.id,
            type='transfer_in',
            amount=amount,
            description=description,
            reference_id=reference_id,
            created_by=user_id
        )

        db.session.add(movement_out)
        db.session.add(movement_in)
        db.session.commit()

        logger.info(f"Transferencia: {from_account.name} -> {to_account.name} monto={amount}")
        return jsonify({
            'success': True,
            'from_account': from_account.to_dict(),
            'to_account': to_account.to_dict(),
            'reference_id': reference_id
        }), 201

    except ValueError as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Dato inválido: {e}'}), 400
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error en transferencia: {e}")
        return jsonify({'success': False, 'message': 'Error al registrar la transferencia'}), 500


# ─────────────────────────────────────────────
#  NOTA DE FECHA "HASTA CUÁNDO SE CONTEMPLA" EL SALDO (ej. ADDI + DATÁFONO,
#  que paga días después de la transacción - permite corroborar si ya tocaría
#  revisar/actualizar el saldo). Puramente informativo, no toca balance.
# ─────────────────────────────────────────────

@bp.route('/api/accounts/<int:account_id>/contemplated-until', methods=['PATCH', 'OPTIONS'])
@token_required
@role_required('admin')
def update_contemplated_until(account_id):
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json() or {}
        date_str = (data.get('contemplated_until') or '').strip() or None

        account = Account.for_current_store().filter(Account.id == account_id).first()
        if not account:
            return jsonify({'success': False, 'message': 'Cuenta no encontrada'}), 404

        if date_str:
            try:
                account.contemplated_until = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return jsonify({'success': False, 'message': 'Fecha inválida, use formato YYYY-MM-DD'}), 400
        else:
            account.contemplated_until = None

        db.session.commit()
        return jsonify({'success': True, 'account': account.to_dict()}), 200

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error actualizando contemplated_until: {e}")
        return jsonify({'success': False, 'message': 'Error al guardar la fecha'}), 500


# ─────────────────────────────────────────────
#  NOTAS: una por tarjeta y la tarjeta "NOTAS IMPORTANTES" de la tienda.
#  Solo texto para el admin, no tocan saldos.
# ─────────────────────────────────────────────

@bp.route('/api/accounts/<int:account_id>/note', methods=['PATCH', 'OPTIONS'])
@token_required
@role_required('admin')
def update_account_note(account_id):
    if request.method == 'OPTIONS':
        return '', 204
    data = request.get_json() or {}
    note = (data.get('note') or '').strip()
    if len(note) > NOTE_MAX_LENGTH:
        return jsonify({'success': False, 'message': f'La nota no puede pasar de {NOTE_MAX_LENGTH} caracteres'}), 400
    account = Account.for_current_store().filter(Account.id == account_id).first()
    if not account:
        return jsonify({'success': False, 'message': 'Cuenta no encontrada'}), 404
    try:
        account.note = note or None
        db.session.commit()
        return jsonify({'success': True, 'account': account.to_dict()}), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error guardando la nota de la cuenta {account_id}: {e}")
        return jsonify({'success': False, 'message': 'Error al guardar la nota'}), 500


@bp.route('/api/accounts/important-notes', methods=['GET', 'PUT', 'OPTIONS'])
@token_required
@role_required('admin')
def important_notes():
    if request.method == 'OPTIONS':
        return '', 204
    key = store_setting_key(IMPORTANT_NOTES_SETTING_KEY)
    setting = AppSetting.query.get(key)
    if request.method == 'GET':
        return jsonify({
            'success': True,
            'text': setting.value if setting else '',
            'updated_at': _iso_utc(setting.updated_at) if setting else None,
        }), 200

    data = request.get_json() or {}
    text_value = (data.get('text') or '').strip()
    if len(text_value) > IMPORTANT_NOTES_MAX_LENGTH:
        return jsonify({'success': False, 'message': f'Las notas no pueden pasar de {IMPORTANT_NOTES_MAX_LENGTH} caracteres'}), 400
    try:
        if setting is None:
            setting = AppSetting(key=key)
            db.session.add(setting)
        setting.value = text_value
        setting.updated_at = datetime.utcnow()
        db.session.commit()
        return jsonify({'success': True, 'text': setting.value, 'updated_at': _iso_utc(setting.updated_at)}), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error guardando las notas importantes: {e}")
        return jsonify({'success': False, 'message': 'Error al guardar las notas'}), 500


# ─────────────────────────────────────────────
#  SINCRONIZACIÓN DIARIA (job de las 9pm / botón "Sincronizar ahora")
# ─────────────────────────────────────────────

def _clear_sync_failure_alert():
    """
    Borra la alerta de "el cron de sincronización falló" (ver
    report_sync_failure) - se llama en cualquier corrida exitosa de
    sync_daily, incluso si no había nada pendiente que sincronizar, porque
    llegar hasta aquí ya prueba que el backend y la base de datos responden
    bien. Nunca debe tumbar la respuesta de éxito si falla.
    """
    try:
        AppSetting.query.filter_by(key=store_setting_key(SYNC_FAILURE_SETTING_KEY)).delete()
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"sync_daily: no se pudo limpiar la alerta de fallo previa: {e}")


def _blocked_message(closing):
    return (f"El cierre del {closing.closing_date.isoformat()} no salió exitoso y no se sincroniza "
            f"hasta que se corrija y se vuelva a enviar con Cierre exitoso.")


def _blocked_info(closing):
    """Cierre pendiente que no se puede sincronizar (no salió exitoso)."""
    return {
        'date': closing.closing_date.isoformat(),
        'validation_status': closing.validation_status,
        'validation_message': closing.validation_message,
        'message': _blocked_message(closing),
    }


def _closing_credit_plan(closing):
    """
    Lo que un cierre suma a las cuentas: [(payment_key, monto, tipo, descripción)],
    sin los montos en 0.

    Mapeo cuenta <- campo del cierre (usa los mismos campos que ya llena la
    vendedora en el cierre de caja diario). Las ventas y los excedentes se
    abonan como movimientos separados ('cash_closing' y 'excedente') para que
    Cuentas → Mes muestre el subtotal de ventas y el total con excedentes.
    `efectivo` es la plata física y ya trae su excedente adentro: la venta en
    efectivo es efectivo − excedente_efectivo.
    """
    date_str = closing.closing_date.isoformat()
    excedentes = closing.excedentes()
    credit_map = [
        ('cash', closing.efectivo - excedentes['cash']),
        ('nequi', closing.nequi),
        ('daviplata', closing.daviplata),
        ('qr', closing.qr),
        # Con "plata real del banco" activo, las ventas por datáfono/Addi entran
        # el día que llegan (card_arrivals), no el día del cierre.
        ('addi_datafono', 0 if card_arrivals.is_active(closing.store_code) else closing.addi_datafono),
    ]
    plan = [(key, amount, 'cash_closing', f'Cierre de caja {date_str}') for key, amount in credit_map]
    plan += [(key, amount, 'excedente', f'Excedente cierre de caja {date_str}')
             for key, amount in excedentes.items()]
    return [p for p in plan if p[1]]


# Desde cuándo se buscan cierres "pasados a Cuentas sin movimientos" (el caso
# del 26-dic de Carreño, el único en 2026: revisado contra Cuentas → Mes de
# oct a dic en las dos tiendas el 2026-12-28). Más atrás no se mira para no
# volver a sumar algo que ya se haya arreglado a mano con un ajuste.
ORPHAN_CHECK_SINCE = datetime(2026, 12, 1).date()


def orphaned_closings(store_code):
    """
    Cierres marcados como pasados a Cuentas que no dejaron ni un movimiento
    aunque tenían algo que sumar. Con el guardado en una sola transacción
    (_claim_and_credit_closing) no deberían volver a aparecer; si aparece uno,
    Cuentas → Resumen lo avisa y el admin lo vuelve a pasar con un clic.
    """
    rows = CashClosing.for_store(store_code).filter(
        CashClosing.synced_to_accounts == True,  # noqa: E712
        CashClosing.closing_date >= ORPHAN_CHECK_SINCE,
        ~db.session.query(AccountMovement.id).filter(
            AccountMovement.cash_closing_id == CashClosing.id).exists(),
    ).order_by(CashClosing.closing_date.asc()).all()
    return [c for c in rows if _closing_credit_plan(c)]


def _is_orphaned(closing):
    return (bool(closing.synced_to_accounts) and closing.closing_date >= ORPHAN_CHECK_SINCE
            and bool(_closing_credit_plan(closing))
            and not AccountMovement.query.filter_by(cash_closing_id=closing.id).first())


# Postgres cancela una de dos transacciones que se bloquean entre sí
# (deadlock) o que esperan demasiado una cuenta: se reintenta entera.
CREDIT_ATTEMPTS = 3


def _claim_and_credit_closing(closing, user_id, repair=False):
    """
    Pasa un cierre a Cuentas: lo marca como sincronizado y suma sus
    movimientos en UNA sola transacción. La comparación con Alegra ya se
    calculó al momento del cierre (ver cash_closing.py) - aquí solo se
    reutiliza, no se vuelve a consultar Alegra.

    Bug real (26-dic-2026, Carreño): antes se marcaba el cierre en un commit y
    los movimientos iban en otro. Si el segundo fallaba (lo más probable, un
    bloqueo entre cuentas tras el cambio a varias consultas a la vez del
    25-dic), el cierre quedaba "pasado" sin sumar nada y nadie lo reintentaba:
    faltaron 3.011.200 en EFECTIVO y el QR del día. Ahora, si algo falla, no
    queda nada guardado y el cierre sigue pendiente (lo reintenta el cron o
    el último recurso).

    El cierre se lee con bloqueo de fila (SELECT ... FOR UPDATE): si dos
    peticiones concurrentes (el cron, "Sincronizar ahora", el último recurso)
    lo intentan a la vez, la segunda espera y lo encuentra ya sincronizado.

    repair=True: vuelve a pasar un cierre marcado como sincronizado que no
    dejó ningún movimiento (orphaned_closings). Si sí tiene movimientos no
    hace nada (nunca suma dos veces).

    Devuelve un dict con el resultado de este cierre puntual.
    """
    from sqlalchemy.exc import OperationalError

    for attempt in range(1, CREDIT_ATTEMPTS + 1):
        try:
            return _credit_closing_once(closing, user_id, repair)
        except OperationalError as e:
            db.session.rollback()
            if attempt == CREDIT_ATTEMPTS:
                raise
            logger.warning(f"Cierre {closing.closing_date} ({closing.store_code}): la base canceló la "
                           f"sincronización ({e.__class__.__name__}), reintento {attempt + 1}")
        except Exception:
            db.session.rollback()
            raise


def _locked_closing_query(closing_id):
    """
    El cierre con bloqueo de fila. Sin cargar a su creador: `creator` es
    lazy='joined' (LEFT OUTER JOIN users) y Postgres no deja FOR UPDATE sobre
    el lado opcional de un outer join (falló en producción el 2026-12-28;
    SQLite lo ignora: ver tests/test_cierre_sync_atomico.py).
    """
    from sqlalchemy.orm import lazyload
    return (CashClosing.query.options(lazyload(CashClosing.creator)).filter_by(id=closing_id)
            .populate_existing().with_for_update())


def _credit_closing_once(closing, user_id, repair):
    date_str = closing.closing_date.isoformat()

    locked = _locked_closing_query(closing.id).first()
    if locked.synced_to_accounts and not (repair and _is_orphaned(locked)):
        synced_at = locked.to_dict()['synced_at']
        db.session.rollback()  # suelta el bloqueo
        return {
            'date': date_str,
            'already_synced': True,
            'credited': [],
            'synced_at': synced_at
        }
    closing = locked
    claim_time = datetime.utcnow()
    movements = _closing_credit_plan(closing)

    # Solo las cuentas de la tienda del cierre, bloqueadas y con el saldo recién
    # leído (populate_existing): sin esto, un gasto o ajuste guardado en el mismo
    # instante se perdía del saldo (tests/test_concurrency.py).
    accounts_by_key = {a.payment_key: a for a in Account.for_store(closing.store_code).filter(
        Account.payment_key.in_(sorted({m[0] for m in movements}) or ['-'])
    ).populate_existing().with_for_update().order_by(Account.id.asc()).all()}

    credited = []
    for payment_key, amount, movement_type, description in movements:
        if not amount:
            continue
        account = accounts_by_key.get(payment_key)
        if not account:
            logger.warning(f"sync_daily: no existe cuenta con payment_key={payment_key}, se omite")
            continue

        movement = AccountMovement(
            account_id=account.id,
            type=movement_type,
            amount=amount,
            description=description,
            cash_closing_id=closing.id,
            created_by=user_id
        )
        account.balance += amount
        db.session.add(movement)
        credited.append({'account': account.name, 'amount': amount, 'date': date_str,
                         'kind': 'excedente' if movement_type == 'excedente' else 'venta'})

    # La comparación con Alegra (con los ajustes de excedentes/gastos/
    # préstamos/desfases - la misma que decide si el cierre sale "exitoso")
    # ya se calculó y guardó en cash_closing.py al momento del cierre, no se
    # vuelve a consultar Alegra aquí.
    #
    # Bug real reportado por el usuario y corregido: esta función SÍ volvía a
    # golpear la API de Alegra y recalculaba la discrepancia con una fórmula
    # más simple (comparaba efectivo_para_consignar_final, YA ajustado,
    # directo contra el efectivo crudo de Alegra, sin sumar excedentes ni
    # restar gastos/préstamos) - dos fuentes de verdad calculando cosas
    # distintas, así que un cierre "exitoso" (sin diferencia real) terminaba
    # mostrando una "Diferencia con Alegra" grande en Cuentas. Ahora
    # simplemente se reutiliza el valor ya correcto.
    discrepancy = closing.alegra_discrepancy

    # La marca de sincronizado va en el MISMO commit que los movimientos.
    was_repair = bool(closing.synced_to_accounts)
    closing.synced_to_accounts = True
    closing.synced_at = claim_time

    db.session.commit()

    if was_repair:
        logger.warning(f"Cierre {date_str} ({closing.store_code}) estaba pasado a Cuentas sin movimientos: "
                       f"se volvió a pasar: {credited}")
    logger.info(f"sync_daily completado para {date_str}: {credited}, discrepancia={discrepancy}")

    return {
        'date': date_str,
        'already_synced': False,
        'credited': credited,
        'alegra_discrepancy': discrepancy,
        'cash_closing': closing.to_dict()
    }


@bp.route('/api/accounts/sync-daily', methods=['POST', 'OPTIONS'])
@sync_token_or_admin_required
def sync_daily():
    """
    Sin `date` en el body: sincroniza TODOS los cierres pendientes
    (synced_to_accounts=False) hasta hoy inclusive, del más antiguo al más
    reciente - así un cierre atrasado (ej. el de ayer, hecho hoy porque no se
    alcanzó a hacer a tiempo) se sincroniza junto con el de hoy en el mismo
    click/corrida del cron, sin necesitar un botón o fecha aparte.

    Con `date`: sincroniza únicamente ese día puntual (comportamiento anterior,
    útil para llamadas directas a la API contra una fecha específica).
    """
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json(silent=True) or {}
        date_str = data.get('date')
        user_id = get_current_user().get('userId') if get_current_user() else None

        if date_str:
            closing_date = parse_colombia_date(date_str).date()
            closing = CashClosing.for_current_store().filter_by(closing_date=closing_date).first()
            if not closing:
                return jsonify({
                    'success': False,
                    'message': f'No hay cierre de caja registrado para {date_str}'
                }), 404
            if not closing.synced_to_accounts and not closing.can_sync:
                return jsonify({
                    'success': False,
                    'message': _blocked_message(closing),
                    'blocked': [_blocked_info(closing)],
                }), 409
            targets = [closing]
            blocked = []
            # Pasado a Cuentas sin ningún movimiento (orphaned_closings): con
            # la fecha puntual se vuelve a pasar. Nunca suma dos veces.
            repair = _is_orphaned(closing)
        else:
            today = get_colombia_now().date()
            pending = CashClosing.for_current_store().filter(
                CashClosing.synced_to_accounts == False,  # noqa: E712
                CashClosing.closing_date <= today
            ).order_by(CashClosing.closing_date.asc()).all()
            # Un cierre que no salió exitoso NO pasa a Cuentas: se queda
            # pendiente hasta que la vendedora lo corrija y lo reenvíe.
            targets = [c for c in pending if c.can_sync]
            repair = False
            blocked = [_blocked_info(c) for c in pending if not c.can_sync]

            if not targets:
                _clear_sync_failure_alert()
                return jsonify({
                    'success': True,
                    'message': (' '.join(b['message'] for b in blocked) if blocked
                                else 'No hay cierres pendientes de sincronizar.'),
                    'results': [],
                    'credited': [],
                    'blocked': blocked,
                }), 200

        results = [_claim_and_credit_closing(closing, user_id, repair=repair) for closing in targets]
        all_credited = [c for r in results for c in r.get('credited', [])]
        newly_synced_dates = [r['date'] for r in results if not r['already_synced']]

        if newly_synced_dates:
            message = f"Sincronizado: {', '.join(newly_synced_dates)}" if len(newly_synced_dates) > 1 else None
        else:
            message = 'Este cierre ya fue sincronizado anteriormente, no se duplica.' if len(results) == 1 else 'Todos los cierres del rango ya estaban sincronizados, no se duplican.'
        if blocked:
            message = ' '.join(filter(None, [message] + [b['message'] for b in blocked]))

        # Esta corrida terminó bien: si había una alerta de fallo de una
        # corrida anterior (ver report_sync_failure), ya no aplica.
        _clear_sync_failure_alert()

        return jsonify({
            'success': True,
            'message': message,
            'results': results,
            'credited': all_credited,
            'synced_dates': newly_synced_dates,
            'blocked': blocked,
            # Compatibilidad con llamadas que aún esperan la forma de un solo cierre
            **({'date': results[0]['date'], 'alegra_discrepancy': results[0].get('alegra_discrepancy'), 'cash_closing': results[0].get('cash_closing')} if len(results) == 1 else {})
        }), 200

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error en sync_daily: {e}", exc_info=True)
        return jsonify({'success': False, 'message': 'Error al sincronizar las cuentas'}), 500


# ─────────────────────────────────────────────
#  ESTADO DE LA SINCRONIZACIÓN (última corrida, discrepancia con Alegra,
#  cuántos cierres siguen pendientes y si hay una alerta de fallo activa)
# ─────────────────────────────────────────────

@bp.route('/api/accounts/sync-status', methods=['GET', 'OPTIONS'])
@token_required
@role_required('admin')
def sync_status():
    if request.method == 'OPTIONS':
        return '', 204

    today = get_colombia_now().date()

    # Mismo ancla que el aviso de "cierre pendiente" (ver cash_closing.py):
    # la "Última sincronización" mostrada en pantalla solo considera cierres
    # de ESTE día en adelante (el día en que se activó esta pantalla), no
    # historial viejo. A pedido del usuario: una diferencia con Alegra de un
    # cierre de antes de que existiera esta pantalla (ej. -$132.620 de un día
    # ya pasado) no debe seguir apareciendo indefinidamente como "lo último" -
    # se prefiere esperar a que haya un cierre nuevo desde hoy en adelante.
    # OJO: esto solo afecta qué se MUESTRA aquí - el acreditado a las cuentas
    # de cierres atrasados de antes del ancla sigue funcionando igual
    # (ver sync_daily / pending_count más abajo, que no se filtran por esto).
    tracking_start = _get_or_init_pending_closings_tracking_start(today)

    # Ordenado por closing_date (el día del cierre), NO por synced_at (cuándo
    # se ejecutó la sincronización): si un cierre atrasado (ej. del día 6) se
    # sincroniza DESPUÉS que uno más reciente (ej. el del día 7, sincronizado
    # anoche por el cron), lo que se quiere mostrar aquí es "cuál es el día
    # más reciente ya sincronizado", no "cuál fue la última vez que se tocó
    # algo" - de lo contrario el día más viejo tapa al más nuevo en pantalla.
    last_synced = CashClosing.for_current_store().filter(
        CashClosing.synced_to_accounts == True,  # noqa: E712
        CashClosing.closing_date >= tracking_start
    ).order_by(CashClosing.closing_date.desc(), CashClosing.synced_at.desc()).first()

    pending = CashClosing.for_current_store().filter(
        CashClosing.synced_to_accounts == False,  # noqa: E712
        CashClosing.closing_date <= today
    ).order_by(CashClosing.closing_date.asc()).all()
    pending_count = len(pending)
    # Pendientes que no se pueden sincronizar porque no salieron exitosos
    blocked = [_blocked_info(c) for c in pending if not c.can_sync]
    # Pasados a Cuentas sin movimientos: avisar y dejar volver a pasarlos
    orphaned = [{
        'date': c.closing_date.isoformat(),
        'missing': [{'payment_key': k, 'amount': a, 'kind': 'excedente' if t == 'excedente' else 'venta'}
                    for k, a, t, _ in _closing_credit_plan(c)],
    } for c in orphaned_closings(get_current_store())]

    last_failure = None
    failure_setting = AppSetting.query.get(store_setting_key(SYNC_FAILURE_SETTING_KEY))
    if failure_setting and failure_setting.value:
        try:
            last_failure = json.loads(failure_setting.value)
        except (ValueError, TypeError):
            last_failure = None

    return jsonify({
        'success': True,
        'last_synced_date': last_synced.closing_date.isoformat() if last_synced else None,
        'last_synced_at': _iso_utc(last_synced.synced_at) if last_synced else None,
        'last_discrepancy': last_synced.alegra_discrepancy if last_synced else None,
        'pending_count': pending_count,
        'blocked': blocked,
        'orphaned': orphaned,
        'last_failure': last_failure
    }), 200


# ─────────────────────────────────────────────
#  ALERTA DE FALLO DEL CRON (workflow de GitHub Actions - ver
#  .github/workflows/daily-accounts-sync.yml, paso "if: failure()")
# ─────────────────────────────────────────────

@bp.route('/api/accounts/sync-failure', methods=['POST', 'OPTIONS'])
@sync_token_or_admin_required
def report_sync_failure():
    """
    El workflow de GitHub Actions llama este endpoint cuando el paso de
    sincronización automática (POST /api/accounts/sync-daily) falla después
    de sus reintentos, para que el fallo quede visible en el sistema en vez
    de perderse en un log de CI que nadie revisa. Se limpia solo en la
    siguiente sincronización exitosa (ver sync_daily).
    """
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json(silent=True) or {}
        message = (data.get('message') or 'La sincronización automática de cuentas falló.').strip()[:500]

        payload = json.dumps({'at': _iso_utc(datetime.utcnow()), 'message': message})
        setting = AppSetting(key=store_setting_key(SYNC_FAILURE_SETTING_KEY), value=payload, updated_at=datetime.utcnow())
        db.session.merge(setting)
        db.session.commit()

        logger.error(f"Fallo de sincronización reportado por el workflow externo (tienda={get_current_store()}): {message}")
        return jsonify({'success': True}), 200

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error registrando alerta de fallo de sync: {e}", exc_info=True)
        return jsonify({'success': False, 'message': 'Error al registrar el fallo'}), 500
