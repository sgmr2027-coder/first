"""El contratista es un usuario externo: solo entra a sus trabajos.

Se cierra en un solo punto y por lista blanca, así cualquier pantalla nueva de
SIGMA queda cerrada para él sin tener que acordarse."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from users.models import Rol

PERMITIDAS = frozenset({
    'favicon',
    'users:login',
    'users:logout',
    'users:correo',
    'servicios:mis',
    'servicios:orden',
    'servicios:iniciar',
    'servicios:informe',
    'servicios:pdf',
    # Fotos: las vistas solo le dejan tocar las de órdenes de su empresa.
    'operations:subir_foto',
    'operations:foto',
    'operations:eliminar_foto',
    # Sus aceptaciones y la firma de sus propios informes.
    'firmas:aceptar',
    'firmas:documentos',
    'firmas:constancia',
    'firmas:mi_firma',
    'firmas:imagen',
    'firmas:firmar',
    'firmas:registrar',
})


class ContratistaMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or user.rol != Rol.CONTRATISTA:
            return None
        if request.resolver_match.view_name in PERMITIDAS:
            return None
        if request.method in ('GET', 'HEAD'):
            return redirect('servicios:mis')
        raise PermissionDenied('Tu usuario solo tiene acceso a sus trabajos.')
