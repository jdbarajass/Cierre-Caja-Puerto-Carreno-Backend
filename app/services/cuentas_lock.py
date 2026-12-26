"""
Contraseña de Cuentas para el admin de solo lectura (pedido del usuario,
2026-12-25). Entra a todo lo demás como siempre, pero los datos de Cuentas solo
los recibe si escribió la contraseña. El admin normal no la necesita.

- La contraseña vive en la variable de entorno CUENTAS_PASSWORD (el repo es
  público). Sin ella, el usuario de solo lectura no puede abrir Cuentas.
- Al acertar recibe un pase firmado (header X-Cuentas-Token) que dura lo mismo
  que la sesión, solo sirve para ese usuario y deja de servir si la contraseña
  cambia. No es un JWT: no sirve para iniciar sesión.
- 5 intentos fallidos = 15 minutos de espera, por usuario (app_settings, para que
  cuente igual en todos los procesos del servidor).
"""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta

from flask import current_app, request
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.models.app_setting import AppSetting
from app.models.user import db

logger = logging.getLogger(__name__)

HEADER = 'X-Cuentas-Token'
# Todo lo que alimenta la pantalla Cuentas. Un blueprint nuevo de Cuentas va aquí.
PROTECTED_BLUEPRINTS = {
    'accounts', 'expenses', 'month_sheet', 'monthly_summary', 'loans',
    'radiografia', 'repurchase', 'repurchase_bills', 'reminders',
}


def _password():
    return (current_app.config.get('CUENTAS_PASSWORD') or '').strip()


def is_configured():
    return bool(_password())


def _serializer():
    return URLSafeTimedSerializer(current_app.config['JWT_SECRET_KEY'], salt='cuentas-unlock')


def _password_mark():
    """Huella de la contraseña vigente: si cambia, los pases viejos no sirven."""
    key = current_app.config['JWT_SECRET_KEY'].encode('utf-8')
    return hmac.new(key, _password().encode('utf-8'), hashlib.sha256).hexdigest()


def create_pass(user):
    return _serializer().dumps({'u': user.get('userId'), 'p': _password_mark()})


def is_locked_for(user):
    """True si este usuario no puede ver datos de Cuentas en esta petición."""
    if not user.get('read_only') or not current_app.config.get('CUENTAS_LOCK', True):
        return False
    token = request.headers.get(HEADER)
    if not token or not is_configured():
        return True
    try:
        hours = current_app.config.get('JWT_EXPIRATION_HOURS', 8)
        data = _serializer().loads(token, max_age=hours * 3600)
    except BadSignature:  # incluye el pase vencido
        return True
    return not (data.get('u') == user.get('userId')
                and hmac.compare_digest(str(data.get('p')), _password_mark()))


def try_password(user, password):
    """
    ('ok', None), ('wrong', intentos que quedan) o ('wait', minutos de espera).
    """
    key = f"cuentas_unlock_{user.get('userId')}"
    if db.session.get(AppSetting, key) is None:
        try:
            db.session.add(AppSetting(key=key, value='{}'))
            db.session.commit()
        except Exception:  # otra petición la creó al mismo tiempo
            db.session.rollback()
    # Fila bloqueada: intentos simultáneos se cuentan uno por uno
    row = AppSetting.query.filter_by(key=key).populate_existing().with_for_update().one()
    state = json.loads(row.value or '{}')
    now = datetime.utcnow()
    until = datetime.fromisoformat(state['until']) if state.get('until') else None
    if until and now < until:
        db.session.rollback()
        return 'wait', int((until - now).total_seconds() // 60) + 1

    if hmac.compare_digest(str(password).strip().encode('utf-8'), _password().encode('utf-8')):
        row.value = '{}'
        result = ('ok', None)
    else:
        fails = (0 if until else state.get('fails', 0)) + 1
        max_attempts = current_app.config.get('MAX_LOGIN_ATTEMPTS', 5)
        minutes = current_app.config.get('LOCKOUT_TIME_MINUTES', 15)
        logger.warning(f"Cuentas: contraseña incorrecta ({fails}/{max_attempts}) - Usuario: {user.get('email')}")
        if fails >= max_attempts:
            row.value = json.dumps({'until': (now + timedelta(minutes=minutes)).isoformat()})
            result = ('wait', minutes)
        else:
            row.value = json.dumps({'fails': fails})
            result = ('wrong', max_attempts - fails)
    row.updated_at = now
    db.session.commit()
    return result
