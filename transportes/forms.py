import re
from datetime import datetime, timedelta

from django import forms
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from inventory.models import Tienda
from planning.models import OrdenPreventiva, formatear_ticket
from servicios import permisos as permisos_servicios
from users.zonas import limitar_a_zonas

from .models import Estado, TipoRegistro, TipoTicket, Transporte
from .services import paradas_del_dia

VALOR_MAXIMO = 1_000_000  # evita ceros de más por error de digitación


def normalizar_ticket(tipo, numero):
    """MP-T: '123', 'mpt 123' o 'MP-T000123' → 'MP-T000123'. MC: mayúsculas sin espacios."""
    numero = (numero or '').strip().upper()
    if tipo == TipoTicket.MPT:
        digitos = re.sub(r'\D', '', numero)
        return formatear_ticket(int(digitos)) if digitos else ''
    return re.sub(r'\s+', '', numero)


def es_mp_c(texto):
    return bool(re.match(r'^\s*MP\s*-?\s*C', (texto or '').upper()))


class TransporteForm(forms.Form):
    fecha = forms.DateField(widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'class': 'form-control'}))
    hora = forms.TimeField(required=False, label='Hora de llegada',
                           widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'form-control'}))
    tienda = forms.ModelChoiceField(queryset=Tienda.objects.order_by('nombre'), label='Establecimiento',
                                    empty_label='Elige el establecimiento',
                                    widget=forms.Select(attrs={'class': 'form-select'}))
    tipo_ticket = forms.ChoiceField(required=False, label='Tipo de ticket',
                                    choices=[('', 'Sin ticket')] + list(TipoTicket.choices),
                                    widget=forms.Select(attrs={'class': 'form-select'}))
    numero_ticket = forms.CharField(required=False, max_length=50, label='Número de ticket',
                                    widget=forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'}))
    motivo = forms.CharField(required=False, max_length=255, label='Motivo u observación',
                             widget=forms.TextInput(attrs={'class': 'form-control'}))
    valor = forms.IntegerField(required=False, min_value=0, max_value=VALOR_MAXIMO, label='Valor en pesos',
                               widget=forms.NumberInput(attrs={'class': 'form-control', 'inputmode': 'numeric',
                                                               'step': 50, 'min': 0}))

    def __init__(self, *args, usuario, tipo, instancia=None, **kwargs):
        self.usuario, self.tipo, self.instancia = usuario, tipo, instancia
        if instancia is not None and not kwargs.get('data') and not (args and args[0]):
            kwargs['initial'] = {
                'fecha': instancia.fecha, 'hora': instancia.hora, 'tienda': instancia.tienda_id,
                'tipo_ticket': instancia.tipo_ticket, 'numero_ticket': instancia.numero_ticket,
                'motivo': instancia.motivo, 'valor': instancia.valor_reportado,
            }
        super().__init__(*args, **kwargs)
        # Coordinador con zonas: solo sus tiendas (más la que ya tenía el registro que corrige).
        tiendas = limitar_a_zonas(Tienda.objects.all(), usuario, 'zona_id')
        if instancia is not None:
            tiendas = Tienda.objects.filter(Q(pk__in=tiendas) | Q(pk=instancia.tienda_id))
        self.fields['tienda'].queryset = tiendas.order_by('nombre')
        self.fields['tienda'].label_from_instance = lambda t: f'{t.nombre} · {t.codigo}' if t.codigo else t.nombre
        hoy = timezone.localdate()
        self.fecha_minima = hoy - timedelta(days=settings.TRANSPORTES_DIAS_ATRAS)
        self.fields['fecha'].widget.attrs.update(min=self.fecha_minima.isoformat(), max=hoy.isoformat())
        if not self.initial.get('fecha'):
            self.initial['fecha'] = hoy
        if tipo == TipoRegistro.PARADA:
            self.fields['hora'].required = True
            self.fields['tipo_ticket'].required = True
            self.fields['tipo_ticket'].choices = list(TipoTicket.choices)
            self.fields['numero_ticket'].required = True
            self.fields['motivo'].max_length = 150
            self.fields['motivo'].label = 'Observación (opcional)'
            self.fields['motivo'].widget.attrs['maxlength'] = 150
        else:
            self.fields['hora'].widget = forms.HiddenInput()
            self.fields['motivo'].label = 'Motivo operativo'
            self.fields['valor'].required = True

    # Paradas vigentes por fecha (para que la pantalla sepa cuál sería la primera del día).
    def paradas_por_fecha(self):
        if self.tipo != TipoRegistro.PARADA:
            return {}
        datos = {}
        qs = Transporte.objects.filter(
            usuario=self.usuario, tipo=TipoRegistro.PARADA, fecha__gte=self.fecha_minima,
        ).exclude(estado=Estado.RECHAZADO)
        if self.instancia is not None:
            qs = qs.exclude(pk=self.instancia.pk)
        for t in qs.order_by('hora'):
            d = datos.setdefault(t.fecha.isoformat(), {'paradas': 0, 'ultima': ''})
            d['paradas'] += 1
            d['ultima'] = t.hora.strftime('%H:%M') if t.hora else ''
        return datos

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        hoy = timezone.localdate()
        if fecha > hoy:
            raise forms.ValidationError('No se pueden registrar fechas futuras.')
        if fecha < self.fecha_minima:
            raise forms.ValidationError(
                f'Solo se puede registrar hasta {settings.TRANSPORTES_DIAS_ATRAS} días atrás '
                f'(desde el {self.fecha_minima:%d/%m/%Y}).')
        return fecha

    def clean(self):
        cd = super().clean()
        tipo_ticket, numero = cd.get('tipo_ticket', ''), cd.get('numero_ticket', '')
        if es_mp_c(numero) or es_mp_c(tipo_ticket):
            self.add_error('numero_ticket', 'Los tickets MP-C (preventivo de contratistas) no se registran en Transportes.')
            return cd
        if numero and not tipo_ticket:
            self.add_error('tipo_ticket', 'Elige si el ticket es MC o MP-T.')
        if tipo_ticket and not numero:
            self.add_error('numero_ticket', 'Escribe el número del ticket.')
        if tipo_ticket and numero:
            numero = normalizar_ticket(tipo_ticket, numero)
            cd['numero_ticket'] = numero
            cd['orden'] = None
            if tipo_ticket == TipoTicket.MPT:
                orden = limitar_a_zonas(OrdenPreventiva.objects.filter(ticket=numero), self.usuario).first()
                # El MP-T también puede ser de un cambio de aceite o trampa (el técnico, solo los suyos).
                if not orden and not permisos_servicios.ordenes_visibles(self.usuario).filter(ticket=numero).exists():
                    self.add_error('numero_ticket', f'No existe el preventivo {numero} en SIGMA.')
                cd['orden'] = orden
            elif not re.fullmatch(r'[A-Z0-9\-_/]{2,50}', numero):
                self.add_error('numero_ticket', 'Usa solo letras, números y guiones.')
        if self.tipo == TipoRegistro.VALE and not numero and not (cd.get('motivo') or '').strip():
            self.add_error('motivo', 'Sin ticket, escribe el motivo operativo (gestión o supervisión realizada).')

        if self.tipo == TipoRegistro.PARADA and cd.get('fecha') and cd.get('hora'):
            self._validar_secuencia(cd)
        return cd

    def _validar_secuencia(self, cd):
        fecha, hora = cd['fecha'], cd['hora']
        ahora = timezone.localtime()
        if fecha == ahora.date() and datetime.combine(fecha, hora) > ahora.replace(tzinfo=None) + timedelta(minutes=15):
            self.add_error('hora', 'La hora de llegada no puede ser posterior a la hora actual.')
            return
        otras = list(paradas_del_dia(self.usuario, fecha, excluir=self.instancia))
        if self.instancia is None:
            # Ruta "solo ida": cada parada nueva va después de la última del día.
            if otras and hora <= otras[-1].hora:
                self.add_error('hora', f'La ruta va en orden: esta parada debe ser después de las '
                                       f'{otras[-1].hora:%H:%M} (tu última parada del día).')
            self.secuencia = len(otras) + 1
        else:
            # Al corregir, la parada conserva su lugar entre la anterior y la siguiente.
            antes = [o for o in otras if o.secuencia < self.instancia.secuencia]
            despues = [o for o in otras if o.secuencia > self.instancia.secuencia]
            if (antes and hora <= antes[-1].hora) or (despues and hora >= despues[0].hora):
                self.add_error('hora', 'La hora debe quedar entre la parada anterior y la siguiente del día.')
            self.secuencia = self.instancia.secuencia
        if self.secuencia == 1:
            cd['valor'] = 0
        elif cd.get('valor') in (None, ''):
            self.add_error('valor', 'Escribe el valor del trayecto desde la parada anterior.')

    def datos(self):
        """Campos para guardar en el modelo."""
        cd = self.cleaned_data
        return {
            'fecha': cd['fecha'], 'hora': cd.get('hora') if self.tipo == TipoRegistro.PARADA else None,
            'tienda': cd['tienda'], 'tipo_ticket': cd.get('tipo_ticket') or '',
            'numero_ticket': cd.get('numero_ticket') or '', 'orden': cd.get('orden'),
            'motivo': (cd.get('motivo') or '').strip(), 'valor_reportado': cd.get('valor') or 0,
        }


class RevisionForm(forms.Form):
    accion = forms.ChoiceField(choices=[('aprobar', 'Aprobar'), ('devolver', 'Devolver'), ('rechazar', 'Rechazar')])
    valor = forms.IntegerField(required=False, min_value=0, max_value=VALOR_MAXIMO)
    comentario = forms.CharField(required=False, max_length=300)
