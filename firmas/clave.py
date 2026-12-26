"""La contraseña que se pide para firmar o aprobar, con un solo conteo de intentos."""
from django.contrib.auth import logout

MAX_FALLOS = 5
FALLOS = 'firmas_fallos'

INCORRECTA = 'incorrecta'
SESION_CERRADA = 'sesion_cerrada'
AVISO_CIERRE = 'Por seguridad cerramos tu sesión: demasiados intentos con la contraseña equivocada.'


def comprobar(request):
    """None si la contraseña de `request.POST['password']` es la suya; INCORRECTA si no; y
    SESION_CERRADA si falló demasiadas veces (ya quedó fuera)."""
    if request.user.check_password(request.POST.get('password', '')):
        request.session[FALLOS] = 0
        return None
    fallos = request.session.get(FALLOS, 0) + 1
    if fallos >= MAX_FALLOS:
        logout(request)
        return SESION_CERRADA
    request.session[FALLOS] = fallos
    return INCORRECTA
