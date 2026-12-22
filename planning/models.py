"""
Programación de mantenimientos preventivos.

- PlanMantenimiento: regla de recurrencia sobre UN equipo (rack, unidad 1 a 1, planta o aire).
- OrdenPreventiva: cada ocurrencia concreta del plan en el calendario.
  Se enlaza con el registro de campo (RegistroActividad / RegistroPlanta / VisitaAires)
  cuando el técnico ejecuta el preventivo, de modo que el cumplimiento se
  mide contra lo programado y no solo contra "lo que se hizo".
"""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from inventory.models import SIN_AIRES, AireAcondicionado, Especialidad, PlantaElectrica, Rack, RegistroPlanta, Tienda
from operations.models import RegistroActividad, VisitaAires


PREFIJO_TICKET = 'MP-T'
DIGITOS_TICKET = 6


class Consecutivo(models.Model):
    """Contador de tickets. Una fila por prefijo; se bloquea al asignar para que
    dos coordinadores programando a la vez nunca obtengan el mismo número."""
    prefijo = models.CharField(max_length=10, primary_key=True)
    ultimo = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = 'Consecutivo de tickets'
        verbose_name_plural = 'Consecutivos de tickets'

    def __str__(self):
        return f'{self.prefijo}: {self.ultimo}'


def formatear_ticket(numero, prefijo=PREFIJO_TICKET):
    return f'{prefijo}{numero:0{DIGITOS_TICKET}d}'


def reservar_tickets(cantidad, prefijo=PREFIJO_TICKET):
    """Reserva `cantidad` tickets consecutivos de forma atómica y los devuelve."""
    if cantidad <= 0:
        return []
    with transaction.atomic():
        Consecutivo.objects.get_or_create(prefijo=prefijo)
        contador = Consecutivo.objects.select_for_update().get(prefijo=prefijo)
        inicio = contador.ultimo + 1
        contador.ultimo += cantidad
        contador.save(update_fields=['ultimo'])
    return [formatear_ticket(n, prefijo) for n in range(inicio, inicio + cantidad)]


class Frecuencia(models.TextChoices):
    SEMANAL = 'semanal', 'Semanal'
    QUINCENAL = 'quincenal', 'Quincenal (cada 14 días)'
    DOS_POR_MES = 'dos_por_mes', 'Dos veces al mes'
    MENSUAL = 'mensual', 'Mensual'
    BIMESTRAL = 'bimestral', 'Bimestral'
    TRIMESTRAL = 'trimestral', 'Trimestral'
    SEMESTRAL = 'semestral', 'Semestral'
    ANUAL = 'anual', 'Anual'


# Paso de cada frecuencia: ('dias', n), ('meses', n) o ('medio_mes', 1)
PASO_FRECUENCIA = {
    Frecuencia.SEMANAL: ('dias', 7),
    Frecuencia.QUINCENAL: ('dias', 14),
    Frecuencia.DOS_POR_MES: ('medio_mes', 1),
    Frecuencia.MENSUAL: ('meses', 1),
    Frecuencia.BIMESTRAL: ('meses', 2),
    Frecuencia.TRIMESTRAL: ('meses', 3),
    Frecuencia.SEMESTRAL: ('meses', 6),
    Frecuencia.ANUAL: ('meses', 12),
}


class PlanMantenimiento(models.Model):
    """Regla de recurrencia de preventivo para un equipo."""

    rack = models.ForeignKey(
        Rack, on_delete=models.CASCADE, null=True, blank=True, related_name='planes'
    )
    planta = models.ForeignKey(
        PlantaElectrica, on_delete=models.CASCADE, null=True, blank=True, related_name='planes'
    )
    aire = models.ForeignKey(
        AireAcondicionado, on_delete=models.CASCADE, null=True, blank=True, related_name='planes'
    )
    frecuencia = models.CharField(max_length=12, choices=Frecuencia.choices, default=Frecuencia.MENSUAL)
    fecha_inicio = models.DateField(
        help_text='Fecha de la primera ocurrencia. Las siguientes se calculan desde aquí '
                  '(ej. inicio el 15 → todos los 15 del mes).'
    )
    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='planes_preventivo',
        help_text='Opcional. Si se deja vacío se usa el técnico asignado a la tienda '
                  '(Asignaciones de preventivos).'
    )
    duracion_estimada_min = models.PositiveSmallIntegerField(
        default=60, verbose_name='Duración estimada (min)'
    )
    tolerancia_dias = models.PositiveSmallIntegerField(
        default=3,
        help_text='Días de gracia después de la fecha programada antes de marcarse como vencida.'
    )
    evitar_domingos = models.BooleanField(
        default=True, help_text='Si la fecha cae domingo se programa el lunes siguiente.'
    )
    activo = models.BooleanField(default=True)
    notas = models.TextField(blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='planes_creados', verbose_name='Programado por'
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Plan de mantenimiento'
        verbose_name_plural = 'Planes de mantenimiento'
        ordering = ['rack__tienda__nombre', 'planta__tienda__nombre', 'aire__tienda__nombre']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(rack__isnull=False, planta__isnull=True, aire__isnull=True)
                    | Q(rack__isnull=True, planta__isnull=False, aire__isnull=True)
                    | Q(rack__isnull=True, planta__isnull=True, aire__isnull=False)
                ),
                name='plan_un_solo_equipo',
            ),
        ]

    def __str__(self):
        return f'{self.equipo} — {self.get_frecuencia_display()}'

    def clean(self):
        if sum(map(bool, (self.rack_id, self.planta_id, self.aire_id))) != 1:
            raise ValidationError('El plan debe tener exactamente un equipo: un rack, una unidad 1 a 1, '
                                  'una planta o un aire acondicionado.')
        if self.activo and self.aire_id and not self.aire.tienda.aires_activo:
            raise ValidationError(SIN_AIRES)
        # Regla del jefe (también aplica a ediciones desde el admin).
        if self.activo and self.frecuencia:
            tipo = tipo_de(self)
            exigida = PoliticaFrecuencia.objects.filter(tipo_equipo=tipo).values_list('frecuencia', flat=True).first()
            if exigida and exigida != self.frecuencia:
                raise ValidationError({'frecuencia': (
                    f'La frecuencia obligatoria para este tipo de equipo es {Frecuencia(exigida).label.lower()} '
                    '(definida por el jefe).'
                )})

    @property
    def equipo(self):
        return self.rack or self.planta or self.aire

    @property
    def tienda(self):
        return self.equipo.tienda

    @property
    def especialidad(self):
        # RACKS = refrigeración: racks y unidades 1 a 1 los atiende el mismo técnico.
        if self.rack_id:
            return Especialidad.RACKS
        return Especialidad.PLANTAS if self.planta_id else Especialidad.AIRES

    @property
    def icono(self):
        if self.rack_id:
            return self.rack.icono
        return PlantaElectrica.icono if self.planta_id else AireAcondicionado.icono


class EstadoOrden(models.TextChoices):
    PROGRAMADA = 'programada', 'Programada'
    EN_EJECUCION = 'en_ejecucion', 'En ejecución'
    COMPLETADA = 'completada', 'Completada'
    CANCELADA = 'cancelada', 'Cancelada'


ESTADOS_ABIERTOS = (EstadoOrden.PROGRAMADA, EstadoOrden.EN_EJECUCION)


class OrdenPreventivaQuerySet(models.QuerySet):
    def abiertas(self):
        return self.filter(estado__in=ESTADOS_ABIERTOS)

    def vencidas(self, hoy=None):
        """Abiertas cuya fecha + tolerancia ya pasó."""
        hoy = hoy or timezone.localdate()
        return self.abiertas().filter(fecha_limite__lt=hoy)

    def de_equipo(self, equipo):
        return self.filter(**filtro_equipo(equipo))


class OrdenPreventiva(models.Model):
    """Una ocurrencia concreta del plan: lo que aparece en el calendario."""

    ticket = models.CharField(
        max_length=20, unique=True, editable=False,
        help_text=f'Consecutivo del preventivo ({PREFIJO_TICKET}000001, {PREFIJO_TICKET}000002, …).'
    )
    plan = models.ForeignKey(
        PlanMantenimiento, on_delete=models.CASCADE, null=True, blank=True, related_name='ordenes',
        help_text='Vacío = preventivo puntual programado a mano.'
    )
    # Copias desnormalizadas para filtrar rápido el calendario.
    rack = models.ForeignKey(Rack, on_delete=models.CASCADE, null=True, blank=True, related_name='ordenes_preventivas')
    planta = models.ForeignKey(PlantaElectrica, on_delete=models.CASCADE, null=True, blank=True, related_name='ordenes_preventivas')
    aire = models.ForeignKey(AireAcondicionado, on_delete=models.CASCADE, null=True, blank=True,
                             related_name='ordenes_preventivas')
    tienda = models.ForeignKey(Tienda, on_delete=models.CASCADE, related_name='ordenes_preventivas')
    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordenes_preventivas'
    )

    fecha_original = models.DateField(help_text='Fecha calculada por el plan.')
    fecha_programada = models.DateField(db_index=True, help_text='Fecha vigente (puede reprogramarse).')
    tolerancia_dias = models.PositiveSmallIntegerField(default=3)
    fecha_limite = models.DateField(db_index=True, help_text='fecha_programada + tolerancia.')

    estado = models.CharField(max_length=15, choices=EstadoOrden.choices, default=EstadoOrden.PROGRAMADA, db_index=True)
    registro_rack = models.OneToOneField(
        RegistroActividad, on_delete=models.SET_NULL, null=True, blank=True, related_name='orden_preventiva'
    )
    registro_planta = models.OneToOneField(
        RegistroPlanta, on_delete=models.SET_NULL, null=True, blank=True, related_name='orden_preventiva'
    )
    # Una visita de aires cubre varias órdenes (una por aire): FK, no OneToOne.
    visita_aires = models.ForeignKey(
        VisitaAires, on_delete=models.SET_NULL, null=True, blank=True, related_name='ordenes'
    )
    iniciada_en = models.DateTimeField(null=True, blank=True)
    completada_en = models.DateTimeField(null=True, blank=True)
    veces_reprogramada = models.PositiveSmallIntegerField(default=0)
    reemplazada = models.BooleanField(
        default=False,
        help_text='Cancelada automáticamente porque el plan cambió de ritmo (el ticket no se reutiliza).'
    )
    notas = models.TextField(blank=True, help_text='Motivos de reprogramación / cancelación.')
    programada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordenes_programadas'
    )
    creada = models.DateTimeField(auto_now_add=True, null=True)
    actualizado = models.DateTimeField(auto_now=True)

    objects = OrdenPreventivaQuerySet.as_manager()

    class Meta:
        verbose_name = 'Orden preventiva'
        verbose_name_plural = 'Órdenes preventivas'
        ordering = ['fecha_programada', 'tienda__nombre']
        constraints = [
            models.UniqueConstraint(
                fields=['plan', 'fecha_original'], condition=Q(reemplazada=False),
                name='orden_unica_por_ocurrencia',
            ),
        ]
        indexes = [
            models.Index(fields=['estado', 'fecha_programada']),
            models.Index(fields=['tecnico', 'fecha_programada']),
        ]

    def __str__(self):
        return f'{self.ticket} · {self.equipo} — {self.fecha_programada:%d/%m/%Y}'

    def clean(self):
        if sum(map(bool, (self.rack_id, self.planta_id, self.aire_id))) != 1:
            raise ValidationError('La orden debe tener exactamente un equipo: un rack, una unidad 1 a 1, '
                                  'una planta o un aire acondicionado.')

    def save(self, *args, **kwargs):
        if not self.ticket:
            self.ticket = reservar_tickets(1)[0]
        if self.fecha_programada:
            self.fecha_limite = self.fecha_programada + timedelta(days=self.tolerancia_dias)
        super().save(*args, **kwargs)

    @property
    def equipo(self):
        return self.rack or self.planta or self.aire

    @property
    def tipo_equipo(self):
        """'Rack', 'Unidad 1 a 1', 'Planta' o 'Aire acondicionado'. Requiere select_related('rack') en listados."""
        if self.rack_id:
            return self.rack.nombre_tipo
        return PlantaElectrica.nombre_tipo if self.planta_id else AireAcondicionado.nombre_tipo

    @property
    def icono(self):
        if self.rack_id:
            return self.rack.icono
        return PlantaElectrica.icono if self.planta_id else AireAcondicionado.icono

    @property
    def esta_abierta(self):
        return self.estado in ESTADOS_ABIERTOS

    def esta_vencida(self, hoy=None):
        hoy = hoy or timezone.localdate()
        return self.esta_abierta and self.fecha_limite < hoy

    @property
    def vencida(self):
        return self.esta_vencida()

    @property
    def a_tiempo(self):
        """Completada dentro de la ventana (fecha_limite)."""
        if self.estado != EstadoOrden.COMPLETADA or not self.completada_en:
            return None
        return timezone.localdate(self.completada_en) <= self.fecha_limite

    @property
    def estado_visual(self):
        """Estado para el calendario: añade 'vencida' como estado derivado."""
        if self.vencida:
            return 'vencida'
        return self.estado

    @property
    def registro(self):
        return self.registro_rack or self.registro_planta or self.visita_aires


# ─────────────────────────────────────────────────────────────────────────────
# Frecuencia obligatoria por tipo de equipo (la define el Jefe)
# ─────────────────────────────────────────────────────────────────────────────

class TipoEquipo(models.TextChoices):
    RACK = 'rack', 'Racks de refrigeración'
    UNIDAD = 'unidad', 'Unidades 1 a 1'
    PLANTA = 'planta', 'Plantas eléctricas'
    AIRE = 'aire', 'Aires acondicionados'


def tipo_de(equipo_o_plan):
    """'rack', 'unidad', 'planta' o 'aire' para un equipo, plan u orden. En planes y órdenes
    lee `rack.clase`: en listados hay que traerlo con select_related."""
    if isinstance(equipo_o_plan, PlantaElectrica):
        return TipoEquipo.PLANTA
    if isinstance(equipo_o_plan, AireAcondicionado):
        return TipoEquipo.AIRE
    if not isinstance(equipo_o_plan, Rack):
        if getattr(equipo_o_plan, 'aire_id', None):
            return TipoEquipo.AIRE
        if not getattr(equipo_o_plan, 'rack_id', None):
            return TipoEquipo.PLANTA
        equipo_o_plan = equipo_o_plan.rack
    return TipoEquipo.UNIDAD if equipo_o_plan.es_unidad else TipoEquipo.RACK


def filtro_tipo(tipo):
    """Filtro de planes u órdenes por tipo ('rack', 'unidad', 'planta' o 'aire')."""
    if tipo == TipoEquipo.PLANTA:
        return {'planta__isnull': False}
    if tipo == TipoEquipo.AIRE:
        return {'aire__isnull': False}
    return {'rack__clase': tipo}


def filtro_equipo(equipo):
    """Filtro de planes u órdenes de UN equipo."""
    if isinstance(equipo, Rack):
        return {'rack': equipo}
    if isinstance(equipo, AireAcondicionado):
        return {'aire': equipo}
    return {'planta': equipo}


class PoliticaFrecuencia(models.Model):
    """Regla del Jefe: con qué frecuencia DEBE programarse cada tipo de equipo.
    Los coordinadores no pueden crear planes recurrentes con otra frecuencia."""
    tipo_equipo = models.CharField(max_length=10, choices=TipoEquipo.choices, unique=True)
    frecuencia = models.CharField(max_length=12, choices=Frecuencia.choices)
    actualizada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Frecuencia obligatoria'
        verbose_name_plural = 'Frecuencias obligatorias'
        ordering = ['tipo_equipo']

    def __str__(self):
        return f'{self.get_tipo_equipo_display()}: {self.get_frecuencia_display()}'


# ─────────────────────────────────────────────────────────────────────────────
# Línea de tiempo (trazabilidad de todo lo que pasa con un ticket o un plan)
# ─────────────────────────────────────────────────────────────────────────────

class TipoEvento(models.TextChoices):
    PROGRAMADA = 'programada', 'Programado'
    TECNICO_CAMBIADO = 'tecnico_cambiado', 'Cambio de técnico'
    REPROGRAMADA = 'reprogramada', 'Reprogramado'
    INICIADA = 'iniciada', 'Inicio en campo'
    COMPLETADA = 'completada', 'Completado'
    CANCELADA = 'cancelada', 'Cancelado'
    NO_REVISADA = 'no_revisada', 'No revisado en la visita'
    REEMPLAZADA = 'reemplazada', 'Reemplazado por cambio de plan'
    PLAN_CREADO = 'plan_creado', 'Plan creado'
    PLAN_MODIFICADO = 'plan_modificado', 'Plan modificado'
    FRECUENCIA_DEFINIDA = 'frecuencia_definida', 'Frecuencia obligatoria definida'


class EventoProgramacion(models.Model):
    """Una entrada de la línea de tiempo. Nunca se edita ni se borra."""
    momento = models.DateTimeField(default=timezone.now, db_index=True)
    tipo = models.CharField(max_length=25, choices=TipoEvento.choices)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='eventos_programacion'
    )
    orden = models.ForeignKey(OrdenPreventiva, on_delete=models.CASCADE, null=True, blank=True, related_name='eventos')
    plan = models.ForeignKey(PlanMantenimiento, on_delete=models.CASCADE, null=True, blank=True, related_name='eventos')
    tipo_equipo = models.CharField(max_length=10, choices=TipoEquipo.choices, blank=True)
    detalle = models.CharField(max_length=300, blank=True)
    datos = models.JSONField(default=dict, blank=True, help_text='Valores antes/después.')

    class Meta:
        verbose_name = 'Evento de programación'
        verbose_name_plural = 'Línea de tiempo'
        ordering = ['momento', 'id']

    def __str__(self):
        return f'{self.momento:%d/%m/%Y %H:%M} {self.get_tipo_display()}'

    @property
    def icono(self):
        return {
            TipoEvento.PROGRAMADA: 'bi-calendar-plus text-primary',
            TipoEvento.TECNICO_CAMBIADO: 'bi-person-gear text-info',
            TipoEvento.REPROGRAMADA: 'bi-calendar-event text-warning',
            TipoEvento.INICIADA: 'bi-play-circle text-warning',
            TipoEvento.COMPLETADA: 'bi-check-circle-fill text-success',
            TipoEvento.CANCELADA: 'bi-x-circle text-danger',
            TipoEvento.NO_REVISADA: 'bi-slash-circle text-warning',
            TipoEvento.REEMPLAZADA: 'bi-arrow-repeat text-secondary',
            TipoEvento.PLAN_CREADO: 'bi-plus-square text-primary',
            TipoEvento.PLAN_MODIFICADO: 'bi-pencil-square text-info',
            TipoEvento.FRECUENCIA_DEFINIDA: 'bi-sliders text-dark',
        }.get(self.tipo, 'bi-dot')
