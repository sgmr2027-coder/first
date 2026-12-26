"""Pide aceptar los textos legales antes de usar SIGMA.

Solo desvía navegaciones GET: un envío en curso nunca se pierde y las llamadas
fetch (JSON, imágenes) pasan."""
from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse

from . import documentos, services

EXENTAS = frozenset({
    'favicon', 'users:login', 'users:logout', 'admin:login', 'admin:logout',
    'firmas:aceptar', 'firmas:documentos', 'firmas:constancia',
})
CLAVE = 'firmas_vigente'


def es_navegacion_a_desviar(request, exentas):
    """¿Un usuario con sesión está abriendo una página (GET de HTML o precarga) no exenta?"""
    user = getattr(request, 'user', None)
    if request.method != 'GET' or not user or not user.is_authenticated:
        return False
    if request.resolver_match.view_name in exentas:
        return False
    return 'text/html' in request.headers.get('Accept', '') or bool(request.headers.get('X-Sigma-Precarga'))


class AceptacionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not settings.EXIGIR_ACEPTACION or not es_navegacion_a_desviar(request, EXENTAS):
            return None
        user = request.user
        if request.session.get(CLAVE) == documentos.VIGENTE:
            return None
        if services.ha_aceptado(user):
            request.session[CLAVE] = documentos.VIGENTE
            return None
        return redirect(f"{reverse('firmas:aceptar')}?{urlencode({'next': request.get_full_path()})}")
