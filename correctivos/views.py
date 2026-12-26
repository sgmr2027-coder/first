from datetime import datetime

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from firmas import clave
from firmas.cierre import pedir_firma
from firmas.models import Metodo, Papel
from firmas.pdf import disposicion
from firmas.services import (
    cajas_pdf, coordinador_de, correctivos_pendientes_de, jefe, marcar_firmas, papel_de,
)
from inventory.models import Rack, Tienda, Zona
from operations import fotos
from users.mixins import RolRequiredMixin, TecnicoRequiredMixin
from users.models import ROLES_GESTION, Rol
from users.zonas import ids_de_zona, zonas_para_filtro

from . import pdf, permisos, services
from .forms import InformeForm, NuevoForm
from .indicadores import CARPETAS, por_zona
from .models import Estado, InformeCorrectivo

POR_PAGINA = 25

PESTANAS_TECNICO = [
    ('por_terminar', 'Por terminar', Q(estado__in=services.EDITABLES)),
    ('revision', 'En revisión', Q(estado=Estado.EN_REVISION)),
    *CARPETAS,
]
PESTANAS_GESTION = [
    ('revision', 'En revisión', Q(estado=Estado.EN_REVISION)),
    ('devueltos', 'Devueltos', Q(estado=Estado.DEVUELTO)),
    *CARPETAS,
]


def _nombre_persona(persona, falta):
    return persona.nombre_visible if persona else falta


def _datos_tienda(tienda):
    """Lo que se llena solo al elegir el punto de venta."""
    if tienda is None:
        return None
    zona = tienda.zona
    return {
        'codigo': tienda.codigo, 'nombre': tienda.nombre, 'direccion': tienda.direccion,
        'zona': zona.nombre if zona else '', 'digito': zona.digito_ticket if zona else '',
        'coordinador': _nombre_persona(coordinador_de(tienda), 'Sin coordinador asignado'),
        'jefe': _nombre_persona(jefe(), 'Sin jefe asignado'),
    }


def _fecha(texto):
    try:
        return datetime.strptime(texto, '%Y-%m-%d').date()
    except ValueError:
        return None


def _numero(texto):
    return int(texto) if texto.isascii() and texto.isdigit() and len(texto) < 19 else None


class ListaView(RolRequiredMixin, View):
    roles_permitidos = (Rol.TECNICO, *ROLES_GESTION)

    def get(self, request):
        usuario = request.user
        es_tecnico = usuario.rol == Rol.TECNICO
        base = permisos.visibles(usuario)
        filtros = {k: request.GET.get(k, '').strip()
                   for k in ('zona', 'tienda', 'tecnico', 'desde', 'hasta', 'ticket')}
        qs = base
        if _numero(filtros['zona']):
            qs = qs.filter(tienda__zona_id__in=ids_de_zona(filtros['zona']))
        if _numero(filtros['tienda']):
            qs = qs.filter(tienda_id=filtros['tienda'])
        if _numero(filtros['tecnico']) and not es_tecnico:
            qs = qs.filter(tecnico_id=filtros['tecnico'])
        if _fecha(filtros['desde']):
            qs = qs.filter(fecha_inicio__gte=_fecha(filtros['desde']))
        if _fecha(filtros['hasta']):
            qs = qs.filter(fecha_inicio__lte=_fecha(filtros['hasta']))
        if filtros['ticket']:
            qs = qs.filter(ticket__icontains=filtros['ticket'])

        definidas = PESTANAS_TECNICO if es_tecnico else PESTANAS_GESTION
        conteos = qs.order_by().aggregate(**{clave_: Count('pk', filter=q) for clave_, _, q in definidas})
        vistas = {clave_: q for clave_, _, q in definidas}
        vista = request.GET.get('vista', '')
        if vista not in vistas:
            vista = definidas[0][0]
            if es_tecnico and not base.filter(vistas['por_terminar']).exists():
                vista = 'revision'

        pendientes = correctivos_pendientes_de(usuario).filter(pk__in=base.values('pk'))
        n_pendientes = pendientes.count()
        firma = request.GET.get('firma') == 'pendiente'
        indicadores = None if es_tecnico or firma else por_zona(qs)  # antes de aplicar la pestaña
        if firma:  # lo pendiente de firma puede estar en cualquier carpeta
            vista = ''
            qs = qs.filter(pk__in=pendientes.values('pk'))
        else:
            qs = qs.filter(vistas[vista])

        pagina = Paginator(qs.select_related('tienda__zona', 'tecnico').order_by('-enviado_en', '-creado', '-pk'),
                           POR_PAGINA).get_page(request.GET.get('page'))
        filas = marcar_firmas(pagina.object_list, usuario)
        for fila in filas:
            fila.url_pdf = reverse('correctivos:pdf', args=[fila.pk])
            fila.descripcion = f'{fila.ticket}, {fila.tienda.nombre}'

        def consulta(**cambios):
            parametros = request.GET.copy()
            parametros.pop('page', None)
            for nombre, valor in cambios.items():
                parametros.pop(nombre, None)
                if valor:
                    parametros[nombre] = valor
            return parametros.urlencode()

        for fila in indicadores['filas'] if indicadores else []:
            fila['consulta'] = consulta(zona=fila['zona_id']) if fila['zona_id'] else ''

        tiendas = Tienda.objects.filter(pk__in=base.values('tienda_id')).order_by('nombre')
        return render(request, 'correctivos/lista.html', {
            'es_tecnico': es_tecnico,
            'pestanas': [{'clave': c, 'titulo': t, 'conteo': conteos[c], 'activa': c == vista,
                          'consulta': consulta(vista=c, firma=None)} for c, t, _ in definidas],
            'vista': vista,
            'indicadores': indicadores,
            'filas': filas,
            'pagina': pagina,
            'consulta_pagina': consulta(),
            'filtros': filtros,
            'hay_filtros': any(filtros.values()),
            'zonas': zonas_para_filtro(usuario, Zona.objects.filter(pk__in=tiendas.values('zona_id'))),
            'tiendas': tiendas,
            'tecnicos': [] if es_tecnico else sorted(
                get_user_model().objects.filter(pk__in=base.values('tecnico_id')),
                key=lambda t: t.nombre_visible.lower()),
            'firma_pendiente': firma,
            'pendientes_mios': n_pendientes,
            'consulta_firma': consulta(firma='pendiente'),
            'consulta_sin_firma': consulta(firma=None),
        })


class NuevoView(TecnicoRequiredMixin, View):

    def get(self, request):
        initial = {}
        pk = _numero(request.GET.get('rack', ''))
        if pk:
            rack = Rack.objects.filter(pk=pk, activo=True).first()
            if rack:
                initial = {'tienda': rack.tienda_id, 'rack': rack.pk}
        return self._render(request, NuevoForm(initial=initial), initial.get('tienda'))

    def post(self, request):
        form = NuevoForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            rack = Rack.objects.filter(pk=cd['rack'], tienda=cd['tienda']).first() if cd['rack'] else None
            try:
                informe = services.crear(request.user, cd['tienda'], cd['ticket'], rack=rack)
            except ValidationError as e:
                form.add_error('ticket', e)
            else:
                return redirect('correctivos:editar', pk=informe.pk)
        return self._render(request, form, request.POST.get('tienda', ''))

    def _render(self, request, form, tienda_id):
        tienda = None
        if _numero(str(tienda_id or '')):
            tienda = Tienda.objects.select_related('zona').filter(pk=tienda_id).first()
        return render(request, 'correctivos/nuevo.html', {'form': form, 'datos': _datos_tienda(tienda)})


class TiendaView(TecnicoRequiredMixin, View):
    """JSON para llenar el recuadro del punto de venta y la lista de equipos."""

    def get(self, request, pk):
        tienda = get_object_or_404(Tienda.objects.select_related('zona'), pk=pk)
        return JsonResponse({**_datos_tienda(tienda), 'equipos': services.equipos_de(tienda)})


class EditarView(TecnicoRequiredMixin, View):

    def _informe(self, request, pk):
        return get_object_or_404(InformeCorrectivo.objects.select_related('tienda__zona', 'tecnico'),
                                 pk=pk, tecnico=request.user)

    def get(self, request, pk):
        informe = self._informe(request, pk)
        if informe.cerrado:
            return redirect('correctivos:detalle', pk=pk)
        return self._render(request, informe, InformeForm(informe=informe))

    def post(self, request, pk):
        informe = self._informe(request, pk)
        if informe.cerrado:
            messages.error(request, 'El informe ya se envió; no se puede editar.')
            return redirect('correctivos:detalle', pk=pk)
        form = InformeForm(request.POST, informe=informe)
        aviso_fotos = ''
        if form.is_valid():
            finalizar = request.POST.get('accion') == 'finalizar'
            guardado = False
            try:
                services.guardar(informe, form.datos())
                guardado = True
                if finalizar:
                    services.enviar(informe, request.user)
            except ValidationError as e:
                errores = e.message_dict if hasattr(e, 'error_dict') else {None: e.messages}
                aviso_fotos = ' '.join(errores.pop('fotos', []))
                for campo, textos in errores.items():
                    if campo == 'materiales':
                        form.errores_materiales = textos
                    for texto in textos:
                        form.add_error(campo if campo in form.fields else None, texto)
                if finalizar:
                    messages.warning(request, 'Todavía falta información para finalizar. Lo escrito quedó guardado.'
                                     if guardado else 'No se pudo guardar el informe.')
            else:
                if not finalizar:
                    messages.success(request, 'Borrador guardado.')
                    return redirect('correctivos:editar', pk=pk)
                informe.refresh_from_db()
                destino = reverse('correctivos:detalle', args=[pk])
                messages.success(request, f'Informe {informe.ticket} enviado a revisión.')
                return pedir_firma(request, informe, destino=destino) or redirect(destino)
        informe = self._informe(request, pk)
        return self._render(request, informe, form, aviso_fotos)

    def _render(self, request, informe, form, aviso_fotos=''):
        elegida = str(form['tienda'].value() or '')
        tienda = informe.tienda
        if _numero(elegida) and elegida != str(tienda.pk):
            tienda = Tienda.objects.select_related('zona').filter(pk=elegida).first() or tienda
        return render(request, 'correctivos/editar.html', {
            'informe': informe, 'form': form, 'datos': _datos_tienda(tienda),
            'secciones': fotos.secciones(informe), 'aviso_fotos': aviso_fotos,
        })


def _visible(request, pk):
    return get_object_or_404(permisos.visibles(request.user).select_related('tienda__zona', 'tecnico',
                                                                          'aprobado_por'), pk=pk)


def _detalle(request, informe, modal='', error='', eleccion=None):
    usuario = request.user
    encargado = coordinador_de(informe.tienda)
    en_revision = informe.estado == Estado.EN_REVISION
    revisa = en_revision and papel_de(usuario, informe) == Papel.COORDINADOR
    return render(request, 'correctivos/detalle.html', {
        'informe': informe,
        'datos': _datos_tienda(informe.tienda),
        'secciones': [s for s in fotos.secciones(informe) if s['fotos']],
        'materiales': [{**m, 'cantidad': pdf.cantidad(m['cantidad'])} for m in informe.materiales],
        'firmas': cajas_pdf(informe),
        'eventos': informe.eventos.select_related('usuario'),
        'puede_revisar': revisa,
        'quien_aprueba': _nombre_persona(encargado, 'el coordinador encargado (la zona no tiene uno)')
        if en_revision and not revisa and usuario.is_gestion else '',
        'es_dueno': informe.tecnico_id == usuario.pk,
        'sin_firma_tecnico': informe.cerrado and not informe.firmas.filter(papel=Papel.EJECUTA).exists(),
        'modal': modal, 'error_modal': error, 'eleccion': eleccion or {},
    })


class DetalleView(LoginRequiredMixin, View):

    def get(self, request, pk):
        return _detalle(request, _visible(request, pk))


class AprobarView(LoginRequiredMixin, View):

    def post(self, request, pk):
        informe = _visible(request, pk)
        if papel_de(request.user, informe) != Papel.COORDINADOR:
            messages.error(request, 'Solo el coordinador encargado de la zona puede aprobar o devolver.')
            return redirect('correctivos:detalle', pk=pk)
        eleccion = {k: request.POST.get(k, '') for k in ('es_use', 'afecta_sgen')}
        fallo = clave.comprobar(request)
        if fallo == clave.SESION_CERRADA:
            messages.error(request, clave.AVISO_CIERRE)
            return redirect('users:login')
        if fallo:
            error = 'Contraseña incorrecta. No se aprobó el informe.'
        else:
            es_use, afecta = ({'si': True, 'no': False}.get(eleccion[k]) for k in ('es_use', 'afecta_sgen'))
            try:
                aprobado = services.aprobar(informe, request.user, es_use, afecta, Metodo.CONTRASENA)
            except ValidationError as e:
                error = ' '.join(e.messages)
            else:
                messages.success(request, f'Informe {aprobado.ticket} aprobado. '
                                          f'Quedó en la carpeta {aprobado.carpeta.label}.')
                return redirect('correctivos:detalle', pk=pk)
        return _detalle(request, _visible(request, pk), 'aprobar', error, eleccion)


class DevolverView(LoginRequiredMixin, View):

    def post(self, request, pk):
        informe = _visible(request, pk)
        motivo = request.POST.get('motivo', '')[:500]
        try:
            services.devolver(informe, request.user, motivo)
        except ValidationError as e:
            return _detalle(request, _visible(request, pk), 'devolver', ' '.join(e.messages), {'motivo': motivo})
        messages.success(request, f'Informe {informe.ticket} devuelto al técnico.')
        return redirect('correctivos:detalle', pk=pk)


class EliminarView(TecnicoRequiredMixin, View):

    def post(self, request, pk):
        informe = get_object_or_404(InformeCorrectivo, pk=pk, tecnico=request.user)
        try:
            services.eliminar(informe, request.user)
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
            return redirect('correctivos:detalle', pk=pk)
        messages.success(request, f'Borrador {informe.ticket} eliminado.')
        return redirect('correctivos:lista')


class PDFView(LoginRequiredMixin, View):

    def get(self, request, pk):
        informe = _visible(request, pk)
        url = request.build_absolute_uri(reverse('correctivos:detalle', args=[pk]))
        response = HttpResponse(pdf.generar(informe, url), content_type='application/pdf')
        response['Content-Disposition'] = disposicion(
            request, f'Correctivo_{informe.ticket}_{timezone.localtime(informe.creado):%Y%m%d}.pdf')
        response['Cache-Control'] = 'private, no-store'
        return response
