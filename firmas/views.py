import io
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render, resolve_url
from django.template.loader import get_template
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from xhtml2pdf import pisa

from operations.views import link_callback
from users.models import Rol

from . import documentos, services
from .cierre import CLAVE_CIERRE
from .middleware import CLAVE
from .models import Aceptacion, FirmaDibujada, Metodo, Papel
from .pdf import disposicion

MAX_INFORMES = 50
MAX_FALLOS = 5
FALLOS = 'firmas_fallos'


def _seguro(request, url):
    return url if url and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()) else None


def _destino(request):
    return (_seguro(request, request.POST.get('next') or request.GET.get('next'))
            or resolve_url(request.user.pagina_inicio()))


@login_required
@require_http_methods(['GET', 'POST'])
def aceptar(request):
    faltan = services.faltantes(request.user)
    if not faltan:
        request.session[CLAVE] = documentos.VIGENTE
        return redirect(_destino(request))
    tipos = list(faltan)
    if not services.autoriza_dibujo(request.user):
        tipos.append(documentos.DIBUJO)
    marcados = {t for t in tipos if request.POST.get(f'acepto_{t}')}
    sin_marcar = set(faltan) - marcados if request.method == 'POST' else set()
    if request.method == 'POST' and not sin_marcar:
        services.aceptar(request.user, [t for t in tipos if t in marcados])
        request.session[CLAVE] = documentos.VIGENTE
        messages.success(request, 'Aceptación registrada.')
        return redirect(_destino(request))
    return render(request, 'firmas/aceptar.html', {
        'tarjetas': [{'doc': documentos.DOCUMENTOS[t], 'marcado': t in marcados, 'falta': t in sin_marcar,
                      'opcional': t not in documentos.OBLIGATORIOS} for t in tipos],
        'faltan': [documentos.DOCUMENTOS[t].titulo for t in tipos if t in sin_marcar],
        'next': request.POST.get('next') or request.GET.get('next', ''),
        'politica': documentos.POLITICA_OLIMPICA,
    })


@require_GET
def documentos_publicos(request):
    return render(request, 'firmas/documentos.html', {
        'docs': documentos.DOCUMENTOS.values(), 'politica': documentos.POLITICA_OLIMPICA,
    })


@login_required
@require_GET
def constancia(request):
    aceptaciones = Aceptacion.objects.filter(usuario=request.user).select_related('documento').order_by(
        'aceptada_en', 'pk')
    html = get_template('firmas/constancia_pdf.html').render({
        'persona': request.user, 'ahora': timezone.now(),
        'filas': [{'a': a, 'titulo': _titulo(a.documento.tipo)} for a in aceptaciones],
    })
    salida = io.BytesIO()
    pdf = pisa.pisaDocument(io.BytesIO(html.encode('UTF-8')), salida, link_callback=link_callback)
    if pdf.err:
        return HttpResponse('Error al generar PDF', status=500)
    response = HttpResponse(salida.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = disposicion(request, f'Constancia_datos_{timezone.localdate():%Y%m%d}.pdf')
    response['Cache-Control'] = 'private, no-store'
    return response


def _titulo(tipo):
    doc = documentos.DOCUMENTOS.get(tipo)
    return doc.titulo if doc else tipo


# ─────────────────────────────────────────────────────────────────────────────
# Mi firma
# ─────────────────────────────────────────────────────────────────────────────

def _pendientes(usuario):
    """Los informes sin firmar del ejecutor, los más recientes primero (máximo 100)."""
    p = services.pendientes_de(usuario)
    filas = []

    def agregar(tipo, pk, momento, titulo, detalle, url):
        filas.append({'valor': f'{tipo}:{pk}', 'momento': momento, 'titulo': titulo, 'detalle': detalle,
                      'pdf': reverse(url, args=[pk])})

    for r in p['racks'].select_related('rack__tienda').order_by('-hora_inicio')[:100]:
        agregar('rack', r.pk, r.hora_inicio, r.rack.tienda.nombre, f'{r.rack.nombre_tipo} {r.rack.id_qr}',
                'operations:pdf_rack')
    for r in p['plantas'].select_related('planta__tienda').order_by('-hora_inicio')[:100]:
        agregar('planta', r.pk, r.hora_inicio, r.planta.tienda.nombre, f'Planta {r.planta.id_qr}',
                'operations:pdf_planta')
    for r in p['aires'].select_related('tienda').order_by('-hora_inicio')[:100]:
        agregar('aires', r.pk, r.hora_inicio, r.tienda.nombre, 'Aires acondicionados', 'operations:pdf_aires')
    for r in p['servicios'].select_related('tienda').order_by('-completada_en')[:100]:
        agregar('servicio', r.pk, r.completada_en, r.tienda.nombre, f'{r.get_tipo_display()} · {r.ticket}',
                'servicios:pdf')
    return sorted(filas, key=lambda f: f['momento'], reverse=True)[:100]


@login_required
@require_http_methods(['GET', 'POST'])
def mi_firma(request):
    user = request.user
    if request.method == 'POST':
        accion = request.POST.get('accion')
        try:
            if accion == 'autorizar':
                if not request.POST.get('acepto_dibujo'):
                    raise ValidationError('Marca la casilla para autorizar tu firma dibujada.')
                services.aceptar(user, [documentos.DIBUJO])
                messages.success(request, 'Autorización registrada. Ya puedes firmar en el recuadro.')
            elif accion == 'guardar':
                services.guardar_dibujo(user, request.POST.get('dibujo', ''))
                messages.success(request, 'Firma guardada.')
            elif accion == 'quitar':
                services.retirar_dibujo(user)
                messages.success(request, 'Quitaste tu firma dibujada y su autorización.')
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        return redirect('firmas:mi_firma')
    ejecuta = user.rol in (Rol.TECNICO, Rol.CONTRATISTA)
    return render(request, 'firmas/mi_firma.html', {
        'aceptado': services.ha_aceptado(user),
        'autoriza': services.autoriza_dibujo(user),
        'doc_dibujo': documentos.DOCUMENTOS[documentos.DIBUJO],
        'firma': FirmaDibujada.objects.filter(usuario=user, activa=True).defer('imagen').first(),
        'ejecuta': ejecuta,
        'pendientes': _pendientes(user) if ejecuta else [],
    })


def _informe_del_cierre(request):
    """(registro, destino) anotados al finalizar, o None si no hay nada válido que firmar."""
    datos = request.session.get(CLAVE_CIERRE)
    if not datos:
        return None
    tipo, _, pk = datos['informe'].partition(':')
    registro = services.TIPOS[tipo][0].objects.filter(pk=pk).first()
    if (registro is None or not services.cerrado(registro)
            or services.papel_de(request.user, registro) != Papel.EJECUTA):
        return None
    return registro, datos['destino']


@login_required
@require_http_methods(['GET', 'POST'])
def registrar(request):
    """Tras finalizar un informe sin firma registrada: registrarla y firmar ese informe."""
    user = request.user
    informe = _informe_del_cierre(request)
    if informe is None:
        request.session.pop(CLAVE_CIERRE, None)
        return redirect('firmas:mi_firma')
    registro, destino = informe
    if registro.firmas.filter(papel=Papel.EJECUTA).exists():
        request.session.pop(CLAVE_CIERRE, None)
        return redirect(destino)
    if not services.ha_aceptado(user):
        return redirect(f"{reverse('firmas:aceptar')}?{urlencode({'next': reverse('firmas:registrar')})}")
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion not in ('guardar', 'firmar'):
            return redirect('firmas:registrar')
        try:
            with transaction.atomic():  # con un dibujo inválido tampoco queda la autorización
                if accion == 'guardar':
                    if not services.autoriza_dibujo(user):
                        if not request.POST.get('acepto_dibujo'):
                            raise ValidationError('Marca la casilla para autorizar tu firma dibujada.')
                        services.aceptar(user, [documentos.DIBUJO])
                    services.guardar_dibujo(user, request.POST.get('dibujo', ''))
                services.firmar(registro, user, Metodo.SESION)
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
            return redirect('firmas:registrar')
        request.session.pop(CLAVE_CIERRE, None)
        messages.success(request, 'Informe firmado.')
        return redirect(destino)
    return render(request, 'firmas/registrar.html', {
        'firma': services.dibujo_vigente(user),
        'autoriza': services.autoriza_dibujo(user),
        'doc_dibujo': documentos.DOCUMENTOS[documentos.DIBUJO],
    })


@login_required
@require_GET
def imagen(request):
    firma = FirmaDibujada.objects.filter(usuario=request.user, activa=True).first()
    if not firma:
        raise Http404
    response = HttpResponse(bytes(firma.imagen), content_type='image/png')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


# ─────────────────────────────────────────────────────────────────────────────
# Firmar con contraseña
# ─────────────────────────────────────────────────────────────────────────────

NO_TE_CORRESPONDE = 'no te corresponde firmarlo'


def _firmar_uno(usuario, valor):
    """None si quedó firmado; si no, el motivo. Lo ajeno y lo inexistente se ven igual."""
    tipo, _, pk = valor.partition(':')
    if tipo not in services.TIPOS or not (pk.isascii() and pk.isdigit() and len(pk) < 19):
        return NO_TE_CORRESPONDE
    registro = services.TIPOS[tipo][0].objects.filter(pk=pk).first()
    if registro is None or not services.papel_de(usuario, registro):
        return NO_TE_CORRESPONDE
    try:
        firma = services.firmar(registro, usuario, Metodo.CONTRASENA)
    except ValidationError as e:
        return ' '.join(e.messages)
    if firma.usuario_id != usuario.pk:
        return f'ya lo firmó {firma.nombre}'
    return None


@login_required
@require_POST
def firmar(request):
    es_fetch = request.headers.get('X-Requested-With') == 'fetch'
    volver = (_seguro(request, request.POST.get('next')) or _seguro(request, request.META.get('HTTP_REFERER'))
              or reverse('firmas:mi_firma'))

    def responder(error='', firmados=(), no_firmados=(), **extra):
        if es_fetch:
            return JsonResponse({'ok': not error, 'firmados': list(firmados), 'no_firmados': list(no_firmados),
                                 'error': error, **extra}, status=400 if error else 200)
        if error:
            messages.error(request, error)
        if firmados:
            messages.success(request, f'Informes firmados: {len(firmados)}.')
        if no_firmados:
            detalle = '; '.join(f"{n['informe']}: {n['motivo']}" for n in no_firmados)
            messages.warning(request, f'No se firmaron {len(no_firmados)}. {detalle}')
        return redirect(volver)

    if not request.user.check_password(request.POST.get('password', '')):
        fallos = request.session.get(FALLOS, 0) + 1
        if fallos >= MAX_FALLOS:
            logout(request)
            aviso = 'Por seguridad cerramos tu sesión: demasiados intentos con la contraseña equivocada.'
            volver = reverse('users:login')
            if es_fetch:
                messages.error(request, aviso)
                return JsonResponse({'ok': False, 'firmados': [], 'no_firmados': [], 'error': aviso,
                                     'login': volver}, status=403)
            return responder(aviso)
        request.session[FALLOS] = fallos
        return responder('Contraseña incorrecta. No se firmó ningún informe.')
    request.session[FALLOS] = 0
    informes = list(dict.fromkeys(request.POST.getlist('informe')))
    if not informes:
        return responder('Selecciona al menos un informe.')
    if len(informes) > MAX_INFORMES:
        return responder(f'Puedes firmar máximo {MAX_INFORMES} informes a la vez.')
    if not services.ha_aceptado(request.user):
        return responder('Primero acepta el aviso de datos y las condiciones de firma.')
    firmados, no_firmados = [], []
    for valor in informes:
        motivo = _firmar_uno(request.user, valor)
        if motivo:
            no_firmados.append({'informe': valor[:30], 'motivo': motivo})
        else:
            firmados.append(valor)
    return responder(firmados=firmados, no_firmados=no_firmados)
