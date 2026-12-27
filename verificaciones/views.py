"""Pantallas del técnico: inventario de la tienda, verificación de un equipo y sus fotos."""
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import F
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from inventory.models import (
    AireAcondicionado, CamaraFrigorifica, Nevera, PlantaElectrica, Rack, Tienda,
)
from servicios.models import TrampaGrasa
from users.mixins import TecnicoRequiredMixin
from users.zonas import ids_de_zona, zona_pedida, zona_visible, zonas_para_filtro

from . import datos as datos_equipo
from . import fotos, services
from .forms import formulario_de, resumen
from .models import EDITABLES, Estado, FotoVerificacion, Resultado, TandaTienda, Tipo, Verificacion


class TiendasView(TecnicoRequiredMixin, View):
    """Elegir la tienda. La zona del técnico solo fija el filtro al entrar."""

    def get(self, request):
        if 'zona' in request.GET:
            zona = zona_pedida(request)
        else:
            mias = list(request.user.zonas.values_list('pk', flat=True))
            zona = str(mias[0]) if len(mias) == 1 else ''
        tiendas = Tienda.objects.order_by('nombre', 'pk')
        if zona:
            tiendas = tiendas.filter(zona_id__in=ids_de_zona(zona))
        iniciadas = dict(TandaTienda.objects.filter(tanda__inicio__lte=timezone.localdate())
                         .values_list('tienda_id', 'tanda__limite_tecnicos'))
        tiendas = list(tiendas)
        for t in tiendas:
            t.limite = iniciadas.get(t.pk)
        con_tanda = sorted((t for t in tiendas if t.limite), key=lambda t: (t.limite, t.nombre))
        return render(request, 'verificaciones/tiendas.html', {
            'zonas': zonas_para_filtro(request.user),
            'zona': zona,
            'con_tanda': con_tanda,
            'otras': [t for t in tiendas if not t.limite],
            'pendientes': Verificacion.objects.filter(tecnico=request.user, estado__in=EDITABLES)
                                      .select_related('tienda').order_by(F('enviada_en').asc(nulls_last=True),
                                                                         'tienda__nombre', 'codigo'),
        })


def _volver(request, tienda_id, error):
    messages.warning(request, str(error))
    return redirect('verificaciones:tienda', tienda_id=tienda_id)


class TiendaView(TecnicoRequiredMixin, View):
    """Inventario de la tienda con el estado de cada verificación. Pocas consultas, sin N+1."""

    def get(self, request, tienda_id):
        tienda = get_object_or_404(Tienda.objects.select_related('zona'), pk=tienda_id)
        ultimas, propuestos, enviados = {}, [], set()
        for v in Verificacion.objects.filter(tienda=tienda).select_related('tecnico').order_by('creada', 'pk'):
            if v.equipo_id is None:
                if v.estado != Estado.APROBADA:
                    propuestos.append(v)
                continue
            ultimas[(v.tipo, v.equipo_id)] = v  # la abierta es siempre la más nueva
            if v.enviada_en:
                enviados.add((v.tipo, v.equipo_id))
        equipos = []
        activos = []
        for modelo in (Rack, PlantaElectrica, AireAcondicionado, Nevera, CamaraFrigorifica, TrampaGrasa):
            for equipo in modelo.objects.filter(tienda=tienda, activo=True).order_by('id_qr'):
                tipo = datos_equipo.tipo_de_equipo(equipo)
                v = ultimas.get((tipo, equipo.pk))
                equipos.append({'equipo': equipo, 'tipo': tipo, 'v': v,
                                'nombre': getattr(equipo, 'nombre_en_lista', equipo.nombre_tipo),
                                'mia': bool(v) and v.tecnico_id == request.user.pk,
                                'enviado': (tipo, equipo.pk) in enviados})
                activos.append(equipo)
        vigencia = services.situaciones(activos)
        for e in equipos:
            e['situacion'] = vigencia[(e['tipo'], e['equipo'].pk)]
        return render(request, 'verificaciones/tienda.html', {
            'tienda': tienda,
            'tanda': TandaTienda.objects.filter(tienda=tienda).select_related('tanda').first(),
            'equipos': equipos,
            'propuestos': propuestos,
            'hechos': sum(e['enviado'] for e in equipos),
            'tipos_nuevos': services.tipos_nuevos(tienda),
        })


class NuevoView(TecnicoRequiredMixin, View):
    """POST: «Agregar un equipo nuevo»."""

    def post(self, request, tienda_id):
        tienda = get_object_or_404(Tienda.objects.select_related('zona'), pk=tienda_id)
        try:
            v = services.proponer_nuevo(request.user, tienda, request.POST.get('tipo', ''))
        except services.NoDisponible as e:
            return _volver(request, tienda.pk, e)
        return redirect('verificaciones:detalle', pk=v.pk)


class EquipoView(TecnicoRequiredMixin, View):
    """A donde llegan las fichas y los avisos: GET muestra los datos; POST empieza la verificación."""

    def _equipo(self, tipo, equipo_id):
        if tipo not in Tipo.values:
            raise Http404
        return get_object_or_404(datos_equipo.equipos_de_tipo(tipo).select_related('tienda'), pk=equipo_id)

    def get(self, request, tipo, equipo_id):
        equipo = self._equipo(tipo, equipo_id)
        abierta = services.abierta_de(tipo, equipo.pk)
        if abierta and abierta.tecnico_id == request.user.pk:
            return redirect('verificaciones:detalle', pk=abierta.pk)
        return render(request, 'verificaciones/equipo.html', {
            'equipo': equipo, 'abierta': abierta,
            'actuales': resumen(tipo, equipo.tienda, datos_equipo.leer(equipo)),
        })

    def post(self, request, tipo, equipo_id):
        equipo = self._equipo(tipo, equipo_id)
        try:
            v = services.iniciar(request.user, equipo)
        except services.NoDisponible as e:
            return _volver(request, equipo.tienda_id, e)
        return redirect('verificaciones:detalle', pk=v.pk)


class TomarView(TecnicoRequiredMixin, View):
    """POST: «Continuar yo» con el borrador de otro técnico."""

    def post(self, request, pk):
        v = get_object_or_404(Verificacion, pk=pk)
        try:
            v = services.tomar(v.pk, request.user)
        except services.NoDisponible as e:
            return _volver(request, v.tienda_id, e)
        return redirect('verificaciones:detalle', pk=v.pk)


class DetalleView(TecnicoRequiredMixin, View):
    """La verificación: solo la de su autor."""

    def _verificacion(self, pk):
        return get_object_or_404(Verificacion.objects.select_related('tienda', 'tecnico'), pk=pk)

    def _ajena(self, request, v):
        return _volver(request, v.tienda_id,
                       f'La verificación de {v.codigo} la hizo {v.tecnico.nombre_visible}; no la puedes abrir.')

    def _render(self, request, v, form=None, errores=()):
        contexto = {'v': v, 'errores': errores, 'secciones': fotos.secciones(v),
                    'url_subir': reverse('verificaciones:subir_foto', args=[v.pk]),
                    'actuales': resumen(v.tipo, v.tienda, v.datos_antes)}
        if not v.editable:
            contexto['propuestos'] = resumen(v.tipo, v.tienda, v.datos_tecnico)
            return render(request, 'verificaciones/enviada.html', contexto)
        if form is None:
            form = formulario_de(v.tipo)(tienda=v.tienda, sin_placa=v.sin_placa,
                                         datos=v.datos_tecnico if v.resultado in
                                         (Resultado.CORREGIR, Resultado.NUEVO) else v.datos_antes)
        contexto.update({
            'form': form, 'filas': form.filas_previas(),
            'opciones': [(r.value, r.label) for r in Resultado if r != Resultado.NUEVO],
        })
        return render(request, 'verificaciones/detalle.html', contexto)

    def get(self, request, pk):
        v = self._verificacion(pk)
        if v.tecnico_id != request.user.pk:
            return self._ajena(request, v)
        return self._render(request, v)

    def post(self, request, pk):
        v = self._verificacion(pk)
        if v.tecnico_id != request.user.pk:
            return self._ajena(request, v)
        accion = request.POST.get('accion')
        try:
            if accion == 'descartar':
                services.descartar(v.pk, request.user)
                messages.success(request, f'Se descartó el borrador de {v.codigo}.')
                return redirect('verificaciones:tienda', tienda_id=v.tienda_id)
            enviar = accion == 'enviar'
            v, form, errores = services.guardar(v.pk, request.user, request.POST, enviar=enviar)
        except services.NoDisponible as e:  # doble toque al enviar, entre otros
            messages.info(request, str(e))
            return redirect('verificaciones:tienda', tienda_id=v.tienda_id)
        if enviar and errores:
            return self._render(request, v, form, errores)
        if enviar:
            messages.success(request, f'Verificación de {v.codigo} enviada. Queda por aprobar.')
            return redirect('verificaciones:tienda', tienda_id=v.tienda_id)
        messages.success(request, 'Borrador guardado.')
        return redirect('verificaciones:detalle', pk=v.pk)


# ── Fotos ───────────────────────────────────────────────────────────────────

def _error_json(error):
    return JsonResponse({'ok': False, 'error': ' '.join(error.messages)}, status=400)


class SubirFotoView(TecnicoRequiredMixin, View):
    def post(self, request, pk):
        v = get_object_or_404(Verificacion, pk=pk, tecnico=request.user, estado__in=EDITABLES)
        archivo = request.FILES.get('foto')
        try:
            if archivo is None:
                raise ValidationError('No llegó ninguna foto.')
            foto = fotos.agregar(v, request.POST.get('momento', ''), archivo)
        except ValidationError as e:
            return _error_json(e)
        return JsonResponse({'ok': True, 'id': foto.pk, 'url': foto.url, 'url_eliminar': foto.url_eliminar})


class FotoView(LoginRequiredMixin, View):
    """La ve su técnico o la gestión que ve la zona de la tienda."""

    def get(self, request, foto_id):
        foto = get_object_or_404(FotoVerificacion.objects.select_related('verificacion__tienda'), pk=foto_id)
        v, usuario = foto.verificacion, request.user
        if not (v.tecnico_id == usuario.pk or (usuario.is_gestion and zona_visible(usuario, v.tienda.zona_id))):
            raise Http404
        respuesta = HttpResponse(bytes(foto.imagen), content_type='image/jpeg')
        respuesta['Cache-Control'] = 'private'
        respuesta['X-Content-Type-Options'] = 'nosniff'
        return respuesta


class EliminarFotoView(TecnicoRequiredMixin, View):
    def post(self, request, foto_id):
        foto = get_object_or_404(FotoVerificacion.objects.defer('imagen'), pk=foto_id,
                                 verificacion__tecnico=request.user, verificacion__estado__in=EDITABLES)
        try:
            fotos.eliminar(foto)
        except ValidationError as e:
            return _error_json(e)
        return JsonResponse({'ok': True})
