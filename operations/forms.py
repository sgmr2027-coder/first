"""
Formularios para parámetros de entrada (check-in) y salida (check-out).
Corriente por compresor según rack; presiones fijas. Estructura en datos_entrada/datos_salida JSON.
"""
from django import forms

MAX_COMPRESORES = 24  # límite para no generar demasiados campos


# Opciones para inspección de compresores
CHOICES_ACEITE_ESTADO = [('limpio', 'Limpio'), ('sucio', 'Sucio')]
CHOICES_ACEITE_NIVEL = [('bajo', 'Bajo'), ('medio', 'Medio'), ('normal', 'Normal')]
CHOICES_RUIDO = [('bajo', 'Bajo'), ('medio', 'Medio'), ('alto', 'Alto')]
CHOICES_SI_NO = [('si', 'Sí'), ('no', 'No')]

# Opciones para inspección general del Rack
CHOICES_NIVEL_RA = [('alto', 'Alto'), ('medio', 'Medio'), ('bajo', 'Bajo')]
CHOICES_LIMPIEZA = [('limpio', 'Limpio'), ('sucio', 'Sucio')]
CHOICES_VENTILADORES = [
    ('todos_ok', 'Todos operativos'), 
    ('un_averiado', 'Un ventilador averiado'), 
    ('varios_averiados', 'Más de un ventilador averiado')
]
CHOICES_CONDICIONES = [('bueno', 'Buenas condiciones'), ('malo', 'Malas condiciones')]


def _corriente_fields(numero, etiqueta_extra=''):
    """3 campos de corriente (Amp 1/2/3) para un compresor trifásico."""
    fields = {}
    for fase in (1, 2, 3):
        label = f'Amp {fase} {etiqueta_extra}'.strip()
        fields[f'corriente{fase}_compresor_{numero}'] = forms.DecimalField(
            label=label,
            required=False,
            min_value=0,
            max_digits=6,
            decimal_places=2,
            widget=forms.NumberInput(attrs={
                'class': 'form-control',
                'step': '0.01',
                'placeholder': 'A',
                'data-label': label,
            })
        )
    return fields


def _choice_field(label, choices):
    return forms.ChoiceField(
        label=label,
        choices=[('', '—')] + choices,
        required=False,
        widget=forms.Select(attrs={
            'class': 'form-select form-select-sm',
            'data-label': label
        })
    )


def _boolean_field(label):
    return _choice_field(label, CHOICES_SI_NO)


class ParametrosEntradaForm(forms.Form):
    """
    Check-in SIMPLIFICADO: Solo corriente por compresor.
    """
    def __init__(self, *args, rack=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.rack = rack
        if rack:
            n = min(rack.total_compresores or 0, MAX_COMPRESORES)
            media = rack.compresores_media or 0
            for i in range(1, n + 1):
                etiqueta = '(media)' if i <= media else '(baja)'
                self.fields.update(_corriente_fields(i, etiqueta))

    def to_json(self):
        from decimal import Decimal
        data = {}
        for k, v in self.cleaned_data.items():
            if v is True or v is False:
                data[k] = v
            elif v is not None and v != '':
                if isinstance(v, Decimal):
                    data[k] = float(v)
                elif isinstance(v, (int, float)):
                    data[k] = v
                else:
                    data[k] = str(v)
        return data

    def get_compresores(self):
        """Helper para renderizar campos en el template (solo corriente en check-in)."""
        if not self.rack:
            return {'media': [], 'baja': []}
        groups = {'media': [], 'baja': []}
        n = min(self.rack.total_compresores or 0, MAX_COMPRESORES)
        media_count = self.rack.compresores_media or 0
        for i in range(1, n + 1):
            temp_key = 'media' if i <= media_count else 'baja'
            groups[temp_key].append({
                'numero': i,
                'corriente_1': self.get(f'corriente1_compresor_{i}'),
                'corriente_2': self.get(f'corriente2_compresor_{i}'),
                'corriente_3': self.get(f'corriente3_compresor_{i}'),
            })
        return groups
    
    def get(self, field_name):
        return self[field_name] if field_name in self.fields else None


class ParametrosSalidaForm(forms.Form):
    """
    Check-out COMPLETO: Amperajes + Presiones + Inspección Detallada + Estado General Rack.
    """
    # Presiones
    presion_succion_media = forms.DecimalField(label='Presión succión media', required=False, min_value=0, max_digits=6, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))
    presion_succion_baja = forms.DecimalField(label='Presión succión baja', required=False, min_value=0, max_digits=6, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))
    presion_descarga = forms.DecimalField(label='Presión descarga', required=False, min_value=0, max_digits=6, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))
    presion_entrada_condensacion = forms.DecimalField(label='Entrada cond.', required=False, min_value=0, max_digits=6, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))
    presion_salida_condensacion = forms.DecimalField(label='Salida cond.', required=False, min_value=0, max_digits=6, decimal_places=2, widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}))

    # Inspección de componentes del Rack
    nivel_acumulador = _choice_field('Nivel acumulador refrigerante', CHOICES_NIVEL_RA)
    ajuste_refrigerante = _boolean_field('Realizó ajuste de refrigerante')
    condensador_limpio = _choice_field('Estado condensador del rack', CHOICES_LIMPIEZA)
    ventiladores_condensadora = _choice_field('Estado ventiladores condensadora', CHOICES_VENTILADORES)
    aislamiento_tuberias = _choice_field('Estado aislamiento de tuberías', CHOICES_CONDICIONES)
    valvulas_cierre = _choice_field('Estado válvulas de cierre', CHOICES_CONDICIONES)
    manifolds_recibidores = _choice_field('Manifolds y recibidores', CHOICES_CONDICIONES)

    def __init__(self, *args, rack=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.rack = rack
        if rack and rack.es_unidad:
            self._ajustar_a_unidad(rack)
        if rack:
            n = min(rack.total_compresores or 0, MAX_COMPRESORES)
            media = rack.compresores_media or 0
            for i in range(1, n + 1):
                etiqueta = '(media)' if i <= media else '(baja)'
                self.fields.update(_corriente_fields(i, etiqueta))
                self.fields[f'estado_aceite_{i}'] = _choice_field(f'Aceite C{i}', CHOICES_ACEITE_ESTADO)
                self.fields[f'nivel_aceite_{i}'] = _choice_field(f'Nivel C{i}', CHOICES_ACEITE_NIVEL)
                self.fields[f'ruido_{i}'] = _choice_field(f'Ruido C{i}', CHOICES_RUIDO)
                self.fields[f'dispara_aceite_{i}'] = _boolean_field(f'Disc. Aceite C{i}')
                self.fields[f'dispara_presion_{i}'] = _boolean_field(f'Disc. Presión C{i}')
                self.fields[f'funciona_traxoil_{i}'] = _boolean_field(f'Traxoil C{i}')

    def _ajustar_a_unidad(self, unidad):
        """Una unidad 1 a 1 no tiene manifolds ni succión de la temperatura que no usa."""
        del self.fields['manifolds_recibidores']
        del self.fields['presion_succion_baja' if unidad.compresores_media else 'presion_succion_media']
        campo = self.fields['condensador_limpio']
        campo.label = 'Estado condensador de la unidad'
        campo.widget.attrs['data-label'] = campo.label

    def to_json(self):
        from decimal import Decimal
        data = {}
        for k, v in self.cleaned_data.items():
            if v is not None and v != '':
                if isinstance(v, Decimal): data[k] = float(v)
                elif isinstance(v, (int, float, bool)): data[k] = v
                else: data[k] = str(v)
        return data

    def get_compresores(self):
        if not self.rack: return {'media': [], 'baja': []}
        groups = {'media': [], 'baja': []}
        n = min(self.rack.total_compresores or 0, MAX_COMPRESORES)
        media_count = self.rack.compresores_media or 0
        for i in range(1, n + 1):
            temp_key = 'media' if i <= media_count else 'baja'
            groups[temp_key].append({
                'numero': i,
                'corriente_1': self[f'corriente1_compresor_{i}'],
                'corriente_2': self[f'corriente2_compresor_{i}'],
                'corriente_3': self[f'corriente3_compresor_{i}'],
                'estado_aceite': self[f'estado_aceite_{i}'],
                'nivel_aceite': self[f'nivel_aceite_{i}'],
                'ruido': self[f'ruido_{i}'],
                'dispara_aceite': self[f'dispara_aceite_{i}'],
                'dispara_presion': self[f'dispara_presion_{i}'],
                'funciona_traxoil': self[f'funciona_traxoil_{i}'],
            })
        return groups


class CierreForm(forms.Form):
    """Check-out: observación del trabajo realizado."""
    observaciones = forms.CharField(
        label='Observaciones del trabajo realizado',
        required=False,
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'rows': 4,
            'placeholder': 'Ej: Cambio de compresor, recarga de gas, ajuste de presiones...'
        })
    )


# ─────────────────────────────────────────────────────────────────────────────
# Visita de aires: checklist por aire
# ─────────────────────────────────────────────────────────────────────────────

CHOICES_ASEO = [('limpio', 'Limpio'), ('sucio', 'Sucio'), ('na', 'No aplica')]
CHOICES_ESTADO_AIRE = [('bueno', 'Bueno'), ('regular', 'Regular'), ('malo', 'Malo'), ('na', 'No aplica')]
CHOICES_RUIDO_AIRE = [('normal', 'Normal'), ('leve', 'Leve'), ('alto', 'Alto'), ('na', 'No aplica')]
CHOICES_REVISADO = [('', 'Pendiente'), ('si', 'Revisado'), ('no', 'No revisado')]

# (campo, etiqueta, opciones o unidad). El orden es el de la pantalla y el PDF.
CHECKLIST_AIRE = [
    ('filtros', 'Limpieza de filtros', CHOICES_ASEO),
    ('evaporador', 'Serpentín evaporador', CHOICES_ASEO),
    ('condensador', 'Serpentín condensador', CHOICES_ASEO),
    ('drenaje', 'Drenaje', CHOICES_ESTADO_AIRE),
    ('electrico', 'Estado eléctrico / conexiones', CHOICES_ESTADO_AIRE),
    ('ruido', 'Ruido / vibración', CHOICES_RUIDO_AIRE),
    ('presion_succion', 'Presión de succión', 'psi'),
    ('presion_descarga', 'Presión de descarga', 'psi'),
    ('amperaje', 'Amperaje', 'A'),
    ('voltaje', 'Voltaje', 'V'),
    ('temp_inyeccion', 'Temperatura de inyección', '°C'),
    ('temp_retorno', 'Temperatura de retorno', '°C'),
]


class _Medida(forms.DecimalField):
    """Número opcional que acepta coma o punto decimal."""
    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(',', '.')
        return super().to_python(value)


class RevisionAireForm(forms.Form):
    """Un aire dentro de la visita. Todo es opcional al guardar avance; las reglas
    de cierre se aplican con validar_cierre()."""
    estado = forms.ChoiceField(label='¿Se revisó?', choices=CHOICES_REVISADO, required=False,
                               widget=forms.Select(attrs={'class': 'form-select', 'data-estado': ''}))
    motivo = forms.CharField(label='Motivo por el que no se revisó', max_length=200, required=False,
                             widget=forms.TextInput(attrs={'class': 'form-control', 'maxlength': 200}))
    observacion = forms.CharField(label='Observación', max_length=200, required=False,
                                  widget=forms.TextInput(attrs={'class': 'form-control', 'maxlength': 200}))

    def __init__(self, *args, revision, **kwargs):
        self.revision = revision
        kwargs.setdefault('prefix', f'a{revision.pk}')
        kwargs.setdefault('initial', {
            **revision.datos, 'motivo': revision.motivo,
            'estado': {True: 'si', False: 'no'}.get(revision.revisado, ''),
        })
        super().__init__(*args, **kwargs)
        for nombre, etiqueta, tipo in CHECKLIST_AIRE:
            if isinstance(tipo, list):
                self.fields[nombre] = forms.ChoiceField(
                    label=etiqueta, choices=[('', '—')] + tipo, required=False,
                    widget=forms.Select(attrs={'class': 'form-select'}))
            else:
                self.fields[nombre] = _Medida(
                    label=f'{etiqueta} ({tipo})', required=False, max_digits=7, decimal_places=2,
                    min_value=-50 if tipo == '°C' else 0,
                    widget=forms.TextInput(attrs={'class': 'form-control', 'inputmode': 'decimal'}))

    def checklist(self):
        return [self[nombre] for nombre, _, _ in CHECKLIST_AIRE]

    def validar_cierre(self):
        """Marcar revisado / no revisado es lo único obligatorio (y su respaldo)."""
        if not self.is_valid() and 'estado' in self.errors:
            return
        datos = self.cleaned_data
        estado = datos.get('estado')
        if not estado:
            self.add_error('estado', 'Marca si este aire se revisó o no.')
        elif estado == 'no' and not (datos.get('motivo') or '').strip():
            self.add_error('motivo', 'Escribe por qué no se revisó.')
        elif estado == 'si' and not self.errors and not any(
                datos.get(nombre) not in (None, '') for nombre, _, _ in CHECKLIST_AIRE):
            self.add_error(None, 'Anota al menos un dato del checklist o márcalo como «No revisado».')

    def guardar(self):
        """Guarda todo lo que sí se pudo leer; un campo con error conserva su valor anterior."""
        self.is_valid()
        limpios, anterior = self.cleaned_data, self.revision.datos
        datos = {}
        for nombre in [c[0] for c in CHECKLIST_AIRE] + ['observacion']:
            if nombre in limpios:
                valor = limpios[nombre]
                if valor not in (None, ''):
                    datos[nombre] = valor if isinstance(valor, str) else float(valor)
            elif nombre in anterior:
                datos[nombre] = anterior[nombre]
        self.revision.datos = datos
        if 'estado' in limpios:
            self.revision.revisado = {'si': True, 'no': False}.get(limpios['estado'])
        if 'motivo' in limpios:
            self.revision.motivo = limpios['motivo'].strip()
        self.revision.save(update_fields=['datos', 'revisado', 'motivo'])
