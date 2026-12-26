from django.shortcuts import render, redirect, get_object_or_404
from django.conf import settings
from django.contrib.auth.decorators import login_required
from users.mixins import TecnicoRequiredMixin
from users.models import Rol
from users.zonas import zona_visible, zonas_para_filtro
from django.views import View
from django.utils import timezone
from django.http import JsonResponse, HttpResponse
from django.template.loader import get_template
from django.views.decorators.http import require_GET
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse
from xhtml2pdf import pisa
import io
import os
from datetime import timedelta
 
from inventory.models import AireAcondicionado, Rack, PlantaElectrica, RegistroPlanta, Tienda, Zona
from .models import FotoIntervencion, MomentoFoto, RegistroActividad, TipoActividad, VisitaAires
from . import fotos
from correctivos import permisos as permisos_correctivos
from correctivos.models import Estado as EstadoCorrectivo, InformeCorrectivo
from servicios import permisos as permisos_servicios
from servicios.models import OrdenServicio
from verificaciones import services as verificaciones
from .services import (
    tecnico_tiene_tarea_abierta,
    obtener_tarea_abierta,
    iniciar_actividad,
    duracion_minutos,
    es_duracion_sospechosa,
    visita_abierta,
    aires_de_tienda,
    iniciar_visita_aires,
)
from .forms import (
    CHECKLIST_AIRE, CierreForm, ParametrosEntradaForm, ParametrosSalidaForm, RevisionAireForm,
)
from planning import services as programacion
from planning.models import EstadoOrden
from firmas.cierre import pedir_firma
from firmas.pdf import disposicion
from firmas.services import cajas_pdf, firmar_cierre
 
 
# ─────────────────────────────────────────────────────────────────────────────
# SCANNER UNIFICADO
# ─────────────────────────────────────────────────────────────────────────────
 
def _zonas_del_escaner():
    """Las zonas con puntos de venta; la principal va antes de sus subzonas y las incluye."""
    zonas = {}
    for zona in zonas_para_filtro(None, Zona.objects.filter(tiendas__isnull=False).distinct()):
        zonas[zona.pk] = {'id': zona.pk, 'nombre': zona.etiqueta, 'aires_activo': zona.aires_activo}
        principal = zonas.get(zona.principal_id)
        if principal:
            principal.setdefault('incluye', [principal['id']]).append(zona.pk)
            principal['aires_activo'] = principal['aires_activo'] or zona.aires_activo
    return list(zonas.values())


class ScannerView(TecnicoRequiredMixin, View):
    """Pantalla principal: tipo de equipo y selectores encadenados zona → punto de venta → equipo
    (en aires no se elige equipo). La zona del técnico solo orienta: fija la elegida al entrar,
    pero se entregan todos los puntos de venta."""
    def get(self, request):
        zonas = _zonas_del_escaner()
        tiendas = (Tienda.objects.order_by('nombre', 'pk')
                   .values('id', 'nombre', 'codigo', 'zona_id')
                   .annotate(n_aires=Count('aires', filter=Q(aires__activo=True))))
        mias = list(request.user.zonas.values_list('pk', flat=True))
        zona_inicial = mias[0] if len(mias) == 1 and any(z['id'] == mias[0] for z in zonas) else None
        orden = ('tienda__nombre', 'ubicacion')
        return render(request, 'operations/scanner.html', {
            'tarea_abierta': obtener_tarea_abierta(request.user),
            'visita_aires': visita_abierta(request.user),
            'zonas_data': zonas,
            # `aires` = aires activos, tenga o no la zona activado el preventivo.
            'tiendas_data': [{'aires': t.pop('n_aires'), **t} for t in tiendas],
            'zona_inicial': zona_inicial,
            # Racks y unidades 1 a 1 comparten API y ficha; el escáner los separa por `clase`.
            'racks_data': list(Rack.objects.filter(activo=True).order_by(*orden)
                               .values('id_qr', 'tienda_id', 'ubicacion', 'clase')),
            'plantas_data': list(PlantaElectrica.objects.filter(activo=True).order_by(*orden)
                                 .values('id_qr', 'tienda_id', 'ubicacion')),
        })
 
 
# ─────────────────────────────────────────────────────────────────────────────
# RACK — Ficha e inicio de actividad
# ─────────────────────────────────────────────────────────────────────────────
 
# ─────────────────────────────────────────────────────────────────────────────
# MIS INTERVENCIONES — Listado de tiendas del mes
# ─────────────────────────────────────────────────────────────────────────────

class MisIntervencionesView(TecnicoRequiredMixin, View):
    """Listado de tiendas intervenidas por el técnico en el mes actual."""
    def get(self, request):
        ahora = timezone.localtime()  # el mes se corta en hora Colombia, no UTC
        inicio_mes = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        mes_siguiente = (inicio_mes + timedelta(days=32)).replace(day=1)

        racks = RegistroActividad.objects.filter(
            tecnico=request.user,
            cerrado=True,
            hora_fin__gte=inicio_mes,
            hora_fin__lt=mes_siguiente,
        ).select_related('rack__tienda')

        plantas = RegistroPlanta.objects.filter(
            tecnico=request.user,
            cerrado=True,
            hora_fin__gte=inicio_mes,
            hora_fin__lt=mes_siguiente,
        ).select_related('planta__tienda')

        visitas = VisitaAires.objects.filter(
            tecnico=request.user,
            cerrado=True,
            hora_fin__gte=inicio_mes,
            hora_fin__lt=mes_siguiente,
        ).select_related('tienda').annotate(
            total=Count('revisiones'), revisados=Count('revisiones', filter=Q(revisiones__revisado=True)))

        intervenciones = []
        for v in visitas:
            intervenciones.append({
                'tienda': v.tienda.nombre,
                'tipo': 'Aires acondicionados',
                'icono': AireAcondicionado.icono,
                'fecha': v.hora_fin,
                'detalle': f'{v.revisados} de {v.total} aires revisados',
            })
        for r in racks:
            intervenciones.append({
                'tienda': r.rack.tienda.nombre,
                'tipo': r.rack.nombre_tipo,
                'icono': r.rack.icono,
                'fecha': r.hora_fin,
            })
        for p in plantas:
            intervenciones.append({
                'tienda': p.planta.tienda.nombre,
                'tipo': 'Planta',
                'fecha': p.hora_fin,
            })
        intervenciones.sort(key=lambda x: x['fecha'], reverse=True)

        return render(request, 'operations/mis_intervenciones.html', {
            'intervenciones': intervenciones,
        })


def _render_ficha_rack(request, rack, preventivo, error=''):
    return render(request, 'operations/ficha_tecnica.html', {
        'rack': rack, 'tipos': TipoActividad.choices, 'preventivo': preventivo, 'error': error,
        'verificacion': verificaciones.estado_ficha(rack),
    })


class FichaTecnicaView(TecnicoRequiredMixin, View):
    """Ficha del rack + botones Preventivo / Correctivo / Emergencia."""
    def get(self, request, rack_id):
        rack = get_object_or_404(Rack, pk=rack_id, activo=True)
        if tecnico_tiene_tarea_abierta(request.user):
            tarea = obtener_tarea_abierta(request.user)
            if tarea.rack_id != rack.id:
                return render(request, 'operations/bloqueo_tarea.html', {
                    'tarea_abierta': tarea,
                    'rack_solicitado': rack,
                })
        return _render_ficha_rack(request, rack, programacion.estado_preventivo(rack))
 
 
class IniciarActividadView(TecnicoRequiredMixin, View):
    """POST: inicia cronómetro y crea registro; redirige a check-in."""
    def post(self, request, rack_id):
        rack = get_object_or_404(Rack, pk=rack_id, activo=True)
        tipo = request.POST.get('tipo_actividad')
        if not tipo:
            return redirect('operations:ficha', rack_id=rack_id)
        preventivo = programacion.estado_preventivo(rack)
        if tipo == TipoActividad.PREVENTIVO and not preventivo['permitido']:
            return _render_ficha_rack(request, rack, preventivo, preventivo['mensaje'])
        if tipo == TipoActividad.PREVENTIVO and verificaciones.pendiente_obligatoria(rack):
            return _render_ficha_rack(request, rack, preventivo, verificaciones.mensaje_pendiente([rack]))
        try:
            registro = iniciar_actividad(request.user, rack, tipo)
            programacion.vincular_inicio_rack(registro)
            return redirect('operations:checkin', registro_id=registro.pk)
        except ValueError as e:
            return _render_ficha_rack(request, rack, preventivo, str(e))
 
 
# ─────────────────────────────────────────────────────────────────────────────
# RACK — Check-in / Check-out
# ─────────────────────────────────────────────────────────────────────────────
 
def _render_checkin(request, registro, form):
    return render(request, 'operations/checkin.html', {
        'registro': registro,
        'form': form,
        'secciones': fotos.secciones(registro, MomentoFoto.ANTES),
    })


def _render_checkout(request, registro, form_salida, form_cierre, aviso_fotos=''):
    return render(request, 'operations/checkout.html', {
        'registro': registro,
        'form_salida': form_salida,
        'form_cierre': form_cierre,
        'secciones': fotos.secciones(registro),
        'aviso_fotos': aviso_fotos,
    })


class CheckInView(TecnicoRequiredMixin, View):
    """Parámetros de entrada. No se puede ver check-out hasta guardar."""
    def get(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id, tecnico=request.user, cerrado=False)
        form = ParametrosEntradaForm(initial=registro.datos_entrada or None, rack=registro.rack)
        return _render_checkin(request, registro, form)
 
    def post(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id, tecnico=request.user, cerrado=False)
        form = ParametrosEntradaForm(request.POST, rack=registro.rack)
        if form.is_valid():
            registro.datos_entrada = form.to_json()
            registro.save(update_fields=['datos_entrada'])
            return redirect('operations:checkout', registro_id=registro.pk)
        return _render_checkin(request, registro, form)
 
 
class SaltarCheckInView(TecnicoRequiredMixin, View):
    """POST: marca todos los parámetros iniciales como 'No medido' y redirige a cierre."""
    def post(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id, tecnico=request.user, cerrado=False)
        form = ParametrosEntradaForm(rack=registro.rack)
        datos = {field_name: 'No medido' for field_name in form.fields}
        registro.datos_entrada = datos
        registro.save(update_fields=['datos_entrada'])
        return redirect('operations:checkout', registro_id=registro.pk)
 
 
class CheckOutView(TecnicoRequiredMixin, View):
    """Cierre: mismos parámetros que entrada + observaciones."""
    def get(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id, tecnico=request.user, cerrado=False)
        form_salida = ParametrosSalidaForm(initial=registro.datos_salida or None, rack=registro.rack)
        form_cierre = CierreForm(initial={'observaciones': registro.observaciones})
        return _render_checkout(request, registro, form_salida, form_cierre)
 
    def post(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id, tecnico=request.user, cerrado=False)
        form_salida = ParametrosSalidaForm(request.POST, rack=registro.rack)
        form_cierre = CierreForm(request.POST)
        if form_salida.is_valid() and form_cierre.is_valid():
            registro.datos_salida = form_salida.to_json()
            registro.observaciones = form_cierre.cleaned_data.get('observaciones', '')
            aviso = fotos.aviso_faltantes(registro)
            if aviso:  # lo escrito se guarda; el registro sigue abierto
                registro.save(update_fields=['datos_salida', 'observaciones'])
                return _render_checkout(request, registro, form_salida, form_cierre, aviso)
            with transaction.atomic():
                registro.hora_fin = timezone.now()
                registro.marcar_cerrado()
                programacion.vincular_cierre_rack(registro)
                firmar_cierre(registro, request.user)
            minutos = duracion_minutos(registro.hora_inicio, registro.hora_fin)
            alerta_corto = es_duracion_sospechosa(minutos)
            pedir = pedir_firma(request, registro, reverse('operations:pdf_rack', args=[registro.pk]))
            if pedir:
                if alerta_corto:  # esta pantalla no se verá: el aviso viaja como mensaje
                    messages.warning(request, f'La duración fue muy corta ({minutos} min). '
                                              'Revisa si el registro es correcto.')
                return pedir
            return render(request, 'operations/actividad_cerrada.html', {
                'registro': registro,
                'minutos': minutos,
                'alerta_corto': alerta_corto,
            })
        return _render_checkout(request, registro, form_salida, form_cierre)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# RACK — API QR
# ─────────────────────────────────────────────────────────────────────────────
 
@require_GET
@login_required
def api_rack_qr(request, id_qr):
    """Devuelve JSON del rack. Solo técnicos."""
    if getattr(request.user, 'rol', None) != Rol.TECNICO:
        return JsonResponse({'ok': False, 'error': 'Acceso restringido.'}, status=403)
    try:
        # Búsqueda insensible a mayúsculas y sin espacios
        rack = Rack.objects.get(id_qr__iexact=id_qr.strip(), activo=True)
        return JsonResponse({
            'ok': True,
            'id': rack.pk,
            'id_qr': rack.id_qr,
            'tienda': rack.tienda.nombre,
            'marca': rack.marca,
            'ubicacion': rack.ubicacion,
            'clase': rack.clase,
            'compresores_media': rack.compresores_media,
            'compresores_baja': rack.compresores_baja,
        })
    except Rack.DoesNotExist:
        return JsonResponse({'ok': False, 'error': f'Equipo de refrigeración "{id_qr}" no encontrado.'}, status=404)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': 'Error interno del servidor.'}, status=500)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# PLANTA ELÉCTRICA — API QR
# ─────────────────────────────────────────────────────────────────────────────
 
@require_GET
@login_required
def api_planta_qr(request, id_qr):
    """Devuelve JSON de la planta eléctrica. Solo técnicos."""
    if getattr(request.user, 'rol', None) != Rol.TECNICO:
        return JsonResponse({'ok': False, 'error': 'Acceso restringido.'}, status=403)
    try:
        planta = PlantaElectrica.objects.get(id_qr__iexact=id_qr.strip(), activo=True)
        return JsonResponse({
            'ok': True,
            'id': planta.pk,
            'id_qr': planta.id_qr,
            'tienda': planta.tienda.nombre,
            'marca': planta.marca,
            'modelo': planta.modelo,
            'capacidad_kva': str(planta.capacidad_kva) if planta.capacidad_kva else None,
            'ubicacion': planta.ubicacion,
        })
    except PlantaElectrica.DoesNotExist:
        return JsonResponse({'ok': False, 'error': f'Planta "{id_qr}" no encontrada.'}, status=404)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': 'Error interno del servidor.'}, status=500)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# PLANTA ELÉCTRICA — Ficha y registro de revisión
# ─────────────────────────────────────────────────────────────────────────────
 
def _render_ficha_planta(request, planta, preventivo, error=''):
    return render(request, 'operations/ficha_planta.html', {
        'planta': planta,
        'ultimo_registro': planta.registros.order_by('-fecha').first(),
        'preventivo': preventivo,
        'error': error,
        'verificacion': verificaciones.estado_ficha(planta),
    })


class FichaPlantaView(TecnicoRequiredMixin, View):
    """Ficha de la planta + botón para iniciar revisión mensual."""
    def get(self, request, planta_id):
        planta = get_object_or_404(PlantaElectrica, pk=planta_id, activo=True)
        return _render_ficha_planta(request, planta, programacion.estado_preventivo(planta))
 
 
class IniciarRevisionPlantaView(TecnicoRequiredMixin, View):
    """POST: crea un RegistroPlanta abierto y redirige al formulario de revisión."""
    def post(self, request, planta_id):
        planta = get_object_or_404(PlantaElectrica, pk=planta_id, activo=True)
        # Si ya hay una revisión abierta del mismo técnico en esta planta, se
        # retoma en lugar de crear registros huérfanos (doble clic / volver atrás).
        registro = RegistroPlanta.objects.filter(
            planta=planta, tecnico=request.user, cerrado=False
        ).order_by('-hora_inicio').first()
        if registro is None:
            preventivo = programacion.estado_preventivo(planta)
            if not preventivo['permitido']:
                return _render_ficha_planta(request, planta, preventivo, preventivo['mensaje'])
            if verificaciones.pendiente_obligatoria(planta):
                return _render_ficha_planta(request, planta, preventivo,
                                            verificaciones.mensaje_pendiente([planta]))
            registro = RegistroPlanta.objects.create(
                planta=planta,
                tecnico=request.user,
                fecha=timezone.localdate(),
            )
            programacion.vincular_inicio_planta(registro)
        return redirect('operations:revision_planta', registro_id=registro.pk)
 
 
# Todo lo que el técnico llena en la revisión de planta.
CAMPOS_REVISION = [f.name for f in RegistroPlanta._meta.fields
                   if f.name not in ('id', 'planta', 'tecnico', 'fecha', 'hora_inicio', 'hora_fin', 'cerrado')]


def _render_revision(request, registro, aviso_fotos=''):
    valores = {campo: getattr(registro, campo) for campo in CAMPOS_REVISION}
    return render(request, 'operations/revision_planta.html', {
        'registro': registro,
        # json_script deja los decimales con punto y las fechas en ISO, como los piden los campos.
        'valores': {campo: valor for campo, valor in valores.items() if valor not in (None, '')},
        'secciones': fotos.secciones(registro),
        'aviso_fotos': aviso_fotos,
    })


class RevisionPlantaView(TecnicoRequiredMixin, View):
    """Formulario completo de revisión mensual de planta eléctrica."""
    def get(self, request, registro_id):
        registro = get_object_or_404(RegistroPlanta, pk=registro_id, tecnico=request.user, cerrado=False)
        return _render_revision(request, registro)
 
    def post(self, request, registro_id):
        registro = get_object_or_404(RegistroPlanta, pk=registro_id, tecnico=request.user, cerrado=False)
 
        def dec(key):
            val = request.POST.get(key, '').strip()
            try:
                return float(val) if val else None
            except ValueError:
                return None
 
        def entero(key):
            val = request.POST.get(key, '').strip()
            try:
                return int(val) if val else None
            except ValueError:
                return None
 
        def choice(key):
            return request.POST.get(key, '').strip()
 
        # Batería
        registro.bateria_cantidad           = entero('bateria_cantidad')
        registro.bateria_modelo             = request.POST.get('bateria_modelo', '').strip()
        registro.bateria_fecha_instalacion  = request.POST.get('bateria_fecha_instalacion') or None
        registro.bateria_estado_cargador    = choice('bateria_estado_cargador')
        registro.bateria_nivel_carga        = choice('bateria_nivel_carga')
 
        # Fluidos
        registro.fugas_aceite_combustible   = choice('fugas_aceite_combustible')
        registro.nivel_combustible          = choice('nivel_combustible')
        registro.tipo_radiador              = request.POST.get('tipo_radiador', '').strip()
        registro.nivel_agua_radiador        = choice('nivel_agua_radiador')
        registro.nivel_aceite               = choice('nivel_aceite')
        registro.horas_funcionamiento       = dec('horas_funcionamiento')
        registro.obstruccion                = choice('obstruccion')
 
        # Voltajes L-L
        registro.voltaje_l1l2 = dec('voltaje_l1l2')
        registro.voltaje_l2l3 = dec('voltaje_l2l3')
        registro.voltaje_l1l3 = dec('voltaje_l1l3')
 
        # Voltajes L-N
        registro.voltaje_l1n = dec('voltaje_l1n')
        registro.voltaje_l2n = dec('voltaje_l2n')
        registro.voltaje_l3n = dec('voltaje_l3n')
 
        # Amperajes
        registro.amperaje_a1 = dec('amperaje_a1')
        registro.amperaje_a2 = dec('amperaje_a2')
        registro.amperaje_a3 = dec('amperaje_a3')
 
        # Lectura de datos
        registro.voltaje_generador   = dec('voltaje_generador')
        registro.frecuencia_hz       = dec('frecuencia_hz')
        registro.rpm                 = entero('rpm')
        registro.voltaje_dc_cargador = dec('voltaje_dc_cargador')
 
        # Arranque / transferencia
        registro.arranque_vacio             = choice('arranque_vacio')
        registro.prueba_transferencia_carga = choice('prueba_transferencia_carga')
 
        # Cierre
        registro.observaciones = request.POST.get('observaciones', '').strip()
        aviso = fotos.aviso_faltantes(registro)
        if aviso:  # lo escrito se guarda; el registro sigue abierto
            registro.save(update_fields=CAMPOS_REVISION)
            registro.refresh_from_db()  # los valores tal como quedaron guardados
            return _render_revision(request, registro, aviso)
        with transaction.atomic():
            registro.hora_fin = timezone.now()
            registro.marcar_cerrado()
            programacion.vincular_cierre_planta(registro)
            firmar_cierre(registro, request.user)

        destino = reverse('operations:pdf_planta', args=[registro.pk])
        return pedir_firma(request, registro, destino) or redirect(destino)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# AIRES ACONDICIONADOS — ficha de la tienda y visita
# ─────────────────────────────────────────────────────────────────────────────

def _tienda_de_aires(request, tienda_id):
    """Tienda de una zona con aires activos (o donde el técnico dejó una visita abierta)."""
    tienda = get_object_or_404(Tienda.objects.select_related('zona'), pk=tienda_id)
    if not tienda.aires_activo and not tienda.visitas_aires.filter(tecnico=request.user, cerrado=False).exists():
        raise Http404
    return tienda


def _render_ficha_aires(request, tienda, error=''):
    abierta = VisitaAires.objects.filter(tienda=tienda, cerrado=False).select_related('tecnico').first()
    if abierta:
        revisiones = abierta.revisiones.select_related('aire', 'orden')
        aires = []
        for revision in revisiones:
            revision.aire.revision = revision
            aires.append(revision.aire)
    else:
        aires = programacion.estados_aires(list(aires_de_tienda(tienda)))
    faltan = set() if abierta else {a.pk for a in verificaciones.pendientes_obligatorias(
        [a for a in aires if a.permitido])}
    vigencia = verificaciones.situaciones(aires)
    for aire in aires:
        aire.verificar_url = verificaciones.url_verificar(aire)
        aire.falta_verificar = aire.pk in faltan
        aire.aviso_verificacion = vigencia[('aire', aire.pk)].aviso
    mia = visita_abierta(request.user)
    return render(request, 'operations/ficha_aires.html', {
        'tienda': tienda,
        'aires': aires,
        'abierta': abierta,
        'es_mia': bool(abierta) and abierta.tecnico_id == request.user.pk,
        'otra_mia': mia if mia and mia.tienda_id != tienda.pk else None,
        'incluidos': 0 if abierta else sum(1 for a in aires if a.permitido),
        'exige': programacion.solo_programado(),
        'error': error,
    })


class FichaAiresView(TecnicoRequiredMixin, View):
    """Aires de la tienda y el estado del preventivo de cada uno."""
    def get(self, request, tienda_id):
        return _render_ficha_aires(request, _tienda_de_aires(request, tienda_id))


class IniciarVisitaAiresView(TecnicoRequiredMixin, View):
    def post(self, request, tienda_id):
        tienda = _tienda_de_aires(request, tienda_id)
        try:
            visita = iniciar_visita_aires(request.user, tienda)
        except ValueError as e:
            return _render_ficha_aires(request, tienda, str(e))
        return redirect('operations:visita_aires', registro_id=visita.pk)


class VisitaAiresView(TecnicoRequiredMixin, View):
    """Una sola página para toda la visita: un bloque por aire, fotos y cierre."""

    def _revisiones(self, visita):
        return list(visita.revisiones.select_related('aire').order_by('aire__ubicacion', 'aire__id_qr'))

    def _render(self, request, visita, formas, observaciones, aviso_fotos=''):
        return render(request, 'operations/visita_aires.html', {
            'registro': visita,
            'formas': formas,
            'observaciones': observaciones,
            'con_resultado': sum(1 for f in formas if f.revision.revisado is not None),
            'hay_errores': any(f.is_bound and f.errors for f in formas),
            'secciones': fotos.secciones(visita),
            'aviso_fotos': aviso_fotos,
        })

    def get(self, request, registro_id):
        visita = get_object_or_404(VisitaAires.objects.select_related('tienda'), pk=registro_id, tecnico=request.user)
        if visita.cerrado:
            return redirect('operations:pdf_aires', registro_id=visita.pk)
        formas = [RevisionAireForm(revision=r) for r in self._revisiones(visita)]
        return self._render(request, visita, formas, visita.observaciones)

    def post(self, request, registro_id):
        finalizar = request.POST.get('accion') == 'finalizar'
        with transaction.atomic():
            # La fila de la visita queda bloqueada: un doble envío no la cierra dos veces.
            visita = get_object_or_404(VisitaAires.objects.select_for_update().order_by('pk'),
                                       pk=registro_id, tecnico=request.user)
            if visita.cerrado:
                destino = reverse('operations:pdf_aires', args=[visita.pk])
                return pedir_firma(request, visita, destino) or redirect(destino)
            revisiones = self._revisiones(visita)
            formas = [RevisionAireForm(request.POST, revision=r) for r in revisiones]
            for forma in formas:
                if finalizar:
                    forma.validar_cierre()
                forma.guardar()  # aun con errores: nada de lo escrito se pierde
            visita.observaciones = request.POST.get('observaciones', '').strip()
            valido = not any(f.errors for f in formas)
            aviso = ''
            # Si no se revisó ningún aire no hay trabajo que soportar con fotos.
            if finalizar and any(f.revision.revisado for f in formas):
                aviso = fotos.aviso_faltantes(visita)
            if finalizar and valido and not aviso:
                visita.hora_fin = timezone.now()
                visita.cerrado = True
            visita.save(update_fields=['observaciones', 'hora_fin', 'cerrado'])
            if visita.cerrado:
                programacion.vincular_cierre_aires(visita, revisiones)
                firmar_cierre(visita, request.user)
        if visita.cerrado:
            destino = reverse('operations:pdf_aires', args=[visita.pk])
            return pedir_firma(request, visita, destino) or redirect(destino)
        if valido and not aviso:
            messages.success(request, 'Avance guardado. La visita sigue abierta.')
            return redirect('operations:visita_aires', registro_id=visita.pk)
        return self._render(request, visita, formas, visita.observaciones, aviso)


def _filas_pdf_aires(visita):
    filas = []
    for revision in visita.revisiones.select_related('aire', 'orden').order_by('aire__ubicacion', 'aire__id_qr'):
        valores = []
        for nombre, etiqueta, tipo in CHECKLIST_AIRE:
            valor = revision.datos.get(nombre)
            if valor in (None, ''):
                texto = '—'
            elif isinstance(tipo, list):
                texto = dict(tipo).get(valor, valor)
            else:
                texto = f'{valor:g} {tipo}'
            valores.append((etiqueta, texto))
        filas.append({
            'revision': revision,
            'aire': revision.aire,
            'ticket': revision.orden.ticket if revision.orden else '—',
            'resultado': {True: 'Revisado', False: 'No revisado'}.get(revision.revisado, 'Pendiente'),
            # xhtml2pdf colapsa las columnas con celdas vacías: siempre va algo (raya).
            'grupos': [valores[i:i + 4] for i in range(0, len(valores), 4)],
        })
    return filas


class AiresPDFView(LoginRequiredMixin, View):
    """Informe único de la visita de aires."""
    def get(self, request, registro_id):
        visita = get_object_or_404(VisitaAires.objects.select_related('tienda__zona', 'tecnico'), pk=registro_id)
        _verificar_acceso_reporte(request.user, visita)
        filas = _filas_pdf_aires(visita)
        context = {
            'registro': visita,
            'filas': filas,
            'revisados': sum(1 for f in filas if f['revision'].revisado),
            'fecha': visita.hora_fin or visita.hora_inicio,
            'fotos_pdf': fotos.secciones_pdf(visita),
            'titulo_anexo': f'{visita.tienda.nombre} · Aires acondicionados',
            'cajas': cajas_pdf(visita),
        }
        html = get_template('operations/reporte_pdf_aires.html').render(context)
        result = io.BytesIO()
        pdf = pisa.pisaDocument(io.BytesIO(html.encode('UTF-8')), result, link_callback=link_callback)
        if not pdf.err:
            response = HttpResponse(result.getvalue(), content_type='application/pdf')
            filename = f"Aires_{visita.tienda.codigo or visita.tienda_id}_{timezone.localtime(context['fecha']):%Y%m%d}.pdf"
            response['Content-Disposition'] = disposicion(request, filename)
            return response
        return HttpResponse('Error al generar PDF', status=500)


# ─────────────────────────────────────────────────────────────────────────────
# PDF — helper link_callback (compartido)
# ─────────────────────────────────────────────────────────────────────────────
 
def link_callback(uri, rel):
    """
    Convierte URIs de static/media en rutas absolutas para xhtml2pdf.
    """
    # Las fotos van embebidas: finders.find falla con una ruta tan larga.
    if uri.startswith('data:'):
        return uri

    import os
    from django.conf import settings
    from django.contrib.staticfiles import finders

    # 1. Intentar resolver con finders (especialmente útil en desarrollo y para assets estáticos)
    clean_uri = uri.replace(settings.STATIC_URL, "")
    result = finders.find(clean_uri)
    if result:
        return result

    # 2. Fallback manual para STATIC_ROOT y MEDIA_ROOT
    path = None
    if uri.startswith(settings.STATIC_URL):
        relative_path = uri.replace(settings.STATIC_URL, "", 1).lstrip('/')
        path = os.path.join(settings.STATIC_ROOT, relative_path)
    elif settings.MEDIA_URL and uri.startswith(settings.MEDIA_URL):
        relative_path = uri.replace(settings.MEDIA_URL, "", 1).lstrip('/')
        path = os.path.join(settings.MEDIA_ROOT, relative_path)

    if path and os.path.isfile(path):
        return path
    
    return uri


def _verificar_acceso_reporte(user, registro):
    """Jefe y coordinadores ven los reportes de sus zonas (otra zona = 404);
    técnicos, solo los propios, sean de la zona que sean."""
    if getattr(user, 'is_gestion', False) or user.is_superuser:
        if isinstance(registro, VisitaAires):
            tienda = registro.tienda
        else:
            tienda = (getattr(registro, 'rack', None) or registro.planta).tienda
        if not zona_visible(user, tienda.zona_id):
            raise Http404
        return
    if registro.tecnico_id != user.id:
        raise PermissionDenied


def _corriente_por_fase(datos, i):
    """Devuelve (corriente_1, corriente_2, corriente_3) de un compresor con fallback histórico."""
    c1 = datos.get(f'corriente1_compresor_{i}')
    if c1 is None:
        c1 = datos.get(f'corriente_compresor_{i}')
    return (
        c1 if c1 is not None else '—',
        datos.get(f'corriente2_compresor_{i}', '—'),
        datos.get(f'corriente3_compresor_{i}', '—'),
    )


# ─────────────────────────────────────────────────────────────────────────────
# PDF — Rack
# ─────────────────────────────────────────────────────────────────────────────
 
class IntervencionPDFView(LoginRequiredMixin, View):
    """Genera el reporte PDF de la intervención técnica de un rack."""
    def get(self, request, registro_id):
        registro = get_object_or_404(RegistroActividad, pk=registro_id)
        _verificar_acceso_reporte(request.user, registro)
        rack = registro.rack
        datos = registro.datos_salida if registro.datos_salida else registro.datos_entrada
 
        detalles_map = {c.numero: c for c in rack.detalles_compresores.all()}
        compresores_media, compresores_baja = [], []
 
        # xhtml2pdf colapsa la columna si la celda va vacía: en las unidades (una sola fila) se pone raya.
        vacio = '—' if rack.es_unidad else ''

        for i in range(1, rack.total_compresores + 1):
            detalle = detalles_map.get(i)
            corriente_1, corriente_2, corriente_3 = _corriente_por_fase(datos, i)
            comp_data = {
                'numero': i,
                'modelo': (detalle.modelo or vacio) if detalle else '—',
                'serie': (detalle.serie or vacio) if detalle else '—',
                'corriente_1': corriente_1,
                'corriente_2': corriente_2,
                'corriente_3': corriente_3,
                'estado_aceite': datos.get(f'estado_aceite_{i}', '—'),
                'nivel_aceite': datos.get(f'nivel_aceite_{i}', '—'),
                'ruido': datos.get(f'ruido_{i}', '—'),
                'dispara_aceite': datos.get(f'dispara_aceite_{i}', '—'),
                'dispara_presion': datos.get(f'dispara_presion_{i}', '—'),
                'funciona_traxoil': datos.get(f'funciona_traxoil_{i}', '—'),
            }
            if i <= rack.compresores_media:
                compresores_media.append(comp_data)
            else:
                compresores_baja.append(comp_data)
 
        mapeo_rack = {
            'ajuste_refrigerante':       {'si': 'SÍ', 'no': 'NO'},
            'condensador_limpio':        {'limpio': 'LIMPIO', 'sucio': 'SUCIO'},
            'nivel_acumulador':          {'alto': 'ALTO', 'medio': 'MEDIO', 'bajo': 'BAJO'},
            'ventiladores_condensadora': {
                'todos_ok': 'TODOS OPERATIVOS',
                'un_averiado': 'UN VENTILADOR AVERIADO',
                'varios_averiados': 'MÁS DE UN VENTILADOR AVERIADO',
            },
            'aislamiento_tuberias': {'bueno': 'BUENAS CONDICIONES', 'malo': 'MALAS CONDICIONES'},
            'valvulas_cierre':      {'bueno': 'BUENAS CONDICIONES', 'malo': 'MALAS CONDICIONES'},
            'manifolds_recibidores':{'bueno': 'BUENAS CONDICIONES', 'malo': 'MALAS CONDICIONES'},
        }
        readable = {
            key: mapeo_rack[key].get(val, val) if key in mapeo_rack else val
            for key, val in datos.items()
        }
 
        context = {
            'registro': registro,
            'rack': rack,
            'compresores_media': compresores_media,
            'compresores_baja': compresores_baja,
            'datos': datos,
            'readable': readable,
            'fecha': registro.hora_fin or registro.hora_inicio,
            'fotos_pdf': fotos.secciones_pdf(registro),
            'titulo_anexo': f'{rack.tienda.nombre} · {rack.nombre_tipo} {rack.id_qr}',
            'cajas': cajas_pdf(registro),
        }
 
        template = get_template('operations/reporte_pdf.html')
        html = template.render(context)
        result = io.BytesIO()
        pdf = pisa.pisaDocument(io.BytesIO(html.encode('UTF-8')), result, link_callback=link_callback)
 
        if not pdf.err:
            response = HttpResponse(result.getvalue(), content_type='application/pdf')
            filename = f"Reporte_{rack.id_qr}_{context['fecha'].strftime('%Y%m%d')}.pdf"
            response['Content-Disposition'] = disposicion(request, filename)
            return response
        return HttpResponse('Error al generar PDF', status=500)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# PDF — Planta Eléctrica
# ─────────────────────────────────────────────────────────────────────────────
 
class PlantaPDFView(LoginRequiredMixin, View):
    """Genera el reporte PDF de la revisión mensual de una planta eléctrica."""
    def get(self, request, registro_id):
        registro = get_object_or_404(RegistroPlanta, pk=registro_id)
        _verificar_acceso_reporte(request.user, registro)
        planta = registro.planta
 
        ESTADO_LABELS = {'bueno': 'Bueno', 'regular': 'Regular', 'malo': 'Malo', 'na': 'N/A', '': '—'}
        lbl = lambda v: ESTADO_LABELS.get(v, v or '—')
 
        context = {
            'registro': registro,
            'planta': planta,
            'fecha': registro.fecha,
            'fugas':                  lbl(registro.fugas_aceite_combustible),
            'nivel_combustible':      lbl(registro.nivel_combustible),
            'bateria_estado_cargador':lbl(registro.bateria_estado_cargador),
            'bateria_nivel_carga':    lbl(registro.bateria_nivel_carga),
            'nivel_agua_radiador':    lbl(registro.nivel_agua_radiador),
            'nivel_aceite':           lbl(registro.nivel_aceite),
            'obstruccion':            lbl(registro.obstruccion),
            'arranque_vacio':         lbl(registro.arranque_vacio),
            'prueba_transferencia':   lbl(registro.prueba_transferencia_carga),
            'fotos_pdf': fotos.secciones_pdf(registro),
            'titulo_anexo': f'{planta.tienda.nombre} · Planta {planta.id_qr}',
            'cajas': cajas_pdf(registro),
        }
 
        template = get_template('operations/reporte_pdf_planta.html')
        html = template.render(context)
        result = io.BytesIO()
        pdf = pisa.pisaDocument(io.BytesIO(html.encode('UTF-8')), result, link_callback=link_callback)
 
        if not pdf.err:
            response = HttpResponse(result.getvalue(), content_type='application/pdf')
            filename = f"Planta_{planta.id_qr}_{registro.fecha}.pdf"
            response['Content-Disposition'] = disposicion(request, filename)
            return response
        return HttpResponse('Error al generar PDF', status=500)


# ─────────────────────────────────────────────────────────────────────────────
# FOTOS de la intervención (antes, después y orden de trabajo)
# ─────────────────────────────────────────────────────────────────────────────

MODELOS_CON_FOTOS = {'rack': RegistroActividad, 'planta': RegistroPlanta, 'aires': VisitaAires,
                     'correctivo': InformeCorrectivo}


def _error_json(error):
    return JsonResponse({'ok': False, 'error': ' '.join(error.messages)}, status=400)


def _registro_con_fotos(request, tipo, registro_id):
    """El registro abierto al que este usuario puede cargarle fotos (o 404)."""
    if tipo == 'servicio':
        ejecutables = permisos_servicios.ordenes_ejecutables(request.user)
        return get_object_or_404(ejecutables, pk=registro_id, estado=EstadoOrden.EN_EJECUCION)
    if tipo == 'correctivo':  # solo su técnico, mientras no esté enviado
        return get_object_or_404(InformeCorrectivo, pk=registro_id, tecnico=request.user,
                                 estado__in=(EstadoCorrectivo.BORRADOR, EstadoCorrectivo.DEVUELTO))
    return get_object_or_404(MODELOS_CON_FOTOS[tipo], pk=registro_id, tecnico=request.user, cerrado=False)


class SubirFotoView(LoginRequiredMixin, View):
    """POST: agrega una foto a un registro abierto propio (o de la orden de servicio asignada)."""
    def post(self, request, tipo, registro_id):
        if tipo != 'servicio':
            # Los informes de equipos siguen siendo solo del técnico.
            if request.user.rol != Rol.TECNICO:
                return redirect(request.user.pagina_inicio())
            if tipo not in MODELOS_CON_FOTOS:
                raise Http404
        registro = _registro_con_fotos(request, tipo, registro_id)
        archivo = request.FILES.get('foto')
        try:
            if archivo is None:
                raise ValidationError('No llegó ninguna foto.')
            foto = fotos.agregar_foto(registro, request.POST.get('momento', ''), archivo)
        except ValidationError as e:
            return _error_json(e)
        return JsonResponse({
            'ok': True,
            'id': foto.pk,
            'url': reverse('operations:foto', args=[foto.pk]),
            'url_eliminar': reverse('operations:eliminar_foto', args=[foto.pk]),
        })


class FotoView(LoginRequiredMixin, View):
    """Sirve el JPEG: su técnico o gestión; en servicios, quien pueda ver la orden."""
    def get(self, request, foto_id):
        foto = get_object_or_404(FotoIntervencion, pk=foto_id)
        if foto.correctivo_id:
            get_object_or_404(permisos_correctivos.visibles(request.user), pk=foto.correctivo_id)
        elif foto.orden_servicio_id:
            get_object_or_404(permisos_servicios.ordenes_visibles(request.user), pk=foto.orden_servicio_id)
        else:
            _verificar_acceso_reporte(request.user, foto.registro)
        response = HttpResponse(bytes(foto.imagen), content_type='image/jpeg')
        response['Cache-Control'] = 'private'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class EliminarFotoView(LoginRequiredMixin, View):
    """POST: quita una foto de un registro abierto propio (o de la orden de servicio asignada)."""
    def post(self, request, foto_id):
        foto = get_object_or_404(FotoIntervencion.objects.defer('imagen'), pk=foto_id)
        if foto.orden_servicio_id:
            _registro_con_fotos(request, 'servicio', foto.orden_servicio_id)
        else:
            if request.user.rol != Rol.TECNICO:
                return redirect(request.user.pagina_inicio())
            registro = foto.registro
            if registro.tecnico_id != request.user.id or registro.cerrado:
                raise Http404
        try:
            fotos.eliminar_foto(foto)
        except ValidationError as e:
            return _error_json(e)
        return JsonResponse({'ok': True})
