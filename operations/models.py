from django.db import models
from django.conf import settings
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


class MomentoFoto(models.TextChoices):
    ANTES = 'antes', 'Fotos antes'
    DESPUES = 'despues', 'Fotos después'
    ORDEN = 'orden', 'Orden de trabajo firmada y sellada'


class FotoIntervencion(models.Model):
    """
    Foto adjunta a una intervención (de rack o de planta).
    Se guarda en la base de datos: en producción el disco es efímero.
    """
    registro_rack = models.ForeignKey(
        RegistroActividad, null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    registro_planta = models.ForeignKey(
        'inventory.RegistroPlanta', null=True, blank=True, on_delete=models.CASCADE, related_name='fotos'
    )
    momento = models.CharField(max_length=10, choices=MomentoFoto.choices)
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
                condition=(
                    models.Q(registro_rack__isnull=False, registro_planta__isnull=True)
                    | models.Q(registro_rack__isnull=True, registro_planta__isnull=False)
                ),
                name='foto_de_un_solo_registro',
            ),
        ]

    def __str__(self):
        return f'{self.get_momento_display()} — {self.registro}'

    @property
    def registro(self):
        return self.registro_rack if self.registro_rack_id else self.registro_planta
