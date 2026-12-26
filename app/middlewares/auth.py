"""
Middleware de autenticación JWT
"""
from functools import wraps
from flask import request, jsonify, g
import jwt
import logging

from app.services.jwt_service import JWTService

logger = logging.getLogger(__name__)


def get_current_user():
    """Obtiene el usuario actual del contexto de la petición"""
    return getattr(g, 'current_user', None)


# Endpoints que no leen datos de ninguna tienda: no se les valida X-Store, así
# un header viejo/ajeno (ej. selección guardada de otra sesión) no rompe la
# verificación de sesión ni la carga del selector de tiendas.
STORE_AGNOSTIC_ENDPOINTS = {'auth.verify_token', 'stores.list_user_stores'}

# Admin de solo lectura: además de GET, solo estos endpoints (no guardan nada).
READ_ONLY_ALLOWED_ENDPOINTS = {'inventory.upload_inventory_file', 'auth.unlock_cuentas'}
# Lo único que el admin de solo lectura SÍ puede modificar (pedido del usuario,
# 2026-11-09): Gestión → Ajustes de inventario completo (crear conteo, cambio de
# prenda y redimir tarjeta regalo, cancelar, aceptar y rechazar).
READ_ONLY_ALLOWED_BLUEPRINTS = {'inventory_requests'}


def _apply_read_only(user):
    """
    El admin de solo lectura (READ_ONLY_ROLE) se trata como admin para VER
    (todas las tiendas, todas las pantallas), pero cualquier petición que
    modifique algo se rechaza aquí, antes de llegar a la ruta. Devuelve una
    respuesta 403 si se rechaza, o None.
    """
    from app.models.user import READ_ONLY_ROLE
    if user.get('role') != READ_ONLY_ROLE:
        return None
    user['role'] = 'admin'
    user['read_only'] = True
    if (request.method in ('GET', 'HEAD') or request.endpoint in READ_ONLY_ALLOWED_ENDPOINTS
            or request.blueprint in READ_ONLY_ALLOWED_BLUEPRINTS):
        return None
    logger.warning(f"Solo lectura: bloqueado {request.method} {request.path} - Usuario: {user.get('email')}")
    return jsonify({
        'success': False,
        'read_only': True,
        'message': 'Usuario de solo lectura: no puede modificar nada'
    }), 403


def _check_cuentas_lock(user):
    """
    Datos de Cuentas: el admin de solo lectura necesita la contraseña de
    Cuentas (app/services/cuentas_lock.py). 423 y no 401/403: con esos dos el
    frontend cierra la sesión o saca de la página.
    """
    from app.services.cuentas_lock import PROTECTED_BLUEPRINTS, is_locked_for
    if request.blueprint not in PROTECTED_BLUEPRINTS or not is_locked_for(user):
        return None
    return jsonify({
        'success': False,
        'cuentas_locked': True,
        'message': 'Escribe la contraseña de Cuentas para ver esta información'
    }), 423


def _check_store_access(user):
    """
    Verifica que el usuario pueda operar sobre la tienda pedida en el request
    (g.store_code, resuelta en create_app a partir del header X-Store).
    Devuelve una respuesta 403 si no puede, o None si puede.

    Las reglas de quién opera qué tienda viven en app.stores.stores_for_user.
    """
    from app.stores import get_current_store, stores_for_user, user_can_access_store

    # Sin X-Store: se opera la tienda del propio usuario (no Carreño a la
    # fuerza) - ej. una vendedora de Primavera con un frontend viejo en caché.
    if not getattr(g, 'store_explicit', False):
        g.store_code = stores_for_user(user)[0]
        return None

    if request.endpoint in STORE_AGNOSTIC_ENDPOINTS:
        return None

    store_code = get_current_store()
    if user_can_access_store(user, store_code):
        return None

    logger.warning(
        f"Acceso denegado a la tienda '{store_code}' - Usuario: {user.get('email')}"
    )
    return jsonify({
        'success': False,
        'message': 'No tiene permisos para acceder a esta tienda'
    }), 403


def token_required(f):
    """
    Decorador que requiere un token JWT válido para acceder al endpoint

    Usage:
        @app.route('/protected')
        @token_required
        def protected_route():
            user = get_current_user()
            return jsonify({'user': user})
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        # IMPORTANTE: Permitir OPTIONS sin validación (CORS preflight)
        if request.method == 'OPTIONS':
            return '', 204  # Respuesta vacía exitosa para preflight

        token = None

        # PRIORIDAD 1: Intentar obtener el token de la cookie httpOnly
        token = request.cookies.get('access_token')

        # PRIORIDAD 2 (fallback): Obtener el token del header Authorization
        if not token:
            auth_header = request.headers.get('Authorization')

            if auth_header:
                # Formato esperado: "Bearer <token>"
                parts = auth_header.split()
                if len(parts) == 2 and parts[0].lower() == 'bearer':
                    token = parts[1]
                elif len(parts) == 1:
                    # Por si envían solo el token sin "Bearer"
                    token = parts[0]

        if not token:
            logger.warning(f"Token no proporcionado - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Token no proporcionado'
            }), 401

        try:
            # Verificar y decodificar el token
            payload = JWTService.verify_token(token)

            # Guardar la información del usuario en el contexto
            from app.stores import DEFAULT_STORE
            g.current_user = {
                'userId': payload.get('userId'),
                'email': payload.get('email'),
                'role': payload.get('role'),
                # Tokens emitidos antes del multi-tienda no traen la tienda:
                # esos usuarios eran todos de Carreño.
                'store_code': payload.get('storeCode') or DEFAULT_STORE,
            }

            logger.debug(f"Token válido para usuario: {payload.get('email')}")

            read_only_error = _apply_read_only(g.current_user)
            if read_only_error:
                return read_only_error

            store_error = _check_store_access(g.current_user)
            if store_error:
                return store_error

            cuentas_error = _check_cuentas_lock(g.current_user)
            if cuentas_error:
                return cuentas_error

        except jwt.ExpiredSignatureError:
            logger.warning(f"Token expirado - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Token expirado. Por favor inicie sesión nuevamente.'
            }), 401

        except jwt.InvalidTokenError as e:
            logger.warning(f"Token inválido: {str(e)} - IP: {request.remote_addr}")
            return jsonify({
                'success': False,
                'message': 'Token inválido'
            }), 401

        except Exception as e:
            logger.error(f"Error validando token: {str(e)}")
            return jsonify({
                'success': False,
                'message': 'Error al validar token'
            }), 500

        return f(*args, **kwargs)

    return decorated


def role_required(required_role):
    """
    Decorador que requiere un rol específico

    Usage:
        @app.route('/admin')
        @token_required
        @role_required('admin')
        def admin_route():
            return jsonify({'message': 'Admin access granted'})
    """
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            user = get_current_user()

            if not user:
                return jsonify({
                    'success': False,
                    'message': 'Usuario no autenticado'
                }), 401

            if user.get('role') != required_role:
                logger.warning(
                    f"Acceso denegado - Usuario: {user.get('email')} "
                    f"- Rol requerido: {required_role} - Rol actual: {user.get('role')}"
                )
                return jsonify({
                    'success': False,
                    'message': 'No tiene permisos para acceder a este recurso'
                }), 403

            return f(*args, **kwargs)
        return decorated
    return decorator


def role_required_any(allowed_roles):
    """
    Decorador que permite acceso si el usuario tiene cualquiera de los roles especificados

    Args:
        allowed_roles: Lista de roles permitidos (ej: ['admin', 'sales'])

    Usage:
        @app.route('/sales')
        @token_required
        @role_required_any(['admin', 'sales'])
        def sales_route():
            return jsonify({'message': 'Access granted'})
    """
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            user = get_current_user()

            if not user:
                return jsonify({
                    'success': False,
                    'message': 'Usuario no autenticado'
                }), 401

            user_role = user.get('role')
            if user_role not in allowed_roles:
                logger.warning(
                    f"Acceso denegado - Usuario: {user.get('email')} "
                    f"- Roles permitidos: {', '.join(allowed_roles)} - Rol actual: {user_role}"
                )
                return jsonify({
                    'success': False,
                    'message': 'No tiene permisos para acceder a este recurso'
                }), 403

            return f(*args, **kwargs)
        return decorated
    return decorator
