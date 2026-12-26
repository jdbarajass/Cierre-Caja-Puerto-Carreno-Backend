"""
Rutas de autenticacion
Autenticacion basada en base de datos con bcrypt
"""
from flask import Blueprint, request, jsonify, current_app, make_response
import bcrypt
import re
import logging
from datetime import datetime, timedelta

from app.services.jwt_service import JWTService
from app.models.user import db, User, READ_ONLY_ROLE

logger = logging.getLogger(__name__)

bp = Blueprint('auth', __name__)


def validate_email(email: str) -> bool:
    """Valida el formato del email"""
    pattern = r'^[^\s@]+@[^\s@]+\.[^\s@]+$'
    return bool(re.match(pattern, email))


def validate_password(password: str) -> bool:
    """Valida la longitud del password"""
    return 8 <= len(password) <= 128



def _user_stores(user):
    """Tiendas que puede operar el usuario, para el selector del frontend."""
    from app.stores import get_store_info, stores_for_user
    return [get_store_info(code) for code in stores_for_user(user)]


@bp.route('/login', methods=['POST', 'OPTIONS'])
def login():
    """
    Endpoint de autenticacion con base de datos
    ---
    tags:
      - Autenticacion
    parameters:
      - name: body
        in: body
        required: true
        schema:
          type: object
          required:
            - email
            - password
          properties:
            email:
              type: string
              example: usuario@ejemplo.com
            password:
              type: string
              example: TuContraseña123*
    responses:
      200:
        description: Login exitoso
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            token:
              type: string
              example: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
            user:
              type: object
              properties:
                email:
                  type: string
                name:
                  type: string
                role:
                  type: string
      400:
        description: Datos de entrada invalidos
      401:
        description: Credenciales incorrectas
      403:
        description: Cuenta bloqueada
      500:
        description: Error interno del servidor
    """
    # Manejar preflight CORS
    if request.method == 'OPTIONS':
        return '', 204

    try:
        data = request.get_json()

        if not data:
            return jsonify({
                'success': False,
                'message': 'No se recibieron datos'
            }), 400

        email = data.get('email', '').strip().lower()
        password = data.get('password', '')

        # Validaciones basicas
        if not email or not password:
            return jsonify({
                'success': False,
                'message': 'Email y contrasena son requeridos'
            }), 400

        if not validate_email(email):
            logger.warning(f"Intento de login con email invalido: {email} - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Formato de email invalido'
            }), 400

        if not validate_password(password):
            return jsonify({
                'success': False,
                'message': 'La contrasena debe tener entre 8 y 128 caracteres'
            }), 400

        # Buscar usuario en la base de datos
        user = User.query.filter_by(email=email).first()

        if not user:
            logger.warning(f"Usuario no existe: {email} - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Credenciales incorrectas'
            }), 401

        # Verificar cuenta activa
        if not user.is_active:
            logger.warning(f"Cuenta inactiva: {email} - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Cuenta inactiva. Contacte al administrador.'
            }), 403

        # Verificar si la cuenta esta bloqueada
        if user.is_locked():
            logger.warning(f"Intento de login en cuenta bloqueada: {email} - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Cuenta bloqueada temporalmente. Intente mas tarde.'
            }), 403

        # Bloqueo ya vencido: se empieza de cero (5 intentos nuevos). Antes el
        # contador seguía en 5 y un solo error volvía a bloquear 15 minutos.
        if user.locked_until is not None:
            user.reset_failed_attempts()
            db.session.commit()

        # Verificar contrasena con bcrypt
        max_attempts = current_app.config.get('MAX_LOGIN_ATTEMPTS', 5)
        lockout_time = current_app.config.get('LOCKOUT_TIME_MINUTES', 15)

        try:
            password_ok = bcrypt.checkpw(password.encode('utf-8'), (user.password_hash or '').encode('utf-8'))
        except ValueError:
            # Hash guardado dañado (no es bcrypt): se trata como contraseña
            # incorrecta y queda en el log para que el admin la resetee.
            logger.error(f"password_hash invalido para {email}: hay que resetear la contrasena")
            password_ok = False

        if not password_ok:
            # Incrementar intentos fallidos
            user.increment_failed_attempts()

            if user.failed_login_attempts >= max_attempts:
                user.lock_account(minutes=lockout_time)
                db.session.commit()
                logger.warning(
                    f"Cuenta bloqueada por multiples intentos fallidos: {email} "
                    f"- IP: {request.remote_addr}"
                )
                return jsonify({
                    'success': False,
                    'message': f'Cuenta bloqueada por {lockout_time} minutos debido a multiples intentos fallidos'
                }), 403

            db.session.commit()
            logger.warning(
                f"Login fallido - Contrasena incorrecta: {email} "
                f"- Intentos: {user.failed_login_attempts}/{max_attempts} - IP: {request.remote_addr}"
            )

            return jsonify({
                'success': False,
                'message': f'Credenciales incorrectas ({user.failed_login_attempts}/{max_attempts} intentos)'
            }), 401

        # Login exitoso - Resetear intentos fallidos
        user.reset_failed_attempts()
        db.session.commit()

        # Generar token JWT
        token = JWTService.generate_token(
            user_id=user.id,
            email=user.email,
            role=user.role,
            store_code=user.store_code
        )

        logger.info(
            f"Login exitoso: {user.email} (rol: {user.role}) - IP: {request.remote_addr} "
            f"- Timestamp: {datetime.utcnow().isoformat()}"
        )

        # Crear respuesta con cookie httpOnly
        response = make_response(jsonify({
            'success': True,
            'token': token,  # También enviamos en body para compatibilidad
            'user': {
                'id': user.id,
                'email': user.email,
                'name': user.name,
                'role': user.role,
                'read_only': user.role == READ_ONLY_ROLE,
                'store_code': user.store_code,
                'stores': _user_stores(user.to_dict())
            }
        }), 200)

        # Configurar cookie httpOnly para el token JWT
        # La cookie expira en 8 horas (igual que el token)
        max_age = 8 * 60 * 60  # 8 horas en segundos
        is_production = not current_app.config.get('DEBUG', False)

        # En desarrollo local (DEBUG=True), usar SameSite=None para cross-origin
        # En producción, usar SameSite=Lax para mayor seguridad
        if is_production:
            response.set_cookie(
                'access_token',
                value=token,
                max_age=max_age,
                httponly=True,
                secure=True,
                samesite='Lax',
                path='/'
            )
        else:
            # En desarrollo: SameSite=None requiere Secure, pero sin HTTPS
            # usamos Lax y confiamos en el fallback del header Authorization
            response.set_cookie(
                'access_token',
                value=token,
                max_age=max_age,
                httponly=True,
                secure=False,
                samesite='Lax',
                path='/'
            )

        return response

    except Exception as e:
        db.session.rollback()
        logger.exception(f"Error en login ({type(e).__name__}): {str(e)} - IP: {request.remote_addr}")
        return jsonify({
            'success': False,
            'message': 'Error interno del servidor'
        }), 500


@bp.route('/logout', methods=['POST', 'OPTIONS'])
def logout():
    """
    Endpoint para cerrar sesion y eliminar cookie
    ---
    tags:
      - Autenticacion
    responses:
      200:
        description: Logout exitoso
    """
    # Manejar preflight CORS
    if request.method == 'OPTIONS':
        return '', 204

    response = make_response(jsonify({
        'success': True,
        'message': 'Sesion cerrada exitosamente'
    }), 200)

    # Eliminar la cookie de acceso
    is_production = not current_app.config.get('DEBUG', False)
    response.set_cookie(
        'access_token',
        value='',
        max_age=0,
        httponly=True,
        secure=is_production,
        samesite='Lax',
        path='/',
        expires=0
    )

    logger.info(f"Logout exitoso - IP: {request.remote_addr}")
    return response


@bp.route('/verify', methods=['GET', 'OPTIONS'])
def verify_token():
    """
    Verifica si el token es valido
    ---
    tags:
      - Autenticacion
    parameters:
      - name: Authorization
        in: header
        type: string
        required: true
        description: Bearer token
    responses:
      200:
        description: Token valido
      401:
        description: Token invalido o expirado
    """
    from app.middlewares.auth import token_required, get_current_user

    @token_required
    def _verify():
        user = dict(get_current_user())
        user['stores'] = _user_stores(user)
        return jsonify({
            'success': True,
            'message': 'Token valido',
            'user': user
        }), 200

    return _verify()


@bp.route('/cuentas-unlock', methods=['POST', 'OPTIONS'])
def unlock_cuentas():
    """
    Contraseña de Cuentas para el admin de solo lectura
    ---
    tags:
      - Autenticacion
    responses:
      200:
        description: Pase para el header X-Cuentas-Token
      400:
        description: Contraseña incorrecta
      429:
        description: Demasiados intentos
      503:
        description: Falta configurar la contraseña en el servidor
    """
    from app.middlewares.auth import token_required, get_current_user
    from app.services import cuentas_lock

    @token_required
    def _unlock():
        user = get_current_user()
        # Solo lo usa el de solo lectura: a los demás no les da ni quita nada
        if not user.get('read_only'):
            return jsonify({'success': False, 'message': 'Este usuario no usa la contraseña de Cuentas'}), 400
        if not cuentas_lock.is_configured():
            return jsonify({
                'success': False,
                'message': 'La contraseña de Cuentas todavía no está configurada en el servidor. Avísale al administrador.'
            }), 503
        data = request.get_json(silent=True)
        password = data.get('password') if isinstance(data, dict) else None
        if not isinstance(password, str) or not password.strip():
            return jsonify({'success': False, 'message': 'Escribe la contraseña'}), 400
        status, extra = cuentas_lock.try_password(user, password)
        if status == 'wait':
            return jsonify({
                'success': False,
                'message': f'Demasiados intentos. Vuelve a intentar en {extra} minuto{"" if extra == 1 else "s"}.'
            }), 429
        if status == 'wrong':
            return jsonify({
                'success': False,
                'message': f'Contraseña incorrecta. Te queda{"" if extra == 1 else "n"} {extra} intento{"" if extra == 1 else "s"}.'
            }), 400
        logger.info(f"Cuentas: acceso con contraseña - Usuario: {user.get('email')}")
        return jsonify({'success': True, 'token': cuentas_lock.create_pass(user)}), 200

    return _unlock()
