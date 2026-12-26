from django.shortcuts import get_object_or_404
from django.http import JsonResponse

from .models import Rack


def rack_by_qr(request, id_qr):
    """API: Buscar rack por ID del QR. Usado por el escáner."""
    rack = get_object_or_404(Rack, id_qr=id_qr, activo=True)
    return JsonResponse({
        'id': rack.pk,
        'id_qr': rack.id_qr,
        'tienda': rack.tienda.nombre,
        'marca': rack.marca,
        'modelo': rack.modelo,
        'ubicacion': rack.ubicacion,
        'clase': rack.clase,
        'compresores_media': rack.compresores_media,
        'compresores_baja': rack.compresores_baja,
        'total_compresores': rack.total_compresores,
    })


# ─────────────────────────────────────────────────────────────────────────────
# Registro de equipos (cualquier usuario) y catálogo de marcas (coordinador)
# ─────────────────────────────────────────────────────────────────────────────
from django.contrib import messages  # noqa: E402
from django.contrib.auth.mixins import LoginRequiredMixin  # noqa: E402
from django.core.paginator import Paginator  # noqa: E402
from django.db import transaction  # noqa: E402
from django.db.models import Count, Q  # noqa: E402
from django.shortcuts import redirect, render  # noqa: E402
from django.views import View  # noqa: E402

from servicios.forms import TrampaForm  # noqa: E402
from servicios.models import TrampaGrasa  # noqa: E402
from users.mixins import GestionRequiredMixin, ProgramadorRequiredMixin  # noqa: E402
from users.zonas import ids_de_zona, limitar_a_zonas, zona_pedida, zona_visible, zonas_para_filtro  # noqa: E402
from verificaciones import services as verificaciones  # noqa: E402

from . import normalizacion as norm  # noqa: E402
from .forms import (  # noqa: E402
    EN_OTRA_ZONA, AireForm, CamaraForm, MarcaForm, NeveraForm, PlantaForm, RackForm, UnidadForm, buscar_por_qr,
    describir_tipo, leer_compresores,
)
from .models import (  # noqa: E402
    AireAcondicionado, CamaraFrigorifica, Compresor, Marca, Nevera, PlantaElectrica, Tienda, TipoEquipoMarca,
)

FORMS = {'rack': RackForm, 'unidad': UnidadForm, 'planta': PlantaForm, 'aire': AireForm, 'trampa': TrampaForm,
         'nevera': NeveraForm, 'camara': CamaraForm}
REGISTRADO = {'rack': 'Rack {} registrado', 'unidad': 'Unidad 1 a 1 {} registrada',
              'planta': 'Planta eléctrica {} registrada', 'aire': 'Aire acondicionado {} registrado',
              'trampa': 'Trampa de grasa {} registrada', 'nevera': 'Nevera {} registrada',
              'camara': 'Cámara frigorífica {} registrada'}


class EquiposView(LoginRequiredMixin, View):
    """Listado de equipos registrados (racks, unidades 1 a 1, plantas, aires trampas, neveras y cámaras) con búsqueda."""

    def get(self, request):
        q = norm.frase(request.GET.get('q'))
        tipo = request.GET.get('tipo', '')
        tienda = request.GET.get('tienda', '')
        zona = zona_pedida(request)
        tiendas = limitar_a_zonas(Tienda.objects.order_by('nombre'), request.user, 'zona_id')
        if zona:
            tiendas = tiendas.filter(zona_id__in=ids_de_zona(zona))
            if tienda.isdigit() and not Tienda.objects.filter(pk=tienda, zona_id__in=ids_de_zona(zona)).exists():
                tienda = ''  # al cambiar de zona, la tienda que quedó de la anterior no aplica
        filas = []
        for clave, base in (('rack', Rack.objects.filter(clase=Rack.Clase.RACK)),
                            ('unidad', Rack.objects.filter(clase=Rack.Clase.UNIDAD)),
                            ('planta', PlantaElectrica.objects.all()),
                            ('aire', AireAcondicionado.objects.all()),
                            ('trampa', TrampaGrasa.objects.all()),
                            ('nevera', Nevera.objects.select_related('rack').prefetch_related('modulos')),
                            ('camara', CamaraFrigorifica.objects.select_related('rack')
                             .prefetch_related('evaporadores'))):
            if tipo and tipo != clave:
                continue
            qs = limitar_a_zonas(base.filter(activo=True), request.user).select_related('tienda__zona', 'registrado_por')
            if zona:
                qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona))
            if tienda.isdigit():
                qs = qs.filter(tienda_id=tienda)
            if q:
                campos = ['id_qr', 'tienda__nombre']
                campos += ['ubicacion'] if clave == 'trampa' else ['marca', 'modelo', 'serie']
                filtro = Q()
                for campo in campos:
                    filtro |= Q(**{f'{campo}__icontains': q})
                qs = qs.filter(filtro)
            for e in qs:
                e.tipo = clave
                filas.append(e)
        vigencia = verificaciones.situaciones(filas)
        for e in filas:
            e.situacion = vigencia[(e.tipo, e.pk)]
        f_verificacion = request.GET.get('verificacion', '')
        if f_verificacion in dict(verificaciones.SITUACIONES):
            filas = [e for e in filas if e.situacion.estado == f_verificacion]
        filas.sort(key=lambda e: (e.registrado_en is None, -(e.registrado_en.timestamp() if e.registrado_en else 0),
                                  e.tienda.nombre, e.id_qr))
        pagina = Paginator(filas, 50).get_page(request.GET.get('page'))
        filtros = request.GET.copy()
        filtros.pop('page', None)
        return render(request, 'inventory/equipos.html', {
            'pagina': pagina, 'q': q, 'f_tipo': tipo, 'f_tienda': tienda,
            'tiendas': tiendas, 'f_zona': zona,
            'zonas': zonas_para_filtro(request.user),
            'query_filtros': filtros.urlencode(),
            'f_verificacion': f_verificacion, 'situaciones': verificaciones.SITUACIONES,
        })


class RegistrarEquipoView(GestionRequiredMixin, View):
    """Formulario de alta que se adapta al tipo de equipo (rack, unidad 1 a 1 o planta).
    Solo coordinador, coordinador transversal y jefe: los técnicos no registran equipos."""

    def _render(self, request, tipo, form, compresores=None, errores_compresores=None):
        return render(request, 'inventory/registrar_equipo.html', {
            'tipo': tipo, 'form': form,
            'compresores': compresores or [],
            'errores_compresores': errores_compresores or [],
            'puede_agregar_marcas': getattr(request.user, 'puede_programar', False) or request.user.is_superuser,
        })

    def get(self, request):
        tipo = request.GET.get('tipo')
        if tipo not in FORMS:
            return render(request, 'inventory/registrar_equipo.html', {'tipo': None})
        initial = {'tienda': request.GET.get('tienda')} if request.GET.get('tienda', '').isdigit() else {}
        return self._render(request, tipo, FORMS[tipo](initial=initial, usuario=request.user))

    def post(self, request):
        tipo = request.POST.get('tipo')
        if tipo not in FORMS:
            return redirect('inventory:registrar')
        form = FORMS[tipo](request.POST, usuario=request.user)
        valido = form.is_valid()
        compresores, errores = [], []
        if tipo == 'rack':
            media = form.cleaned_data.get('compresores_media') if valido else _entero(request.POST.get('compresores_media'))
            baja = form.cleaned_data.get('compresores_baja') if valido else _entero(request.POST.get('compresores_baja'))
            compresores, errores = leer_compresores(request.POST, media, baja, request.user)
        elif tipo == 'unidad':
            compresores = form.compresores  # sus errores ya quedan en el formulario
        if not valido or errores:
            return self._render(request, tipo, form, compresores, errores)
        with transaction.atomic():
            # Revalida dentro de la transacción (dos personas registrando el mismo equipo a la vez).
            if buscar_por_qr(form.cleaned_data['id_qr']):
                form.add_error('id_qr', 'Ese código acaba de ser registrado por otra persona.')
                return self._render(request, tipo, form, compresores, errores)
            equipo = form.save(commit=False)
            equipo.registrado_por = request.user
            equipo.full_clean()
            equipo.save()
            for c in compresores:
                Compresor.objects.create(rack=equipo, **c)
            if tipo in ('nevera', 'camara'):
                form.guardar_filas(equipo)
        messages.success(request, f'{REGISTRADO[tipo].format(equipo.id_qr)} en {equipo.tienda.nombre}.')
        if getattr(equipo, 'aviso_compresor', ''):
            messages.warning(request, equipo.aviso_compresor)
        return redirect(f"{request.path}?tipo={tipo}&tienda={equipo.tienda_id}")


def _entero(valor):
    try:
        return max(int(valor), 0)
    except (TypeError, ValueError):
        return 0


class VerificarCodigoView(LoginRequiredMixin, View):
    """GET ?id_qr=… → ¿está libre ese código? (validación mientras se escribe)."""

    def get(self, request):
        valor = norm.texto(request.GET.get('id_qr'))
        # La búsqueda es en todas las zonas (no se puede repetir un código); los datos, no.
        existente = buscar_por_qr(valor) if valor else None
        mensaje = ''
        if existente and not zona_visible(request.user, existente.tienda.zona_id):
            mensaje = EN_OTRA_ZONA.capitalize()
        elif existente:
            mensaje = f'Ya registrado: {describir_tipo(existente)} {existente.id_qr} en {existente.tienda.nombre}'
        return JsonResponse({
            'normalizado': valor,
            'disponible': bool(valor) and existente is None,
            'mensaje': mensaje,
        })


class MarcasView(ProgramadorRequiredMixin, View):
    """Catálogo de marcas: el coordinador agrega, activa o desactiva."""

    def _render(self, request, form):
        marcas = Marca.objects.all()
        usos = {}
        for modelo in (Rack, PlantaElectrica, AireAcondicionado, Nevera, CamaraFrigorifica):  # conteo agrupado en la base de datos
            visibles = limitar_a_zonas(modelo.objects.exclude(marca=''), request.user)
            for fila in visibles.values('marca').annotate(n=Count('id')).order_by():
                usos[fila['marca']] = usos.get(fila['marca'], 0) + fila['n']
        for m in marcas:
            m.equipos = usos.get(m.nombre, 0)
        return render(request, 'inventory/marcas.html', {'form': form, 'marcas': marcas})

    def get(self, request):
        return self._render(request, MarcaForm())

    def post(self, request):
        if request.POST.get('accion') == 'aires':
            marca = get_object_or_404(Marca, pk=request.POST.get('marca'))
            if marca.tipo_equipo != TipoEquipoMarca.AIRE:  # las exclusivas de aires no se pueden quitar
                marca.para_aires = not marca.para_aires
                marca.save(update_fields=['para_aires'])
                messages.info(request, f'Marca {marca.nombre}: {"disponible" if marca.para_aires else "ya no disponible"} '
                                       'para aires acondicionados.')
            return redirect('inventory:marcas')
        if request.POST.get('accion') == 'alternar':
            marca = get_object_or_404(Marca, pk=request.POST.get('marca'))
            marca.activo = not marca.activo
            marca.save(update_fields=['activo'])
            messages.info(request, f'Marca {marca.nombre} {"activada" if marca.activo else "desactivada"}.')
            return redirect('inventory:marcas')
        form = MarcaForm(request.POST)
        if form.is_valid():
            marca = form.save(commit=False)
            marca.creada_por = request.user
            marca.save()
            messages.success(request, f'Marca {marca.nombre} agregada.')
            return redirect('inventory:marcas')
        return self._render(request, form)
