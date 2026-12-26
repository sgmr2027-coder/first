"""Middleware de usuarios: correo pendiente y precarga de la página de inicio durante la animación de ingreso.

static/js/ingreso.js la descarga con la cabecera X-Sigma-Precarga y después
navega a ella. Para que el navegador reutilice esa descarga en vez de pedirla
otra vez, la respuesta se marca cacheable unos segundos, solo para ese usuario
(private y Vary: Cookie). La cabecera de precarga no va en Vary: la navegación
no la envía y no podría reutilizarla."""
from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import patch_vary_headers

from firmas.middleware import EXENTAS, es_navegacion_a_desviar

from . import correo

SEGUNDOS = 10
EXENTAS_CORREO = EXENTAS | {'users:correo'}


class CorreoMiddleware:
    """Pide el correo a quien le toca antes de usar SIGMA (va después de la aceptación)."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not settings.EXIGIR_CORREO or not es_navegacion_a_desviar(request, EXENTAS_CORREO):
            return None
        # El superusuario entra al admin aunque le falte: desde ahí se corrige.
        if request.user.is_superuser and request.resolver_match.namespace == 'admin':
            return None
        if not correo.pendiente(request.user):
            return None
        return redirect(f"{reverse('users:correo')}?{urlencode({'next': request.get_full_path()})}")


class PrecargaIngresoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (request.method == 'GET'
                and request.headers.get('X-Sigma-Precarga') == '1'
                and request.user.is_authenticated
                and response.status_code == 200
                and response.get('Content-Type', '').startswith('text/html')
                and not response.has_header('Cache-Control')):
            response['Cache-Control'] = f'private, max-age={SEGUNDOS}'
            patch_vary_headers(response, ('Cookie',))
        return response
