"""
Configuración centralizada de la aplicación
"""
import os
from dotenv import load_dotenv

# Cargar variables de entorno desde .env
load_dotenv()


class Config:
    """Configuración base de la aplicación"""

    # Flask
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-CHANGE-IN-PRODUCTION')
    DEBUG = os.getenv('DEBUG', 'False').lower() == 'true'
    TESTING = os.getenv('TESTING', 'False').lower() == 'true'

    # Credenciales Alegra
    ALEGRA_USER = os.getenv('ALEGRA_USER', '')
    ALEGRA_PASS = os.getenv('ALEGRA_PASS', '')
    ALEGRA_API_BASE_URL = os.getenv(
        'ALEGRA_API_BASE_URL',
        'https://api.alegra.com/api/v1'
    )
    ALEGRA_TIMEOUT = int(os.getenv('ALEGRA_TIMEOUT', '180'))  # 3 minutos para consultas de inventario completo

    # Configuración de negocio - Cierre de caja
    BASE_OBJETIVO = int(os.getenv('BASE_OBJETIVO', '450000'))
    UMBRAL_MENUDO = int(os.getenv('UMBRAL_MENUDO', '10000'))

    # Denominaciones de dinero colombiano
    DENOMINACIONES_MONEDAS = [50, 100, 200, 500, 1000]
    DENOMINACIONES_BILLETES = [2000, 5000, 10000, 20000, 50000, 100000]

    # CORS - Orígenes permitidos
    ALLOWED_ORIGINS = [
        origin.strip()
        for origin in os.getenv(
            'ALLOWED_ORIGINS',
            'http://localhost:5173,'
            'http://localhost:5174,'
            'http://localhost:5175,'
            'http://localhost:5176,'
            'http://localhost:5000,'
            'http://10.28.168.57:5000,'
            'http://10.28.168.57:5175,'
            'https://jdbarajass.pythonanywhere.com,'
            'https://cierre-caja-api.onrender.com'
        ).split(',')
        if origin.strip()  # Eliminar elementos vacíos
    ]

    # Zona horaria
    TIMEZONE = os.getenv('TIMEZONE', 'America/Bogota')

    # Frontend path - Ruta al directorio dist del frontend
    # En PythonAnywhere, configurar esta variable de entorno con la ruta correcta
    # Ejemplo: /home/jdbarajass/cierre-caja-frontend/dist
    FRONTEND_DIST_PATH = os.getenv('FRONTEND_DIST_PATH', None)

    # Rate Limiting
    RATELIMIT_STORAGE_URL = os.getenv('RATELIMIT_STORAGE_URL', 'memory://')
    RATELIMIT_DEFAULT = os.getenv('RATELIMIT_DEFAULT', '200 per day;50 per hour')

    # JWT Authentication
    JWT_SECRET_KEY = os.getenv('JWT_SECRET_KEY', 'dev-jwt-secret-CHANGE-IN-PRODUCTION-min-32-chars')
    JWT_EXPIRATION_HOURS = int(os.getenv('JWT_EXPIRATION_HOURS', '8'))
    JWT_ALGORITHM = 'HS256'

    # Database
    SQLALCHEMY_DATABASE_URI = os.getenv(
        'DATABASE_URL',
        'sqlite:///cierre_caja.db'
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Database connection pooling (para PostgreSQL/Supabase)
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_size': 10,
        'pool_recycle': 3600,
        'pool_pre_ping': True,
        'max_overflow': 20,
        'pool_timeout': 30
    }

    # Security
    MAX_LOGIN_ATTEMPTS = int(os.getenv('MAX_LOGIN_ATTEMPTS', '5'))
    LOCKOUT_TIME_MINUTES = int(os.getenv('LOCKOUT_TIME_MINUTES', '15'))

    # Contraseña de Cuentas para el admin de solo lectura (app/services/cuentas_lock.py).
    # Vacía = ese usuario no puede abrir Cuentas. CUENTAS_LOCK solo se apaga en pruebas.
    CUENTAS_PASSWORD = os.getenv('CUENTAS_PASSWORD', '')
    CUENTAS_LOCK = True

    # Token compartido con el workflow de GitHub Actions que dispara la
    # sincronización diaria de Cuentas (POST /api/accounts/sync-daily) a las
    # 10 pm y 5 am Colombia. Si queda vacío, ese endpoint solo acepta JWT de
    # un usuario admin.
    DAILY_SYNC_TOKEN = os.getenv('DAILY_SYNC_TOKEN', '')

    # Último recurso si el cron no corrió: al entrar cualquiera, pasar a
    # Cuentas los cierres exitosos de días anteriores (app/services/closing_auto_sync.py).
    AUTO_SYNC_CLOSINGS = True
    # La corrida completa de último recurso (copia de facturas + alertas) va
    # en segundo plano para que quien entra no espere (False = en la misma
    # petición, solo para pruebas).
    AUTO_SYNC_BACKGROUND = True

    @classmethod
    def validate(cls):
        """
        Valida que la configuración de NEGOCIO crítica esté presente.
        NOTA: este método también se usa en cada request de /api/sum_payments
        (app/routes/cash_closing.py) para bloquear el cierre si falta algo -
        por eso NO debe incluir checks de secretos (ver validate_security()),
        que solo deben frenar el ARRANQUE del servidor, no cada petición.
        """
        # Import diferido: app.stores importa Config.
        from app.stores import DEFAULT_STORE, get_alegra_credentials

        errors = []

        # Solo se exige la cuenta de Alegra de la tienda por defecto (Carreño:
        # ALEGRA_USER/ALEGRA_PASS o ALEGRA_USER_CARRENO/ALEGRA_PASS_CARRENO).
        # Una tienda nueva sin Alegra configurado NO debe bloquear el arranque
        # ni los cierres de las demás - ver app/stores.py.
        alegra_user, alegra_pass = get_alegra_credentials(DEFAULT_STORE)
        if not alegra_user:
            errors.append("ALEGRA_USER no está configurado")

        if not alegra_pass:
            errors.append("ALEGRA_PASS no está configurado")

        if cls.BASE_OBJETIVO <= 0:
            errors.append("BASE_OBJETIVO debe ser mayor a 0")

        if cls.UMBRAL_MENUDO <= 0:
            errors.append("UMBRAL_MENUDO debe ser mayor a 0")

        return errors

    @classmethod
    def validate_security(cls):
        """
        Valida que los secretos de seguridad no sigan en su valor por defecto.
        Se usa SOLO al arrancar la app (app/__init__.py), nunca por request.
        """
        errors = []

        if cls.SECRET_KEY == 'dev-secret-key-CHANGE-IN-PRODUCTION':
            errors.append("SECRET_KEY sigue en su valor por defecto inseguro")

        if cls.JWT_SECRET_KEY == 'dev-jwt-secret-CHANGE-IN-PRODUCTION-min-32-chars':
            errors.append("JWT_SECRET_KEY sigue en su valor por defecto inseguro")

        return errors

    @classmethod
    def get_all_denominations(cls):
        """Retorna todas las denominaciones en un dict"""
        return {
            'monedas': cls.DENOMINACIONES_MONEDAS,
            'billetes': cls.DENOMINACIONES_BILLETES
        }


class DevelopmentConfig(Config):
    """Configuración para ambiente de desarrollo"""
    DEBUG = True


class ProductionConfig(Config):
    """Configuración para ambiente de producción"""
    DEBUG = False


class TestingConfig(Config):
    """Configuración para tests"""
    TESTING = True
    DEBUG = True
    # Las pruebas crean cierres de días pasados y esperan que sigan pendientes
    # hasta llamar sync-daily; tests/test_closing_auto_sync.py lo prende.
    AUTO_SYNC_CLOSINGS = False
    CUENTAS_LOCK = False  # se prueba en tests/test_cuentas_lock.py
    AUTO_SYNC_BACKGROUND = False


# Mapeo de configuraciones
config_by_name = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': Config
}


def get_config(config_name=None):
    """
    Obtiene la configuración según el nombre

    Args:
        config_name: Nombre de la configuración ('development', 'production', 'testing')

    Returns:
        Clase de configuración correspondiente
    """
    if config_name is None:
        config_name = os.getenv('FLASK_ENV', 'production')

    return config_by_name.get(config_name, Config)
