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


class AceptacionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not settings.EXIGIR_ACEPTACION or request.method != 'GET':
            return None
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or request.resolver_match.view_name in EXENTAS:
            return None
        if not ('text/html' in request.headers.get('Accept', '') or request.headers.get('X-Sigma-Precarga')):
            return None
        if request.session.get(CLAVE) == documentos.VIGENTE:
            return None
        if services.ha_aceptado(user):
            request.session[CLAVE] = documentos.VIGENTE
            return None
        return redirect(f"{reverse('firmas:aceptar')}?{urlencode({'next': request.get_full_path()})}")
