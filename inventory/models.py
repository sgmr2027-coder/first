from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from . import normalizacion as norm


class TipoEquipoMarca(models.TextChoices):
    # 'rack' cubre toda la refrigeración: racks y unidades 1 a 1.
    RACK = 'rack', 'Refrigeración (racks y unidades)'
    PLANTA = 'planta', 'Plantas eléctricas'
    # AMBOS no incluye aires: eso lo marca aparte `Marca.para_aires`.
    AMBOS = 'ambos', 'Refrigeración y plantas'
    AIRE = 'aire', 'Aires acondicionados'
    FRIO = 'frio', 'Neveras y cámaras frigoríficas'


class Marca(models.Model):
    """Catálogo estandarizado de marcas. Lo administra el coordinador; los
    formularios de registro solo permiten marcas de este listado."""
    nombre = models.CharField(max_length=100, unique=True, help_text='Se guarda en MAYÚSCULAS.')
    tipo_equipo = models.CharField(max_length=10, choices=TipoEquipoMarca.choices, default=TipoEquipoMarca.AMBOS,
                                   verbose_name='Aplica a')
    # Una marca puede ser de racks o plantas y además fabricar aires (p. ej. CARRIER).
    para_aires = models.BooleanField(default=False, verbose_name='También para aires acondicionados')
    activo = models.BooleanField(default=True)
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    creada = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Marca'
        verbose_name_plural = 'Marcas'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre

    def clean(self):
        self.nombre = norm.texto(self.nombre)
        if not self.nombre:
            raise ValidationError({'nombre': 'Escribe el nombre de la marca.'})
        k = norm.clave(self.nombre)
        for otra in Marca.objects.exclude(pk=self.pk).only('nombre'):
            if norm.clave(otra.nombre) == k:
                raise ValidationError({'nombre': f'Ya existe la marca {otra.nombre}.'})

    def save(self, *args, **kwargs):
        self.nombre = norm.texto(self.nombre)
        if self.tipo_equipo == TipoEquipoMarca.AIRE:
            self.para_aires = True
        super().save(*args, **kwargs)

    @classmethod
    def para(cls, tipo):
        """Marcas activas que aplican a 'rack', 'unidad' (las mismas del rack), 'planta', 'aire' o 'frio'
        (neveras y cámaras: las propias, las de refrigeración y las de aires, porque el nombre de la marca
        no se repite y varias fabricantes de aires también hacen neveras)."""
        if tipo == TipoEquipoMarca.AIRE:
            return cls.objects.filter(activo=True, para_aires=True)
        if tipo == TipoEquipoMarca.FRIO:
            return cls.objects.filter(models.Q(tipo_equipo__in=[
                TipoEquipoMarca.FRIO, TipoEquipoMarca.RACK, TipoEquipoMarca.AMBOS]) | models.Q(para_aires=True),
                activo=True)
        if tipo == 'unidad':
            tipo = TipoEquipoMarca.RACK
        return cls.objects.filter(activo=True, tipo_equipo__in=[tipo, TipoEquipoMarca.AMBOS])


def validar_marca(marca, tipo):
    if marca and not Marca.para(tipo).filter(nombre=norm.texto(marca)).exists():
        raise ValidationError({'marca': f'La marca "{marca}" no está en el listado de marcas. '
                                        'Pide al coordinador que la agregue.'})


class Distrito(models.Model):
    """Agrupa zonas (p. ej. Costa 1). No limita nada: lo que se asigna es la zona."""
    nombre = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name = 'Distrito'
        verbose_name_plural = 'Distritos'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Zona(models.Model):
    """
    Zona geográfica/operativa que agrupa varias tiendas (PDVs).
    Ej: Caribe Norte, Caribe Sur, Barranquilla Metro, etc.
    """
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.CharField(max_length=255, blank=True)
    distrito = models.ForeignKey(Distrito, on_delete=models.PROTECT, null=True, blank=True, related_name='zonas')
    tiene_subzonas = models.BooleanField(
        default=False, verbose_name='Tiene subzonas',
        help_text='Sus tiendas van en las subzonas.'
    )
    principal = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='subzonas',
        limit_choices_to={'tiene_subzonas': True}, verbose_name='Subzona de',
        help_text='Solo para subzonas: la zona a la que pertenece. Toma su distrito.'
    )
    activo = models.BooleanField(default=True)
    aires_activo = models.BooleanField(
        default=False, verbose_name='Preventivo de aires acondicionados',
        help_text='Permite registrar, programar y ejecutar aires en las tiendas de esta zona.'
    )
    encargado = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='zonas_a_cargo', verbose_name='Coordinador encargado',
        limit_choices_to={'activo': True, 'rol__in': ('coordinador', 'coordinador_transversal')},
        help_text='Firma como coordinador los informes de las tiendas de esta zona.'
    )
    digito_ticket = models.CharField(
        max_length=1, blank=True, verbose_name='Primer número del ticket MC',
        validators=[RegexValidator(r'^[1-9]$', 'Escribe un número del 1 al 9.')],
        help_text='Los tickets MC de las tiendas de esta zona empiezan por este número.'
    )

    class Meta:
        verbose_name = 'Zona'
        verbose_name_plural = 'Zonas'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre

    def clean(self):
        # Errores sin campo: el listado del admin valida con formularios que no traen estos campos.
        tiene_hijas = bool(self.pk) and Zona.objects.filter(principal_id=self.pk).exists()
        if tiene_hijas and not self.tiene_subzonas:
            raise ValidationError(f'{self.nombre} todavía tiene subzonas: muévelas antes.')
        if not self.principal_id:
            return
        if self.principal_id == self.pk:
            raise ValidationError('Una zona no puede ser subzona de sí misma.')
        if self.tiene_subzonas or tiene_hijas:
            raise ValidationError('Una subzona no puede tener subzonas.')
        if not self.principal.tiene_subzonas or self.principal.principal_id:
            raise ValidationError(f'{self.principal.nombre} no está marcada como zona con subzonas.')
        self.distrito = self.principal.distrito

    def save(self, *args, **kwargs):
        # El distrito de una subzona es siempre el de su principal.
        if self.principal_id:
            self.distrito_id = self.principal.distrito_id
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = {*kwargs['update_fields'], 'distrito'}
        super().save(*args, **kwargs)
        if self.tiene_subzonas:
            self.subzonas.update(distrito=self.distrito_id)

    def ids_con_subzonas(self):
        return [self.pk, *self.subzonas.values_list('pk', flat=True)]


class Tienda(models.Model):
    """Sucursal donde está instalado el rack (Punto de Venta / Establecimiento)."""
    nombre = models.CharField(max_length=200)
    codigo = models.CharField(max_length=50, unique=True, blank=True)
    direccion = models.CharField(max_length=300, blank=True)
    zona = models.ForeignKey(
        Zona, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tiendas',
        help_text='Zona a la que pertenece este punto de venta'
    )

    class Meta:
        verbose_name = 'Tienda'
        verbose_name_plural = 'Tiendas'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre

    def clean(self):
        # Solo al ponerla en la zona: las que ya estaban cuando ganó subzonas se pueden seguir editando.
        if self.zona_id and self.zona.tiene_subzonas and not (
                self.pk and Tienda.objects.filter(pk=self.pk, zona_id=self.zona_id).exists()):
            raise ValidationError(f'{self.zona.nombre} tiene subzonas: elige una de ellas.')

    @property
    def aires_activo(self):
        """¿La zona de esta tienda trabaja aires acondicionados? Requiere select_related('zona') en listados."""
        return bool(self.zona_id) and self.zona.aires_activo


class Rack(models.Model):
    """
    Activo de refrigeración: un rack de compresores o una unidad 1 a 1 (unidad
    condensadora con un solo compresor). El QR contiene id_qr que identifica
    este registro. Las dos clases comparten el flujo de campo, pero para el
    usuario son tipos de equipo distintos.
    """
    class Clase(models.TextChoices):
        RACK = 'rack', 'Rack'
        UNIDAD = 'unidad', 'Unidad 1 a 1'

    FASES = [(1, 'Monofásica'), (3, 'Trifásica')]

    clase = models.CharField(max_length=10, choices=Clase.choices, default=Clase.RACK, db_index=True)
    id_qr = models.CharField(max_length=100, unique=True, db_index=True,
                             help_text='ID único en el código QR del rack')
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='racks')
    marca = models.CharField(max_length=100, blank=True, help_text='Del listado de marcas (MAYÚSCULAS).')
    modelo = models.CharField(max_length=100, blank=True)
    serie = models.CharField(max_length=100, blank=True, verbose_name='Número de serie')
    refigerante = models.CharField(max_length=100, blank=True, verbose_name='Refrigerante',
                                   choices=norm.REFRIGERANTE_CHOICES)
    ubicacion = models.CharField(max_length=200, blank=True,
                                 help_text='Ej: Bodega norte, Pasillo 3')
    compresores_media = models.PositiveSmallIntegerField(default=0,
                                                         verbose_name='Cantidad compresores media')
    compresores_baja = models.PositiveSmallIntegerField(default=0,
                                                        verbose_name='Cantidad compresores baja')
    # Datos de placa que solo se usan en las unidades 1 a 1.
    potencia_hp = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                      verbose_name='Potencia (HP)')
    capacidad_btu = models.PositiveIntegerField(null=True, blank=True, verbose_name='Capacidad (BTU/h)')
    voltaje = models.CharField(max_length=30, blank=True)
    fases = models.PositiveSmallIntegerField(choices=FASES, null=True, blank=True)
    corriente_nominal = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                            verbose_name='Corriente nominal (A)')
    corriente_maxima = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                           verbose_name='Corriente máxima (A)')
    activo = models.BooleanField(default=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='racks_registrados')
    # Claves normalizadas (solo letras y números) para detectar duplicados con un índice.
    clave_qr = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    clave_serie = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    registrado_en = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Rack'
        verbose_name_plural = 'Racks'
        ordering = ['tienda', 'id_qr']

    def __str__(self):
        return f'{self.id_qr} — {self.tienda.nombre}'

    def clean(self):
        validar_marca(self.marca, 'rack')
        if self.es_unidad and self.total_compresores != 1:
            raise ValidationError('Una unidad 1 a 1 debe tener exactamente 1 compresor.')

    def save(self, *args, **kwargs):
        # Estandarización. El código QR solo se normaliza al crear (los ya impresos no se tocan).
        if self.pk is None:
            self.id_qr = norm.texto(self.id_qr)
        self.marca, self.modelo, self.serie = norm.texto(self.marca), norm.texto(self.modelo), norm.texto(self.serie)
        self.refigerante = norm.refrigerante(self.refigerante)
        self.ubicacion = norm.frase(self.ubicacion)
        self.voltaje = norm.frase(self.voltaje)
        self.clave_qr, self.clave_serie = norm.clave(self.id_qr), norm.clave(self.serie)
        super().save(*args, **kwargs)

    @property
    def es_unidad(self):
        return self.clase == self.Clase.UNIDAD

    @property
    def nombre_tipo(self):
        """'Rack' o 'Unidad 1 a 1'."""
        return self.get_clase_display()

    @property
    def icono(self):
        return 'bi-fan' if self.es_unidad else 'bi-snow'

    @property
    def total_compresores(self):
        return (self.compresores_media or 0) + (self.compresores_baja or 0)


class Compresor(models.Model):
    """
    Detalle técnico de cada compresor individual en un rack.
    """
    class Temperatura(models.TextChoices):
        MEDIA = 'media', 'Media Temperatura'
        BAJA = 'baja', 'Baja Temperatura'

    rack = models.ForeignKey(Rack, on_delete=models.CASCADE, related_name='detalles_compresores')
    numero = models.PositiveSmallIntegerField(help_text='Ej: 1, 2, 3...')
    temperatura = models.CharField(max_length=10, choices=Temperatura.choices)
    modelo = models.CharField(max_length=100, blank=True)
    serie = models.CharField(max_length=100, blank=True, verbose_name='Número de serie')
    clave_serie = models.CharField(max_length=100, blank=True, db_index=True, editable=False)

    class Meta:
        verbose_name = 'Detalle de compresor'
        verbose_name_plural = 'Detalles de compresores'
        ordering = ['rack', 'temperatura', 'numero']
        unique_together = ['rack', 'numero']

    def __str__(self):
        return f'C{self.numero} ({self.get_temperatura_display()}) — {self.rack.id_qr}'

    def save(self, *args, **kwargs):
        self.modelo, self.serie = norm.texto(self.modelo), norm.texto(self.serie)
        self.clave_serie = norm.clave(self.serie)
        super().save(*args, **kwargs)

# ─────────────────────────────────────────────────────────────────────────────
# PLANTA ELÉCTRICA
# ─────────────────────────────────────────────────────────────────────────────

class PlantaElectrica(models.Model):
    """
    Activo (planta eléctrica / generador). El QR contiene id_qr que identifica este registro.
    Sigue la misma lógica que Rack.
    """
    id_qr = models.CharField(
        max_length=100, unique=True, db_index=True,
        help_text='ID único en el código QR de la planta'
    )
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='plantas_electricas')
    marca = models.CharField(max_length=100, blank=True)
    modelo = models.CharField(max_length=100, blank=True)
    serie = models.CharField(max_length=100, blank=True, verbose_name='Número de serie')
    capacidad_kva = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        verbose_name='Capacidad (KVA)'
    )
    ubicacion = models.CharField(max_length=200, blank=True,
                                 help_text='Ej: Patio trasero, Cuarto de máquinas')
    activo = models.BooleanField(default=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='plantas_registradas')
    # Claves normalizadas (solo letras y números) para detectar duplicados con un índice.
    clave_qr = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    clave_serie = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    registrado_en = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Planta Eléctrica'
        verbose_name_plural = 'Plantas Eléctricas'
        ordering = ['tienda', 'id_qr']

    def __str__(self):
        return f'{self.id_qr} — {self.tienda.nombre}'

    nombre_tipo = 'Planta'
    icono = 'bi-lightning-charge'

    def clean(self):
        validar_marca(self.marca, 'planta')

    def save(self, *args, **kwargs):
        if self.pk is None:
            self.id_qr = norm.texto(self.id_qr)
        self.marca, self.modelo, self.serie = norm.texto(self.marca), norm.texto(self.modelo), norm.texto(self.serie)
        self.ubicacion = norm.frase(self.ubicacion)
        self.clave_qr, self.clave_serie = norm.clave(self.id_qr), norm.clave(self.serie)
        super().save(*args, **kwargs)


class RegistroPlanta(models.Model):
    """
    Checklist de revisión mensual de una PlantaElectrica.
    Mapea campo a campo el 'Formato de Revisión Mensual de Plantas Eléctricas' de Olímpica.
    """

    class EstadoGeneral(models.TextChoices):
        BUENO   = 'bueno',   'Bueno'
        REGULAR = 'regular', 'Regular'
        MALO    = 'malo',    'Malo'
        NA      = 'na',      'N/A'

    # ── Identificación ───────────────────────────────────────────────────────
    planta      = models.ForeignKey(PlantaElectrica, on_delete=models.PROTECT, related_name='registros')
    tecnico     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='registros_planta')
    fecha       = models.DateField()
    hora_inicio = models.DateTimeField(auto_now_add=True)
    hora_fin    = models.DateTimeField(null=True, blank=True)
    cerrado     = models.BooleanField(default=False)

    # ── Batería ──────────────────────────────────────────────────────────────
    bateria_cantidad          = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Cantidad de baterías')
    bateria_modelo            = models.CharField(max_length=100, blank=True, verbose_name='Modelo de batería')
    bateria_fecha_instalacion = models.DateField(null=True, blank=True, verbose_name='Fecha instalación batería')
    bateria_estado_cargador   = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Estado cargador')
    bateria_nivel_carga       = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Nivel de carga')

    # ── Fluidos y componentes ────────────────────────────────────────────────
    fugas_aceite_combustible = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Fugas aceite/combustible')
    nivel_combustible        = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Nivel combustible')
    tipo_radiador            = models.CharField(max_length=100, blank=True, verbose_name='Tipo de radiador')
    nivel_agua_radiador      = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Nivel agua radiador')
    nivel_aceite             = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Nivel de aceite')
    horas_funcionamiento     = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True, verbose_name='Horas de funcionamiento')
    obstruccion              = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Obstrucción')

    # ── Voltajes L-L (línea a línea) ─────────────────────────────────────────
    voltaje_l1l2 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L1-L2')
    voltaje_l2l3 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L2-L3')
    voltaje_l1l3 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L1-L3')

    # ── Voltajes L-N (línea a neutro) ────────────────────────────────────────
    voltaje_l1n = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L1-N')
    voltaje_l2n = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L2-N')
    voltaje_l3n = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje L3-N')

    # ── Amperajes ────────────────────────────────────────────────────────────
    amperaje_a1 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Amperaje A1')
    amperaje_a2 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Amperaje A2')
    amperaje_a3 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Amperaje A3')

    # ── Lectura de datos ─────────────────────────────────────────────────────
    voltaje_generador  = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje generador')
    frecuencia_hz      = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='Frecuencia (Hz)')
    rpm                = models.PositiveIntegerField(null=True, blank=True, verbose_name='RPM')
    voltaje_dc_cargador= models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name='Voltaje DC cargador')

    # ── Arranque / Prueba de transferencia ───────────────────────────────────
    arranque_vacio             = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Arranque en vacío')
    prueba_transferencia_carga = models.CharField(max_length=20, choices=EstadoGeneral.choices, blank=True, verbose_name='Prueba transferencia con carga')

    # ── Observaciones ────────────────────────────────────────────────────────
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Registro de Revisión Planta'
        verbose_name_plural = 'Registros de Revisión Plantas'
        ordering = ['-fecha', '-hora_inicio']
        indexes = [
            models.Index(fields=['-hora_inicio'], name='registro_planta_inicio'),
            models.Index(fields=['tecnico', 'cerrado'], name='registro_planta_tec_abierto'),
        ]

    def __str__(self):
        return f'Rev. {self.planta.id_qr} — {self.fecha}'

    def marcar_cerrado(self):
        self.cerrado = True
        self.save()

    @property
    def duracion_minutos(self):
        if self.hora_fin and self.hora_inicio:
            return round((self.hora_fin - self.hora_inicio).total_seconds() / 60)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# AIRE ACONDICIONADO
# ─────────────────────────────────────────────────────────────────────────────

SIN_AIRES = 'El preventivo de aires acondicionados no está activo en la zona de esa tienda.'


class AireAcondicionado(models.Model):
    """
    Aire acondicionado de un punto de venta. Se programa aire por aire, pero se
    revisan todos en una sola visita (operations.VisitaAires). Solo en tiendas de
    zonas con `aires_activo`.
    """
    class Tipo(models.TextChoices):
        MINI_SPLIT = 'mini_split', 'Mini split'
        PISO_TECHO = 'piso_techo', 'Piso techo'
        CASSETTE = 'cassette', 'Cassette'
        CENTRAL = 'central', 'Central / paquete'
        OTRO = 'otro', 'Otro'

    nombre_tipo = 'Aire acondicionado'
    icono = 'bi-thermometer-snow'

    id_qr = models.CharField(max_length=100, unique=True, db_index=True,
                             help_text='ID único en el código QR del aire')
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='aires')
    tipo = models.CharField(max_length=12, choices=Tipo.choices)
    marca = models.CharField(max_length=100, blank=True)
    modelo = models.CharField(max_length=100, blank=True)
    serie = models.CharField(max_length=100, blank=True, verbose_name='Número de serie')
    capacidad_btu = models.PositiveIntegerField(null=True, blank=True, verbose_name='Capacidad (BTU/h)')
    refigerante = models.CharField(max_length=100, blank=True, verbose_name='Refrigerante',
                                   choices=norm.REFRIGERANTE_CHOICES)
    voltaje = models.CharField(max_length=30, blank=True)
    fases = models.PositiveSmallIntegerField(choices=Rack.FASES, null=True, blank=True)
    ubicacion = models.CharField(max_length=200, help_text='Ej: Oficina administrativa, cajas')
    activo = models.BooleanField(default=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='aires_registrados')
    clave_qr = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    clave_serie = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    registrado_en = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Aire acondicionado'
        verbose_name_plural = 'Aires acondicionados'
        ordering = ['tienda', 'id_qr']

    def __str__(self):
        return f'{self.id_qr} — {self.tienda.nombre}'

    def clean(self):
        validar_marca(self.marca, 'aire')
        # Solo al registrar: desactivar una zona no invalida lo que ya existe.
        if self.pk is None and self.tienda_id and not self.tienda.aires_activo:
            raise ValidationError({'tienda': SIN_AIRES})

    def save(self, *args, **kwargs):
        if self.pk is None:
            self.id_qr = norm.texto(self.id_qr)
        self.marca, self.modelo, self.serie = norm.texto(self.marca), norm.texto(self.modelo), norm.texto(self.serie)
        self.refigerante = norm.refrigerante(self.refigerante)
        self.ubicacion = norm.frase(self.ubicacion)
        self.voltaje = norm.frase(self.voltaje)
        self.clave_qr, self.clave_serie = norm.clave(self.id_qr), norm.clave(self.serie)
        super().save(*args, **kwargs)


# ─────────────────────────────────────────────────────────────────────────────
# NEVERAS Y CÁMARAS FRIGORÍFICAS
# ─────────────────────────────────────────────────────────────────────────────

MAX_FILAS = 30  # módulos de una nevera o evaporadores de una cámara


class EquipoFrio(models.Model):
    """
    Base de neveras y cámaras frigoríficas. Se conectan a un rack, a una unidad 1 a 1
    (las dos son un Rack) o, las neveras, traen su propio compresor. No tienen
    preventivo propio: solo correctivos.
    """
    class Conexion(models.TextChoices):
        RACK = 'rack', 'Rack'
        UNIDAD = 'unidad', 'Unidad 1 a 1'
        AUTOCONTENIDA = 'autocontenida', 'Autocontenida'

    class Defrost(models.TextChoices):
        GAS_CALIENTE = 'gas_caliente', 'Gas caliente'
        RESISTENCIA = 'resistencia', 'Resistencia'
        AIRE_FORZADO = 'aire_forzado', 'Aire forzado'

    id_qr = models.CharField(max_length=100, unique=True, db_index=True, verbose_name='Código del equipo')
    tienda = models.ForeignKey(Tienda, on_delete=models.PROTECT, related_name='%(class)ss')
    marca = models.CharField(max_length=100, blank=True)
    modelo = models.CharField(max_length=100, blank=True)
    serie = models.CharField(max_length=100, blank=True, verbose_name='Número de serie')
    ubicacion = models.CharField(max_length=200, blank=True, verbose_name='Ubicación')
    conexion = models.CharField(max_length=15, choices=Conexion.choices, verbose_name='Conexión')
    rack = models.ForeignKey(Rack, on_delete=models.PROTECT, null=True, blank=True, related_name='%(class)ss',
                             verbose_name='Rack o unidad 1 a 1')
    defrost = models.CharField(max_length=15, choices=Defrost.choices)
    activo = models.BooleanField(default=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='%(class)ss_registradas')
    clave_qr = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    clave_serie = models.CharField(max_length=100, blank=True, db_index=True, editable=False)
    registrado_en = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        abstract = True
        ordering = ['tienda', 'id_qr']

    def __str__(self):
        return f'{self.id_qr} — {self.tienda.nombre}'

    @property
    def nombre_en_lista(self):
        return self.nombre_tipo

    def errores(self):
        """{campo: mensaje} de las reglas propias. También vacía lo que no aplica."""
        errores = {}
        if self.conexion == self.Conexion.AUTOCONTENIDA:
            self.rack = None
        elif self.conexion in (self.Conexion.RACK, self.Conexion.UNIDAD):
            unidad = self.conexion == self.Conexion.UNIDAD
            cual = 'la unidad 1 a 1' if unidad else 'el rack'
            if not self.rack_id:
                errores['rack'] = f'Elige {cual} al que está conectada.'
            elif self.rack.clase != self.conexion:
                errores['rack'] = f'Elige {cual}: {self.rack.id_qr} es {self.rack.nombre_tipo.lower()}.'
            elif self.tienda_id and self.rack.tienda_id != self.tienda_id:
                errores['rack'] = f'{self.rack.nombre_tipo} {self.rack.id_qr} no es de esta tienda.'
        return errores

    def clean(self):
        errores = self.errores()
        try:
            validar_marca(self.marca, TipoEquipoMarca.FRIO)
        except ValidationError as e:
            errores.update(e.message_dict)
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        if self.pk is None:
            self.id_qr = norm.texto(self.id_qr)
        self.marca, self.modelo, self.serie = norm.texto(self.marca), norm.texto(self.modelo), norm.texto(self.serie)
        self.ubicacion = norm.frase(self.ubicacion)
        self.clave_qr, self.clave_serie = norm.clave(self.id_qr), norm.clave(self.serie)
        super().save(*args, **kwargs)


class Nevera(EquipoFrio):
    class Forma(models.TextChoices):
        MURAL = 'mural', 'Mural'
        SEMIMURAL = 'semimural', 'Semimural'
        OTRA = 'otra', 'Otra'

    nombre_tipo = 'Nevera'
    icono = 'bi-door-closed'
    CAMPOS_COMPRESOR = ('compresor_marca', 'compresor_modelo', 'compresor_rla', 'compresor_lra',
                        'compresor_voltaje')

    forma = models.CharField(max_length=10, choices=Forma.choices)
    forma_otra = models.CharField(max_length=60, blank=True, verbose_name='¿Cuál forma?')
    # Solo las autocontenidas.
    compresor_marca = models.CharField(max_length=100, blank=True, verbose_name='Marca del compresor')
    compresor_modelo = models.CharField(max_length=100, blank=True, verbose_name='Modelo del compresor')
    compresor_rla = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                        verbose_name='RLA del compresor (A)')
    compresor_lra = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                        verbose_name='LRA del compresor (A)')
    compresor_voltaje = models.CharField(max_length=30, blank=True, verbose_name='Voltaje del compresor')

    class Meta(EquipoFrio.Meta):
        verbose_name = 'Nevera'
        verbose_name_plural = 'Neveras'

    @property
    def aviso_compresor(self):
        """Aviso (no error) cuando la corriente de arranque no supera a la de trabajo."""
        rla, lra = self.compresor_rla, self.compresor_lra
        if rla is not None and lra is not None and lra <= rla:
            return 'Revisa el compresor: el LRA (arranque) normalmente es mayor que el RLA (trabajo).'
        return ''

    def errores(self):
        errores = super().errores()
        if self.forma != self.Forma.OTRA:
            self.forma_otra = ''
        elif not norm.oracion(self.forma_otra):
            errores['forma_otra'] = 'Escribe cuál es la forma.'
        if self.conexion == self.Conexion.AUTOCONTENIDA:
            for campo in self.CAMPOS_COMPRESOR:
                valor = getattr(self, campo)
                if valor is None or not str(valor).strip():
                    errores[campo] = 'Es obligatorio en las neveras autocontenidas.'
                elif campo in ('compresor_rla', 'compresor_lra') and valor <= 0:
                    errores[campo] = 'Debe ser mayor que 0.'
        else:
            for campo in self.CAMPOS_COMPRESOR:
                setattr(self, campo, None if campo in ('compresor_rla', 'compresor_lra') else '')
        return errores

    def save(self, *args, **kwargs):
        self.forma_otra = norm.oracion(self.forma_otra)
        self.compresor_marca = norm.texto(self.compresor_marca)
        self.compresor_modelo = norm.texto(self.compresor_modelo)
        self.compresor_voltaje = norm.frase(self.compresor_voltaje)
        super().save(*args, **kwargs)


class CamaraFrigorifica(EquipoFrio):
    """Cuarto frío de conservación o de congelación."""
    class Temperatura(models.TextChoices):
        CONSERVACION = 'conservacion', 'Conservación'
        CONGELACION = 'congelacion', 'Congelación'

    nombre_tipo = 'Cámara frigorífica'
    icono = 'bi-box-seam'

    temperatura = models.CharField(max_length=12, choices=Temperatura.choices)

    class Meta(EquipoFrio.Meta):
        verbose_name = 'Cámara frigorífica'
        verbose_name_plural = 'Cámaras frigoríficas'

    @property
    def nombre_en_lista(self):
        return f'{self.nombre_tipo} · {self.get_temperatura_display()}'

    def errores(self):
        errores = super().errores()
        if self.conexion == self.Conexion.AUTOCONTENIDA:
            errores['conexion'] = 'Una cámara frigorífica se conecta a un rack o a una unidad 1 a 1.'
        return errores


class FilaFrio(models.Model):
    """Un módulo de nevera o un evaporador de cámara."""
    numero = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(MAX_FILAS)])
    medida_m = models.DecimalField(max_digits=6, decimal_places=2, verbose_name='Medida (metros lineales)')
    motores = models.PositiveSmallIntegerField(verbose_name='Cantidad de motores')
    vatiaje = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                  verbose_name='Vatiaje de cada motor (W)')
    voltaje = models.CharField(max_length=30, blank=True, verbose_name='Voltaje de los motores')

    class Meta:
        abstract = True
        ordering = ['numero']

    def clean(self):
        errores = {}
        if self.medida_m is not None and self.medida_m <= 0:
            errores['medida_m'] = 'La medida debe ser mayor que 0.'
        if self.motores:
            if self.vatiaje is None or self.vatiaje <= 0:
                errores['vatiaje'] = 'Escribe el vatiaje de los motores (mayor que 0).'
            if not norm.frase(self.voltaje):
                errores['voltaje'] = 'Escribe el voltaje de los motores.'
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        self.voltaje = norm.frase(self.voltaje)
        super().save(*args, **kwargs)


class ModuloNevera(FilaFrio):
    nevera = models.ForeignKey(Nevera, on_delete=models.CASCADE, related_name='modulos')

    class Meta(FilaFrio.Meta):
        verbose_name = 'Módulo'
        verbose_name_plural = 'Módulos'
        constraints = [models.UniqueConstraint(fields=['nevera', 'numero'], name='modulo_numero_por_nevera')]

    def __str__(self):
        return f'Módulo {self.numero} — {self.nevera.id_qr}'


class Evaporador(FilaFrio):
    camara = models.ForeignKey(CamaraFrigorifica, on_delete=models.CASCADE, related_name='evaporadores')

    class Meta(FilaFrio.Meta):
        verbose_name = 'Evaporador'
        verbose_name_plural = 'Evaporadores'
        constraints = [models.UniqueConstraint(fields=['camara', 'numero'], name='evaporador_numero_por_camara')]

    def __str__(self):
        return f'Evaporador {self.numero} — {self.camara.id_qr}'


# ─────────────────────────────────────────────────────────────────────────────
# ASIGNACIÓN DE PREVENTIVOS (Técnico ↔ Tienda ↔ Especialidad)
# ─────────────────────────────────────────────────────────────────────────────
class Especialidad(models.TextChoices):
    RACKS = 'racks', 'Racks'
    PLANTAS = 'plantas', 'Plantas Eléctricas'
    AIRES = 'aires', 'Aires acondicionados'
class AsignacionTecnico(models.Model):
    """
    Define qué punto de venta (Tienda) tiene a cargo cada técnico para el
    mantenimiento preventivo, en cada especialidad (Racks o Plantas).
    Es la base para calcular la cobertura de preventivos por técnico.
    """
    tecnico = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='asignaciones_preventivo'
    )
    tienda = models.ForeignKey(
        Tienda, on_delete=models.CASCADE, related_name='asignaciones_preventivo'
    )
    especialidad = models.CharField(max_length=10, choices=Especialidad.choices)
    activo = models.BooleanField(default=True)
    class Meta:
        verbose_name = 'Asignación de preventivo'
        verbose_name_plural = 'Asignaciones de preventivos'
        ordering = ['especialidad', 'tienda__nombre']
        unique_together = ('tecnico', 'tienda', 'especialidad')
    def __str__(self):
        return f'{self.tecnico} — {self.tienda} — {self.get_especialidad_display()}'
