"""Aceptaciones de los textos legales y firmas electrónicas de los informes.

Nada de esto se edita: es la prueba de quién aceptó y firmó qué."""
from django.conf import settings
from django.db import models
from django.db.models import Q


class VersionDocumento(models.Model):
    """Texto exacto de una versión de un documento, tal como se le mostró a alguien."""
    tipo = models.CharField(max_length=20)
    version = models.CharField(max_length=20)
    huella = models.CharField(max_length=64)
    texto = models.TextField()
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Versión de documento'
        verbose_name_plural = 'Versiones de documentos'
        ordering = ['tipo', 'creada']
        constraints = [models.UniqueConstraint(fields=['tipo', 'version', 'huella'], name='version_documento_unica')]

    def __str__(self):
        return f'{self.tipo} v{self.version}'


class Aceptacion(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='aceptaciones')
    documento = models.ForeignKey(VersionDocumento, on_delete=models.PROTECT, related_name='aceptaciones')
    nombre = models.CharField(max_length=200)
    aceptada_en = models.DateTimeField(auto_now_add=True)
    retirada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Aceptación'
        verbose_name_plural = 'Aceptaciones'
        ordering = ['-aceptada_en', '-pk']

    def __str__(self):
        return f'{self.nombre} · {self.documento}'


class FirmaDibujada(models.Model):
    """Imagen opcional de la firma. Solo una activa por usuario."""
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='firmas_dibujadas')
    imagen = models.BinaryField()  # PNG ya recortado y reducido
    ancho = models.PositiveIntegerField()
    alto = models.PositiveIntegerField()
    autorizacion = models.ForeignKey(Aceptacion, on_delete=models.PROTECT, related_name='dibujos')
    activa = models.BooleanField(default=True)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Firma dibujada'
        verbose_name_plural = 'Firmas dibujadas'
        constraints = [models.UniqueConstraint(fields=['usuario'], condition=Q(activa=True),
                                               name='firma_dibujada_una_activa')]

    def __str__(self):
        return f'Firma dibujada de {self.usuario}'


class Papel(models.TextChoices):
    EJECUTA = 'ejecuta', 'Quien ejecuta'
    COORDINADOR = 'coordinador', 'Coordinador'
    JEFE = 'jefe', 'Jefe de Mantenimiento'


class Metodo(models.TextChoices):
    SESION = 'sesion', 'Al finalizar con su sesión'
    CONTRASENA = 'contrasena', 'Con su contraseña'


REGISTROS = ('registro_rack', 'registro_planta', 'registro_aires', 'orden_servicio', 'correctivo')


def _solo(campo):
    return Q(**{f'{c}__isnull': c != campo for c in REGISTROS})


class FirmaInforme(models.Model):
    registro_rack = models.ForeignKey('operations.RegistroActividad', null=True, blank=True,
                                      on_delete=models.PROTECT, related_name='firmas')
    registro_planta = models.ForeignKey('inventory.RegistroPlanta', null=True, blank=True,
                                        on_delete=models.PROTECT, related_name='firmas')
    registro_aires = models.ForeignKey('operations.VisitaAires', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='firmas')
    orden_servicio = models.ForeignKey('servicios.OrdenServicio', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='firmas')
    correctivo = models.ForeignKey('correctivos.InformeCorrectivo', null=True, blank=True,
                                   on_delete=models.PROTECT, related_name='firmas')
    papel = models.CharField(max_length=12, choices=Papel.choices)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='firmas_informes')
    nombre = models.CharField(max_length=200)
    cargo = models.CharField(max_length=200)
    metodo = models.CharField(max_length=12, choices=Metodo.choices)
    firmada_en = models.DateTimeField(auto_now_add=True)
    huella = models.CharField(max_length=64)
    esquema = models.PositiveSmallIntegerField()
    acuerdo = models.ForeignKey(VersionDocumento, on_delete=models.PROTECT, related_name='firmas')
    dibujo = models.ForeignKey(FirmaDibujada, null=True, blank=True, on_delete=models.PROTECT, related_name='firmas')

    class Meta:
        verbose_name = 'Firma de informe'
        verbose_name_plural = 'Firmas de informes'
        ordering = ['-firmada_en', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=(_solo('registro_rack') | _solo('registro_planta') | _solo('registro_aires')
                           | _solo('orden_servicio') | _solo('correctivo')),
                name='firma_de_un_solo_registro'),
            *[models.UniqueConstraint(fields=[c, 'papel'], condition=Q(**{f'{c}__isnull': False}),
                                      name=f'firma_unica_{c}') for c in REGISTROS],
        ]

    def __str__(self):
        return f'{self.get_papel_display()}: {self.nombre}'
