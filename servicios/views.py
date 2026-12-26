import calendar
import csv
import io
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Q
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import get_template
from django.urls import reverse
from django.utils import timezone
from django.views import View
from xhtml2pdf import pisa

from firmas.cierre import pedir_firma
from firmas.pdf import disposicion
from firmas.services import cajas_pdf, cerrado, firmar_cierre
from inventory.models import Tienda
from operations import fotos
from operations.views import link_callback
from planning.models import ESTADOS_ABIERTOS, EstadoOrden
from users.mixins import RolRequiredMixin
from users.models import ROLES_GESTION, ROLES_PROGRAMAN_SERVICIOS, Rol
from users.zonas import ids_de_zona, limitar_a_zonas, zonas_para_filtro

from . import permisos, services
from .forms import EmpresaForm, MarcarHechoForm, ProgramarForm, ReasignarForm, equipos_de, opciones_responsable
from .informe import Bloque, filas_pdf, general_de, guardar_general, items_de
from .models import EmpresaContratista, OrdenServicio, PlanServicio, TipoServicio


class GestionMixin(RolRequiredMixin):
    roles_permitidos = ROLES_GESTION


class ProgramadorServiciosMixin(RolRequiredMixin):
    """Solo jefe y coordinador transversal."""
    roles_permitidos = ROLES_PROGRAMAN_SERVICIOS


class VerOrdenMixin(RolRequiredMixin):
    roles_permitidos = ROLES_GESTION + (Rol.TECNICO, Rol.CONTRATISTA)


class EjecutorMixin(RolRequiredMixin):
    roles_permitidos = (Rol.TECNICO, Rol.CONTRATISTA)


def _error(request, e):
    messages.error(request, ' '.join(e.messages))


def _orden(usuario, orden_id, qs=None):
    """La orden, solo si este usuario la puede ver (si no, 404)."""
    qs = permisos.ordenes_visibles(usuario) if qs is None else qs
    return get_object_or_404(qs.select_related('tienda__zona', 'empresa', 'tecnico', 'plan', 'origen'), pk=orden_id)


# ─────────────────────────────────────────────────────────────────────────────
# Listado, programación y planes
# ─────────────────────────────────────────────────────────────────────────────

def _es_id(valor):
    """¿Sirve como id en una consulta? (ni letras, ni '²', ni números que desborden la base de datos)."""
    return valor.isascii() and valor.isdigit() and len(valor) < 19


def filtrar_responsable(qs, valor):
    """'e:ID' (empresa) o 't:ID' (técnico)."""
    clase, _, pk = (valor or '').partition(':')
    if _es_id(pk) and clase in ('e', 't'):
        return qs.filter(**{'empresa_id' if clase == 'e' else 'tecnico_id': pk})
    return qs


def _mes(valor, hoy):
    """(primer día, último día) del mes pedido; por defecto el actual. 'todos' = sin límite."""
    if valor == 'todos':
        return None
    try:
        d = datetime.strptime(valor or '', '%Y-%m').date()
    except ValueError:
        d = hoy
    return date(d.year, d.month, 1), date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


class ListaView(GestionMixin, View):

    def get(self, request):
        hoy = timezone.localdate()
        f = {k: request.GET.get(k, '').strip() for k in ('tipo', 'estado', 'zona', 'responsable', 'mes', 'ticket')}
        qs = permisos.ordenes_visibles(request.user).filter(reemplazada=False)
        if f['tipo'] in TipoServicio.values:
            qs = qs.filter(tipo=f['tipo'])
        if f['zona'].isdigit():
            qs = qs.filter(tienda__zona_id__in=ids_de_zona(f['zona']))
        qs = filtrar_responsable(qs, f['responsable'])
        abiertas_vencidas = qs.filter(estado__in=ESTADOS_ABIERTOS, fecha_limite__lt=hoy)

        # Los vencidos se miran de todos los meses, salvo que se pida uno.
        mes = _mes(f['mes'] or ('todos' if f['estado'] == 'vencida' or f['ticket'] else ''), hoy)
        del_periodo = qs.filter(fecha_programada__range=mes) if mes else qs
        resumen = del_periodo.aggregate(
            programados=Count('pk', filter=~Q(estado=EstadoOrden.CANCELADA)),
            completados=Count('pk', filter=Q(estado=EstadoOrden.COMPLETADA)),
        )
        resumen['vencidos'] = abiertas_vencidas.count()

        lista = del_periodo
        if f['estado'] == 'vencida':
            lista = lista.filter(estado__in=ESTADOS_ABIERTOS, fecha_limite__lt=hoy)
        elif f['estado'] in EstadoOrden.values:
            lista = lista.filter(estado=f['estado'])
        if f['ticket']:
            lista = lista.filter(ticket__icontains=f['ticket'])
        lista = (lista.select_related('tienda__zona', 'empresa', 'tecnico')
                 .annotate(n_items=Count('items')).order_by('fecha_programada', 'pk'))
        filtros = request.GET.copy()
        filtros.pop('page', None)
        return render(request, 'servicios/lista.html', {
            'pagina': Paginator(lista, 50).get_page(request.GET.get('page')),
            'resumen': resumen, 'f': f,
            'mes_valor': f'{mes[0]:%Y-%m}' if mes else '',
            'tipos': TipoServicio.choices,
            'estados': EstadoOrden.choices,
            'zonas': zonas_para_filtro(request.user),
            'responsables': opciones_responsable(),
            'query_filtros': filtros.urlencode(),
        })


def _tiendas(usuario):
    return limitar_a_zonas(Tienda.objects.order_by('nombre'), usuario, 'zona_id')


class ProgramarView(ProgramadorServiciosMixin, View):
    """Primero tipo y tienda; luego sus equipos, fecha, frecuencia y responsable."""

    def _render(self, request, tipo, tienda, form):
        return render(request, 'servicios/programar.html', {
            'tipos': TipoServicio.choices, 'tipo': tipo, 'tiendas': _tiendas(request.user), 'tienda': tienda,
            'form': form, 'hay_equipos': bool(tienda) and equipos_de(tipo, tienda).exists(),
            'planes': (PlanServicio.objects.filter(tienda=tienda, tipo=tipo, activo=True)
                       .select_related('empresa', 'tecnico') if tienda else []),
        })

    def _seleccion(self, request, datos):
        tipo = datos.get('tipo', '')
        if tipo not in TipoServicio.values:
            tipo = ''
        pk = datos.get('tienda', '')
        tienda = None
        if tipo and pk.isdigit():
            tienda = get_object_or_404(_tiendas(request.user).select_related('zona'), pk=pk)
        return tipo, tienda

    def get(self, request):
        tipo, tienda = self._seleccion(request, request.GET)
        form = ProgramarForm(usuario=request.user, tipo=tipo, tienda=tienda) if tienda else None
        return self._render(request, tipo, tienda, form)

    def post(self, request):
        tipo, tienda = self._seleccion(request, request.POST)
        if not tienda:
            return redirect('servicios:programar')
        form = ProgramarForm(request.POST, usuario=request.user, tipo=tipo, tienda=tienda)
        if not form.is_valid():
            return self._render(request, tipo, tienda, form)
        d = form.cleaned_data
        comunes = dict(tipo=tipo, tienda=tienda, equipos=list(d['equipos']), usuario=request.user,
                       empresa=d['empresa'], tecnico=d['tecnico'], tolerancia_dias=d['tolerancia_dias'])
        try:
            if d['frecuencia']:
                plan, creadas = services.crear_plan(frecuencia=d['frecuencia'], fecha_inicio=d['fecha'], **comunes)
                primera = plan.ordenes.order_by('fecha_programada').first()
                messages.success(request, f'{tienda.nombre}: plan creado con {creadas} trabajo(s). '
                                          f'Primer ticket: {primera.ticket} ({primera.fecha_programada:%d/%m/%Y}).')
                return redirect('servicios:orden', orden_id=primera.pk)
            orden = services.programar_una_vez(fecha=d['fecha'], **comunes)
        except ValidationError as e:
            form.add_error(None, e)
            return self._render(request, tipo, tienda, form)
        messages.success(request, f'{orden.ticket} programado para el {orden.fecha_programada:%d/%m/%Y}.')
        return redirect('servicios:orden', orden_id=orden.pk)


class PlanesView(GestionMixin, View):

    def get(self, request):
        planes = (limitar_a_zonas(PlanServicio.objects.all(), request.user)
                  .select_related('tienda', 'empresa', 'tecnico')
                  .annotate(n_racks=Count('racks', distinct=True), n_trampas=Count('trampas', distinct=True))
                  .order_by('-activo', 'tienda__nombre', 'pk'))
        return render(request, 'servicios/planes.html', {'planes': planes})

    def post(self, request):
        if not permisos.puede_programar(request.user):
            return redirect('servicios:planes')
        pk = request.POST.get('plan', '')
        plan = get_object_or_404(PlanServicio, pk=pk if pk.isdigit() else None)
        activar = request.POST.get('activar') == '1'
        services.pausar_plan(plan, activar, request.user)
        messages.success(request, f'Plan de {plan.tienda.nombre} {"reactivado" if activar else "pausado"}.')
        return redirect('servicios:planes')


class PlanEditarView(ProgramadorServiciosMixin, View):

    def _plan(self, plan_id):
        return get_object_or_404(PlanServicio.objects.select_related('tienda__zona', 'empresa', 'tecnico'), pk=plan_id)

    def _render(self, request, plan, form):
        return render(request, 'servicios/plan_form.html', {'plan': plan, 'form': form})

    def get(self, request, plan_id):
        plan = self._plan(plan_id)
        return self._render(request, plan, ProgramarForm(usuario=request.user, tipo=plan.tipo, tienda=plan.tienda,
                                                         plan=plan))

    def post(self, request, plan_id):
        plan = self._plan(plan_id)
        form = ProgramarForm(request.POST, usuario=request.user, tipo=plan.tipo, tienda=plan.tienda, plan=plan)
        if not form.is_valid():
            return self._render(request, plan, form)
        d = form.cleaned_data
        try:
            services.editar_plan(plan, equipos=list(d['equipos']), frecuencia=d['frecuencia'], fecha_inicio=d['fecha'],
                                 usuario=request.user, empresa=d['empresa'], tecnico=d['tecnico'],
                                 tolerancia_dias=d['tolerancia_dias'])
        except ValidationError as e:
            form.add_error(None, e)
            return self._render(request, plan, form)
        messages.success(request, 'Plan actualizado.')
        return redirect('servicios:planes')


class GenerarView(ProgramadorServiciosMixin, View):

    def post(self, request):
        creadas = services.generar_ordenes()
        messages.success(request, f'{creadas} trabajo(s) nuevo(s).' if creadas
                         else 'La programación ya estaba al día.')
        return redirect('servicios:lista')


# ─────────────────────────────────────────────────────────────────────────────
# Ficha de la orden y acciones
# ─────────────────────────────────────────────────────────────────────────────

class OrdenView(VerOrdenMixin, View):

    def get(self, request, orden_id):
        return self._render(request, _orden(request.user, orden_id))

    def _render(self, request, orden, form_marcar=None, no_hechos=None):
        user = request.user
        gestion = user.is_gestion
        programa = permisos.puede_programar(user)
        visibles = permisos.ordenes_visibles(user)
        items = items_de(orden)
        marcar = programa and orden.externa and orden.esta_abierta
        for item in items:
            if no_hechos is None:
                item.marcado, item.motivo_marca = item.hecho is not False, item.motivo
            else:
                item.marcado, item.motivo_marca = item.pk not in no_hechos, no_hechos.get(item.pk, '')
        if marcar and form_marcar is None:
            form_marcar = MarcarHechoForm(initial={'fecha_realizada': timezone.localdate()})
        return render(request, 'servicios/orden.html', {
            'orden': orden,
            'items': items,
            'form_marcar': form_marcar if marcar else None,
            'hay_pdf': _hay_pdf(orden),
            'ejecuta': user.rol in (Rol.TECNICO, Rol.CONTRATISTA),
            'gestion': gestion,
            'programa': programa,
            'form_reasignar': ReasignarForm() if programa and orden.estado == EstadoOrden.PROGRAMADA else None,
            'origen_visible': bool(orden.origen_id) and visibles.filter(pk=orden.origen_id).exists(),
            'pendientes': visibles.filter(origen=orden),
            # La línea de tiempo y las notas nombran a otros responsables: solo gestión.
            'eventos': orden.eventos.select_related('usuario').order_by('-momento', '-pk') if gestion else None,
            'fotos': [s for s in fotos.secciones(orden) if s['fotos']],
            'hoy': timezone.localdate(),
        })

    def post(self, request, orden_id):
        orden = _orden(request.user, orden_id)
        if not permisos.puede_programar(request.user):
            messages.error(request, 'Solo el jefe o el coordinador transversal pueden modificar la programación.')
            return redirect('servicios:orden', orden_id=orden.pk)
        accion = request.POST.get('accion')
        motivo = request.POST.get('motivo', '')[:200]
        if accion == 'marcar':
            return self._marcar(request, orden)
        try:
            if accion == 'reprogramar':
                try:
                    fecha = datetime.strptime(request.POST.get('fecha', ''), '%Y-%m-%d').date()
                except ValueError:
                    raise ValidationError('Indica la nueva fecha.')
                if fecha < timezone.localdate():
                    raise ValidationError('No se puede programar en una fecha pasada.')
                services.reprogramar(orden, fecha, motivo, request.user)
                messages.success(request, 'Trabajo reprogramado.')
            elif accion == 'reasignar':
                form = ReasignarForm(request.POST)
                if not form.is_valid():
                    raise ValidationError('Elige el nuevo responsable.')
                orden = services.reasignar(orden, request.user, motivo=motivo, **form.cleaned_data['responsable'])
                messages.success(request, f'{orden.ticket}: ahora a cargo de {orden.asignado}.')
            elif accion == 'cancelar':
                services.cancelar(orden, motivo, request.user)
                messages.warning(request, 'Trabajo cancelado.')
            elif accion == 'liberar':
                services.liberar(orden, request.user)
                messages.success(request, 'Liberado: volvió a programada.')
        except ValidationError as e:
            _error(request, e)
        return redirect('servicios:orden', orden_id=orden.pk)


    def _marcar(self, request, orden):
        form = MarcarHechoForm(request.POST)
        # Ítems desmarcados (no se hicieron) con su motivo.
        no_hechos = {i.pk: request.POST.get(f'motivo_{i.pk}', '') for i in orden.items.all()
                     if not request.POST.get(f'hecho_{i.pk}')}
        if form.is_valid():
            try:
                nueva = services.marcar_hecho(orden, usuario=request.user, no_hechos=no_hechos,
                                              soportes=request.FILES.getlist('soporte'), **form.cleaned_data)
            except ValidationError as e:
                form.add_error(None, e)
            else:
                orden.refresh_from_db()
                if not orden.completada:
                    messages.warning(request, f'{orden.ticket} quedó programado otra vez: no se realizó ningún equipo.')
                elif nueva:
                    messages.success(request, f'{orden.ticket} completado. Lo pendiente quedó en {nueva.ticket}.')
                else:
                    messages.success(request, f'{orden.ticket} marcado como hecho.')
                return redirect('servicios:orden', orden_id=orden.pk)
        return self._render(request, _orden(request.user, orden.pk), form, no_hechos)


def _hay_pdf(orden):
    """Los trabajos externos no tienen informe de SIGMA: en su lugar va la constancia."""
    if orden.fecha_realizada or orden.estado == EstadoOrden.CANCELADA:
        return False
    return orden.completada or not orden.externa


class IniciarView(EjecutorMixin, View):

    def post(self, request, orden_id):
        orden = _orden(request.user, orden_id, permisos.ordenes_ejecutables(request.user))
        try:
            services.iniciar(orden, request.user)
        except ValidationError as e:
            _error(request, e)
            return redirect('servicios:orden', orden_id=orden.pk)
        return redirect('servicios:informe', orden_id=orden.pk)


class InformeView(EjecutorMixin, View):
    """Una sola página para toda la visita: un bloque por equipo, fotos y cierre."""

    def _render(self, request, orden, bloques, general, faltan=''):
        return render(request, 'servicios/informe.html', {
            'orden': orden,
            'bloques': bloques,
            'general': general,
            'hay_errores': any(b.con_errores for b in bloques) or (general.is_bound and bool(general.errors)),
            'faltan': faltan,
            'secciones': fotos.secciones(orden),
        })

    def get(self, request, orden_id):
        orden = _orden(request.user, orden_id, permisos.ordenes_ejecutables(request.user))
        if orden.estado != EstadoOrden.EN_EJECUCION:
            return redirect('servicios:orden', orden_id=orden.pk)
        bloques = [Bloque(i) for i in items_de(orden)]
        return self._render(request, orden, bloques, general_de(orden, request.user))

    def post(self, request, orden_id):
        finalizar = request.POST.get('accion') == 'finalizar'
        faltan = ''
        with transaction.atomic():
            # La fila queda bloqueada: un doble envío no la cierra dos veces.
            orden = get_object_or_404(
                permisos.ordenes_ejecutables(request.user).select_for_update().order_by('pk'), pk=orden_id)
            if orden.estado != EstadoOrden.EN_EJECUCION:
                destino = reverse('servicios:orden', args=[orden.pk])
                terminada = finalizar and cerrado(orden)
                return (terminada and pedir_firma(request, orden, destino)) or redirect(destino)
            items = items_de(orden)
            bloques = [Bloque(i, request.POST) for i in items]
            general = general_de(orden, request.user, data=request.POST)
            if finalizar:
                for b in bloques:
                    for forma in b.formas:
                        forma.validar_cierre()
            for b in bloques:
                b.guardar()  # aun con errores: nada de lo escrito se pierde
            guardar_general(orden, general)
            orden.save()
            valido = not any(b.con_errores for b in bloques) and not general.errors
            algo_hecho = any(i.hecho for i in items)
            if finalizar and algo_hecho:
                if not orden.ejecutado_por:
                    general.add_error('ejecutado_por', 'Escribe quién ejecutó el trabajo.')
                    valido = False
                faltan = fotos.aviso_faltantes(orden)
                valido = valido and not faltan
            cerrada = finalizar and valido
            if cerrada:
                nueva = services.cerrar(orden, items, request.user)
                if algo_hecho:
                    firmar_cierre(orden, request.user)
        if cerrada:
            if not algo_hecho:
                messages.warning(request, f'{orden.ticket} quedó programado otra vez: no se realizó ningún equipo.')
            elif nueva:
                messages.success(request, f'{orden.ticket} completado. Lo pendiente quedó en {nueva.ticket}.')
            else:
                messages.success(request, f'{orden.ticket} completado.')
            destino = reverse('servicios:orden', args=[orden.pk])
            return (algo_hecho and pedir_firma(request, orden, destino)) or redirect(destino)
        if valido and not finalizar:
            messages.success(request, 'Avance guardado. El trabajo sigue en ejecución.')
            return redirect('servicios:informe', orden_id=orden.pk)
        return self._render(request, orden, bloques, general, faltan)


class PDFView(VerOrdenMixin, View):
    """Informe único de la visita."""

    def get(self, request, orden_id):
        orden = _orden(request.user, orden_id)
        if not _hay_pdf(orden) and orden.estado != EstadoOrden.CANCELADA:
            raise Http404('Este trabajo no tiene informe en SIGMA.')
        filas = filas_pdf(orden)
        fecha = timezone.localtime(orden.completada_en).date() if orden.completada_en else orden.fecha_programada
        html = get_template('servicios/reporte_pdf.html').render({
            'registro': orden,
            'filas': filas,
            'es_aceite': orden.tipo == TipoServicio.ACEITE,
            'hechos': sum(1 for f in filas if f['item'].hecho),
            'fecha': fecha,
            'receptor': orden.datos.get('receptor') or '—',
            'certificado': orden.datos.get('certificado') or '—',
            'fotos_pdf': fotos.secciones_pdf(orden),
            'titulo_anexo': f'{orden.tienda.nombre} · {orden.get_tipo_display()} · {orden.ticket}',
            'cajas': cajas_pdf(orden),
        })
        salida = io.BytesIO()
        pdf = pisa.pisaDocument(io.BytesIO(html.encode('UTF-8')), salida, link_callback=link_callback)
        if pdf.err:
            return HttpResponse('Error al generar PDF', status=500)
        response = HttpResponse(salida.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = disposicion(request, f'{orden.ticket}_{fecha:%Y%m%d}.pdf')
        return response


# ─────────────────────────────────────────────────────────────────────────────
# Contratista
# ─────────────────────────────────────────────────────────────────────────────

class MisTrabajosView(RolRequiredMixin, View):
    roles_permitidos = (Rol.CONTRATISTA,)

    def get(self, request):
        hoy = timezone.localdate()
        mias = permisos.ordenes_visibles(request.user).select_related('tienda', 'empresa').annotate(n_items=Count('items'))
        programadas = mias.filter(estado=EstadoOrden.PROGRAMADA).order_by('fecha_programada', 'pk')
        return render(request, 'servicios/mis_trabajos.html', {
            'empresa': permisos.empresa_de(request.user),
            'hoy': hoy,
            'grupos': [
                ('En curso', 'warning', mias.filter(estado=EstadoOrden.EN_EJECUCION), ''),
                ('Vencidos', 'danger', programadas.filter(fecha_limite__lt=hoy), ''),
                ('Para hoy', 'primary', programadas.filter(fecha_programada__lte=hoy, fecha_limite__gte=hoy),
                 'Nada programado para hoy.'),
                ('Próximos', 'secondary', programadas.filter(fecha_programada__gt=hoy)[:50], ''),
                ('Terminados', 'success',
                 mias.filter(estado=EstadoOrden.COMPLETADA).order_by('-completada_en')[:30], ''),
            ],
        })


class ContratistasView(ProgramadorServiciosMixin, View):

    def _render(self, request, form):
        empresas = EmpresaContratista.objects.prefetch_related('usuarios')
        return render(request, 'servicios/contratistas.html', {'empresas': empresas, 'form': form})

    def get(self, request):
        return self._render(request, EmpresaForm(initial={'activo': True}))

    def post(self, request):
        form = EmpresaForm(request.POST)
        if not form.is_valid():
            return self._render(request, form)
        empresa = form.save()
        messages.success(request, f'Empresa {empresa.nombre} creada.')
        return redirect('servicios:contratistas')


class ContratistaEditarView(ProgramadorServiciosMixin, View):

    def _render(self, request, empresa, form):
        return render(request, 'servicios/contratista.html', {
            'empresa': empresa, 'form': form, 'usuarios': empresa.usuarios.order_by('first_name', 'username'),
        })

    def get(self, request, empresa_id):
        empresa = get_object_or_404(EmpresaContratista, pk=empresa_id)
        return self._render(request, empresa, EmpresaForm(instance=empresa))

    def post(self, request, empresa_id):
        empresa = get_object_or_404(EmpresaContratista, pk=empresa_id)
        form = EmpresaForm(request.POST, instance=empresa)
        if not form.is_valid():
            return self._render(request, EmpresaContratista.objects.get(pk=empresa_id), form)
        form.save()
        messages.success(request, f'Empresa {empresa.nombre} actualizada.')
        return redirect('servicios:contratistas')


# ─────────────────────────────────────────────────────────────────────────────
# Reportes
# ─────────────────────────────────────────────────────────────────────────────

def resumen_reportes(usuario, desde=None, hasta=None, tienda_id=None, zona_id=None, responsable=''):
    """Cifras de servicios para Reportes, aparte de la cobertura de preventivos.
    Sin fechas, el mes en curso. Lista vacía si no hay nada."""
    hoy = timezone.localdate()
    if not desde and not hasta:
        desde, hasta = _mes('', hoy)
    qs = permisos.ordenes_visibles(usuario).filter(reemplazada=False)
    if desde:
        qs = qs.filter(fecha_programada__gte=desde)
    if hasta:
        qs = qs.filter(fecha_programada__lte=hasta)
    if tienda_id:
        qs = qs.filter(tienda_id=tienda_id)
    if zona_id:
        qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona_id))
    qs = filtrar_responsable(qs, responsable)
    filas = (qs.order_by().values('tipo').annotate(
        programados=Count('pk', filter=~Q(estado=EstadoOrden.CANCELADA)),
        completados=Count('pk', filter=Q(estado=EstadoOrden.COMPLETADA)),
        vencidos=Count('pk', filter=Q(estado__in=ESTADOS_ABIERTOS, fecha_limite__lt=hoy)),
        a_tiempo=Count('pk', filter=Q(estado=EstadoOrden.COMPLETADA) & (
            Q(fecha_realizada__lte=F('fecha_limite'))
            | Q(fecha_realizada__isnull=True, completada_en__date__lte=F('fecha_limite')))),
    ).order_by('tipo'))
    return [{**f, 'nombre': TipoServicio(f['tipo']).label} for f in filas if f['programados']]


def _celda(valor):
    """Evita que Excel ejecute como fórmula lo que escribió un usuario."""
    texto = str(valor)
    return f"'{texto}" if texto[:1] in ('=', '+', '-', '@', '\t', '\r') else texto


class ExportarView(GestionMixin, View):
    """CSV propio de servicios, una fila por equipo."""

    def get(self, request):
        qs = permisos.ordenes_visibles(request.user).filter(reemplazada=False)
        if _es_id(request.GET.get('tienda', '')):
            qs = qs.filter(tienda_id=request.GET['tienda'])
        if _es_id(request.GET.get('zona', '')):
            qs = qs.filter(tienda__zona_id__in=ids_de_zona(request.GET['zona']))
        qs = filtrar_responsable(qs, request.GET.get('responsable'))
        for nombre, lookup in (('fecha_inicio', 'fecha_programada__gte'), ('fecha_fin', 'fecha_programada__lte')):
            try:
                qs = qs.filter(**{lookup: datetime.strptime(request.GET.get(nombre, ''), '%Y-%m-%d').date()})
            except ValueError:
                pass
        qs = (qs.select_related('tienda__zona', 'empresa', 'tecnico')
              .prefetch_related('items__rack', 'items__trampa').order_by('-fecha_programada', '-pk'))

        class _Eco:
            def write(self, valor):
                return valor
        writer = csv.writer(_Eco())

        def fecha_hora(momento):
            return timezone.localtime(momento).strftime('%d/%m/%Y %H:%M') if momento else ''

        def filas():
            yield '\ufeff'
            yield writer.writerow(['Ticket', 'Servicio', 'Tienda', 'Zona', 'Responsable', 'Programado', 'Límite',
                                   'Estado', 'Inicio', 'Fin', 'Ejecutado por', 'Equipo', 'Resultado', 'Motivo',
                                   'Fecha de realización', 'Número de reporte', 'A tiempo'])
            for o in qs.iterator(chunk_size=300):
                for item in o.items.all():
                    yield writer.writerow([_celda(v) for v in (
                        o.ticket, o.get_tipo_display(), o.tienda.nombre,
                        o.tienda.zona.nombre if o.tienda.zona else '', o.asignado,
                        f'{o.fecha_programada:%d/%m/%Y}', f'{o.fecha_limite:%d/%m/%Y}', o.etiqueta_estado,
                        fecha_hora(o.iniciada_en), fecha_hora(o.completada_en), o.ejecutado_por, item.equipo.id_qr,
                        {True: 'Realizado', False: 'No realizado'}.get(item.hecho, ''), item.motivo,
                        f'{o.fecha_realizada:%d/%m/%Y}' if o.fecha_realizada else '', o.numero_reporte,
                        {True: 'Sí', False: 'No'}.get(o.a_tiempo, ''),
                    )])

        response = StreamingHttpResponse(filas(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="servicios_sigma.csv"'
        return response
