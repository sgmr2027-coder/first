"""
Lógica de negocio de la programación de preventivos.

Puntos de entrada principales:
- generar_ordenes(): crea las ocurrencias futuras de todos los planes activos
  (idempotente; se puede correr a diario por cron o desde el calendario).
- vincular_inicio_* / vincular_cierre_*: enganchan la ejecución en campo
  (escáner → check-in → cierre) con la orden programada.
- reprogramar() / cancelar() / asignar_tecnico(): acciones del coordinador.
- definir_frecuencia(): regla del jefe (frecuencia obligatoria por tipo de equipo).
- metricas() / cumplimiento_por(): KPIs de cumplimiento.

Toda acción deja un EventoProgramacion: la línea de tiempo es la fuente de
verdad de quién programó, reasignó, reprogramó o canceló cada ticket.
"""
import calendar
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from inventory.models import SIN_AIRES, AireAcondicionado, AsignacionTecnico, Especialidad, PlantaElectrica, Rack
from operations.models import TipoActividad
from users.zonas import ids_de_zona, limitar_a_zonas, zonas_visibles

from .models import (
    ESTADOS_ABIERTOS,
    PASO_FRECUENCIA,
    EstadoOrden,
    EventoProgramacion,
    Frecuencia,
    OrdenPreventiva,
    PlanMantenimiento,
    PoliticaFrecuencia,
    TipoEquipo,
    TipoEvento,
    filtro_equipo,
    filtro_tipo,
    reservar_tickets,
    tipo_de,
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
    elif unidad == 'medio_mes':
        # Exactamente 2 por mes calendario: el día de inicio y 15 días después
        # (sin salirse del mes: si no cabe, el último día del mes).
        fecha = _sumar_meses(plan.fecha_inicio, n // 2)
        if n % 2:
            ultimo = calendar.monthrange(fecha.year, fecha.month)[1]
            fecha = fecha.replace(day=min(fecha.day + 15, ultimo))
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
    elif unidad == 'medio_mes':
        meses = (desde.year - plan.fecha_inicio.year) * 12 + desde.month - plan.fecha_inicio.month
        n = max(meses * 2 - 2, 0)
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
# Línea de tiempo
# ─────────────────────────────────────────────────────────────────────────────

def _nombre(usuario):
    return usuario.nombre_visible if usuario else 'Sistema'


def registrar_evento(tipo, usuario=None, orden=None, plan=None, detalle='', datos=None, momento=None):
    """Agrega una entrada inmutable a la línea de tiempo."""
    referencia = orden or plan
    return EventoProgramacion.objects.create(
        tipo=tipo,
        usuario=usuario if getattr(usuario, 'pk', None) else None,
        orden=orden,
        plan=plan if plan is not None else getattr(orden, 'plan', None),
        tipo_equipo=tipo_de(referencia) if referencia is not None else datos.get('tipo_equipo', '') if datos else '',
        detalle=detalle[:300],
        datos=datos or {},
        momento=momento or timezone.now(),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Frecuencia obligatoria (regla del jefe)
# ─────────────────────────────────────────────────────────────────────────────

def frecuencia_obligatoria(tipo):
    """Frecuencia exigida para 'rack', 'unidad' o 'planta', o None si el jefe no la ha definido."""
    return PoliticaFrecuencia.objects.filter(tipo_equipo=tipo).values_list('frecuencia', flat=True).first()


_LOS_TIPOS = {'rack': 'los racks', 'unidad': 'las unidades 1 a 1', 'planta': 'las plantas eléctricas',
              'aire': 'los aires acondicionados'}


def especialidad_de(equipo):
    if isinstance(equipo, Rack):
        return Especialidad.RACKS
    return Especialidad.AIRES if isinstance(equipo, AireAcondicionado) else Especialidad.PLANTAS


def aire_inactivo(equipo_o_plan):
    """¿Es un aire (o su plan/orden) de una tienda cuya zona no tiene aires activos?"""
    if isinstance(equipo_o_plan, AireAcondicionado):
        return not equipo_o_plan.tienda.aires_activo
    if getattr(equipo_o_plan, 'aire_id', None):
        return not equipo_o_plan.aire.tienda.aires_activo
    return False


def _exigir_aires_activos(equipo):
    if aire_inactivo(equipo):
        raise ValidationError(SIN_AIRES)


def validar_frecuencia(equipo, frecuencia):
    """Lanza ValidationError si `frecuencia` no es la que el jefe definió para ese tipo de equipo."""
    exigida = frecuencia_obligatoria(tipo_de(equipo))
    if exigida and frecuencia != exigida:
        etiqueta = Frecuencia(exigida).label.lower()
        raise ValidationError(
            f'El jefe definió que {_LOS_TIPOS[tipo_de(equipo)]} se programan con frecuencia {etiqueta}. '
            'No se puede programar con otra frecuencia.'
        )


@transaction.atomic
def definir_frecuencia(tipo, frecuencia, usuario, ajustar_planes=False):
    """Fija la frecuencia obligatoria de un tipo de equipo. Si `ajustar_planes`,
    los planes activos de ese tipo con otra frecuencia se cambian y se replanifican.
    Devuelve cuántos planes se ajustaron."""
    politica = PoliticaFrecuencia.objects.select_for_update().filter(tipo_equipo=tipo).first()
    anterior = politica.frecuencia if politica else None
    if politica is None:
        politica = PoliticaFrecuencia(tipo_equipo=tipo)
    politica.frecuencia = frecuencia
    politica.actualizada_por = usuario
    politica.save()
    if anterior != frecuencia:
        registrar_evento(
            TipoEvento.FRECUENCIA_DEFINIDA, usuario,
            detalle=f'{politica.get_tipo_equipo_display()}: '
                    f'{Frecuencia(anterior).label if anterior else "sin regla"} → {Frecuencia(frecuencia).label}',
            datos={'tipo_equipo': tipo, 'antes': anterior, 'despues': frecuencia},
        )
    ajustados = 0
    if ajustar_planes:
        planes = (PlanMantenimiento.objects.filter(activo=True, **filtro_tipo(tipo))
                  .exclude(frecuencia=frecuencia)
                  .select_related('rack__tienda', 'planta__tienda', 'aire__tienda__zona', 'tecnico'))
        for plan in planes:
            antes = plan.frecuencia
            plan.frecuencia = frecuencia
            plan.save(update_fields=['frecuencia'])
            registrar_evento(
                TipoEvento.PLAN_MODIFICADO, usuario, plan=plan,
                detalle=f'Frecuencia {Frecuencia(antes).label} → {Frecuencia(frecuencia).label} (regla del jefe)',
                datos={'frecuencia': [antes, frecuencia]},
            )
            replanificar(plan, usuario=usuario)
            ajustados += 1
    return ajustados


def planes_fuera_de_regla():
    """Planes activos cuya frecuencia no coincide con la regla vigente de su tipo."""
    reglas = dict(PoliticaFrecuencia.objects.values_list('tipo_equipo', 'frecuencia'))
    qs = PlanMantenimiento.objects.none()
    for tipo in TipoEquipo.values:
        if tipo in reglas:
            qs = qs | (PlanMantenimiento.objects.filter(activo=True, **filtro_tipo(tipo))
                       .exclude(frecuencia=reglas[tipo]))
    return qs


def tecnico_asignado(equipo):
    """Técnico asignado a la tienda del equipo para su especialidad (sugerencia)."""
    asignacion = (
        AsignacionTecnico.objects
        .filter(tienda=equipo.tienda, especialidad=especialidad_de(equipo), activo=True, tecnico__activo=True)
        .select_related('tecnico').order_by('id').first()
    )
    return asignacion.tecnico if asignacion else None


# ─────────────────────────────────────────────────────────────────────────────
# Generación
# ─────────────────────────────────────────────────────────────────────────────

def bloqueo_plan(pk):
    """Consulta que bloquea solo la fila del plan. Sin orden por tienda: el orden por
    defecto del plan une tablas opcionales (LEFT JOIN) y PostgreSQL no permite
    FOR UPDATE sobre ellas."""
    return PlanMantenimiento.objects.select_for_update().filter(pk=pk).order_by('pk')


def generar_ordenes_plan(plan, hasta, hoy=None):
    """Crea las órdenes del plan entre hoy y `hasta`. Devuelve cuántas creó."""
    hoy = hoy or timezone.localdate()
    if not plan.activo or aire_inactivo(plan):
        return 0

    # Se continúa después de la última ocurrencia ya generada (nunca se
    # rellenan fechas pasadas: eso solo crearía vencidas artificiales).
    ultima = (
        plan.ordenes.filter(reemplazada=False)
        .order_by('-fecha_original').values_list('fecha_original', flat=True).first()
    )
    desde = hoy if ultima is None else max(hoy, ultima + timedelta(days=1))
    # Bloquea el plan: dos generaciones simultáneas no duplican fechas ni gastan tickets.
    bloqueo_plan(plan.pk).first()
    return _guardar_ordenes(_ordenes_nuevas(plan, desde, hasta, tecnico_para(plan)))


def _ordenes_nuevas(plan, desde, hasta, tecnico):
    """Órdenes (sin guardar) del plan con fecha original entre `desde` y `hasta`."""
    n = _primera_ocurrencia_desde(plan, desde)
    tienda_id = plan.equipo.tienda_id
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
            aire_id=plan.aire_id,
            tienda_id=tienda_id,
            tecnico=tecnico,
            programada_por_id=plan.creado_por_id,
            fecha_original=original,
            fecha_programada=programada,
            tolerancia_dias=plan.tolerancia_dias,
            fecha_limite=programada + timedelta(days=plan.tolerancia_dias),
        ))
        n += 1
    return nuevas


def _guardar_ordenes(nuevas):
    """Da ticket MP-T (en orden cronológico), guarda las órdenes y registra en la
    línea de tiempo que quedaron programadas. Pocas consultas aunque sean miles."""
    if not nuevas:
        return 0
    nuevas.sort(key=lambda o: (o.fecha_programada, o.plan_id or 0))
    for orden, ticket in zip(nuevas, reservar_tickets(len(nuevas))):
        orden.ticket = ticket
    OrdenPreventiva.objects.bulk_create(nuevas, batch_size=500)
    # bulk_create no devuelve pk en todos los motores: se releen por ticket.
    tickets = [o.ticket for o in nuevas]
    ahora = timezone.now()
    eventos = []
    for k in range(0, len(tickets), 900):
        for o in (OrdenPreventiva.objects.filter(ticket__in=tickets[k:k + 900])
                  .select_related('tecnico', 'plan__rack')):
            eventos.append(EventoProgramacion(
                tipo=TipoEvento.PROGRAMADA, momento=ahora, usuario_id=o.plan.creado_por_id, orden=o, plan=o.plan,
                tipo_equipo=tipo_de(o.plan),
                detalle=f'Programado para el {o.fecha_programada:%d/%m/%Y} · técnico {o.tecnico or "sin asignar"} '
                        f'(plan {o.plan.get_frecuencia_display().lower()})',
                datos={'fecha': o.fecha_programada.isoformat(), 'tecnico': o.tecnico_id},
            ))
    EventoProgramacion.objects.bulk_create(eventos, batch_size=500)
    return len(nuevas)


def generar_ordenes(dias=HORIZONTE_DIAS_DEFECTO, hoy=None, planes=None):
    """Genera la programación de todos los planes activos hasta hoy + `dias`."""
    hoy = hoy or timezone.localdate()
    hasta = hoy + timedelta(days=dias)
    planes = planes if planes is not None else PlanMantenimiento.objects.filter(activo=True)
    planes = planes.select_related('rack__tienda', 'planta__tienda', 'aire__tienda__zona', 'tecnico')
    total = 0
    for plan in planes:
        with transaction.atomic():
            total += generar_ordenes_plan(plan, hasta, hoy=hoy)
    return total


# ─────────────────────────────────────────────────────────────────────────────
# Programación por el coordinador
# ─────────────────────────────────────────────────────────────────────────────

def _equipo_kwargs(equipo):
    if not isinstance(equipo, (Rack, PlantaElectrica, AireAcondicionado)):
        raise ValueError('Equipo no válido.')
    return {'rack': None, 'planta': None, 'aire': None, **filtro_equipo(equipo)}


@transaction.atomic
def crear_plan(equipo, usuario, dias=HORIZONTE_DIAS_DEFECTO, **datos):
    """Crea un plan recurrente y programa de inmediato sus órdenes (con ticket).
    Respeta la frecuencia obligatoria que definió el jefe."""
    _exigir_aires_activos(equipo)
    plan = PlanMantenimiento(creado_por=usuario, **_equipo_kwargs(equipo), **datos)
    validar_frecuencia(equipo, plan.frecuencia)
    plan.full_clean()
    plan.save()
    registrar_evento(
        TipoEvento.PLAN_CREADO, usuario, plan=plan,
        detalle=f'Plan {plan.get_frecuencia_display().lower()} desde el {plan.fecha_inicio:%d/%m/%Y} · '
                f'técnico {plan.tecnico or "según asignación de la tienda"}',
        datos={'frecuencia': plan.frecuencia, 'fecha_inicio': plan.fecha_inicio.isoformat(), 'tecnico': plan.tecnico_id},
    )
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


def equipos_sin_plan(tipo='todos', zona=None, tienda=None, usuario=None):
    """Equipos activos sin plan activo, filtrados por zona/tienda. Con `usuario`,
    solo los de las zonas que puede ver."""
    def filtrar(qs):
        qs = qs.filter(activo=True).exclude(planes__activo=True).select_related('tienda__zona')
        if usuario is not None:
            qs = limitar_a_zonas(qs, usuario)
        if zona:
            qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona.pk))
        if tienda:
            qs = qs.filter(tienda=tienda)
        return list(qs.order_by('tienda__nombre', 'id_qr'))
    aires = (filtrar(AireAcondicionado.objects.filter(tienda__zona__aires_activo=True)
                     .select_related('tienda__zona'))
             if tipo in ('todos', 'aires') else [])
    racks = filtrar(Rack.objects.filter(clase=Rack.Clase.RACK)) if tipo in ('todos', 'racks') else []
    unidades = filtrar(Rack.objects.filter(clase=Rack.Clase.UNIDAD)) if tipo in ('todos', 'unidades') else []
    plantas = filtrar(PlantaElectrica.objects.all()) if tipo in ('todos', 'plantas') else []
    return racks + unidades + plantas + aires


@transaction.atomic
def programacion_masiva(usuario, equipos, frecuencia, fecha_inicio, dias_reparto=20,
                        tecnico=None, tolerancia_dias=3, dias=HORIZONTE_DIAS_DEFECTO, fecha_fija=False):
    """Crea un plan para cada equipo. Las tiendas se reparten entre `dias_reparto`
    días hábiles; los equipos de una misma tienda caen el mismo día (una sola visita).
    `tecnico=None` usa el técnico asignado a cada tienda (todos deben tenerlo).
    `fecha_fija` pone todo exactamente en `fecha_inicio`, aunque no sea día hábil."""
    # Todo por lotes: crear los planes uno a uno hacía ~26 consultas por equipo y, con
    # cientos de equipos, la petición superaba el límite del servidor (error 502).
    # Frecuencia: la indicada o, si es None, la regla del jefe de cada tipo de equipo.
    frecuencias = {}
    for equipo in equipos:
        _exigir_aires_activos(equipo)
        tipo = tipo_de(equipo)
        if tipo not in frecuencias:
            frecuencias[tipo] = frecuencia or frecuencia_obligatoria(tipo)
            if not frecuencias[tipo]:
                raise ValidationError(
                    f'El jefe aún no definió la frecuencia de {_LOS_TIPOS[tipo]}: elige una frecuencia.'
                )
            validar_frecuencia(equipo, frecuencias[tipo])
    # El coordinador decide: un técnico para todo el bloque, o el asignado a cada tienda.
    if tecnico is None:
        asignados = {}
        for a in (AsignacionTecnico.objects
                  .filter(tienda_id__in={e.tienda_id for e in equipos}, activo=True, tecnico__activo=True)
                  .select_related('tecnico').order_by('id')):
            asignados.setdefault((a.tienda_id, a.especialidad), a.tecnico)
        sin_tecnico = [f'{e.tienda.nombre} ({e.id_qr})' for e in equipos
                       if (e.tienda_id, especialidad_de(e)) not in asignados]
        if sin_tecnico:
            raise ValidationError(
                'Estas tiendas no tienen técnico asignado para ese tipo de equipo: '
                + ', '.join(sin_tecnico[:8]) + ('…' if len(sin_tecnico) > 8 else '')
                + '. Elige un técnico para el bloque o asígnalos primero.'
            )
    slots = [fecha_inicio] if fecha_fija else _dias_habiles(fecha_inicio, max(dias_reparto, 1))
    dia_por_tienda = {}
    planes = []
    for equipo in equipos:
        if equipo.tienda_id not in dia_por_tienda:
            dia_por_tienda[equipo.tienda_id] = slots[len(dia_por_tienda) % len(slots)]
        planes.append(PlanMantenimiento(
            creado_por=usuario, **_equipo_kwargs(equipo),
            frecuencia=frecuencias[tipo_de(equipo)],
            fecha_inicio=dia_por_tienda[equipo.tienda_id],
            tecnico=tecnico or asignados[equipo.tienda_id, especialidad_de(equipo)],
            tolerancia_dias=tolerancia_dias,
        ))
    PlanMantenimiento.objects.bulk_create(planes, batch_size=500)
    ahora = timezone.now()
    EventoProgramacion.objects.bulk_create([
        EventoProgramacion(
            tipo=TipoEvento.PLAN_CREADO, momento=ahora, usuario=usuario, plan=p, tipo_equipo=tipo_de(p),
            detalle=f'Plan {p.get_frecuencia_display().lower()} desde el {p.fecha_inicio:%d/%m/%Y} · técnico {p.tecnico}',
            datos={'frecuencia': p.frecuencia, 'fecha_inicio': p.fecha_inicio.isoformat(), 'tecnico': p.tecnico_id},
        )
        for p in planes
    ], batch_size=500)
    hoy = timezone.localdate()
    nuevas = []
    for p in planes:
        nuevas += _ordenes_nuevas(p, hoy, max(hoy, p.fecha_inicio) + timedelta(days=dias), p.tecnico)
    return len(planes), _guardar_ordenes(nuevas)


@transaction.atomic
def crear_orden_puntual(equipo, fecha, usuario, tecnico=None, tolerancia_dias=3, notas=''):
    """Preventivo de una sola vez (sin plan recurrente)."""
    _exigir_aires_activos(equipo)
    kwargs = _equipo_kwargs(equipo)
    if tecnico is None:
        tecnico = tecnico_asignado(equipo)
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
    registrar_evento(
        TipoEvento.PROGRAMADA, usuario, orden=orden,
        detalle=f'Preventivo puntual para el {fecha:%d/%m/%Y} · técnico {tecnico or "sin asignar"}'
                + (f' · {notas}' if notas else ''),
        datos={'fecha': fecha.isoformat(), 'tecnico': getattr(tecnico, 'pk', None)},
    )
    return orden


@transaction.atomic
def replanificar(plan, dias=HORIZONTE_DIAS_DEFECTO, hoy=None, usuario=None):
    """Tras cambiar frecuencia/fecha de inicio/técnico: cancela las órdenes
    futuras aún no tocadas y las vuelve a generar. No se borran para que el
    consecutivo MP-T nunca tenga huecos sin explicación."""
    hoy = hoy or timezone.localdate()
    # Zona desactivada: no se cancela ni se crea nada (salvo que se esté pausando el plan).
    if plan.activo and aire_inactivo(plan):
        return 0
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    for orden in plan.ordenes.filter(
        estado=EstadoOrden.PROGRAMADA,
        fecha_programada__gte=hoy,
        veces_reprogramada=0,
        registro_rack__isnull=True,
        registro_planta__isnull=True,
        visita_aires__isnull=True,
    ).select_related('rack'):
        orden.estado = EstadoOrden.CANCELADA
        orden.reemplazada = True
        orden.notas = f'{orden.notas}\n[{marca} · {_nombre(usuario)}] Cancelada por cambio en el plan.'.strip()
        orden.save()
        registrar_evento(TipoEvento.REEMPLAZADA, usuario, orden=orden,
                         detalle='Cancelado: el plan cambió y se reprogramó con un ticket nuevo.')
    if not plan.activo:
        return 0
    return generar_ordenes_plan(plan, hoy + timedelta(days=dias), hoy=hoy)


@transaction.atomic
def cambiar_tecnico_plan(plan, tecnico, usuario=None, hoy=None):
    """Cambia el técnico del plan y de sus preventivos futuros aún sin iniciar.
    Los tickets se conservan (no se replanifica). Devuelve cuántos reasignó."""
    hoy = hoy or timezone.localdate()
    anterior = plan.tecnico
    plan.tecnico = tecnico
    plan.save(update_fields=['tecnico'])
    registrar_evento(
        TipoEvento.PLAN_MODIFICADO, usuario, plan=plan,
        detalle=f'Técnico del plan: {anterior or "sin asignar"} → {tecnico or "según asignación"}',
        datos={'tecnico': [getattr(anterior, 'pk', None), getattr(tecnico, 'pk', None)]},
    )
    n = 0
    for orden in (plan.ordenes.filter(estado=EstadoOrden.PROGRAMADA, reemplazada=False, fecha_programada__gte=hoy)
                  .select_related('rack')):
        if orden.tecnico_id != getattr(tecnico, 'pk', None):
            asignar_tecnico(orden, tecnico, usuario, motivo='Cambio de técnico del plan')
            n += 1
    return n


def avisos_carga_externa(pares, usuario):
    """Avisos (no bloquean) cuando un técnico ya tiene preventivos en zonas que el
    coordinador no ve. `pares` = {(tecnico_id, fecha)}. No revela dónde ni cuáles."""
    ids = zonas_visibles(usuario)
    pares = {(t, f) for t, f in pares if t}
    if ids is None or not pares:
        return []
    filas = (OrdenPreventiva.objects
             .filter(tecnico_id__in={t for t, _ in pares}, fecha_programada__in={f for _, f in pares})
             .exclude(estado=EstadoOrden.CANCELADA)
             .exclude(tienda__zona_id__in=ids)
             .values('tecnico_id', 'fecha_programada', 'tecnico__first_name', 'tecnico__last_name',
                     'tecnico__nombre_completo', 'tecnico__username')
             .annotate(n=Count('id'))
             .order_by('tecnico_id', 'fecha_programada'))
    carga = {}  # técnico → [nombre, preventivos, días]
    for f in filas:
        if (f['tecnico_id'], f['fecha_programada']) not in pares:
            continue
        nombre = (f'{f["tecnico__first_name"]} {f["tecnico__last_name"]}'.strip()
                  or f['tecnico__nombre_completo'] or f['tecnico__username'])
        fila = carga.setdefault(f['tecnico_id'], [nombre, 0, 0])
        fila[1] += f['n']
        fila[2] += 1
    avisos = []
    for tecnico_id, (nombre, total, dias) in carga.items():
        cuantos = f'{total} preventivo{"s" if total != 1 else ""}'
        if sum(1 for t, _ in pares if t == tecnico_id) == 1:
            avisos.append(f'{nombre} ya tiene {cuantos} ese día.')
        else:
            avisos.append(f'{nombre} ya tiene {cuantos} en {dias} de los días programados.')
    return avisos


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


def solo_programado(hoy=None):
    """¿Ya rige la regla de 'solo preventivos programados'?"""
    from django.conf import settings
    hoy = hoy or timezone.localdate()
    desde = getattr(settings, 'PREVENTIVO_SOLO_PROGRAMADO_DESDE', None)
    return bool(desde) and hoy >= desde


def estado_preventivo(equipo, hoy=None):
    """Si el técnico puede iniciar hoy un preventivo en este equipo, y por qué."""
    hoy = hoy or timezone.localdate()
    filtro = filtro_equipo(equipo)
    orden = _orden_pendiente(filtro, hoy)
    proxima = None
    if orden is None:
        proxima = (OrdenPreventiva.objects.filter(estado=EstadoOrden.PROGRAMADA, fecha_programada__gt=hoy, **filtro)
                   .order_by('fecha_programada').first())
    exige = solo_programado(hoy)
    if orden:
        mensaje = f'Preventivo programado: {orden.ticket} ({orden.fecha_programada:%d/%m/%Y}).'
    elif exige:
        mensaje = ('Este equipo no tiene un preventivo programado para hoy. '
                   + (f'El próximo es {proxima.ticket} el {proxima.fecha_programada:%d/%m/%Y}.' if proxima
                      else 'Pide al coordinador que lo programe.'))
    else:
        from django.conf import settings
        mensaje = (f'Sin preventivo programado. Hasta el {settings.PREVENTIVO_SOLO_PROGRAMADO_DESDE:%d/%m/%Y} '
                   'se permite hacerlo igual; después solo se podrá según la programación.')
    return {'permitido': bool(orden) or not exige, 'orden': orden, 'proxima': proxima, 'exige': exige, 'mensaje': mensaje}


def estados_aires(aires, hoy=None):
    """Como estado_preventivo, pero para todos los aires de una tienda en dos consultas.
    Cada aire recibe `orden` (la que se puede ejecutar hoy), `proxima` y `permitido`."""
    hoy = hoy or timezone.localdate()
    exige = solo_programado(hoy)
    primeras = {}
    for orden in (OrdenPreventiva.objects
                  .filter(aire__in=[a.pk for a in aires], estado=EstadoOrden.PROGRAMADA)
                  .order_by('fecha_programada', 'pk')):
        primeras.setdefault(orden.aire_id, orden)
    for aire in aires:
        primera = primeras.get(aire.pk)
        en_ventana = primera and primera.fecha_programada - timedelta(days=primera.tolerancia_dias) <= hoy
        aire.orden = primera if en_ventana else None
        aire.proxima = None if en_ventana else primera
        aire.permitido = bool(aire.orden) or not exige
    return aires


def vincular_inicio_aires(visita, ordenes):
    """Marca en ejecución las órdenes de los aires que entran a la visita."""
    ids = [o.pk for o in ordenes]
    bloqueadas = OrdenPreventiva.objects.select_for_update().filter(pk__in=ids, estado=EstadoOrden.PROGRAMADA)
    for orden in bloqueadas.order_by('pk'):
        orden.estado = EstadoOrden.EN_EJECUCION
        orden.visita_aires = visita
        orden.iniciada_en = visita.hora_inicio
        if orden.tecnico_id is None:
            orden.tecnico = visita.tecnico
        orden.save()
        _evento_inicio(orden, visita)


def vincular_cierre_aires(visita, revisiones):
    """Al finalizar la visita: completa las órdenes de los aires revisados; las de los
    no revisados vuelven a programada con el motivo."""
    hoy = timezone.localdate(visita.hora_inicio)
    for revision in revisiones:
        orden = None
        if revision.orden_id:
            orden = (OrdenPreventiva.objects.select_for_update()
                     .filter(pk=revision.orden_id, visita_aires=visita).order_by('pk').first())
        if revision.revisado:
            if orden is None:  # se programó después de iniciar la visita
                orden = _orden_pendiente({'aire': revision.aire_id}, hoy)
                if orden is None:
                    continue
                orden.visita_aires = visita
                orden.iniciada_en = visita.hora_inicio
                revision.orden = orden
                revision.save(update_fields=['orden'])
            if orden.estado not in ESTADOS_ABIERTOS:
                continue
            if orden.tecnico_id is None:
                orden.tecnico = visita.tecnico
            orden.estado = EstadoOrden.COMPLETADA
            orden.completada_en = visita.hora_fin
            orden.save()
            _evento_cierre(orden, visita)
        elif orden is not None and orden.estado == EstadoOrden.EN_EJECUCION:
            orden.estado = EstadoOrden.PROGRAMADA
            orden.visita_aires = None
            orden.iniciada_en = None
            _nota(orden, f'No revisado en la visita: {revision.motivo}', visita.tecnico)
            orden.save()
            registrar_evento(
                TipoEvento.NO_REVISADA, visita.tecnico, orden=orden, detalle=revision.motivo,
                datos={'registro': visita.pk, 'motivo': revision.motivo},
            )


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
        _evento_inicio(orden, registro)
    return orden


def _evento_inicio(orden, registro):
    otro = orden.tecnico_id and registro.tecnico_id and orden.tecnico_id != registro.tecnico_id
    registrar_evento(
        TipoEvento.INICIADA, registro.tecnico, orden=orden, momento=orden.iniciada_en,
        detalle=f'Iniciado en campo por {registro.tecnico}'
                + (f' (estaba asignado a {orden.tecnico})' if otro else ''),
        datos={'registro': registro.pk},
    )


def _evento_cierre(orden, registro):
    registrar_evento(
        TipoEvento.COMPLETADA, registro.tecnico, orden=orden, momento=orden.completada_en,
        detalle='Completado ' + ('a tiempo' if orden.a_tiempo else f'fuera de plazo (límite {orden.fecha_limite:%d/%m/%Y})'),
        datos={'registro': registro.pk, 'a_tiempo': orden.a_tiempo},
    )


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
    _evento_cierre(orden, registro)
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
        _evento_inicio(orden, registro)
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
    _evento_cierre(orden, registro)
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Acciones del coordinador
# ─────────────────────────────────────────────────────────────────────────────

def _nota(orden, texto, usuario):
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    autor = _nombre(usuario)
    linea = f'[{marca} · {autor}] {texto}'
    orden.notas = f'{orden.notas}\n{linea}'.strip()


def reprogramar(orden, nueva_fecha, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('Solo se pueden reprogramar órdenes abiertas.')
    if aire_inactivo(orden):
        raise ValueError(SIN_AIRES)
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la reprogramación.')
    anterior = orden.fecha_programada
    orden.fecha_programada = nueva_fecha
    orden.veces_reprogramada += 1
    _nota(orden, f'Reprogramada {anterior:%d/%m/%Y} → {nueva_fecha:%d/%m/%Y}: {motivo.strip()}', usuario)
    orden.save()
    registrar_evento(
        TipoEvento.REPROGRAMADA, usuario, orden=orden,
        detalle=f'{anterior:%d/%m/%Y} → {nueva_fecha:%d/%m/%Y} · {motivo.strip()}',
        datos={'fecha': [anterior.isoformat(), nueva_fecha.isoformat()], 'motivo': motivo.strip()},
    )
    return orden


def cancelar(orden, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('La orden ya está cerrada.')
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la cancelación.')
    orden.estado = EstadoOrden.CANCELADA
    _nota(orden, f'Cancelada: {motivo.strip()}', usuario)
    orden.save()
    registrar_evento(TipoEvento.CANCELADA, usuario, orden=orden, detalle=motivo.strip(), datos={'motivo': motivo.strip()})
    return orden


def asignar_tecnico(orden, tecnico, usuario=None, motivo=''):
    """Cambia el técnico del preventivo; el ticket se conserva y el cambio queda en la línea de tiempo."""
    if not orden.esta_abierta:
        raise ValueError('Solo se puede reasignar una orden abierta.')
    anterior = orden.tecnico
    if anterior == tecnico:
        return orden
    orden.tecnico = tecnico
    texto = f'{anterior or "Sin asignar"} → {tecnico or "Sin asignar"}' + (f' · {motivo.strip()}' if motivo.strip() else '')
    _nota(orden, f'Técnico: {texto}', usuario)
    orden.save()
    registrar_evento(
        TipoEvento.TECNICO_CAMBIADO, usuario, orden=orden, detalle=texto,
        datos={'tecnico': [getattr(anterior, 'pk', None), getattr(tecnico, 'pk', None)], 'motivo': motivo.strip()},
    )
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


def _pct(a, b):
    return round(a / b * 100, 1) if b else None


def cumplimiento_por(ordenes, clave, etiqueta, hoy=None):
    """Agrupa órdenes por `clave(orden)` y calcula los KPIs de cada grupo,
    ordenado de peor a mejor cumplimiento (lo que necesita atención, primero)."""
    grupos = {}
    for o in ordenes:
        grupos.setdefault(clave(o), []).append(o)
    filas = []
    for k, lista in grupos.items():
        m = metricas(lista, hoy=hoy)
        if not m['total']:
            continue
        m['clave'] = k
        m['nombre'] = etiqueta(lista[0])
        m['avance'] = _pct(m['completadas'], m['total'])
        filas.append(m)
    filas.sort(key=lambda f: (f['cumplimiento'] is None, f['cumplimiento'] if f['cumplimiento'] is not None else 0, f['nombre']))
    return filas


def tendencia_mensual(base_qs, meses=6, hoy=None):
    """Cumplimiento y puntualidad de los últimos `meses` meses (incluye el actual)."""
    hoy = hoy or timezone.localdate()
    primero = _sumar_meses(hoy.replace(day=1), -(meses - 1))
    fin = _sumar_meses(hoy.replace(day=1), 1)
    # Una sola consulta para todos los meses, solo con los campos que usan las métricas.
    ordenes = (base_qs.filter(fecha_programada__gte=primero, fecha_programada__lt=fin)
               .select_related(None).prefetch_related(None)
               .only('id', 'estado', 'fecha_programada', 'fecha_limite', 'completada_en'))
    por_mes = {}
    for o in ordenes:
        por_mes.setdefault(o.fecha_programada.replace(day=1), []).append(o)
    salida = []
    for i in range(meses - 1, -1, -1):
        inicio = _sumar_meses(hoy.replace(day=1), -i)
        m = metricas(por_mes.get(inicio, []), hoy=hoy)
        m['mes'] = inicio
        salida.append(m)
    return salida
