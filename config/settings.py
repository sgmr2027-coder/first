"""
Django settings for SIGMA (Sistema Integral de Gestión de Mantenimiento de Activos).
El proyecto y el repositorio conservan el nombre técnico "SGMR".
"""
import sys
from pathlib import Path

from datetime import date

import environ
from django.core.exceptions import ImproperlyConfigured

env = environ.Env(DEBUG=(bool, False))

BASE_DIR = Path(__file__).resolve().parent.parent
environ.Env.read_env(BASE_DIR / '.env')

_SECRET_KEY_DEV = 'dev-change-me-in-production'
SECRET_KEY = env('SECRET_KEY', default=_SECRET_KEY_DEV)
DEBUG = env.bool('DEBUG', default=False)
# En producción la clave por defecto permitiría falsificar sesiones: se exige una real.
if not DEBUG and SECRET_KEY in ('', _SECRET_KEY_DEV) and 'test' not in sys.argv:
    raise ImproperlyConfigured('Define SECRET_KEY en el entorno (DEBUG=False).')
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1', '.onrender.com'])
# Render inyecta RENDER_EXTERNAL_HOSTNAME; añadirlo si existe
if env('RENDER_EXTERNAL_HOSTNAME', default=''):
    ALLOWED_HOSTS.append(env('RENDER_EXTERNAL_HOSTNAME'))

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'users',
    'inventory',
    'operations',
    'analytics',
    'planning',
    'transportes',
    'servicios',
    'firmas',
    'correctivos',
    'verificaciones',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'firmas.middleware.AceptacionMiddleware',
    'users.middleware.CorreoMiddleware',
    'servicios.middleware.ContratistaMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'users.middleware.PrecargaIngresoMiddleware',
]

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'

DATABASES = {
    'default': env.db(),
}

# SSL solo para PostgreSQL (evita error en desarrollo con SQLite)
if DATABASES['default'].get('ENGINE', '').endswith('postgresql'):
    DATABASES['default'].setdefault('OPTIONS', {})['sslmode'] = 'require'

AUTH_USER_MODEL = 'users.Tecnico'
LOGIN_URL = 'users:login'
LOGIN_REDIRECT_URL = 'operations:scanner'
LOGOUT_REDIRECT_URL = 'users:login'

LANGUAGE_CODE = 'es-co'
TIME_ZONE = 'America/Bogota'

# Desde esta fecha, un preventivo (rack o planta) solo se puede iniciar si el
# equipo tiene un preventivo programado en su ventana (fecha ± tolerancia).
# Antes de esa fecha se permite hacerlo cuando sea. Formato AAAA-MM-DD.
# Módulo de Transportes. TRANSPORTES_ACTIVO=True lo abre a todos; mientras tanto solo
# lo ven los roles del piloto (por defecto, el coordinador transversal, el jefe y los técnicos).
TRANSPORTES_ACTIVO = env.bool('TRANSPORTES_ACTIVO', default=DEBUG)
TRANSPORTES_ROLES_PILOTO = env.list('TRANSPORTES_ROLES_PILOTO', default=['coordinador_transversal', 'jefe', 'tecnico'])
# Días hacia atrás que se permiten al registrar una parada o un vale.
TRANSPORTES_DIAS_ATRAS = 3

# El informe de cambio de aceite tiene unos 17 campos por compresor: con varios racks
# grandes en una sola visita se superan los 1000 campos que Django admite por defecto.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000
PREVENTIVO_SOLO_PROGRAMADO_DESDE = date.fromisoformat(env('PREVENTIVO_SOLO_PROGRAMADO_DESDE', default='2027-01-01'))
# Antes de usar SIGMA hay que aceptar el aviso de datos y las condiciones de firma.
EXIGIR_ACEPTACION = True
# Todos menos los técnicos registran su correo antes de usar SIGMA (users/correo.py).
EXIGIR_CORREO = env.bool('EXIGIR_CORREO', default=True)
CORREO_DOMINIO = env('CORREO_DOMINIO', default='olimpica.com.co').strip().lower()
# Los informes finalizados antes de esta fecha se hicieron sin firma electrónica: no se pide ni se pone.
FIRMAS_DESDE = date(2026, 12, 24)

USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []
# Django 5.1+ ya no lee STATICFILES_STORAGE: se usa STORAGES.
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'users.navegacion.menu',
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# Errores del servidor (500) con su detalle en los registros (en Render: Logs).
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'consola': {'class': 'logging.StreamHandler'}},
    'loggers': {'django.request': {'handlers': ['consola'], 'level': 'ERROR', 'propagate': False}},
}
