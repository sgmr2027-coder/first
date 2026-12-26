"""Tandas: todos los de gestión ven el avance de sus zonas; jefe y coordinador transversal las
crean y cambian."""
from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from inventory.models import Tienda
from users.mixins import FrecuenciasRequiredMixin, GestionRequiredMixin
from users.zonas import limitar_a_zonas, zonas_visibles

from . import tandas as avance_tandas
from .models import Tanda, TandaTienda

_FECHA = {'attrs': {'type': 'date', 'class': 'form-control'}, 'format': '%Y-%m-%d'}


class _Tiendas(forms.ModelMultipleChoiceField):
    def label_from_instance(self, tienda):
        texto = f'{tienda.codigo} · {tienda.nombre}' if tienda.codigo else tienda.nombre
        return f'{texto} · {tienda.zona.nombre}' if tienda.zona else texto


class TandaForm(forms.ModelForm):
    tiendas = _Tiendas(queryset=Tienda.objects.none(), required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Tanda
        fields = ['nombre', 'inicio', 'limite_tecnicos', 'limite_aprobacion']
        widgets = {'nombre': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'}),
                   'inicio': forms.DateInput(**_FECHA), 'limite_tecnicos': forms.DateInput(**_FECHA),
                   'limite_aprobacion': forms.DateInput(**_FECHA)}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tiendas'].queryset = (Tienda.objects.select_related('zona', 'tanda_inventario__tanda')
                                           .order_by('nombre', 'pk'))
        if self.instance.pk:
            self.initial['tiendas'] = list(
                TandaTienda.objects.filter(tanda=self.instance).values_list('tienda_id', flat=True))

    def opciones(self):
        """(casilla, nombre de la otra tanda donde está, o '')."""
        otras = {pk: nombre for pk, nombre in TandaTienda.objects.exclude(tanda_id=self.instance.pk)
                 .values_list('tienda_id', 'tanda__nombre')}
        return [(casilla, otras.get(casilla.data['value'].value, '')) for casilla in self['tiendas']]

    @transaction.atomic
    def guardar(self):
        """Devuelve [(tienda, tanda anterior)] de las que se movieron desde otra."""
        tanda = self.save()
        elegidas = list(self.cleaned_data['tiendas'])
        movidas = [(a.tienda.nombre, a.tanda.nombre) for a in
                   TandaTienda.objects.filter(tienda__in=elegidas).exclude(tanda=tanda)
                   .select_related('tienda', 'tanda').order_by('tienda__nombre')]
        TandaTienda.objects.filter(tanda=tanda).exclude(tienda__in=elegidas).delete()
        for tienda in elegidas:
            TandaTienda.objects.update_or_create(tienda=tienda, defaults={'tanda': tanda})
        return movidas


class TandasView(GestionRequiredMixin, View):
    def get(self, request):
        asignaciones = limitar_a_zonas(TandaTienda.objects.select_related('tienda__zona')
                                       .order_by('tienda__nombre'), request.user)
        tandas = list(Tanda.objects.all())
        if zonas_visibles(request.user) is not None:  # solo las que tocan sus zonas
            con_tiendas = {a.tanda_id for a in asignaciones}
            tandas = [t for t in tandas if t.pk in con_tiendas]
        sin_tanda = (limitar_a_zonas(Tienda.objects.filter(tanda_inventario__isnull=True), request.user, 'zona_id')
                     .select_related('zona').order_by('nombre'))
        return render(request, 'verificaciones/tandas.html', {
            'filas': avance_tandas.avance(asignaciones, tandas),
            'sin_tanda': sin_tanda,
            'puede_editar': request.user.puede_definir_frecuencias,
        })


class TandaEditarView(FrecuenciasRequiredMixin, View):
    def _tanda(self, pk):
        return get_object_or_404(Tanda, pk=pk) if pk else Tanda()

    def _render(self, request, form):
        return render(request, 'verificaciones/tanda_form.html', {'form': form, 'tanda': form.instance})

    def get(self, request, pk=None):
        return self._render(request, TandaForm(instance=self._tanda(pk)))

    def post(self, request, pk=None):
        form = TandaForm(request.POST, instance=self._tanda(pk))
        if not form.is_valid():
            return self._render(request, form)
        movidas = form.guardar()
        messages.success(request, f'Se guardó {form.instance.nombre}.')
        if movidas:
            detalle = '; '.join(f'{tienda} (estaba en {anterior})' for tienda, anterior in movidas)
            messages.warning(request, f'Se movieron de otra tanda: {detalle}.')
        return redirect('verificaciones:tandas')
