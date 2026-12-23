from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models


class Rol(models.TextChoices):
    TECNICO = 'tecnico', 'Técnico'
    COORDINADOR = 'coordinador', 'Coordinador'
    COORDINADOR_TRANSVERSAL = 'coordinador_transversal', 'Coordinador transversal'
    JEFE = 'jefe', 'Jefe'
    PLANEACION = 'planeacion', 'Planeación'
    CONTRATISTA = 'contratista', 'Contratista'


# ¿Quién puede hacer qué?
#   Coordinador              → programa preventivos y asigna/cambia técnicos.
#   Jefe                     → define la frecuencia obligatoria por tipo de equipo; ve el calendario.
#   Coordinador transversal  → ambas cosas.
#   Planeación               → solo Transportes (consulta y liquidación); no entra a preventivos.
#   Cambios de aceite y trampas de grasa (app servicios): los programan solo jefe y transversal.
#   Contratista              → usuario externo: solo los trabajos de su empresa.
ROLES_PROGRAMAN = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL)
ROLES_DEFINEN_FRECUENCIA = (Rol.JEFE, Rol.COORDINADOR_TRANSVERSAL)
ROLES_GESTION = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE)
ROLES_PROGRAMAN_SERVICIOS = (Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE)


class Tecnico(AbstractUser):
    """Usuario de SIGMA (técnico, coordinador, coordinador transversal, jefe, planeación o contratista).
    Solo usuarios activos pueden hacer login."""
    rol = models.CharField(max_length=30, choices=Rol.choices, default=Rol.TECNICO)
    activo = models.BooleanField(default=True)
    nombre_completo = models.CharField(max_length=200, blank=True)
    # En coordinadores LIMITA lo que ven (users/zonas.py); en técnicos solo ORIENTA.
    zonas = models.ManyToManyField(
        'inventory.Zona', blank=True, related_name='usuarios', verbose_name='Zonas',
        help_text='Coordinador: solo ve las tiendas de estas zonas (sin zonas, ve todas). '
                  'Técnico: su zona habitual; puede trabajar en cualquiera.',
    )

    # Solo para el rol contratista: la empresa de la que es empleado.
    empresa = models.ForeignKey(
        'servicios.EmpresaContratista', on_delete=models.PROTECT, null=True, blank=True,
        related_name='usuarios', verbose_name='Empresa contratista',
    )

    class Meta:
        verbose_name = 'Usuario'
        verbose_name_plural = 'Usuarios'

    def __str__(self):
        return self.nombre_visible

    @property
    def nombre_visible(self):
        """Nombre para mostrar en listas y selectores: el nombre completo; el usuario solo si no hay nombre."""
        return self.get_full_name() or self.nombre_completo or self.username

    def clean(self):
        super().clean()
        if self.rol != Rol.CONTRATISTA:
            self.empresa = None
        elif not self.empresa_id:
            raise ValidationError({'empresa': 'Un contratista necesita la empresa a la que pertenece.'})
        elif not self.empresa.reporta_en_sigma:
            raise ValidationError({'empresa': f'{self.empresa.nombre} reporta en su propia aplicación: '
                                              'no se le crean usuarios en SIGMA.'})

    def save(self, *args, **kwargs):
        if not self.nombre_completo and (self.first_name or self.last_name):
            self.nombre_completo = f'{self.first_name or ""} {self.last_name or ""}'.strip()
        super().save(*args, **kwargs)

    @property
    def is_tecnico(self):
        return self.rol == Rol.TECNICO

    @property
    def is_gestion(self):
        """Coordinador, coordinador transversal o jefe."""
        return self.rol in ROLES_GESTION

    @property
    def puede_programar(self):
        return self.rol in ROLES_PROGRAMAN

    @property
    def puede_definir_frecuencias(self):
        return self.rol in ROLES_DEFINEN_FRECUENCIA

    @property
    def puede_programar_servicios(self):
        """Cambios de aceite y trampas de grasa."""
        return self.rol in ROLES_PROGRAMAN_SERVICIOS

    @property
    def is_contratista(self):
        return self.rol == Rol.CONTRATISTA

    @property
    def is_jefe(self):
        return self.rol == Rol.JEFE

    @property
    def is_planeacion(self):
        return self.rol == Rol.PLANEACION

    def pagina_inicio(self):
        # Coordinadores y jefe entran a Reportes (historial de visitas con PDF), como antes.
        if self.is_gestion:
            return 'analytics:dashboard'
        if self.is_planeacion:
            return 'transportes:bandeja'
        if self.is_contratista:
            return 'servicios:mis'
        return 'operations:scanner'
