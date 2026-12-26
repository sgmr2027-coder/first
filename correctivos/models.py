"""Informe técnico de un correctivo: lo llena el técnico, lo aprueba el coordinador y queda en una
de tres carpetas (USE, SGEn o General). Las reglas de escritura están en services.py."""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class TipoServicio(models.TextChoices):
    ELECTRICO = 'electrico', 'Eléctrico'
    REFRIGERACION = 'refrigeracion', 'Refrigeración'
    PROCESO = 'proceso', 'Proceso'
    MECANICO = 'mecanico', 'Mecánico'
    METALMECANICO = 'metalmecanico', 'Metalmecánico'
    HIDROSANITARIO = 'hidrosanitario', 'Hidrosanitario'
    ESPECIAL = 'especial', 'Especial'
    INFRAESTRUCTURA = 'infraestructura', 'Infraestructura'
    GASODOMESTICOS = 'gasodomesticos', 'Gasodomésticos'


class Estado(models.TextChoices):
    BORRADOR = 'borrador', 'Borrador'
    EN_REVISION = 'en_revision', 'En revisión'
    DEVUELTO = 'devuelto', 'Devuelto'
    APROBADO = 'aprobado', 'Aprobado'


class Carpeta(models.TextChoices):
    USE = 'use', 'USE'
    SGEN = 'sgen', 'SGEn'
    GENERAL = 'general', 'General'


# Caracteres máximos de cada texto (los del informe de CRP: con ellos cabe en una hoja).
LIMITES = {'descripcion': 220, 'diagnostico': 600, 'trabajo': 1500, 'conclusiones': 600}
MAX_SALTOS = 8
MAX_MATERIALES = 8


class InformeCorrectivo(models.Model):
    ticket = models.CharField(max_length=8, unique=True, verbose_name='Ticket')
    tienda = models.ForeignKey('inventory.Tienda', on_delete=models.PROTECT, related_name='correctivos',
                               verbose_name='Punto de venta')
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='correctivos',
                                verbose_name='Técnico')
    # A lo sumo uno; `equipo` es el texto que se imprime (también el de «Otro»).
    rack = models.ForeignKey('inventory.Rack', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='correctivos')
    planta = models.ForeignKey('inventory.PlantaElectrica', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='correctivos')
    aire = models.ForeignKey('inventory.AireAcondicionado', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='correctivos')
    nevera = models.ForeignKey('inventory.Nevera', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='correctivos')
    camara = models.ForeignKey('inventory.CamaraFrigorifica', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='correctivos')
    equipo = models.CharField(max_length=120, blank=True)

    fecha_inicio = models.DateField(null=True, blank=True, verbose_name='Fecha de inicio')
    fecha_fin = models.DateField(null=True, blank=True, verbose_name='Fecha de fin')
    tipo_servicio = models.CharField(max_length=20, choices=TipoServicio.choices, blank=True,
                                     verbose_name='Tipo de servicio')
    descripcion = models.CharField(max_length=LIMITES['descripcion'], blank=True, verbose_name='Descripción general')
    diagnostico = models.TextField(blank=True, verbose_name='Diagnóstico inicial')
    trabajo = models.TextField(blank=True, verbose_name='Trabajo realizado')
    conclusiones = models.TextField(blank=True)
    uso_materiales = models.BooleanField(null=True, blank=True, verbose_name='Usó materiales')
    # [{'descripcion': str, 'cantidad': str decimal, 'unidad': str}]
    materiales = models.JSONField(default=list, blank=True)
    paro = models.BooleanField(null=True, blank=True, verbose_name='El equipo paró')
    paro_desde = models.DateTimeField(null=True, blank=True, verbose_name='Paró')
    paro_hasta = models.DateTimeField(null=True, blank=True, verbose_name='Volvió a funcionar')
    producto_perdido = models.BooleanField(null=True, blank=True, verbose_name='Hubo producto perdido')
    producto_detalle = models.CharField(max_length=150, blank=True, verbose_name='Producto perdido')

    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.BORRADOR)
    motivo_devolucion = models.TextField(blank=True, verbose_name='Motivo de la devolución')
    enviado_en = models.DateTimeField(null=True, blank=True, verbose_name='Enviado')  # el último envío
    aprobado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+')
    aprobado_en = models.DateTimeField(null=True, blank=True)
    es_use = models.BooleanField(null=True, blank=True, verbose_name='Equipo USE')
    afecta_sgen = models.BooleanField(null=True, blank=True, verbose_name='Afecta el SGEn')
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Informe de correctivo'
        verbose_name_plural = 'Informes de correctivos'
        ordering = ['-creado', '-pk']
        indexes = [
            models.Index(fields=['estado', '-enviado_en'], name='correctivo_estado_envio'),
            models.Index(fields=['tecnico', 'estado'], name='correctivo_tec_estado'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(es_use=True) | Q(afecta_sgen__isnull=False, afecta_sgen=True),
                name='correctivo_use_afecta_sgen'),
            models.CheckConstraint(
                condition=(Q(estado='aprobado', es_use__isnull=False, afecta_sgen__isnull=False)
                           | (~Q(estado='aprobado') & Q(es_use__isnull=True, afecta_sgen__isnull=True))),
                name='correctivo_clasificado_si_aprobado'),
        ]

    def __str__(self):
        return f'{self.ticket} · {self.tienda}'

    @property
    def carpeta(self):
        """Carpeta del informe aprobado (cada uno está en una sola); None si no lo está."""
        if not self.aprobado:
            return None
        if self.es_use:
            return Carpeta.USE
        return Carpeta.SGEN if self.afecta_sgen else Carpeta.GENERAL

    @property
    def cerrado(self):
        """El técnico ya lo envió: no se puede editar."""
        return self.estado not in (Estado.BORRADOR, Estado.DEVUELTO)

    @property
    def aprobado(self):
        return self.estado == Estado.APROBADO

    @property
    def hora_fin(self):
        """Cuándo se finalizó (lo que miran las firmas)."""
        return self.enviado_en

    @property
    def horas_paro(self):
        """Horas fuera de servicio con un decimal; None si falta un extremo."""
        if not (self.paro_desde and self.paro_hasta):
            return None
        horas = Decimal((self.paro_hasta - self.paro_desde) // timedelta(seconds=1)) / 3600
        return horas.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


class Evento(models.Model):
    """Línea de tiempo del informe. No se edita."""

    class Tipo(models.TextChoices):
        ENVIADO = 'enviado', 'Enviado'
        REENVIADO = 'reenviado', 'Reenviado'
        DEVUELTO = 'devuelto', 'Devuelto'
        APROBADO = 'aprobado', 'Aprobado'

    informe = models.ForeignKey(InformeCorrectivo, on_delete=models.CASCADE, related_name='eventos')
    momento = models.DateTimeField(default=timezone.now)
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    detalle = models.TextField(blank=True)

    class Meta:
        ordering = ['momento', 'pk']

    def __str__(self):
        return f'{self.get_tipo_display()} · {self.informe.ticket}'
