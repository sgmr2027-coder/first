"""Transportes: paradas de ruta de los técnicos y vales de los coordinadores.

Reglas (acordadas con Mantenimiento):
- Técnico registra paradas "solo ida": la primera del día vale $0; desde la
  segunda se cobra. Las aprueba un coordinador.
- Coordinador (y transversal) registra vales; los aprueba el Jefe. El Jefe no
  registra vales.
- Una vez enviado, quien lo registró no lo edita. El aprobador puede aprobar
  (ajustando el valor con motivo), devolver con un comentario (quien lo
  registró lo corrige y lo reenvía) o rechazar (final).
- Valores en pesos enteros. Se conservan el valor reportado y el aprobado.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from inventory.models import Tienda
from users.models import Rol

from .letras import pesos_en_letras


class TipoRegistro(models.TextChoices):
    PARADA = 'parada', 'Parada de ruta'
    VALE = 'vale', 'Vale de transporte'


class Estado(models.TextChoices):
    PENDIENTE = 'pendiente', 'Pendiente'
    DEVUELTO = 'devuelto', 'Devuelto para corregir'
    APROBADO = 'aprobado', 'Aprobado'
    RECHAZADO = 'rechazado', 'Rechazado'


class TipoTicket(models.TextChoices):
    MC = 'MC', 'MC · Mantenimiento correctivo'
    MPT = 'MP-T', 'MP-T · Preventivo técnico'


# Quién aprueba cada tipo de registro.
APRUEBAN = {
    TipoRegistro.PARADA: (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL),
    TipoRegistro.VALE: (Rol.JEFE,),
}
# Quién registra cada tipo.
REGISTRAN = {
    TipoRegistro.PARADA: (Rol.TECNICO,),
    TipoRegistro.VALE: (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL),
}
# Quién ve la línea de tiempo de auditoría (el técnico nunca).
VEN_AUDITORIA = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE, Rol.PLANEACION)


class Transporte(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='transportes')
    tipo = models.CharField(max_length=10, choices=TipoRegistro.choices)
    fecha = models.DateField()
    hora = models.TimeField(null=True, blank=True, help_text='Hora de llegada (paradas).')
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='transportes',
                               verbose_name='Establecimiento')
    secuencia = models.PositiveSmallIntegerField(default=1, help_text='Número de parada en el día (1 = inicio, $0).')
    tipo_ticket = models.CharField(max_length=5, choices=TipoTicket.choices, blank=True)
    numero_ticket = models.CharField(max_length=50, blank=True)
    orden = models.ForeignKey('planning.OrdenPreventiva', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='transportes')
    motivo = models.CharField(max_length=255, blank=True, verbose_name='Motivo u observación')
    valor_reportado = models.PositiveIntegerField(default=0)
    valor_aprobado = models.PositiveIntegerField(null=True, blank=True)
    valor_letras = models.CharField(max_length=255)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    comentario_revision = models.CharField(max_length=300, blank=True,
                                           help_text='Por qué se devolvió, se rechazó o se ajustó el valor.')
    revisado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='transportes_revisados')
    revisado_en = models.DateTimeField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Transporte'
        verbose_name_plural = 'Transportes'
        ordering = ['-fecha', '-hora', '-id']
        indexes = [
            models.Index(fields=['usuario', 'fecha'], name='transporte_usuario_fecha'),
            models.Index(fields=['tipo', 'estado', 'fecha'], name='transporte_bandeja'),
        ]

    def __str__(self):
        return f'{self.get_tipo_display()} · {self.usuario} · {self.fecha:%d/%m/%Y} · {self.tienda}'

    def save(self, *args, **kwargs):
        self.valor_letras = pesos_en_letras(self.valor_final)
        super().save(*args, **kwargs)

    @property
    def valor_final(self):
        return self.valor_aprobado if self.valor_aprobado is not None else self.valor_reportado

    @property
    def ticket(self):
        return f'{self.numero_ticket}' if self.numero_ticket else ''

    @property
    def ajustado(self):
        return self.valor_aprobado is not None and self.valor_aprobado != self.valor_reportado

    @property
    def es_parada_inicial(self):
        return self.tipo == TipoRegistro.PARADA and self.secuencia == 1

    def puede_revisar(self, user):
        return (self.estado == Estado.PENDIENTE and user.pk != self.usuario_id
                and user.rol in APRUEBAN[self.tipo])

    def puede_corregir(self, user):
        return self.estado == Estado.DEVUELTO and user.pk == self.usuario_id


class Accion(models.TextChoices):
    CREADO = 'creado', 'Registrado'
    REENVIADO = 'reenviado', 'Corregido y reenviado'
    DEVUELTO = 'devuelto', 'Devuelto para corregir'
    VALOR_AJUSTADO = 'valor_ajustado', 'Valor ajustado'
    APROBADO = 'aprobado', 'Aprobado'
    RECHAZADO = 'rechazado', 'Rechazado'


class EventoTransporte(models.Model):
    """Línea de tiempo de un registro. Nunca se edita ni se borra; el técnico no la ve."""
    transporte = models.ForeignKey(Transporte, on_delete=models.CASCADE, related_name='eventos')
    momento = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='eventos_transporte')
    accion = models.CharField(max_length=15, choices=Accion.choices)
    valor_anterior = models.PositiveIntegerField(null=True, blank=True)
    valor_nuevo = models.PositiveIntegerField(null=True, blank=True)
    comentario = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = 'Evento de transporte'
        verbose_name_plural = 'Línea de tiempo de transportes'
        ordering = ['momento', 'id']

    def __str__(self):
        return f'{self.momento:%d/%m/%Y %H:%M} {self.get_accion_display()}'

    @property
    def icono(self):
        return {
            Accion.CREADO: 'bi-plus-circle text-primary',
            Accion.REENVIADO: 'bi-arrow-repeat text-info',
            Accion.DEVUELTO: 'bi-arrow-return-left text-warning',
            Accion.VALOR_AJUSTADO: 'bi-pencil-square text-info',
            Accion.APROBADO: 'bi-check-circle-fill text-success',
            Accion.RECHAZADO: 'bi-x-circle text-danger',
        }.get(self.accion, 'bi-dot')
