"""Lo que pasa al finalizar un informe cuando quien lo ejecuta aún no ha podido firmarlo.

Aparte de views.py para que operations y servicios lo importen sin ciclos."""
from django.shortcuts import redirect

from . import services
from .models import Papel

CLAVE_CIERRE = 'firma_cierre'


def pedir_firma(request, registro, destino):
    """Redirección a registrar la firma si el informe quedó sin la de quien ejecuta; si no, None.

    El informe queda anotado en la sesión: nunca se toma de la URL ni del formulario."""
    if (services.papel_de(request.user, registro) != Papel.EJECUTA
            or not services.lleva_firma(registro)
            or registro.firmas.filter(papel=Papel.EJECUTA).exists()):
        return None
    request.session[CLAVE_CIERRE] = {'informe': f'{services.tipo_de(registro)}:{registro.pk}', 'destino': destino}
    return redirect('firmas:registrar')
