from django.db import models
from django.conf import settings
from django.utils import timezone
from inventory.models import Rack


class TipoActividad(models.TextChoices):
    PREVENTIVO = 'preventivo', 'Mantenimiento Preventivo'
    CORRECTIVO = 'correctivo', 'Mantenimiento Correctivo'
    EMERGENCIA = 'emergencia', 'Emergencia'


class RegistroActividad(models.Model):
    """
    Bitácora: una intervención sobre un rack.
    hora_inicio se registra al elegir tipo; hora_fin al finalizar.
    Datos de entrada y salida en JSON para comparar antes/después.
    """
    rack = models.ForeignKey(Rack, on_delete=models.PROTECT, related_name='registros')
    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='registros_actividad'
    )
    tipo_actividad = models.CharField(
        max_length=20,
        choices=TipoActividad.choices
    )
    hora_inicio = models.DateTimeField()
    hora_fin = models.DateTimeField(null=True, blank=True)
    datos_entrada = models.JSONField(
        default=dict,
        blank=True,
        help_text='Presiones, temperaturas, setpoints, amperajes al inicio'
    )
    datos_salida = models.JSONField(
        default=dict,
        blank=True,
        help_text='Parámetros finales para comparar'
    )
    observaciones = models.TextField(blank=True)
    cerrado = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Registro de actividad'
        verbose_name_plural = 'Registros de actividad'
        ordering = ['-hora_inicio']
        indexes = [
            models.Index(fields=['-hora_inicio'], name='registro_rack_inicio'),
            models.Index(fields=['tecnico', 'cerrado'], name='registro_rack_tec_abierto'),
        ]

    def __str__(self):
        return f'{self.get_tipo_actividad_display()} — {self.rack} — {self.tecnico}'

    def duracion_minutos(self):
        if not self.hora_fin:
            return None
        delta = self.hora_fin - self.hora_inicio
        return round(delta.total_seconds() / 60, 1)

    def marcar_cerrado(self):
        self.cerrado = True
        self.save()


class VisitaAires(models.Model):
    """
    Visita de preventivo de aires a una tienda: un informe único para todos sus
    aires (una RevisionAire por cada uno), con fotos y una sola orden de trabajo.
    """
    tienda = models.ForeignKey('inventory.Tienda', on_delete=models.PROTECT, related_name='visitas_aires')
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='visitas_aires')
    hora_inicio = models.DateTimeField(default=timezone.now)
    hora_fin = models.DateTimeField(null=True, blank=True)
    cerrado = models.BooleanField(default=False)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Visita de aires'
        verbose_name_plural = 'Visitas de aires'
        ordering = ['-hora_inicio']
        indexes = [
            models.Index(fields=['-hora_inicio'], name='visita_aires_inicio'),
        ]
        constraints = [
            # La base de datos impide dos visitas abiertas del mismo técnico o a la misma tienda.
            models.UniqueConstraint(fields=['tecnico'], condition=models.Q(cerrado=False),
                                    name='visita_aires_una_abierta_por_tecnico'),
            models.UniqueConstraint(fields=['tienda'], condition=models.Q(cerrado=False),
                                    name='visita_aires_una_abierta_por_tienda'),
        ]

    def __str__(self):
        return f'Aires {self.tienda} — {timezone.localtime(self.hora_inicio):%d/%m/%Y}'

    @property
    def duracion_minutos(self):
        if self.hora_fin and self.hora_inicio:
            return round((self.hora_fin - self.hora_inicio).total_seconds() / 60)
        return None


class RevisionAire(models.Model):
    """Lo encontrado en un aire durante una visita. El checklist va en `datos`
    (campos en operations.forms.RevisionAireForm)."""
    visita = models.ForeignKey(VisitaAires, on_delete=models.CASCADE, related_name='revisiones')
    aire = models.ForeignKey('inventory.AireAcondicionado', on_delete=models.PROTECT, related_name='revisiones')
    orden = models.ForeignKey('planning.OrdenPreventiva', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='revisiones_aire', help_text='Ticket que cubre esta revisión.')
    revisado = models.BooleanField(null=True, blank=True, help_text='Vacío = todavía sin decidir.')
    motivo = models.CharField(max_length=200, blank=True, help_text='Por qué no se revisó.')
    datos = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = 'Revisión de aire'
        verbose_name_plural = 'Revisiones de aires'
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['visita', 'aire'], name='revision_unica_por_visita')]

    def __str__(self):
        return f'{self.aire.id_qr} — visita {self.visita_id}'


class MomentoFoto(models.TextChoices):
    ANTES = 'antes', 'Fotos antes'
    DESPUES = 'despues', 'Fotos después'
    ORDEN = 'orden', 'Orden de trabajo firmada y sellada'
    CERTIFICADO = 'certificado', 'Certificado de disposición'  # solo servicios
    # Solo informes de correctivos.
    DIAGNOSTICO = 'diagnostico', 'Diagnóstico inicial'
    TRABAJO = 'trabajo', 'Trabajo realizado'
    CONCLUSION = 'conclusion', 'Conclusión'


REGISTROS_FOTO = ('registro_rack', 'registro_planta', 'registro_aires', 'orden_servicio', 'correctivo')


def _solo(campo):
    return models.Q(**{f'{c}__isnull': c != campo for c in REGISTROS_FOTO})


class FotoIntervencion(models.Model):
    """
    Foto adjunta a una intervención (de rack, de planta, visita de aires, orden de servicio o correctivo).
    Se guarda en la base de datos: en producción el disco es efímero.
    """
    registro_rack = models.ForeignKey(
        RegistroActividad, null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    registro_planta = models.ForeignKey(
        'inventory.RegistroPlanta', null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    registro_aires = models.ForeignKey(
        VisitaAires, null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    orden_servicio = models.ForeignKey(
        'servicios.OrdenServicio', null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    correctivo = models.ForeignKey(
        'correctivos.InformeCorrectivo', null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    momento = models.CharField(max_length=15, choices=MomentoFoto.choices)
    imagen = models.BinaryField()  # JPEG ya reducido y sin EXIF
    ancho = models.PositiveIntegerField()
    alto = models.PositiveIntegerField()
    tamano = models.PositiveIntegerField()
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Foto de intervención'
        verbose_name_plural = 'Fotos de intervención'
        ordering = ['creada', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=(_solo('registro_rack') | _solo('registro_planta') | _solo('registro_aires')
                           | _solo('orden_servicio') | _solo('correctivo')),
                name='foto_de_un_solo_registro',
            ),
        ]

    def __str__(self):
        return f'{self.get_momento_display()} — {self.registro}'

    @property
    def registro(self):
        if self.correctivo_id:
            return self.correctivo
        if self.orden_servicio_id:
            return self.orden_servicio
        if self.registro_aires_id:
            return self.registro_aires
        return self.registro_rack if self.registro_rack_id else self.registro_planta
