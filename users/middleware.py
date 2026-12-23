"""Precarga de la página de inicio durante la animación de ingreso.

static/js/ingreso.js la descarga con la cabecera X-Sigma-Precarga y después
navega a ella. Para que el navegador reutilice esa descarga en vez de pedirla
otra vez, la respuesta se marca cacheable unos segundos, solo para ese usuario
(private y Vary: Cookie). La cabecera de precarga no va en Vary: la navegación
no la envía y no podría reutilizarla."""
from django.utils.cache import patch_vary_headers

SEGUNDOS = 10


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
