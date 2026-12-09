import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from django.urls import reverse

from inventory.models import Zona
from users.mixins import SupervisorRequiredMixin, TecnicoRequiredMixin
from users.models import Rol

from . import services
from .forms import (
    AsignarTecnicoForm,
    CancelarForm,
    OrdenPuntualForm,
    PlanForm,
    ProgramacionMasivaForm,
    ReprogramarForm,
)
from .models import EstadoOrden, OrdenPreventiva, PlanMantenimiento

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
        qs = qs.filter(tienda__zona_id=zona)
    if tipo == 'racks':
        qs = qs.filter(rack__isnull=False)
    elif tipo == 'plantas':
        qs = qs.filter(planta__isnull=False)
    return qs


class CalendarioView(SupervisorRequiredMixin, View):
    """Calendario mensual de preventivos con KPIs de cumplimiento."""

    def get(self, request):
        hoy = timezone.localdate()
        buscar = request.GET.get('ticket', '').strip().upper()
        if buscar:
            if buscar.isdigit():
                buscar = f'MP-T{int(buscar):06d}'
            orden = OrdenPreventiva.objects.filter(ticket=buscar).first()
            if orden:
                return redirect('planning:orden', orden_id=orden.pk)
            messages.warning(request, f'No existe el ticket {buscar}.')
        anio, mes = _parse_mes(request.GET.get('mes'), hoy)
        semanas = calendar.Calendar(firstweekday=0).monthdatescalendar(anio, mes)
        inicio, fin = semanas[0][0], semanas[-1][-1]

        base = OrdenPreventiva.objects.filter(reemplazada=False).select_related(
            'plan', 'rack', 'planta', 'tienda', 'tecnico'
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

        # Vencidas de cualquier mes (backlog): lo que el supervisor debe atacar ya.
        backlog = base.vencidas(hoy).order_by('fecha_programada')[:50]

        semanas_ctx = [
            [
                {
                    'fecha': d,
                    'del_mes': d.month == mes,
                    'es_hoy': d == hoy,
                    'ordenes': por_dia.get(d, []),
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
            'kpis': kpis,
            'backlog': backlog,
            'tecnicos': get_user_model().objects.filter(rol=Rol.TECNICO, activo=True).order_by('first_name', 'username'),
            'zonas': Zona.objects.filter(activo=True),
            'f_tecnico': request.GET.get('tecnico', ''),
            'f_zona': request.GET.get('zona', ''),
            'f_tipo': request.GET.get('tipo', ''),
            'hoy': hoy,
        })


class GenerarProgramacionView(SupervisorRequiredMixin, View):
    """POST: genera las órdenes de los próximos 90 días para todos los planes."""

    def post(self, request):
        creadas = services.generar_ordenes()
        if creadas:
            messages.success(request, f'Se programaron {creadas} preventivos nuevos para los próximos 90 días.')
        else:
            messages.info(request, 'La programación ya estaba al día: no hubo preventivos nuevos.')
        destino = request.POST.get('next') or ''
        if not destino.startswith('/'):
            destino = ''
        return redirect(destino or 'planning:calendario')


class OrdenDetalleView(SupervisorRequiredMixin, View):
    """Detalle de una orden + acciones (reprogramar, reasignar, cancelar)."""

    def _contexto(self, orden, **forms):
        return {
            'orden': orden,
            'form_reprogramar': forms.get('form_reprogramar') or ReprogramarForm(initial={'fecha': orden.fecha_programada}),
            'form_asignar': forms.get('form_asignar') or AsignarTecnicoForm(initial={'tecnico': orden.tecnico_id}),
            'form_cancelar': forms.get('form_cancelar') or CancelarForm(),
            'historial': (
                OrdenPreventiva.objects
                .filter(rack=orden.rack, planta=orden.planta)
                .exclude(pk=orden.pk)
                .order_by('-fecha_programada')[:6]
            ),
        }

    def get(self, request, orden_id):
        orden = get_object_or_404(
            OrdenPreventiva.objects.select_related('plan', 'rack', 'planta', 'tienda', 'tecnico'),
            pk=orden_id,
        )
        return render(request, 'planning/orden_detalle.html', self._contexto(orden))

    def post(self, request, orden_id):
        orden = get_object_or_404(OrdenPreventiva.objects.select_related('plan'), pk=orden_id)
        accion = request.POST.get('accion')
        forms = {}
        try:
            if accion == 'reprogramar':
                form = ReprogramarForm(request.POST)
                forms['form_reprogramar'] = form
                if form.is_valid():
                    services.reprogramar(orden, form.cleaned_data['fecha'], form.cleaned_data['motivo'], request.user)
                    messages.success(request, 'Orden reprogramada.')
                    return redirect('planning:orden', orden_id=orden.pk)
            elif accion == 'asignar':
                form = AsignarTecnicoForm(request.POST)
                forms['form_asignar'] = form
                if form.is_valid():
                    services.asignar_tecnico(orden, form.cleaned_data['tecnico'], request.user)
                    messages.success(request, 'Técnico asignado.')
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


class MiAgendaView(TecnicoRequiredMixin, View):
    """Agenda del técnico: vencidas, hoy y próximos 14 días."""

    def get(self, request):
        hoy = timezone.localdate()
        mias = (
            OrdenPreventiva.objects
            .filter(tecnico=request.user)
            .select_related('plan', 'rack', 'planta', 'tienda')
        )
        abiertas = mias.abiertas()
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

        return render(request, 'planning/mi_agenda.html', {
            'vencidas': vencidas,
            'en_curso': en_curso,
            'hoy_lista': hoy_lista,
            'proximas': proximas,
            'kpis': kpis,
            'hoy': hoy,
        })


# ─────────────────────────────────────────────────────────────────────────────
# Programación por el supervisor
# ─────────────────────────────────────────────────────────────────────────────

class PlanesView(SupervisorRequiredMixin, View):
    """Listado de planes recurrentes + equipos que aún no tienen programación."""

    def get(self, request):
        planes = (
            PlanMantenimiento.objects
            .select_related('rack__tienda__zona', 'planta__tienda__zona', 'tecnico', 'creado_por')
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
            planes = planes.filter(Q(rack__tienda__zona_id=zona) | Q(planta__tienda__zona_id=zona))
        tipo = request.GET.get('tipo', '')
        if tipo == 'racks':
            planes = planes.filter(rack__isnull=False)
        elif tipo == 'plantas':
            planes = planes.filter(planta__isnull=False)
        planes = sorted(planes, key=lambda p: (p.tienda.nombre, p.equipo.id_qr))
        hoy = timezone.localdate()
        for p in planes:
            p.proxima = p.ordenes.abiertas().filter(fecha_programada__gte=hoy).order_by('fecha_programada').first()
        return render(request, 'planning/planes.html', {
            'planes': planes,
            'sin_plan': services.equipos_sin_plan(),
            'zonas': Zona.objects.filter(activo=True),
            'f_estado': estado, 'f_zona': zona, 'f_tipo': tipo,
        })


class PlanFormView(SupervisorRequiredMixin, View):
    """Crear (plan_id=None) o editar un plan recurrente."""

    def _render(self, request, form, plan):
        return render(request, 'planning/plan_form.html', {'form': form, 'plan': plan})

    def get(self, request, plan_id=None):
        plan = get_object_or_404(PlanMantenimiento, pk=plan_id) if plan_id else None
        initial = {}
        if not plan and request.GET.get('equipo'):
            initial['equipo'] = request.GET['equipo']
        return self._render(request, PlanForm(instance=plan, initial=initial), plan)

    def post(self, request, plan_id=None):
        plan = get_object_or_404(PlanMantenimiento, pk=plan_id) if plan_id else None
        form = PlanForm(request.POST, instance=plan)
        if not form.is_valid():
            return self._render(request, form, plan)
        datos = {k: v for k, v in form.cleaned_data.items() if k != 'equipo'}
        if plan is None:
            plan, creadas = services.crear_plan(form.cleaned_data['equipo'], request.user, **datos)
            primera = plan.ordenes.order_by('fecha_programada').first()
            extra = f' Primer ticket: {primera.ticket} ({primera.fecha_programada:%d/%m/%Y}).' if primera else ''
            messages.success(request, f'Plan creado para {plan.equipo.id_qr}: {creadas} preventivos programados.{extra}')
        else:
            plan = form.save()
            ritmo = {'frecuencia', 'fecha_inicio', 'tecnico', 'tolerancia_dias', 'evitar_domingos', 'activo'}
            if ritmo & set(form.changed_data):
                n = services.replanificar(plan)
                messages.success(request, f'Plan actualizado. Se reprogramaron los preventivos futuros ({n} nuevos).')
            else:
                messages.success(request, 'Plan actualizado.')
        return redirect('planning:planes')


class ProgramacionMasivaView(SupervisorRequiredMixin, View):
    """Crea planes para muchos equipos a la vez (por zona / tienda / tipo)."""

    def get(self, request):
        form = ProgramacionMasivaForm()
        return render(request, 'planning/masiva.html', {'form': form, 'pendientes': len(services.equipos_sin_plan())})

    def post(self, request):
        form = ProgramacionMasivaForm(request.POST)
        if not form.is_valid():
            return render(request, 'planning/masiva.html', {'form': form, 'pendientes': len(services.equipos_sin_plan())})
        d = form.cleaned_data
        equipos = services.equipos_sin_plan(tipo=d['tipo'], zona=d['zona'], tienda=d['tienda'])
        if not equipos:
            messages.info(request, 'Todos los equipos de esa selección ya tienen un plan activo.')
            return redirect('planning:masiva')
        planes, ordenes = services.programacion_masiva(
            request.user, equipos, d['frecuencia'], d['fecha_inicio'],
            dias_reparto=d['dias_reparto'], tecnico=d['tecnico'], tolerancia_dias=d['tolerancia_dias'],
        )
        messages.success(request, f'Programación creada: {planes} planes y {ordenes} preventivos con ticket MP-T.')
        return redirect(f"{reverse('planning:calendario')}?mes={d['fecha_inicio']:%Y-%m}")


class OrdenPuntualView(SupervisorRequiredMixin, View):
    """Programa un preventivo de una sola vez en una fecha concreta."""

    def get(self, request):
        initial = {}
        fecha = request.GET.get('fecha')
        if fecha:
            try:
                initial['fecha'] = datetime.strptime(fecha, '%Y-%m-%d').date()
            except ValueError:
                pass
        return render(request, 'planning/orden_puntual.html', {'form': OrdenPuntualForm(initial=initial)})

    def post(self, request):
        form = OrdenPuntualForm(request.POST)
        if not form.is_valid():
            return render(request, 'planning/orden_puntual.html', {'form': form})
        d = form.cleaned_data
        orden = services.crear_orden_puntual(
            d['equipo'], d['fecha'], request.user,
            tecnico=d['tecnico'], tolerancia_dias=d['tolerancia_dias'], notas=d['notas'],
        )
        messages.success(request, f'Preventivo {orden.ticket} programado para el {orden.fecha_programada:%d/%m/%Y}.')
        return redirect('planning:orden', orden_id=orden.pk)
