import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from django.urls import reverse

from inventory.models import AireAcondicionado, PlantaElectrica, Rack, Tienda, Zona
from operations.models import VisitaAires
from operations.services import cerrar_visita_abandonada
from servicios import permisos as permisos_servicios
from users.mixins import (
    FrecuenciasRequiredMixin,
    GestionRequiredMixin,
    ProgramadorRequiredMixin,
    TecnicoRequiredMixin,
)
from users.models import Rol
from users.zonas import ids_de_zona, limitar_a_zonas, zona_pedida, zonas_para_filtro, zonas_visibles

from . import services
from .forms import (
    AsignarTecnicoForm,
    CancelarForm,
    FrecuenciasForm,
    OrdenPuntualForm,
    PlanForm,
    ProgramacionMasivaForm,
    ProgramarAiresForm,
    ReprogramarForm,
)
from .models import (
    EstadoOrden,
    EventoProgramacion,
    Frecuencia,
    OrdenPreventiva,
    PlanMantenimiento,
    PoliticaFrecuencia,
    TipoEquipo,
    TipoEvento,
    filtro_tipo,
    tipo_de,
)

MESES = [
    '', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
    'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
]
DIAS_SEMANA = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']


def _parse_mes(valor, hoy):
    try:
        d = datetime.strptime(valor, '%Y-%m').date()
        return d.year, d.month
    except (TypeError, ValueError):
        return hoy.year, hoy.month


def _mes_relativo(anio, mes, delta):
    total = anio * 12 + (mes - 1) + delta
    return total // 12, total % 12 + 1


# Ruta hasta la zona: las órdenes guardan su tienda; los planes, por el equipo.
ZONA_PLAN = ('rack__tienda__zona_id', 'planta__tienda__zona_id', 'aire__tienda__zona_id')


def _ordenes(usuario):
    """Órdenes de las zonas que ve el usuario (otra zona = 404)."""
    return limitar_a_zonas(OrdenPreventiva.objects.all(), usuario)


def _planes(usuario):
    return limitar_a_zonas(PlanMantenimiento.objects.all(), usuario, ZONA_PLAN)


def _zonas(usuario):
    return zonas_para_filtro(usuario)


def _avisar_carga(request, pares):
    for aviso in services.avisos_carga_externa(pares, request.user):
        messages.warning(request, aviso)


def _pares(ordenes):
    """{(técnico, fecha)} de las órdenes abiertas y vigentes."""
    return set(ordenes.abiertas().filter(reemplazada=False).values_list('tecnico_id', 'fecha_programada').order_by())


# Valor del filtro «tipo» en la URL → tipo de equipo.
TIPOS_FILTRO = {'racks': TipoEquipo.RACK, 'unidades': TipoEquipo.UNIDAD, 'plantas': TipoEquipo.PLANTA,
                'aires': TipoEquipo.AIRE}


def _filtrar(qs, params):
    """Aplica filtros comunes (técnico, zona, tipo de equipo, tienda)."""
    tecnico = params.get('tecnico', '').strip()
    zona = params.get('zona', '').strip()
    tipo = params.get('tipo', '').strip()
    if tecnico == 'sin':
        qs = qs.filter(tecnico__isnull=True)
    elif tecnico.isdigit():
        qs = qs.filter(tecnico_id=tecnico)
    if zona.isdigit():
        qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona))
    if tipo in TIPOS_FILTRO:
        qs = qs.filter(**filtro_tipo(TIPOS_FILTRO[tipo]))
    return qs


def _servicios(usuario, params):
    """Órdenes de servicio para el calendario con los mismos filtros. Con un filtro de
    tipo de equipo (o «sin técnico») no se muestran: son filtros de preventivos."""
    qs = permisos_servicios.ordenes_visibles(usuario).filter(reemplazada=False)
    tecnico, zona = params.get('tecnico', '').strip(), params.get('zona', '').strip()
    if params.get('tipo', '').strip() in TIPOS_FILTRO or tecnico == 'sin':
        return qs.none()
    if tecnico.isdigit():
        qs = qs.filter(tecnico_id=tecnico)
    if zona.isdigit():
        qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona))
    return qs.select_related('tienda', 'empresa', 'tecnico').order_by('fecha_programada', 'pk')


class CalendarioView(GestionRequiredMixin, View):
    """Calendario mensual de preventivos con KPIs de cumplimiento."""

    def get(self, request):
        hoy = timezone.localdate()
        buscar = request.GET.get('ticket', '').strip().upper()
        if buscar:
            if buscar.isdigit():
                buscar = f'MP-T{int(buscar):06d}'
            orden = _ordenes(request.user).filter(ticket=buscar).first()
            if orden:
                return redirect('planning:orden', orden_id=orden.pk)
            servicio = permisos_servicios.ordenes_visibles(request.user).filter(ticket=buscar).first()
            if servicio:
                return redirect('servicios:orden', orden_id=servicio.pk)
            messages.warning(request, f'No existe el ticket {buscar}.')
        anio, mes = _parse_mes(request.GET.get('mes'), hoy)
        semanas = calendar.Calendar(firstweekday=0).monthdatescalendar(anio, mes)
        inicio, fin = semanas[0][0], semanas[-1][-1]

        base = _ordenes(request.user).filter(reemplazada=False).select_related(
            'plan', 'rack', 'planta', 'aire', 'tienda', 'tecnico'
        )
        base = _filtrar(base, request.GET)

        visibles = base.filter(fecha_programada__range=(inicio, fin))
        por_dia = defaultdict(list)
        for orden in visibles:
            por_dia[orden.fecha_programada].append(orden)

        del_mes = [
            o for d, lista in por_dia.items() if d.month == mes for o in lista
        ]
        kpis = services.metricas(del_mes, hoy=hoy)

        # Vencidas de cualquier mes (backlog): lo que el coordinador debe atacar ya.
        backlog = base.vencidas(hoy).order_by('fecha_programada')[:50]

        # Cambios de aceite y trampas: se ven en el calendario, pero no suman a los KPI de preventivos.
        servicios_dia = defaultdict(list)
        for s in _servicios(request.user, request.GET).filter(fecha_programada__range=(inicio, fin)):
            servicios_dia[s.fecha_programada].append(s)

        semanas_ctx = [
            [
                {
                    'fecha': d,
                    'del_mes': d.month == mes,
                    'es_hoy': d == hoy,
                    'ordenes': por_dia.get(d, []),
                    'servicios': servicios_dia.get(d, []),
                }
                for d in semana
            ]
            for semana in semanas
        ]

        prev_a, prev_m = _mes_relativo(anio, mes, -1)
        sig_a, sig_m = _mes_relativo(anio, mes, 1)
        filtros = request.GET.copy()
        filtros.pop('mes', None)

        return render(request, 'planning/calendario.html', {
            'titulo_mes': f'{MESES[mes]} {anio}',
            'mes_actual': f'{anio:04d}-{mes:02d}',
            'mes_anterior': f'{prev_a:04d}-{prev_m:02d}',
            'mes_siguiente': f'{sig_a:04d}-{sig_m:02d}',
            'mes_hoy': f'{hoy.year:04d}-{hoy.month:02d}',
            'query_filtros': filtros.urlencode(),
            'dias_semana': DIAS_SEMANA,
            'semanas': semanas_ctx,
            'hay_servicios': bool(servicios_dia),
            'kpis': kpis,
            'backlog': backlog,
            'tecnicos': get_user_model().objects.filter(rol=Rol.TECNICO, activo=True).order_by('first_name', 'username'),
            'zonas': _zonas(request.user),
            'f_tecnico': request.GET.get('tecnico', ''),
            'f_zona': request.GET.get('zona', ''),
            'f_tipo': request.GET.get('tipo', ''),
            'hoy': hoy,
        })


class GenerarProgramacionView(ProgramadorRequiredMixin, View):
    """POST: genera las órdenes de los próximos 90 días para todos los planes."""

    def post(self, request):
        creadas = services.generar_ordenes(planes=_planes(request.user).filter(activo=True))
        if creadas:
            messages.success(request, f'Se programaron {creadas} preventivos nuevos para los próximos 90 días.')
        else:
            messages.info(request, 'La programación ya estaba al día: no hubo preventivos nuevos.')
        destino = request.POST.get('next') or ''
        if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
            destino = ''
        return redirect(destino or 'planning:calendario')


class OrdenDetalleView(GestionRequiredMixin, View):
    """Detalle de una orden + acciones (reprogramar, reasignar, cancelar)."""

    def _contexto(self, orden, **forms):
        usuario = self.request.user
        return {
            'orden': orden,
            'form_reprogramar': forms.get('form_reprogramar') or ReprogramarForm(initial={'fecha': orden.fecha_programada}),
            'form_asignar': forms.get('form_asignar') or AsignarTecnicoForm(
                initial={'tecnico': orden.tecnico_id}, usuario=usuario, zona=orden.tienda.zona),
            'form_cancelar': forms.get('form_cancelar') or CancelarForm(),
            'historial': (
                _ordenes(usuario)
                .filter(rack=orden.rack, planta=orden.planta, aire=orden.aire)
                .exclude(pk=orden.pk)
                .order_by('-fecha_programada')[:6]
            ),
            'eventos': orden.eventos.select_related('usuario').order_by('-momento', '-id'),
        }

    def get(self, request, orden_id):
        orden = get_object_or_404(
            _ordenes(request.user).select_related('plan', 'rack', 'planta', 'aire', 'tienda__zona', 'tecnico'),
            pk=orden_id,
        )
        return render(request, 'planning/orden_detalle.html', self._contexto(orden))

    def post(self, request, orden_id):
        orden = get_object_or_404(_ordenes(request.user).select_related('plan', 'tienda__zona'), pk=orden_id)
        if not request.user.puede_programar:
            messages.error(request, 'Solo un coordinador puede modificar la programación.')
            return redirect('planning:orden', orden_id=orden.pk)
        accion = request.POST.get('accion')
        forms = {}
        try:
            if accion == 'reprogramar':
                form = ReprogramarForm(request.POST)
                forms['form_reprogramar'] = form
                if form.is_valid():
                    services.reprogramar(orden, form.cleaned_data['fecha'], form.cleaned_data['motivo'], request.user)
                    messages.success(request, 'Orden reprogramada.')
                    _avisar_carga(request, {(orden.tecnico_id, orden.fecha_programada)})
                    return redirect('planning:orden', orden_id=orden.pk)
            elif accion == 'asignar':
                form = AsignarTecnicoForm(request.POST, usuario=request.user, zona=orden.tienda.zona)
                forms['form_asignar'] = form
                if form.is_valid():
                    services.asignar_tecnico(orden, form.cleaned_data['tecnico'], request.user,
                                             motivo=form.cleaned_data['motivo'])
                    messages.success(request, f'Técnico de {orden.ticket}: {form.cleaned_data["tecnico"]}.')
                    _avisar_carga(request, {(orden.tecnico_id, orden.fecha_programada)})
                    return redirect('planning:orden', orden_id=orden.pk)
            elif accion == 'cancelar':
                form = CancelarForm(request.POST)
                forms['form_cancelar'] = form
                if form.is_valid():
                    services.cancelar(orden, form.cleaned_data['motivo'], request.user)
                    messages.warning(request, 'Orden cancelada.')
                    return redirect('planning:orden', orden_id=orden.pk)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('planning:orden', orden_id=orden.pk)
        return render(request, 'planning/orden_detalle.html', self._contexto(orden, **forms))


def _agrupar_aires(ordenes, visita):
    """Los aires de una misma tienda y fecha van en una sola fila (una visita)."""
    filas, grupos = [], {}
    for o in ordenes:
        if not o.aire_id:
            filas.append(o)
            continue
        clave = (o.tienda_id, o.fecha_programada)
        if clave not in grupos:
            grupos[clave] = {
                'es_grupo': True, 'tienda': o.tienda, 'fecha': o.fecha_programada, 'ordenes': [],
                'visita': visita if visita and visita.tienda_id == o.tienda_id else None,
            }
            filas.append(grupos[clave])
        grupos[clave]['ordenes'].append(o)
    return filas


class MiAgendaView(TecnicoRequiredMixin, View):
    """Agenda del técnico: vencidas, hoy y próximos 14 días."""

    def get(self, request):
        hoy = timezone.localdate()
        mias = (
            OrdenPreventiva.objects
            .filter(tecnico=request.user)
            .select_related('plan', 'rack', 'planta', 'aire', 'tienda')
        )
        # Los aires de una zona desactivada no se pueden ejecutar: no se muestran pendientes.
        abiertas = mias.abiertas().filter(
            Q(aire__isnull=True) | Q(tienda__zona__aires_activo=True) | Q(estado=EstadoOrden.EN_EJECUCION))
        vencidas = abiertas.filter(fecha_limite__lt=hoy).order_by('fecha_programada')
        en_curso = abiertas.filter(estado=EstadoOrden.EN_EJECUCION)
        hoy_lista = abiertas.filter(fecha_programada__lte=hoy, fecha_limite__gte=hoy).exclude(
            estado=EstadoOrden.EN_EJECUCION
        )
        proximas = abiertas.filter(
            fecha_programada__gt=hoy, fecha_programada__lte=hoy + timedelta(days=14)
        ).exclude(estado=EstadoOrden.EN_EJECUCION)

        inicio_mes = hoy.replace(day=1)
        fin_mes = date(hoy.year, hoy.month, calendar.monthrange(hoy.year, hoy.month)[1])
        kpis = services.metricas(mias.filter(fecha_programada__range=(inicio_mes, fin_mes)), hoy=hoy)

        visita = VisitaAires.objects.filter(tecnico=request.user, cerrado=False).select_related('tienda').first()
        # Aceite y trampas asignados a este técnico: pendientes hasta 14 días y lo terminado del mes.
        servicios = permisos_servicios.ordenes_visibles(request.user).select_related('tienda', 'empresa')
        pendientes = servicios.filter(
            Q(estado=EstadoOrden.EN_EJECUCION)
            | Q(estado=EstadoOrden.PROGRAMADA, fecha_programada__lte=hoy + timedelta(days=14)))
        terminados = servicios.filter(estado=EstadoOrden.COMPLETADA, completada_en__date__gte=inicio_mes)
        return render(request, 'planning/mi_agenda.html', {
            'servicios': list(pendientes) + list(terminados),
            'vencidas': _agrupar_aires(vencidas, visita),
            'n_vencidas': len(vencidas),
            'en_curso': _agrupar_aires(en_curso, visita),
            'hoy_lista': _agrupar_aires(hoy_lista, visita),
            'proximas': _agrupar_aires(proximas, visita),
            'kpis': kpis,
            'hoy': hoy,
        })


# ─────────────────────────────────────────────────────────────────────────────
# Programación por el coordinador
# ─────────────────────────────────────────────────────────────────────────────

class PlanesView(GestionRequiredMixin, View):
    """Listado de planes recurrentes + equipos que aún no tienen programación."""

    def get(self, request):
        planes = (
            _planes(request.user)
            .select_related('rack__tienda__zona', 'planta__tienda__zona', 'aire__tienda__zona', 'tecnico',
                            'creado_por')
            .annotate(
                abiertas=Count('ordenes', filter=Q(ordenes__estado__in=[EstadoOrden.PROGRAMADA, EstadoOrden.EN_EJECUCION])),
            )
        )
        estado = request.GET.get('estado', 'activos')
        if estado == 'activos':
            planes = planes.filter(activo=True)
        elif estado == 'inactivos':
            planes = planes.filter(activo=False)
        zona = request.GET.get('zona', '')
        if zona.isdigit():
            zonas = ids_de_zona(zona)
            planes = planes.filter(Q(rack__tienda__zona_id__in=zonas) | Q(planta__tienda__zona_id__in=zonas)
                                   | Q(aire__tienda__zona_id__in=zonas))
        tipo = request.GET.get('tipo', '')
        if tipo in TIPOS_FILTRO:
            planes = planes.filter(**filtro_tipo(TIPOS_FILTRO[tipo]))
        hoy = timezone.localdate()
        planes = planes.prefetch_related(Prefetch(
            'ordenes', to_attr='proximas',
            queryset=_ordenes(request.user).abiertas().filter(fecha_programada__gte=hoy)
            .order_by('fecha_programada').only('id', 'plan_id', 'ticket', 'fecha_programada'),
        ))
        planes = sorted(planes, key=lambda p: (p.tienda.nombre, p.equipo.id_qr))
        for p in planes:
            p.proxima = p.proximas[0] if p.proximas else None
        fuera = set(limitar_a_zonas(services.planes_fuera_de_regla(), request.user, ZONA_PLAN)
                    .values_list('pk', flat=True))
        for p in planes:
            p.fuera_de_regla = p.pk in fuera
        return render(request, 'planning/planes.html', {
            'planes': planes,
            'fuera_de_regla': len(fuera),
            'reglas': PoliticaFrecuencia.objects.all(),
            'sin_plan': services.equipos_sin_plan(usuario=request.user),
            'zonas': _zonas(request.user),
            'f_estado': estado, 'f_zona': zona, 'f_tipo': tipo,
        })


class PlanFormView(ProgramadorRequiredMixin, View):
    """Crear (plan_id=None) o editar un plan recurrente."""

    def _plan(self, request, plan_id):
        if not plan_id:
            return None
        return get_object_or_404(_planes(request.user).select_related('rack__tienda__zona', 'planta__tienda__zona',
                                                                      'aire__tienda__zona'),
                                 pk=plan_id)

    def _render(self, request, form, plan):
        return render(request, 'planning/plan_form.html', {
            'form': form, 'plan': plan,
            'reglas': PoliticaFrecuencia.objects.all(),
            'eventos': plan.eventos.filter(orden__isnull=True).select_related('usuario').order_by('-momento')[:30] if plan else [],
        })

    def get(self, request, plan_id=None):
        plan = self._plan(request, plan_id)
        initial = {}
        if not plan and request.GET.get('equipo'):
            initial['equipo'] = request.GET['equipo']
        return self._render(request, PlanForm(instance=plan, initial=initial, usuario=request.user), plan)

    def post(self, request, plan_id=None):
        plan = self._plan(request, plan_id)
        form = PlanForm(request.POST, instance=plan, usuario=request.user)
        if not form.is_valid():
            return self._render(request, form, plan)
        datos = {k: v for k, v in form.cleaned_data.items() if k != 'equipo'}
        if plan is None:
            try:
                plan, creadas = services.crear_plan(form.cleaned_data['equipo'], request.user, **datos)
            except ValidationError as e:
                form.add_error(None, e)
                return self._render(request, form, None)
            primera = plan.ordenes.order_by('fecha_programada').first()
            extra = f' Primer ticket: {primera.ticket} ({primera.fecha_programada:%d/%m/%Y}).' if primera else ''
            messages.success(request, f'Plan creado para {plan.equipo.id_qr}: {creadas} preventivos programados.{extra}')
            _avisar_carga(request, _pares(plan.ordenes.all()))
            return redirect('planning:planes')

        previo = PlanMantenimiento.objects.select_related('tecnico').get(pk=plan.pk)
        cambios = [f for f in form.changed_data if f != 'tecnico']
        nuevo_tecnico = form.cleaned_data['tecnico']
        tecnico_cambio = previo.tecnico_id != getattr(nuevo_tecnico, 'pk', None)
        plan = form.save()
        if cambios:
            detalle = '; '.join(
                f'{form.fields[f].label}: {_valor(previo, f)} → {_valor(plan, f)}' for f in cambios
            )
            services.registrar_evento(TipoEvento.PLAN_MODIFICADO, request.user, plan=plan, detalle=detalle,
                                      datos={f: [str(getattr(previo, f)), str(getattr(plan, f))] for f in cambios})
        ritmo = {'frecuencia', 'fecha_inicio', 'tolerancia_dias', 'evitar_domingos', 'activo'}
        if ritmo & set(cambios):
            if tecnico_cambio:
                services.registrar_evento(
                    TipoEvento.PLAN_MODIFICADO, request.user, plan=plan,
                    detalle=f'Técnico del plan: {previo.tecnico or "sin asignar"} → {nuevo_tecnico}',
                )
            n = services.replanificar(plan, usuario=request.user)
            messages.success(request, f'Plan actualizado. Se reprogramaron los preventivos futuros ({n} tickets nuevos).')
        elif tecnico_cambio:
            plan.tecnico = previo.tecnico  # cambiar_tecnico_plan registra el antes/después
            n = services.cambiar_tecnico_plan(plan, nuevo_tecnico, request.user)
            messages.success(request, f'Técnico cambiado a {nuevo_tecnico}: {n} preventivos reasignados (conservan su ticket).')
        else:
            messages.success(request, 'Plan actualizado.')
        if tecnico_cambio or ritmo & set(cambios):
            _avisar_carga(request, _pares(plan.ordenes.all()))
        return redirect('planning:planes')


def _valor(plan, campo):
    valor = getattr(plan, campo)
    if campo == 'frecuencia':
        return plan.get_frecuencia_display()
    if isinstance(valor, bool):
        return 'sí' if valor else 'no'
    if isinstance(valor, date):
        return f'{valor:%d/%m/%Y}'
    return valor if valor not in (None, '') else '—'


class ProgramacionMasivaView(ProgramadorRequiredMixin, View):
    """Crea planes para muchos equipos a la vez (por zona / tienda / tipo)."""

    def _render(self, request, form):
        return render(request, 'planning/masiva.html', {
            'form': form, 'pendientes': len(services.equipos_sin_plan(usuario=request.user)),
            'reglas': PoliticaFrecuencia.objects.all(),
        })

    def get(self, request):
        return self._render(request, ProgramacionMasivaForm(usuario=request.user))

    def post(self, request):
        form = ProgramacionMasivaForm(request.POST, usuario=request.user)
        if not form.is_valid():
            return self._render(request, form)
        d = form.cleaned_data
        equipos = services.equipos_sin_plan(tipo=d['tipo'], zona=d['zona'], tienda=d['tienda'], usuario=request.user)
        if not equipos:
            messages.info(request, 'Todos los equipos de esa selección ya tienen un plan activo.')
            return redirect('planning:masiva')
        try:
            planes, ordenes = services.programacion_masiva(
                request.user, equipos, d['frecuencia'], d['fecha_inicio'],
                dias_reparto=d['dias_reparto'], tecnico=d['tecnico'], tolerancia_dias=d['tolerancia_dias'],
            )
        except ValidationError as e:
            form.add_error(None, e)
            return self._render(request, form)
        messages.success(request, f'Programación creada: {planes} planes y {ordenes} preventivos con ticket MP-T.')
        if zonas_visibles(request.user) is not None:
            _avisar_carga(request, _pares(OrdenPreventiva.objects.filter(
                Q(plan__rack_id__in=[e.pk for e in equipos if isinstance(e, Rack)])
                | Q(plan__planta_id__in=[e.pk for e in equipos if isinstance(e, PlantaElectrica)])
                | Q(plan__aire_id__in=[e.pk for e in equipos if isinstance(e, AireAcondicionado)]),
                plan__activo=True,
            )))
        return redirect(f"{reverse('planning:calendario')}?mes={d['fecha_inicio']:%Y-%m}")


class ProgramarAiresView(ProgramadorRequiredMixin, View):
    """Elegir una tienda y programar de una vez todos sus aires sin plan."""

    def _tiendas(self, request):
        return limitar_a_zonas(
            Tienda.objects.filter(zona__aires_activo=True, aires__activo=True).distinct().order_by('nombre'),
            request.user, 'zona_id')

    def _visitas_abiertas(self, request):
        return limitar_a_zonas(VisitaAires.objects.filter(cerrado=False), request.user).select_related(
            'tienda', 'tecnico').order_by('hora_inicio')

    def _cerrar_visita(self, request):
        pk = request.POST.get('visita', '')
        if not pk.isdigit():
            raise Http404
        visita = get_object_or_404(limitar_a_zonas(VisitaAires.objects.all(), request.user), pk=pk)
        if cerrar_visita_abandonada(visita.pk, request.user):
            messages.success(request, f'Visita de {visita.tienda.nombre} cerrada. Los aires sin revisar '
                                      'quedaron otra vez programados.')
        else:
            messages.info(request, 'Esa visita ya estaba cerrada.')
        return redirect('planning:programar_aires')

    def _tienda(self, request, pk):
        if not str(pk or '').isdigit():
            raise Http404
        # Zona ajena o sin aires activos: para este usuario no existe.
        return get_object_or_404(self._tiendas(request).select_related('zona'), pk=pk)

    def _render(self, request, tienda, form):
        return render(request, 'planning/programar_aires.html', {
            'tiendas': self._tiendas(request), 'tienda': tienda, 'form': form,
            'visitas_abiertas': self._visitas_abiertas(request),
            'ya_programados': tienda.aires.filter(activo=True, planes__activo=True).distinct().count()
                              if tienda else 0,
        })

    def get(self, request):
        pk = request.GET.get('tienda')
        tienda = self._tienda(request, pk) if pk else None
        form = ProgramarAiresForm(usuario=request.user, tienda=tienda) if tienda else None
        return self._render(request, tienda, form)

    def post(self, request):
        if request.POST.get('accion') == 'cerrar_visita':
            return self._cerrar_visita(request)
        tienda = self._tienda(request, request.POST.get('tienda'))
        form = ProgramarAiresForm(request.POST, usuario=request.user, tienda=tienda)
        if not form.is_valid():
            return self._render(request, tienda, form)
        d = form.cleaned_data
        try:
            planes, ordenes = services.programacion_masiva(
                request.user, list(d['aires']), d['frecuencia'], d['fecha'], tecnico=d['tecnico'],
                tolerancia_dias=d['tolerancia_dias'], fecha_fija=True,
            )
        except ValidationError as e:
            form.add_error(None, e)
            return self._render(request, tienda, form)
        messages.success(request, f'{tienda.nombre}: {planes} aires programados, '
                                  f'{ordenes} preventivos con ticket MP-T.')
        if zonas_visibles(request.user) is not None:
            _avisar_carga(request, _pares(OrdenPreventiva.objects.filter(plan__aire__in=d['aires'],
                                                                         plan__activo=True)))
        return redirect(f"{reverse('planning:calendario')}?mes={d['fecha']:%Y-%m}")


class OrdenPuntualView(ProgramadorRequiredMixin, View):
    """Programa un preventivo de una sola vez en una fecha concreta."""

    def get(self, request):
        initial = {}
        fecha = request.GET.get('fecha')
        if fecha:
            try:
                initial['fecha'] = datetime.strptime(fecha, '%Y-%m-%d').date()
            except ValueError:
                pass
        return render(request, 'planning/orden_puntual.html', {
            'form': OrdenPuntualForm(initial=initial, usuario=request.user)})

    def post(self, request):
        form = OrdenPuntualForm(request.POST, usuario=request.user)
        if not form.is_valid():
            return render(request, 'planning/orden_puntual.html', {'form': form})
        d = form.cleaned_data
        orden = services.crear_orden_puntual(
            d['equipo'], d['fecha'], request.user,
            tecnico=d['tecnico'], tolerancia_dias=d['tolerancia_dias'], notas=d['notas'],
        )
        messages.success(request, f'Preventivo {orden.ticket} programado para el {orden.fecha_programada:%d/%m/%Y}.')
        _avisar_carga(request, {(orden.tecnico_id, orden.fecha_programada)})
        return redirect('planning:orden', orden_id=orden.pk)



# ─────────────────────────────────────────────────────────────────────────────
# Jefe: frecuencias obligatorias
# ─────────────────────────────────────────────────────────────────────────────

class FrecuenciasView(FrecuenciasRequiredMixin, View):
    """El jefe define con qué frecuencia DEBE programarse cada tipo de equipo."""

    def _render(self, request, form):
        reglas = {p.tipo_equipo: p for p in PoliticaFrecuencia.objects.select_related('actualizada_por')}
        fuera = services.planes_fuera_de_regla()
        tipos = []
        for valor, etiqueta in TipoEquipo.choices:
            filtro = filtro_tipo(valor)
            tipos.append({
                'valor': valor, 'etiqueta': etiqueta, 'regla': reglas.get(valor),
                'planes': PlanMantenimiento.objects.filter(activo=True, **filtro).count(),
                'fuera': fuera.filter(**filtro).count(),
            })
        return render(request, 'planning/frecuencias.html', {
            'form': form, 'tipos': tipos,
            'historial': EventoProgramacion.objects.filter(tipo=TipoEvento.FRECUENCIA_DEFINIDA)
                         .select_related('usuario').order_by('-momento')[:20],
        })

    def get(self, request):
        return self._render(request, FrecuenciasForm())

    def post(self, request):
        form = FrecuenciasForm(request.POST)
        if not form.is_valid():
            return self._render(request, form)
        ajustados = 0
        for tipo in TipoEquipo.values:
            valor = form.cleaned_data[tipo]
            if valor:
                ajustados += services.definir_frecuencia(tipo, valor, request.user,
                                                         ajustar_planes=form.cleaned_data['ajustar_planes'])
            else:
                existente = PoliticaFrecuencia.objects.filter(tipo_equipo=tipo).first()
                if existente:
                    services.registrar_evento(
                        TipoEvento.FRECUENCIA_DEFINIDA, request.user,
                        detalle=f'{existente.get_tipo_equipo_display()}: {existente.get_frecuencia_display()} → sin regla',
                        datos={'tipo_equipo': tipo, 'antes': existente.frecuencia, 'despues': None},
                    )
                    existente.delete()
        extra = f' Se ajustaron {ajustados} planes existentes.' if ajustados else ''
        messages.success(request, 'Frecuencias obligatorias guardadas.' + extra)
        return redirect('planning:frecuencias')


# ─────────────────────────────────────────────────────────────────────────────
# Línea de tiempo global
# ─────────────────────────────────────────────────────────────────────────────

def _eventos_de_zonas(ids):
    """Eventos de esas zonas: la de la tienda de la orden o, sin orden, la del equipo del plan."""
    condicion = Q(orden__tienda__zona_id__in=ids)
    for ruta in ZONA_PLAN:
        condicion |= Q(orden__isnull=True, **{f'plan__{ruta}__in': ids})
    return condicion


class LineaTiempoView(GestionRequiredMixin, View):
    """Todo lo que pasó en la programación: quién, qué, cuándo y sobre qué ticket."""

    def get(self, request):
        eventos = EventoProgramacion.objects.all()
        ids = zonas_visibles(request.user)
        if ids is not None:
            # Lo de sus zonas, más las reglas de frecuencia (no pertenecen a ninguna).
            eventos = eventos.filter(_eventos_de_zonas(ids) | Q(tipo=TipoEvento.FRECUENCIA_DEFINIDA))
        qs = eventos.select_related('usuario', 'orden__tienda', 'plan').order_by('-momento', '-id')
        f = {k: request.GET.get(k, '').strip() for k in ('tipo', 'usuario', 'ticket', 'desde', 'hasta')}
        f['zona'] = zona_pedida(request)
        if f['zona']:
            # Las reglas de frecuencia no son de ninguna zona: con una elegida no salen.
            qs = qs.filter(_eventos_de_zonas(ids_de_zona(f['zona']))).exclude(tipo=TipoEvento.FRECUENCIA_DEFINIDA)
        if f['tipo'] in TipoEvento.values:
            qs = qs.filter(tipo=f['tipo'])
        if f['usuario'].isdigit():
            qs = qs.filter(usuario_id=f['usuario'])
        if f['ticket']:
            t = f['ticket'].upper()
            if t.isdigit():
                t = f'MP-T{int(t):06d}'
            qs = qs.filter(orden__ticket__icontains=t)
        for campo, lookup in (('desde', 'momento__date__gte'), ('hasta', 'momento__date__lte')):
            try:
                qs = qs.filter(**{lookup: datetime.strptime(f[campo], '%Y-%m-%d').date()})
            except ValueError:
                pass
        pagina = Paginator(qs, 50).get_page(request.GET.get('page'))
        filtros = request.GET.copy()
        filtros.pop('page', None)
        return render(request, 'planning/linea_tiempo.html', {
            'pagina': pagina,
            'tipos': TipoEvento.choices,
            'zonas': _zonas(request.user),
            'usuarios': get_user_model().objects.filter(pk__in=eventos.values('usuario_id'))
                        .order_by('first_name', 'username'),
            'f': f,
            'query_filtros': filtros.urlencode(),
        })


# ─────────────────────────────────────────────────────────────────────────────
# Dashboard ejecutivo de cumplimiento
# ─────────────────────────────────────────────────────────────────────────────

PERIODOS = [('mes', 'Mes'), ('trimestre', 'Últimos 3 meses'), ('anio', 'Año en curso')]


def _rango_periodo(periodo, anio, mes, hoy):
    inicio_mes = date(anio, mes, 1)
    fin_mes = date(anio, mes, calendar.monthrange(anio, mes)[1])
    if periodo == 'trimestre':
        a, m = _mes_relativo(anio, mes, -2)
        return date(a, m, 1), fin_mes
    if periodo == 'anio':
        return date(anio, 1, 1), date(anio, 12, 31)
    return inicio_mes, fin_mes


class CumplimientoView(GestionRequiredMixin, View):
    """KPIs ejecutivos: cumplimiento general, por zona, por técnico y por tipo de equipo."""

    def get(self, request):
        hoy = timezone.localdate()
        periodo = request.GET.get('periodo', 'mes')
        if periodo not in dict(PERIODOS):
            periodo = 'mes'
        anio, mes = _parse_mes(request.GET.get('mes'), hoy)
        inicio, fin = _rango_periodo(periodo, anio, mes, hoy)

        base = _ordenes(request.user).filter(reemplazada=False).select_related(
            'tienda__zona', 'tecnico', 'rack', 'planta', 'aire')
        zona = request.GET.get('zona', '')
        tipo = request.GET.get('tipo', '')
        base = _filtrar(base, {'zona': zona, 'tipo': tipo})
        ordenes = list(base.filter(fecha_programada__range=(inicio, fin)))

        general = services.metricas(ordenes, hoy=hoy)
        general['avance'] = services._pct(general['completadas'], general['total'])
        general['reprogramadas'] = sum(1 for o in ordenes if o.veces_reprogramada)
        general['sin_tecnico'] = sum(1 for o in ordenes if o.tecnico_id is None and o.esta_abierta)
        # Meta: lo que ya debería estar hecho a hoy vs. lo hecho.
        general['exigibles'] = sum(1 for o in ordenes if o.estado != EstadoOrden.CANCELADA
                                   and (o.estado == EstadoOrden.COMPLETADA or o.fecha_limite < hoy))

        por_zona = services.cumplimiento_por(
            ordenes, lambda o: o.tienda.zona_id, lambda o: o.tienda.zona.nombre if o.tienda.zona else 'Sin zona', hoy=hoy)
        por_tecnico = services.cumplimiento_por(
            ordenes, lambda o: o.tecnico_id, lambda o: str(o.tecnico) if o.tecnico else 'Sin técnico', hoy=hoy)
        por_tipo = services.cumplimiento_por(
            ordenes, tipo_de, lambda o: TipoEquipo(tipo_de(o)).label, hoy=hoy)
        tendencia = services.tendencia_mensual(base, meses=6, hoy=hoy)
        for t in tendencia:
            t['etiqueta'] = f"{MESES[t['mes'].month][:3]} {t['mes']:%y}"

        criticos = sorted((o for o in ordenes if o.esta_vencida(hoy)), key=lambda o: o.fecha_limite)[:10]

        prev_a, prev_m = _mes_relativo(anio, mes, -1)
        sig_a, sig_m = _mes_relativo(anio, mes, 1)
        return render(request, 'planning/cumplimiento.html', {
            'general': general,
            'por_zona': por_zona,
            'por_tecnico': por_tecnico,
            'por_tipo': por_tipo,
            'tendencia': tendencia,
            'criticos': criticos,
            'periodos': PERIODOS,
            'periodo': periodo,
            'inicio': inicio, 'fin': fin, 'hoy': hoy,
            'titulo': f'{MESES[mes]} {anio}' if periodo == 'mes'
                      else (f'{anio}' if periodo == 'anio' else f'{inicio:%d/%m/%Y} – {fin:%d/%m/%Y}'),
            'mes_actual': f'{anio:04d}-{mes:02d}',
            'mes_anterior': f'{prev_a:04d}-{prev_m:02d}',
            'mes_siguiente': f'{sig_a:04d}-{sig_m:02d}',
            'zonas': _zonas(request.user),
            'f_zona': zona, 'f_tipo': tipo,
            'meta': META_CUMPLIMIENTO,
        })


META_CUMPLIMIENTO = 95  # % objetivo; por debajo de 80 se marca en rojo.
