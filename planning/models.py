"""
Programación de mantenimientos preventivos.

- PlanMantenimiento: regla de recurrencia sobre UN equipo (rack o planta).
- OrdenPreventiva: cada ocurrencia concreta del plan en el calendario.
  Se enlaza con el registro de campo (RegistroActividad / RegistroPlanta)
  cuando el técnico ejecuta el preventivo, de modo que el cumplimiento se
  mide contra lo programado y no solo contra "lo que se hizo".
"""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from inventory.models import Especialidad, PlantaElectrica, Rack, RegistroPlanta, Tienda
from operations.models import RegistroActividad


class Frecuencia(models.TextChoices):
    SEMANAL = 'semanal', 'Semanal'
    QUINCENAL = 'quincenal', 'Quincenal (cada 14 días)'
    MENSUAL = 'mensual', 'Mensual'
    BIMESTRAL = 'bimestral', 'Bimestral'
    TRIMESTRAL = 'trimestral', 'Trimestral'
    SEMESTRAL = 'semestral', 'Semestral'
    ANUAL = 'anual', 'Anual'


# Paso de cada frecuencia: ('dias', n) o ('meses', n)
PASO_FRECUENCIA = {
    Frecuencia.SEMANAL: ('dias', 7),
    Frecuencia.QUINCENAL: ('dias', 14),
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
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Plan de mantenimiento'
        verbose_name_plural = 'Planes de mantenimiento'
        ordering = ['rack__tienda__nombre', 'planta__tienda__nombre']
        constraints = [
            models.CheckConstraint(
                condition=(
                    (Q(rack__isnull=False) & Q(planta__isnull=True))
                    | (Q(rack__isnull=True) & Q(planta__isnull=False))
                ),
                name='plan_un_solo_equipo',
            ),
        ]

    def __str__(self):
        return f'{self.equipo} — {self.get_frecuencia_display()}'

    def clean(self):
        if bool(self.rack_id) == bool(self.planta_id):
            raise ValidationError('El plan debe tener exactamente un equipo: un rack o una planta.')

    @property
    def equipo(self):
        return self.rack or self.planta

    @property
    def tienda(self):
        return self.equipo.tienda

    @property
    def especialidad(self):
        return Especialidad.RACKS if self.rack_id else Especialidad.PLANTAS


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
        if isinstance(equipo, Rack):
            return self.filter(rack=equipo)
        return self.filter(planta=equipo)


class OrdenPreventiva(models.Model):
    """Una ocurrencia concreta del plan: lo que aparece en el calendario."""

    plan = models.ForeignKey(PlanMantenimiento, on_delete=models.CASCADE, related_name='ordenes')
    # Copias desnormalizadas para filtrar rápido el calendario.
    rack = models.ForeignKey(Rack, on_delete=models.CASCADE, null=True, blank=True, related_name='ordenes_preventivas')
    planta = models.ForeignKey(PlantaElectrica, on_delete=models.CASCADE, null=True, blank=True, related_name='ordenes_preventivas')
    tienda = models.ForeignKey(Tienda, on_delete=models.CASCADE, related_name='ordenes_preventivas')
    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordenes_preventivas'
    )

    fecha_original = models.DateField(help_text='Fecha calculada por el plan.')
    fecha_programada = models.DateField(db_index=True, help_text='Fecha vigente (puede reprogramarse).')
    fecha_limite = models.DateField(db_index=True, help_text='fecha_programada + tolerancia del plan.')

    estado = models.CharField(max_length=15, choices=EstadoOrden.choices, default=EstadoOrden.PROGRAMADA, db_index=True)
    registro_rack = models.OneToOneField(
        RegistroActividad, on_delete=models.SET_NULL, null=True, blank=True, related_name='orden_preventiva'
    )
    registro_planta = models.OneToOneField(
        RegistroPlanta, on_delete=models.SET_NULL, null=True, blank=True, related_name='orden_preventiva'
    )
    iniciada_en = models.DateTimeField(null=True, blank=True)
    completada_en = models.DateTimeField(null=True, blank=True)
    veces_reprogramada = models.PositiveSmallIntegerField(default=0)
    notas = models.TextField(blank=True, help_text='Motivos de reprogramación / cancelación.')
    actualizado = models.DateTimeField(auto_now=True)

    objects = OrdenPreventivaQuerySet.as_manager()

    class Meta:
        verbose_name = 'Orden preventiva'
        verbose_name_plural = 'Órdenes preventivas'
        ordering = ['fecha_programada', 'tienda__nombre']
        constraints = [
            models.UniqueConstraint(fields=['plan', 'fecha_original'], name='orden_unica_por_ocurrencia'),
        ]
        indexes = [
            models.Index(fields=['estado', 'fecha_programada']),
            models.Index(fields=['tecnico', 'fecha_programada']),
        ]

    def __str__(self):
        return f'{self.equipo} — {self.fecha_programada:%d/%m/%Y} ({self.get_estado_display()})'

    def save(self, *args, **kwargs):
        if self.fecha_programada and self.plan_id:
            self.fecha_limite = self.fecha_programada + timedelta(days=self.plan.tolerancia_dias)
        super().save(*args, **kwargs)

    @property
    def equipo(self):
        return self.rack or self.planta

    @property
    def tipo_equipo(self):
        return 'Rack' if self.rack_id else 'Planta'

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
        return self.registro_rack or self.registro_planta
