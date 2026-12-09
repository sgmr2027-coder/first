"""
Lógica de negocio de la programación de preventivos.

Puntos de entrada principales:
- generar_ordenes(): crea las ocurrencias futuras de todos los planes activos
  (idempotente; se puede correr a diario por cron o desde el calendario).
- vincular_inicio_* / vincular_cierre_*: enganchan la ejecución en campo
  (escáner → check-in → cierre) con la orden programada.
- reprogramar() / cancelar() / asignar_tecnico(): acciones del supervisor.
- metricas(): KPIs de cumplimiento para el calendario.
"""
import calendar
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from inventory.models import AsignacionTecnico, Especialidad, PlantaElectrica, Rack
from operations.models import TipoActividad

from .models import (
    ESTADOS_ABIERTOS,
    PASO_FRECUENCIA,
    EstadoOrden,
    OrdenPreventiva,
    PlanMantenimiento,
    reservar_tickets,
)

HORIZONTE_DIAS_DEFECTO = 90
_MAX_OCURRENCIAS_POR_CORRIDA = 400  # salvaguarda (semanal ≈ 52/año)


# ─────────────────────────────────────────────────────────────────────────────
# Cálculo de fechas
# ─────────────────────────────────────────────────────────────────────────────

def _sumar_meses(base, meses):
    """Suma meses conservando el día de `base`; si no existe usa el último del mes."""
    total = base.month - 1 + meses
    anio = base.year + total // 12
    mes = total % 12 + 1
    dia = min(base.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def fecha_ocurrencia(plan, n, ajustar=True):
    """Fecha de la ocurrencia n (0 = fecha_inicio). Siempre se calcula desde la
    fecha de inicio para que no se acumule desfase (31 ene → 28 feb → 31 mar)."""
    unidad, paso = PASO_FRECUENCIA[plan.frecuencia]
    if unidad == 'dias':
        fecha = plan.fecha_inicio + timedelta(days=paso * n)
    else:
        fecha = _sumar_meses(plan.fecha_inicio, paso * n)
    if ajustar and plan.evitar_domingos and fecha.weekday() == 6:
        fecha += timedelta(days=1)
    return fecha


def _primera_ocurrencia_desde(plan, desde):
    """Índice n de la primera ocurrencia (sin ajustar) con fecha >= desde."""
    if plan.fecha_inicio >= desde:
        return 0
    unidad, paso = PASO_FRECUENCIA[plan.frecuencia]
    if unidad == 'dias':
        dias = (desde - plan.fecha_inicio).days
        n = dias // paso
    else:
        meses = (desde.year - plan.fecha_inicio.year) * 12 + desde.month - plan.fecha_inicio.month
        n = max(meses // paso - 1, 0)
    while fecha_ocurrencia(plan, n, ajustar=False) < desde:
        n += 1
    return n


def tecnico_para(plan):
    """Técnico del plan o, si no tiene, el asignado a la tienda en esa especialidad."""
    if plan.tecnico_id:
        return plan.tecnico
    asignacion = (
        AsignacionTecnico.objects
        .filter(tienda=plan.tienda, especialidad=plan.especialidad, activo=True, tecnico__activo=True)
        .select_related('tecnico')
        .order_by('id')
        .first()
    )
    return asignacion.tecnico if asignacion else None


# ─────────────────────────────────────────────────────────────────────────────
# Generación
# ─────────────────────────────────────────────────────────────────────────────

def generar_ordenes_plan(plan, hasta, hoy=None):
    """Crea las órdenes del plan entre hoy y `hasta`. Devuelve cuántas creó."""
    hoy = hoy or timezone.localdate()
    if not plan.activo:
        return 0

    # Se continúa después de la última ocurrencia ya generada (nunca se
    # rellenan fechas pasadas: eso solo crearía vencidas artificiales).
    ultima = (
        plan.ordenes.filter(reemplazada=False)
        .order_by('-fecha_original').values_list('fecha_original', flat=True).first()
    )
    desde = hoy if ultima is None else max(hoy, ultima + timedelta(days=1))
    n = _primera_ocurrencia_desde(plan, desde)

    # Bloquea el plan: dos generaciones simultáneas no duplican fechas ni gastan tickets.
    PlanMantenimiento.objects.select_for_update().filter(pk=plan.pk).first()
    tecnico = tecnico_para(plan)
    nuevas = []
    for _ in range(_MAX_OCURRENCIAS_POR_CORRIDA):
        original = fecha_ocurrencia(plan, n, ajustar=False)
        if original > hasta:
            break
        programada = fecha_ocurrencia(plan, n)
        nuevas.append(OrdenPreventiva(
            plan=plan,
            rack_id=plan.rack_id,
            planta_id=plan.planta_id,
            tienda_id=plan.tienda.id,
            tecnico=tecnico,
            programada_por_id=plan.creado_por_id,
            fecha_original=original,
            fecha_programada=programada,
            tolerancia_dias=plan.tolerancia_dias,
            fecha_limite=programada + timedelta(days=plan.tolerancia_dias),
        ))
        n += 1

    # Tickets MP-T en orden cronológico.
    for orden, ticket in zip(nuevas, reservar_tickets(len(nuevas))):
        orden.ticket = ticket
    OrdenPreventiva.objects.bulk_create(nuevas)
    return len(nuevas)


def generar_ordenes(dias=HORIZONTE_DIAS_DEFECTO, hoy=None, planes=None):
    """Genera la programación de todos los planes activos hasta hoy + `dias`."""
    hoy = hoy or timezone.localdate()
    hasta = hoy + timedelta(days=dias)
    planes = planes if planes is not None else PlanMantenimiento.objects.filter(activo=True)
    planes = planes.select_related('rack__tienda', 'planta__tienda', 'tecnico')
    total = 0
    for plan in planes:
        with transaction.atomic():
            total += generar_ordenes_plan(plan, hasta, hoy=hoy)
    return total


# ─────────────────────────────────────────────────────────────────────────────
# Programación por el supervisor
# ─────────────────────────────────────────────────────────────────────────────

def _equipo_kwargs(equipo):
    if isinstance(equipo, Rack):
        return {'rack': equipo, 'planta': None}
    if isinstance(equipo, PlantaElectrica):
        return {'rack': None, 'planta': equipo}
    raise ValueError('Equipo no válido.')


@transaction.atomic
def crear_plan(equipo, usuario, dias=HORIZONTE_DIAS_DEFECTO, **datos):
    """Crea un plan recurrente y programa de inmediato sus órdenes (con ticket)."""
    plan = PlanMantenimiento(creado_por=usuario, **_equipo_kwargs(equipo), **datos)
    plan.full_clean()
    plan.save()
    hoy = timezone.localdate()
    creadas = generar_ordenes_plan(plan, max(hoy, plan.fecha_inicio) + timedelta(days=dias), hoy=hoy)
    return plan, creadas


def _dias_habiles(desde, cantidad):
    dias, d = [], desde
    while len(dias) < cantidad:
        if d.weekday() < 5:
            dias.append(d)
        d += timedelta(days=1)
    return dias


def equipos_sin_plan(tipo='todos', zona=None, tienda=None):
    """Equipos activos sin plan activo, filtrados por zona/tienda."""
    def filtrar(qs):
        qs = qs.filter(activo=True).exclude(planes__activo=True).select_related('tienda')
        if zona:
            qs = qs.filter(tienda__zona=zona)
        if tienda:
            qs = qs.filter(tienda=tienda)
        return list(qs.order_by('tienda__nombre', 'id_qr'))
    racks = filtrar(Rack.objects.all()) if tipo in ('todos', 'racks') else []
    plantas = filtrar(PlantaElectrica.objects.all()) if tipo in ('todos', 'plantas') else []
    return racks + plantas


@transaction.atomic
def programacion_masiva(usuario, equipos, frecuencia, fecha_inicio, dias_reparto=20,
                        tecnico=None, tolerancia_dias=3, dias=HORIZONTE_DIAS_DEFECTO):
    """Crea un plan para cada equipo. Las tiendas se reparten entre `dias_reparto`
    días hábiles; los equipos de una misma tienda caen el mismo día (una sola visita)."""
    slots = _dias_habiles(fecha_inicio, max(dias_reparto, 1))
    dia_por_tienda = {}
    planes = 0
    ordenes = 0
    for equipo in equipos:
        if equipo.tienda_id not in dia_por_tienda:
            dia_por_tienda[equipo.tienda_id] = slots[len(dia_por_tienda) % len(slots)]
        _, n = crear_plan(
            equipo, usuario, dias=dias,
            frecuencia=frecuencia,
            fecha_inicio=dia_por_tienda[equipo.tienda_id],
            tecnico=tecnico,
            tolerancia_dias=tolerancia_dias,
        )
        planes += 1
        ordenes += n
    return planes, ordenes


def crear_orden_puntual(equipo, fecha, usuario, tecnico=None, tolerancia_dias=3, notas=''):
    """Preventivo de una sola vez (sin plan recurrente)."""
    kwargs = _equipo_kwargs(equipo)
    if tecnico is None:
        especialidad = Especialidad.RACKS if kwargs['rack'] else Especialidad.PLANTAS
        asignacion = (
            AsignacionTecnico.objects
            .filter(tienda=equipo.tienda, especialidad=especialidad, activo=True, tecnico__activo=True)
            .select_related('tecnico').order_by('id').first()
        )
        tecnico = asignacion.tecnico if asignacion else None
    orden = OrdenPreventiva(
        **kwargs,
        tienda=equipo.tienda,
        tecnico=tecnico,
        programada_por=usuario,
        fecha_original=fecha,
        fecha_programada=fecha,
        tolerancia_dias=tolerancia_dias,
    )
    if notas:
        _nota(orden, f'Programada: {notas}', usuario)
    orden.save()
    return orden


@transaction.atomic
def replanificar(plan, dias=HORIZONTE_DIAS_DEFECTO, hoy=None):
    """Tras cambiar frecuencia/fecha de inicio/técnico: cancela las órdenes
    futuras aún no tocadas y las vuelve a generar. No se borran para que el
    consecutivo MP-T nunca tenga huecos sin explicación."""
    hoy = hoy or timezone.localdate()
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    for orden in plan.ordenes.filter(
        estado=EstadoOrden.PROGRAMADA,
        fecha_programada__gte=hoy,
        veces_reprogramada=0,
        registro_rack__isnull=True,
        registro_planta__isnull=True,
    ):
        orden.estado = EstadoOrden.CANCELADA
        orden.reemplazada = True
        orden.notas = f'{orden.notas}\n[{marca} · sistema] Cancelada por cambio en el plan.'.strip()
        orden.save()
    if not plan.activo:
        return 0
    return generar_ordenes_plan(plan, hoy + timedelta(days=dias), hoy=hoy)


# ─────────────────────────────────────────────────────────────────────────────
# Vinculación con la ejecución en campo
# ─────────────────────────────────────────────────────────────────────────────

def _orden_pendiente(filtro_equipo, hoy):
    """La orden abierta más antigua del equipo que ya está en ventana
    (programada como máximo `tolerancia` días en el futuro → se permite adelantar)."""
    candidatas = (
        OrdenPreventiva.objects
        .filter(estado=EstadoOrden.PROGRAMADA, **filtro_equipo)
        .order_by('fecha_programada')
    )
    for orden in candidatas[:5]:
        if orden.fecha_programada - timedelta(days=orden.tolerancia_dias) <= hoy:
            return orden
        break  # ordenadas por fecha: si la primera no está en ventana, ninguna lo está
    return None


def vincular_inicio_rack(registro):
    """Al iniciar un PREVENTIVO en un rack, marca su orden como en ejecución."""
    if registro.tipo_actividad != TipoActividad.PREVENTIVO:
        return None
    hoy = timezone.localdate(registro.hora_inicio)
    with transaction.atomic():
        orden = _orden_pendiente({'rack': registro.rack}, hoy)
        if not orden:
            return None
        orden.estado = EstadoOrden.EN_EJECUCION
        orden.registro_rack = registro
        orden.iniciada_en = registro.hora_inicio
        if orden.tecnico_id is None:
            orden.tecnico = registro.tecnico
        orden.save()
    return orden


def vincular_cierre_rack(registro):
    """Al cerrar el registro, completa la orden enlazada (o la busca si el
    registro se inició antes de existir la programación)."""
    orden = OrdenPreventiva.objects.filter(registro_rack=registro).first()
    if orden is None:
        orden = vincular_inicio_rack(registro)
    if orden is None:
        return None
    orden.estado = EstadoOrden.COMPLETADA
    orden.completada_en = registro.hora_fin or timezone.now()
    orden.save()
    return orden


def vincular_inicio_planta(registro):
    """Las revisiones de planta siempre son preventivas."""
    hoy = timezone.localdate(registro.hora_inicio) if registro.hora_inicio else timezone.localdate()
    with transaction.atomic():
        orden = _orden_pendiente({'planta': registro.planta}, hoy)
        if not orden:
            return None
        orden.estado = EstadoOrden.EN_EJECUCION
        orden.registro_planta = registro
        orden.iniciada_en = registro.hora_inicio or timezone.now()
        if orden.tecnico_id is None:
            orden.tecnico = registro.tecnico
        orden.save()
    return orden


def vincular_cierre_planta(registro):
    orden = OrdenPreventiva.objects.filter(registro_planta=registro).first()
    if orden is None:
        orden = vincular_inicio_planta(registro)
    if orden is None:
        return None
    orden.estado = EstadoOrden.COMPLETADA
    orden.completada_en = registro.hora_fin or timezone.now()
    orden.save()
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Acciones del supervisor
# ─────────────────────────────────────────────────────────────────────────────

def _nota(orden, texto, usuario):
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    autor = (usuario.get_full_name() or usuario.username) if usuario else 'sistema'
    linea = f'[{marca} · {autor}] {texto}'
    orden.notas = f'{orden.notas}\n{linea}'.strip()


def reprogramar(orden, nueva_fecha, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('Solo se pueden reprogramar órdenes abiertas.')
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la reprogramación.')
    anterior = orden.fecha_programada
    orden.fecha_programada = nueva_fecha
    orden.veces_reprogramada += 1
    _nota(orden, f'Reprogramada {anterior:%d/%m/%Y} → {nueva_fecha:%d/%m/%Y}: {motivo.strip()}', usuario)
    orden.save()
    return orden


def cancelar(orden, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('La orden ya está cerrada.')
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la cancelación.')
    orden.estado = EstadoOrden.CANCELADA
    _nota(orden, f'Cancelada: {motivo.strip()}', usuario)
    orden.save()
    return orden


def asignar_tecnico(orden, tecnico, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('Solo se puede reasignar una orden abierta.')
    orden.tecnico = tecnico
    _nota(orden, f'Asignada a {tecnico}', usuario)
    orden.save()
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Métricas
# ─────────────────────────────────────────────────────────────────────────────

def metricas(ordenes, hoy=None):
    """KPIs de un conjunto de órdenes (normalmente las de un mes).

    - cumplimiento: completadas / órdenes ya exigibles (fecha_limite < hoy o completadas).
    - puntualidad: completadas a tiempo / completadas.
    """
    hoy = hoy or timezone.localdate()
    ordenes = list(ordenes)
    activas = [o for o in ordenes if o.estado != EstadoOrden.CANCELADA]
    completadas = [o for o in activas if o.estado == EstadoOrden.COMPLETADA]
    vencidas = [o for o in activas if o.esta_vencida(hoy)]
    exigibles = [o for o in activas if o.estado == EstadoOrden.COMPLETADA or o.fecha_limite < hoy]
    a_tiempo = [o for o in completadas if o.a_tiempo]
    return {
        'total': len(activas),
        'completadas': len(completadas),
        'en_ejecucion': sum(1 for o in activas if o.estado == EstadoOrden.EN_EJECUCION),
        'pendientes': sum(1 for o in activas if o.estado in ESTADOS_ABIERTOS and not o.esta_vencida(hoy)),
        'vencidas': len(vencidas),
        'canceladas': len(ordenes) - len(activas),
        'cumplimiento': round(len(completadas) / len(exigibles) * 100, 1) if exigibles else None,
        'puntualidad': round(len(a_tiempo) / len(completadas) * 100, 1) if completadas else None,
    }
