"""Inventario verificado: el técnico propone los datos de cada equipo y la gestión los aprueba.
Nada de aquí cambia el inventario mientras no se apruebe."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse

from inventory.models import Tienda


class Tanda(models.Model):
    """Grupo de tiendas con las mismas fechas para verificar su inventario."""
    nombre = models.CharField(max_length=60, unique=True)
    inicio = models.DateField()
    limite_tecnicos = models.DateField(verbose_name='Límite para los técnicos')
    limite_aprobacion = models.DateField(verbose_name='Límite para aprobar')

    class Meta:
        verbose_name = 'Tanda'
        verbose_name_plural = 'Tandas'
        ordering = ['inicio', 'nombre']

    def __str__(self):
        return self.nombre

    def clean(self):
        if self.inicio and self.limite_tecnicos and self.limite_tecnicos < self.inicio:
            raise ValidationError({'limite_tecnicos': 'No puede ser anterior al inicio.'})
        if self.limite_tecnicos and self.limite_aprobacion and self.limite_aprobacion < self.limite_tecnicos:
            raise ValidationError({'limite_aprobacion': 'No puede ser anterior al límite de los técnicos.'})


class TandaTienda(models.Model):
    """Una tienda está en una sola tanda."""
    tanda = models.ForeignKey(Tanda, on_delete=models.CASCADE, related_name='tiendas')
    tienda = models.OneToOneField(Tienda, on_delete=models.CASCADE, related_name='tanda_inventario')

    class Meta:
        verbose_name = 'Tienda de la tanda'
        verbose_name_plural = 'Tiendas de la tanda'

    def __str__(self):
        return f'{self.tanda} — {self.tienda}'


class Tipo(models.TextChoices):
    RACK = 'rack', 'Rack'
    UNIDAD = 'unidad', 'Unidad 1 a 1'
    PLANTA = 'planta', 'Planta'
    AIRE = 'aire', 'Aire acondicionado'
    TRAMPA = 'trampa', 'Trampa de grasa'
    NEVERA = 'nevera', 'Nevera'
    CAMARA = 'camara', 'Cámara frigorífica'


class Resultado(models.TextChoices):
    CORRECTO = 'correcto', 'Está y los datos son correctos'
    CORREGIR = 'corregir', 'Está y hay que corregir datos'
    NO_ESTA = 'no_esta', 'No está en la tienda'
    NUEVO = 'nuevo', 'Equipo nuevo (no estaba registrado)'


class Estado(models.TextChoices):
    BORRADOR = 'borrador', 'Borrador'
    ENVIADA = 'enviada', 'Por aprobar'
    DEVUELTA = 'devuelta', 'Devuelta'
    APROBADA = 'aprobada', 'Aprobada'


# Mientras el técnico la puede cambiar.
EDITABLES = (Estado.BORRADOR, Estado.DEVUELTA)


class Verificacion(models.Model):
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='verificaciones')
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    # Sin llave foránea: son siete tablas. Vacío en un equipo nuevo hasta que se apruebe.
    equipo_id = models.PositiveBigIntegerField(null=True, blank=True)
    # Código del equipo; en uno nuevo es el que sugiere SIGMA.
    codigo = models.CharField(max_length=100, verbose_name='Código del equipo')
    resultado = models.CharField(max_length=10, choices=Resultado.choices, blank=True)
    sin_placa = models.BooleanField(default=False, verbose_name='Placa ilegible o sin placa')
    observacion = models.TextField(blank=True, verbose_name='Observación')
    datos_antes = models.JSONField(default=dict, blank=True)
    datos_tecnico = models.JSONField(default=dict, blank=True)
    datos_finales = models.JSONField(default=dict, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.BORRADOR)
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name='verificaciones_inventario')
    creada = models.DateTimeField(auto_now_add=True)
    enviada_en = models.DateTimeField(null=True, blank=True)
    revisada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    revisada_en = models.DateTimeField(null=True, blank=True)
    motivo = models.TextField(blank=True, verbose_name='Motivo de la devolución')

    class Meta:
        verbose_name = 'Verificación de equipo'
        verbose_name_plural = 'Verificaciones de equipos'
        ordering = ['-creada', '-pk']
        indexes = [models.Index(fields=['tipo', 'equipo_id', 'estado'], name='verificacion_equipo_estado')]
        constraints = [
            # Una sola abierta por equipo (los equipos nuevos no tienen equipo_id y no chocan aquí).
            models.UniqueConstraint(fields=['tipo', 'equipo_id'], condition=~Q(estado='aprobada'),
                                    name='verificacion_abierta_por_equipo'),
            # Dos propuestas abiertas no pueden llevar el mismo código.
            models.UniqueConstraint(fields=['codigo'], condition=Q(equipo_id__isnull=True) & ~Q(estado='aprobada'),
                                    name='verificacion_codigo_propuesto'),
        ]

    def __str__(self):
        return f'{self.codigo} — {self.get_estado_display()}'

    @property
    def editable(self):
        return self.estado in EDITABLES

    @property
    def tomable(self):
        """Un borrador que nunca se envió lo puede continuar otro técnico."""
        return self.estado == Estado.BORRADOR and not self.enviada_en


class MomentoVerificacion(models.TextChoices):
    PLACA = 'placa', 'Foto de la placa'
    EQUIPO = 'equipo', 'Foto del equipo completo'


class FotoVerificacion(models.Model):
    """JPEG reducido y sin metadatos, guardado en la base de datos como las de las intervenciones."""
    verificacion = models.ForeignKey(Verificacion, on_delete=models.CASCADE, related_name='fotos')
    momento = models.CharField(max_length=10, choices=MomentoVerificacion.choices)
    imagen = models.BinaryField()
    ancho = models.PositiveIntegerField()
    alto = models.PositiveIntegerField()
    tamano = models.PositiveIntegerField()
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Foto de verificación'
        verbose_name_plural = 'Fotos de verificación'
        ordering = ['momento']
        constraints = [models.UniqueConstraint(fields=['verificacion', 'momento'],
                                               name='foto_verificacion_por_momento')]

    def __str__(self):
        return f'{self.get_momento_display()} — {self.verificacion_id}'

    @property
    def url(self):
        return reverse('verificaciones:foto', args=[self.pk])

    @property
    def url_eliminar(self):
        return reverse('verificaciones:eliminar_foto', args=[self.pk])
