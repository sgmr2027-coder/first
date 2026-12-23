"""
Servicios programados aparte del preventivo: cambios de aceite (racks y unidades
1 a 1) y mantenimiento de trampas de grasa, hechos por un contratista o un técnico.

Van separados de planning.OrdenPreventiva a propósito: un cambio de aceite jamás
cuenta, bloquea ni se confunde con el preventivo normal de un rack. Solo se
comparten los tickets, las frecuencias, el cálculo de fechas y las fotos.

Una OrdenServicio es UNA visita a una tienda con uno o varios ítems.
"""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from inventory import normalizacion as norm
from inventory.models import Rack, Tienda
from planning.models import (
    ESTADOS_ABIERTOS, PREFIJO_TICKET, EstadoOrden, Frecuencia, reservar_tickets,
)

PREFIJO_CONTRATISTA = 'MP-C'


class EmpresaContratista(models.Model):
    nombre = models.CharField(max_length=150)
    clave = models.CharField(max_length=150, unique=True, editable=False)
    nit = models.CharField(max_length=30, blank=True, verbose_name='NIT')
    telefono = models.CharField(max_length=40, blank=True, verbose_name='Teléfono')
    activo = models.BooleanField(default=True)
    reporta_en_sigma = models.BooleanField(
        default=True, verbose_name='Entra a SIGMA y llena el informe',
        help_text='Desmarcar si la empresa reporta en su propia aplicación: sus usuarios no entran a SIGMA.')
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Empresa contratista'
        verbose_name_plural = 'Empresas contratistas'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre

    def clean(self):
        self.nombre = norm.frase(self.nombre)
        self.clave = norm.clave(self.nombre)
        if not self.clave:
            raise ValidationError({'nombre': 'Escribe el nombre de la empresa.'})
        otra = EmpresaContratista.objects.filter(clave=self.clave).exclude(pk=self.pk).first()
        if otra:
            raise ValidationError({'nombre': f'Ya existe la empresa {otra.nombre}.'})

    def save(self, *args, **kwargs):
        self.nombre = norm.frase(self.nombre)
        self.clave = norm.clave(self.nombre)
        super().save(*args, **kwargs)


class TrampaGrasa(models.Model):
    """Trampa de grasa de una tienda. No depende de que la zona tenga algo activo."""
    nombre_tipo = 'Trampa de grasa'
    icono = 'bi-funnel'

    id_qr = models.CharField(max_length=100, unique=True, db_index=True,
                             help_text='ID único en la etiqueta de la trampa')
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='trampas')
    ubicacion = models.CharField(max_length=200, help_text='Ej: Panadería, cocina, carnes')
    capacidad_litros = models.PositiveIntegerField(null=True, blank=True, verbose_name='Capacidad (litros)')
    activo = models.BooleanField(default=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='trampas_registradas')
    clave_qr = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    registrado_en = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Trampa de grasa'
        verbose_name_plural = 'Trampas de grasa'
        ordering = ['tienda', 'id_qr']

    def __str__(self):
        return f'{self.id_qr} — {self.tienda.nombre}'

    def save(self, *args, **kwargs):
        if self.pk is None:
            self.id_qr = norm.texto(self.id_qr)
        self.ubicacion = norm.frase(self.ubicacion)
        self.clave_qr = norm.clave(self.id_qr)
        super().save(*args, **kwargs)


class TipoServicio(models.TextChoices):
    ACEITE = 'aceite', 'Cambio de aceite'
    TRAMPAS = 'trampas', 'Trampas de grasa'


ICONOS = {TipoServicio.ACEITE: 'bi-droplet-half', TipoServicio.TRAMPAS: 'bi-funnel'}

# Exactamente un responsable: empresa contratista o técnico.
_UN_RESPONSABLE = (Q(empresa__isnull=False, tecnico__isnull=True)
                   | Q(empresa__isnull=True, tecnico__isnull=False))


class _Asignable(models.Model):
    empresa = models.ForeignKey(EmpresaContratista, on_delete=models.PROTECT, null=True, blank=True,
                                related_name='%(class)ss', verbose_name='Empresa contratista')
    tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                related_name='%(class)ss', verbose_name='Técnico')

    class Meta:
        abstract = True

    @property
    def asignado(self):
        """Nombre del responsable. En listados, traer empresa y tecnico con select_related."""
        if self.empresa_id:
            return self.empresa.nombre
        return self.tecnico.nombre_visible if self.tecnico_id else 'Sin asignar'

    @property
    def icono(self):
        return ICONOS.get(self.tipo, 'bi-tools')


class PlanServicio(_Asignable):
    """Recurrencia de un servicio en una tienda, sobre varios equipos."""
    tipo = models.CharField(max_length=10, choices=TipoServicio.choices)
    tienda = models.ForeignKey(Tienda, on_delete=models.CASCADE, related_name='planes_servicio')
    racks = models.ManyToManyField(Rack, blank=True, related_name='planes_servicio')
    trampas = models.ManyToManyField(TrampaGrasa, blank=True, related_name='planes_servicio')
    frecuencia = models.CharField(max_length=12, choices=Frecuencia.choices)
    fecha_inicio = models.DateField()
    tolerancia_dias = models.PositiveSmallIntegerField(default=3)
    evitar_domingos = models.BooleanField(default=True)  # lo usa planning.services.fecha_ocurrencia
    activo = models.BooleanField(default=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Plan de servicio'
        verbose_name_plural = 'Planes de servicio'
        ordering = ['pk']
        constraints = [models.CheckConstraint(condition=_UN_RESPONSABLE, name='plan_servicio_un_responsable')]

    def __str__(self):
        return f'{self.get_tipo_display()} — {self.tienda} ({self.get_frecuencia_display()})'

    def equipos_activos(self):
        rel = self.racks if self.tipo == TipoServicio.ACEITE else self.trampas
        return list(rel.filter(activo=True, tienda_id=self.tienda_id).order_by('id_qr'))


class OrdenServicio(_Asignable):
    """Una visita programada. El informe se guarda aquí mismo."""
    ticket = models.CharField(max_length=20, unique=True, editable=False)
    tipo = models.CharField(max_length=10, choices=TipoServicio.choices)
    tienda = models.ForeignKey(Tienda, on_delete=models.CASCADE, related_name='ordenes_servicio')
    plan = models.ForeignKey(PlanServicio, on_delete=models.SET_NULL, null=True, blank=True, related_name='ordenes')
    origen = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='pendientes',
                               help_text='Orden de la que quedaron estos ítems pendientes.')
    fecha_original = models.DateField()
    fecha_programada = models.DateField(db_index=True)
    tolerancia_dias = models.PositiveSmallIntegerField(default=3)
    fecha_limite = models.DateField(db_index=True)
    estado = models.CharField(max_length=15, choices=EstadoOrden.choices, default=EstadoOrden.PROGRAMADA,
                              db_index=True)
    veces_reprogramada = models.PositiveSmallIntegerField(default=0)
    reemplazada = models.BooleanField(default=False)
    notas = models.TextField(blank=True)
    programada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+')
    creada = models.DateTimeField(auto_now_add=True)

    # ── Informe ──────────────────────────────────────────────────────────────
    iniciada_en = models.DateTimeField(null=True, blank=True)
    completada_en = models.DateTimeField(null=True, blank=True)
    ejecutado_por = models.CharField(max_length=150, blank=True, verbose_name='Nombre de quien ejecuta')
    ejecutado_usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    observaciones = models.TextField(blank=True)
    # Solo en trabajos de contratistas con aplicación propia, cerrados con «Marcar como hecho».
    fecha_realizada = models.DateField(null=True, blank=True, verbose_name='Fecha de realización')
    numero_reporte = models.CharField(max_length=60, blank=True, verbose_name='Reporte del contratista')
    datos = models.JSONField(default=dict, blank=True)  # quién recibió los residuos y certificado

    class Meta:
        verbose_name = 'Orden de servicio'
        verbose_name_plural = 'Órdenes de servicio'
        ordering = ['fecha_programada', 'pk']
        constraints = [
            models.CheckConstraint(condition=_UN_RESPONSABLE, name='orden_servicio_un_responsable'),
            models.UniqueConstraint(fields=['plan', 'fecha_original'], condition=Q(reemplazada=False),
                                    name='orden_servicio_unica_por_ocurrencia'),
        ]
        indexes = [
            models.Index(fields=['estado', 'fecha_programada']),
            models.Index(fields=['empresa', 'fecha_programada']),
            models.Index(fields=['tecnico', 'fecha_programada']),
        ]

    def __str__(self):
        return f'{self.ticket} · {self.get_tipo_display()} — {self.tienda}'

    @property
    def prefijo_ticket(self):
        return PREFIJO_CONTRATISTA if self.empresa_id else PREFIJO_TICKET

    def save(self, *args, **kwargs):
        if not self.ticket:
            self.ticket = reservar_tickets(1, self.prefijo_ticket)[0]
        if self.fecha_original is None:
            self.fecha_original = self.fecha_programada
        self.fecha_limite = self.fecha_programada + timedelta(days=self.tolerancia_dias)
        super().save(*args, **kwargs)

    @property
    def cerrado(self):
        """Para las fotos: solo se cargan o quitan mientras la orden está en ejecución."""
        return self.estado != EstadoOrden.EN_EJECUCION

    @property
    def completada(self):
        return self.estado == EstadoOrden.COMPLETADA

    @property
    def esta_abierta(self):
        return self.estado in ESTADOS_ABIERTOS

    def esta_vencida(self, hoy=None):
        return self.esta_abierta and self.fecha_limite < (hoy or timezone.localdate())

    @property
    def vencida(self):
        return self.esta_vencida()

    @property
    def estado_visual(self):
        return 'vencida' if self.vencida else self.estado

    @property
    def etiqueta_estado(self):
        return 'Vencida' if self.vencida else self.get_estado_display()

    @property
    def externa(self):
        """La empresa reporta en su propia aplicación: aquí no se diligencia el informe."""
        return bool(self.empresa_id) and not self.empresa.reporta_en_sigma

    @property
    def a_tiempo(self):
        """Realizada dentro de la ventana; en las externas cuenta la fecha de realización."""
        if not self.completada or not self.completada_en:
            return None
        return (self.fecha_realizada or timezone.localdate(self.completada_en)) <= self.fecha_limite

    @property
    def puede_iniciarse(self):
        """Programada y ya dentro de su ventana (se puede adelantar la tolerancia)."""
        return (self.estado == EstadoOrden.PROGRAMADA and not self.externa
                and self.fecha_programada - timedelta(days=self.tolerancia_dias) <= timezone.localdate())


class ItemServicio(models.Model):
    """Un equipo dentro de la visita. El detalle del informe va en `datos`."""
    orden = models.ForeignKey(OrdenServicio, on_delete=models.CASCADE, related_name='items')
    rack = models.ForeignKey(Rack, on_delete=models.PROTECT, null=True, blank=True, related_name='items_servicio')
    trampa = models.ForeignKey(TrampaGrasa, on_delete=models.PROTECT, null=True, blank=True,
                               related_name='items_servicio')
    hecho = models.BooleanField(null=True, blank=True)
    motivo = models.CharField(max_length=300, blank=True)
    datos = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = 'Ítem de servicio'
        verbose_name_plural = 'Ítems de servicio'
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(
                condition=(Q(rack__isnull=False, trampa__isnull=True) | Q(rack__isnull=True, trampa__isnull=False)),
                name='item_un_solo_equipo'),
            models.UniqueConstraint(fields=['orden', 'rack'], condition=Q(rack__isnull=False),
                                    name='item_rack_unico'),
            models.UniqueConstraint(fields=['orden', 'trampa'], condition=Q(trampa__isnull=False),
                                    name='item_trampa_unica'),
        ]

    def __str__(self):
        return f'{self.orden.ticket} · {self.equipo.id_qr}'

    @property
    def equipo(self):
        return self.rack if self.rack_id else self.trampa


class TipoEventoServicio(models.TextChoices):
    PROGRAMADA = 'programada', 'Programado'
    REPROGRAMADA = 'reprogramada', 'Reprogramado'
    REASIGNADA = 'reasignada', 'Reasignado'
    INICIADA = 'iniciada', 'Inicio del trabajo'
    COMPLETADA = 'completada', 'Completado'
    NO_REALIZADA = 'no_realizada', 'No se pudo realizar'
    CANCELADA = 'cancelada', 'Cancelado'
    LIBERADA = 'liberada', 'Liberado'


class EventoServicio(models.Model):
    """Línea de tiempo del ticket. Nunca se edita ni se borra."""
    orden = models.ForeignKey(OrdenServicio, on_delete=models.CASCADE, related_name='eventos')
    momento = models.DateTimeField(default=timezone.now)
    tipo = models.CharField(max_length=20, choices=TipoEventoServicio.choices)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    detalle = models.CharField(max_length=300, blank=True)
    datos = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = 'Evento de servicio'
        verbose_name_plural = 'Línea de tiempo de servicios'
        ordering = ['momento', 'pk']

    def __str__(self):
        return f'{self.orden.ticket} {self.get_tipo_display()}'
