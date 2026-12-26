"""Pantallas de gestión: lo que está por aprobar y su revisión. Cada quien ve sus zonas."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from inventory.models import Tienda
from users.mixins import GestionRequiredMixin
from users.zonas import ids_de_zona, limitar_a_zonas, zona_pedida, zonas_para_filtro

from . import datos as datos_equipo
from . import fotos, services
from .forms import formulario_de, resumen
from .models import Estado, Resultado, Tipo, Verificacion


class PorAprobarView(GestionRequiredMixin, View):
    def get(self, request):
        estado = Estado.DEVUELTA if request.GET.get('estado') == Estado.DEVUELTA else Estado.ENVIADA
        zona = zona_pedida(request)
        tienda = request.GET.get('tienda', '')
        tipo = request.GET.get('tipo', '')
        tiendas = limitar_a_zonas(Tienda.objects.order_by('nombre'), request.user, 'zona_id')
        qs = limitar_a_zonas(Verificacion.objects.filter(estado=estado), request.user)
        if zona:
            tiendas = tiendas.filter(zona_id__in=ids_de_zona(zona))
            qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona))
            if tienda.isdecimal() and not tiendas.filter(pk=tienda).exists():
                tienda = ''  # quedó de la zona anterior
        if tienda.isdecimal():
            qs = qs.filter(tienda_id=tienda)
        if tipo in Tipo.values:
            qs = qs.filter(tipo=tipo)
        qs = (qs.select_related('tienda__zona', 'tecnico')
              .defer('datos_antes', 'datos_tecnico', 'datos_finales').order_by('enviada_en', 'pk'))
        filtros = request.GET.copy()
        filtros.pop('page', None)
        return render(request, 'verificaciones/por_aprobar.html', {
            'pagina': Paginator(qs, 30).get_page(request.GET.get('page')),
            'zonas': zonas_para_filtro(request.user), 'tiendas': tiendas, 'tipos': Tipo.choices,
            'f_zona': zona, 'f_tienda': tienda, 'f_tipo': tipo, 'f_estado': estado,
            'query_filtros': filtros.urlencode(),
        })


def _comparar(antes, despues):
    """Filas {etiqueta, antes, despues, cambio} a partir de dos resúmenes [(etiqueta, valor)]."""
    a, d = dict(antes), dict(despues)
    etiquetas = list(a) + [e for e in d if e not in a]
    return [{'etiqueta': e, 'antes': a.get(e, '—'), 'despues': d.get(e, '—'),
             'cambio': str(a.get(e, '—')) != str(d.get(e, '—'))} for e in etiquetas]


def _verificacion(request, pk):
    qs = Verificacion.objects.select_related('tienda__zona', 'tecnico', 'revisada_por')
    return get_object_or_404(limitar_a_zonas(qs, request.user), pk=pk)


def _render(request, v, form=None, errores=(), enlace=None, motivo='', modal=False):
    equipo = None
    if v.equipo_id:
        equipo = (datos_equipo.MODELOS[v.tipo].objects.filter(pk=v.equipo_id).select_related('tienda__zona')
                  .first())
    abierta = v.estado in services.POR_REVISAR
    cambio = bool(abierta and equipo and services.cambio_desde_el_envio(v, equipo))
    antes = datos_equipo.leer(equipo) if cambio else v.datos_antes
    tienda = equipo.tienda if equipo else v.tienda

    def lineas(datos):
        return resumen(v.tipo, tienda, datos)

    contexto = {
        'v': v, 'cambio': cambio, 'errores': errores, 'enlace': enlace, 'motivo': motivo, 'modal': modal,
        'abierta': abierta, 'huella': services.huella(equipo) if cambio else '',
        'fotos': [f for s in fotos.secciones(v) for f in s['fotos']],
        'faltan': services.fotos_faltantes(v) if v.resultado else [],
        'nuevo': v.resultado == Resultado.NUEVO,
    }
    if v.estado == Estado.APROBADA:
        despues = v.datos_finales
        contexto['ajustes'] = [f for f in _comparar(lineas(v.datos_tecnico), lineas(despues))
                               if f['cambio']] if v.datos_tecnico else []
    else:
        despues = antes if v.resultado == Resultado.CORRECTO else v.datos_tecnico
    if v.resultado != Resultado.NO_ESTA:
        contexto['filas_comparacion'] = _comparar(lineas(antes), lineas(despues))
    else:
        contexto['lineas_actuales'] = lineas(antes)

    editable = abierta and v.resultado and v.resultado != Resultado.NO_ESTA and (not equipo or equipo.activo)
    if editable:
        if form is None:
            form = formulario_de(v.tipo)(tienda=tienda, sin_placa=v.sin_placa, datos=despues)
        contexto.update({'form': form, 'filas': form.filas_previas()})
    contexto['puede_aprobar'] = abierta and bool(v.resultado)
    return render(request, 'verificaciones/revisar.html', contexto)


def _lista(request, mensaje, nivel=messages.success):
    nivel(request, mensaje)
    return redirect('verificaciones:por_aprobar')


class RevisarView(GestionRequiredMixin, View):
    def get(self, request, pk):
        return _render(request, _verificacion(request, pk))

    def post(self, request, pk):
        """Aprobar, con lo que se haya corregido."""
        v = _verificacion(request, pk)
        try:
            v = services.aprobar(v.pk, request.user, request.POST)
        except services.NoDisponible as e:  # doble toque u otra persona se adelantó
            return _lista(request, str(e), messages.info)
        except services.NoAprobado as e:
            v = _verificacion(request, pk)  # como sigue guardada
            if request.POST.get('sin_placa') and v.tipo != Tipo.TRAMPA:
                v.sin_placa = True
            # Si el equipo cambió, se vuelve a pintar desde cero con el dato actual.
            return _render(request, v, None if e.cambio else e.form, e.errores, e.enlace)
        return _lista(request, f'Aprobada la verificación de {v.codigo}.')


class DevolverView(GestionRequiredMixin, View):
    def get(self, request, pk):
        return redirect(reverse('verificaciones:revisar', args=[pk]))

    def post(self, request, pk):
        v = _verificacion(request, pk)
        try:
            services.devolver(v.pk, request.user, request.POST.get('motivo'))
        except services.NoDisponible as e:
            return _lista(request, str(e), messages.info)
        except services.NoAprobado as e:
            return _render(request, v, errores=e.errores, modal=True)
        return _lista(request, f'Se devolvió la verificación de {v.codigo} a {v.tecnico.nombre_visible}.')
