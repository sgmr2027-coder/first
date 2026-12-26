"""Formularios del informe. Aquí solo se revisa la forma (límites, números y fechas legibles);
lo que hace falta para finalizar lo decide services.errores_para_enviar."""
from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError

from inventory.models import Tienda

from . import services
from .models import LIMITES, MAX_MATERIALES, MAX_SALTOS, TipoServicio

OTRO = 'otro'
FILAS_SIN_JS = 3
CANTIDAD_MAXIMA = Decimal('1000000')
SI_NO = [('si', 'Sí'), ('no', 'No')]


def _nombre_tienda(tienda):
    return f'{tienda.nombre} · {tienda.codigo}' if tienda.codigo else tienda.nombre


class CampoTienda(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(queryset=Tienda.objects.select_related('zona').order_by('nombre'), label='Punto de venta',
                         empty_label='Elige el punto de venta',
                         widget=forms.Select(attrs={'class': 'form-select'}), **kwargs)

    def label_from_instance(self, tienda):
        return _nombre_tienda(tienda)


def _campo_ticket():
    return forms.CharField(label='Ticket de servicio', widget=forms.TextInput(attrs={
        'class': 'form-control', 'inputmode': 'numeric', 'maxlength': 6, 'autocomplete': 'off',
        'placeholder': '6 números'}))


class NuevoForm(forms.Form):
    tienda = CampoTienda()
    ticket = _campo_ticket()
    rack = forms.IntegerField(required=False, widget=forms.HiddenInput)  # al venir de la ficha

    def clean(self):
        cd = super().clean()
        if cd.get('tienda') and cd.get('ticket'):
            try:
                cd['ticket'] = services.validar_ticket(cd['ticket'], cd['tienda'])
            except ValidationError as e:
                self.add_error('ticket', e)
        return cd


class TextoLimitado(forms.CharField):
    """El navegador envía \\r\\n: se normaliza antes de medir."""

    def __init__(self, limite, filas, **kwargs):
        self.limite = limite
        kwargs.setdefault('required', False)
        super().__init__(widget=forms.Textarea(attrs={
            'class': 'form-control con-contador', 'rows': filas, 'maxlength': limite}), **kwargs)

    def clean(self, value):
        texto = super().clean(str(value or '').replace('\r\n', '\n').replace('\r', '\n'))
        if len(texto) > self.limite:
            raise ValidationError(f'Máximo {self.limite} caracteres (tiene {len(texto)}).')
        if texto.count('\n') > MAX_SALTOS:
            raise ValidationError(f'Máximo {MAX_SALTOS} saltos de línea.')
        return texto


def _si_no(etiqueta):
    return forms.TypedChoiceField(label=etiqueta, choices=SI_NO, required=False, empty_value=None,
                                  coerce=lambda v: v == 'si', widget=forms.RadioSelect)


def _fecha(etiqueta):
    return forms.DateField(label=etiqueta, required=False, widget=forms.DateInput(
        format='%Y-%m-%d', attrs={'type': 'date', 'class': 'form-control'}))


def _momento(etiqueta):
    return forms.DateTimeField(label=etiqueta, required=False, widget=forms.DateTimeInput(
        format='%Y-%m-%dT%H:%M', attrs={'type': 'datetime-local', 'class': 'form-control'}))


class InformeForm(forms.Form):
    tienda = CampoTienda()
    ticket = _campo_ticket()
    equipo = forms.ChoiceField(label='Equipo', required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    equipo_otro = forms.CharField(label='¿Cuál equipo?', required=False, max_length=120,
                                  widget=forms.TextInput(attrs={'class': 'form-control'}))
    fecha_inicio = _fecha('Fecha de inicio')
    fecha_fin = _fecha('Fecha de fin')
    tipo_servicio = forms.ChoiceField(label='Tipo de servicio', required=False,
                                      choices=[('', 'Elige el tipo de servicio')] + list(TipoServicio.choices),
                                      widget=forms.Select(attrs={'class': 'form-select'}))
    descripcion = TextoLimitado(LIMITES['descripcion'], 2, label='Descripción general')
    diagnostico = TextoLimitado(LIMITES['diagnostico'], 4, label='1. Diagnóstico inicial')
    trabajo = TextoLimitado(LIMITES['trabajo'], 7, label='2. Trabajo realizado')
    conclusiones = TextoLimitado(LIMITES['conclusiones'], 4, label='4. Conclusiones')
    uso_materiales = _si_no('3. ¿Usaste materiales?')
    paro = _si_no('¿El equipo paró?')
    paro_desde = _momento('¿Cuándo paró?')
    paro_hasta = _momento('¿Cuándo volvió a funcionar?')
    producto_perdido = _si_no('¿Hubo producto perdido?')
    producto_detalle = forms.CharField(label='¿Qué producto y cuánto?', required=False, max_length=150,
                                       widget=forms.TextInput(attrs={'class': 'form-control'}))

    def __init__(self, data=None, *, informe):
        self.informe = informe
        initial = None
        if data is None:
            initial = {f: getattr(informe, f) for f in (
                'fecha_inicio', 'fecha_fin', 'tipo_servicio', 'descripcion', 'diagnostico', 'trabajo',
                'conclusiones', 'paro_desde', 'paro_hasta', 'producto_detalle')}
            initial.update(tienda=informe.tienda_id, ticket=informe.ticket[2:])
            for campo in ('uso_materiales', 'paro', 'producto_perdido'):
                valor = getattr(informe, campo)
                initial[campo] = None if valor is None else ('si' if valor else 'no')
            elegido = next((f'{c}:{getattr(informe, c + "_id")}' for c in ('rack', 'planta', 'aire')
                            if getattr(informe, c + '_id')), '')
            if not elegido and informe.equipo:
                elegido, initial['equipo_otro'] = OTRO, informe.equipo
            initial['equipo'] = elegido
        super().__init__(data, initial=initial)

        tienda = informe.tienda
        if data is not None:
            pk = str(data.get('tienda', ''))
            if pk.isdigit():
                tienda = Tienda.objects.filter(pk=pk).first() or tienda
        self.equipos = dict(services.equipos_de(tienda))
        # Un equipo que dejó de estar activo se conserva en el informe que ya lo tenía.
        if tienda.pk == informe.tienda_id:
            for campo in ('rack', 'planta', 'aire'):
                pk = getattr(informe, f'{campo}_id')
                if pk:
                    self.equipos.setdefault(f'{campo}:{pk}', informe.equipo)
        self.fields['equipo'].choices = [('', 'Elige el equipo'), *self.equipos.items(), (OTRO, 'Otro')]
        self.fields['equipo'].error_messages['invalid_choice'] = 'Ese equipo no es de este punto de venta.'

        if data is None:
            filas = informe.materiales
        else:
            filas = [{'descripcion': d.strip(), 'cantidad': c.strip(), 'unidad': u.strip()}
                     for d, c, u in zip(data.getlist('mat_descripcion'), data.getlist('mat_cantidad'),
                                        data.getlist('mat_unidad'))]
        filas = [f for f in filas if any(f.values())]
        self.filas_materiales = [
            {**f, 'cantidad': '' if f['cantidad'] == '0' else f['cantidad'].replace('.', ',')} for f in filas]
        self.filas_materiales += [{'descripcion': '', 'cantidad': '', 'unidad': ''}
                                  for _ in range(FILAS_SIN_JS - len(filas))]
        self._filas = filas
        self.errores_materiales = []

    def _materiales(self):
        """Las filas escritas, con la cantidad como texto decimal ('0' = sin escribir)."""
        if len(self._filas) > MAX_MATERIALES:
            raise ValidationError(f'Máximo {MAX_MATERIALES} materiales.')
        materiales = []
        for fila in self._filas:
            if len(fila['descripcion']) > 100 or len(fila['unidad']) > 20:
                raise ValidationError('La descripción de un material admite 100 caracteres y la unidad, 20.')
            cantidad = '0'
            if fila['cantidad']:
                try:
                    numero = Decimal(fila['cantidad'].replace(',', '.'))
                except InvalidOperation:
                    numero = None
                if (numero is None or not numero.is_finite() or not 0 < numero < CANTIDAD_MAXIMA
                        or numero != round(numero, 2)):
                    raise ValidationError('La cantidad es un número mayor que 0, con máximo dos decimales.')
                cantidad = format(numero.normalize(), 'f')
            materiales.append({'descripcion': fila['descripcion'], 'cantidad': cantidad, 'unidad': fila['unidad']})
        return materiales

    def clean(self):
        cd = super().clean()
        try:
            cd['materiales'] = self._materiales()
        except ValidationError as e:
            self.errores_materiales = e.messages
            self.add_error(None, e)
        return cd

    def datos(self):
        """Los campos del modelo que se guardan."""
        cd = self.cleaned_data
        campos = {f: cd[f] for f in (
            'tienda', 'ticket', 'fecha_inicio', 'fecha_fin', 'tipo_servicio', 'descripcion', 'diagnostico',
            'trabajo', 'conclusiones', 'uso_materiales', 'paro', 'paro_desde', 'paro_hasta', 'producto_perdido',
            'producto_detalle')}
        ticket = campos['ticket'].upper().replace(' ', '')
        campos['ticket'] = ticket if ticket.startswith('MC') else f'MC{ticket}'
        campos['materiales'] = [] if cd['uso_materiales'] is False else cd['materiales']
        if cd['paro'] is False:
            campos['paro_desde'] = campos['paro_hasta'] = None
        if cd['producto_perdido'] is False:
            campos['producto_detalle'] = ''
        tipo, _, pk = cd['equipo'].partition(':')
        campos.update(rack=None, planta=None, aire=None, equipo='')
        if tipo == OTRO:
            campos['equipo'] = cd['equipo_otro']
        elif pk:
            campos[f'{tipo}_id'] = int(pk)
            del campos[tipo]
            campos['equipo'] = self.equipos[cd['equipo']]
        return campos
