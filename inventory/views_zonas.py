"""
Pantalla «Zonas»: quién atiende qué.

- Jefe y coordinador transversal: crean zonas, asignan coordinadores, encargados, técnicos y tiendas.
- Coordinador con zonas: ve las suyas y solo mueve técnicos entre «sin zona» y sus zonas.
- Coordinador sin zonas: solo consulta.
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from users.mixins import GestionRequiredMixin
from users.models import Rol
from users.zonas import limitar_a_zonas, zonas_visibles

from . import normalizacion as norm
from .models import Distrito, Tienda, Zona

ROLES_ADMINISTRAN = (Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE)
ROLES_ENCARGADO = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL)
MAX_LINEAS = 1000


def administra(usuario):
    return usuario.rol in ROLES_ADMINISTRAN or usuario.is_superuser


def _personas(rol):
    personas = get_user_model().objects.filter(rol=rol, activo=True).prefetch_related('zonas')
    return sorted(personas, key=lambda u: u.nombre_visible.lower())


def _tecnicos_editables(usuario):
    """Técnicos a los que este usuario puede cambiar la zona."""
    tecnicos = _personas(Rol.TECNICO)
    if administra(usuario):
        return tecnicos
    mias = zonas_visibles(usuario)
    if mias is None:  # coordinador sin zona: no tiene una zona propia que asignar
        return []
    return [t for t in tecnicos if {z.pk for z in t.zonas.all()} <= mias]


def buscar_tiendas(texto, zona):
    """Compara cada línea pegada (código o nombre) con las tiendas, sin importar
    mayúsculas, tildes, espacios ni guiones."""
    por_clave = {}
    for tienda in Tienda.objects.select_related('zona').order_by('nombre', 'pk'):
        for k in {norm.clave(tienda.codigo), norm.clave(tienda.nombre)} - {''}:
            por_clave.setdefault(k, []).append(tienda)
    encontradas, no_encontradas, ambiguas = {}, [], []
    for linea in texto.splitlines():
        linea = norm.frase(linea)
        if not linea:
            continue
        candidatas = por_clave.get(norm.clave(linea), [])
        if not candidatas:
            no_encontradas.append(linea)
        elif len(candidatas) > 1:
            ambiguas.append({'linea': linea, 'tiendas': candidatas})
        else:
            encontradas[candidatas[0].pk] = candidatas[0]
    tiendas = list(encontradas.values())
    return {
        'zona': zona, 'texto': texto,
        'encontradas': tiendas,
        'no_encontradas': no_encontradas,
        'ambiguas': ambiguas,
        'cambian': [t for t in tiendas if t.zona_id and t.zona_id != zona.pk],
        'por_asignar': [t for t in tiendas if t.zona_id != zona.pk],
    }


def _zona(valor):
    if not str(valor or '').isdigit():
        raise Http404('Zona no válida.')
    return get_object_or_404(Zona, pk=valor)


def _distrito(valor):
    if not str(valor or '').isdigit():
        raise Http404('Distrito no válido.')
    return get_object_or_404(Distrito, pk=valor)


def _opciones_agrupadas(zonas):
    """Las casillas de un coordinador: las subzonas de una misma zona principal van juntas."""
    opciones, grupos = [], {}
    for zona in zonas:
        if not zona.grupo:
            opciones.append({'distrito': zona.distrito_id, 'grupo': '', 'zona': zona})
            continue
        llave = (zona.distrito_id, norm.clave(zona.grupo))
        if llave not in grupos:
            grupos[llave] = {'distrito': zona.distrito_id, 'grupo': zona.grupo, 'zonas': []}
            opciones.append(grupos[llave])
        grupos[llave]['zonas'].append(zona)
    return opciones


def _distrito_elegido(coordinador, distritos):
    """El distrito de sus zonas; sin zonas, el único que haya. Con zonas de varios distritos (o sin
    distrito) no se elige ninguno: así guardar no quita nada."""
    suyos = {z.distrito_id for z in coordinador.zonas.all()}
    if not suyos:
        return distritos[0].pk if len(distritos) == 1 else None
    return suyos.pop() if len(suyos) == 1 else None


class ZonasView(GestionRequiredMixin, View):

    def get(self, request):
        return self._render(request)

    def _render(self, request, previa=None):
        usuario = request.user
        es_admin = administra(usuario)
        coordinadores, tecnicos = _personas(Rol.COORDINADOR), _personas(Rol.TECNICO)
        zonas = list(limitar_a_zonas(Zona.objects.annotate(n_tiendas=Count('tiendas')), usuario, 'pk')
                     .select_related('distrito', 'encargado').order_by('nombre'))
        for zona in zonas:
            zona.coordinadores = [u for u in coordinadores if zona in u.zonas.all()]
            zona.tecnicos = [u for u in tecnicos if zona in u.zonas.all()]
            encargado = zona.encargado
            zona.encargado_activo = encargado if encargado and encargado.activo and encargado.is_active else None
            unicos = [u for u in zona.coordinadores if u.is_active]
            zona.coordinador_unico = unicos[0] if len(unicos) == 1 else None
        ctx = {
            'es_admin': es_admin,
            'zonas': zonas,
            'sin_zona_propia': not es_admin and zonas_visibles(usuario) is None,
            'tecnicos_editables': _tecnicos_editables(usuario),
            'opciones_zona': zonas,
            'previa': previa,
        }
        if es_admin:
            distritos = list(Distrito.objects.all())
            for coordinador in coordinadores:
                coordinador.distrito_elegido = _distrito_elegido(coordinador, distritos)
            ctx['distritos'] = distritos
            ctx['grupos'] = sorted({z.grupo for z in zonas if z.grupo})
            ctx['opciones_agrupadas'] = _opciones_agrupadas(zonas)
            ctx['coordinadores'] = coordinadores
            ctx['posibles_encargados'] = sorted(
                (u for u in coordinadores + _personas(Rol.COORDINADOR_TRANSVERSAL) if u.is_active),
                key=lambda u: u.nombre_visible.lower())
            ctx['tiendas_sin_zona'] = Tienda.objects.filter(zona__isnull=True).order_by('nombre')
        return render(request, 'inventory/zonas.html', ctx)

    def post(self, request):
        accion = request.POST.get('accion')
        if accion == 'tecnico':
            return self._tecnico(request)
        if not administra(request.user):
            raise PermissionDenied('Solo el jefe o el coordinador transversal pueden cambiar esto.')
        if accion == 'crear_zona':
            return self._crear(request)
        if accion == 'crear_distrito':
            return self._crear_distrito(request)
        if accion == 'distrito_zona':
            return self._distrito_zona(request)
        if accion == 'aires':
            return self._aires(request)
        if accion == 'coordinador':
            return self._coordinador(request)
        if accion == 'encargado':
            return self._encargado(request)
        if accion == 'digito_ticket':
            return self._digito(request)
        if accion in ('tiendas_previa', 'tiendas_guardar'):
            return self._tiendas(request, guardar=accion == 'tiendas_guardar')
        return redirect('inventory:zonas')

    def _crear(self, request):
        nombre = norm.frase(request.POST.get('nombre'))[:100]
        grupo = norm.frase(request.POST.get('grupo'))[:50]
        subzona = norm.frase(request.POST.get('subzona'))[:50]
        pk = request.POST.get('distrito', '')
        distrito = _distrito(pk) if pk else None
        if not nombre:
            messages.error(request, 'Escribe el nombre de la zona.')
        elif any(norm.clave(z.nombre) == norm.clave(nombre) for z in Zona.objects.all()):
            messages.error(request, f'Ya existe una zona llamada {nombre}.')
        elif bool(grupo) != bool(subzona):
            messages.error(request, 'Para una subzona escribe «Subzona de» y el nombre de la subzona; '
                                    'si no, deja los dos vacíos.')
        else:
            # «sur» y «Sur» son la misma zona principal: se conserva como ya estaba escrita.
            grupo = next((g for g in Zona.objects.exclude(grupo='').values_list('grupo', flat=True)
                          if norm.clave(g) == norm.clave(grupo)), grupo)
            Zona.objects.create(nombre=nombre, descripcion=norm.frase(request.POST.get('descripcion'))[:255],
                                distrito=distrito, grupo=grupo, subzona=subzona)
            messages.success(request, f'Zona {nombre} creada.')
        return redirect('inventory:zonas')

    def _crear_distrito(self, request):
        nombre = norm.frase(request.POST.get('nombre'))[:100]
        if not nombre:
            messages.error(request, 'Escribe el nombre del distrito.')
        elif any(norm.clave(d.nombre) == norm.clave(nombre) for d in Distrito.objects.all()):
            messages.error(request, f'Ya existe un distrito llamado {nombre}.')
        else:
            Distrito.objects.create(nombre=nombre)
            messages.success(request, f'Distrito {nombre} creado.')
        return redirect('inventory:zonas')

    def _distrito_zona(self, request):
        zona = _zona(request.POST.get('zona'))
        pk = request.POST.get('distrito', '')
        zona.distrito = _distrito(pk) if pk else None
        zona.save(update_fields=['distrito'])
        messages.success(request, f'{zona.nombre}: {zona.distrito or "sin distrito"}.')
        return redirect('inventory:zonas')

    def _aires(self, request):
        zona = _zona(request.POST.get('zona'))
        zona.aires_activo = request.POST.get('activar') == '1'
        zona.save(update_fields=['aires_activo'])
        messages.success(request, f'{zona.nombre}: preventivo de aires '
                                  f'{"activado" if zona.aires_activo else "desactivado (no se borró nada)"}.')
        return redirect('inventory:zonas')

    def _usuario(self, request, rol):
        pk = request.POST.get('usuario', '')
        if not pk.isdigit():
            raise Http404
        return get_object_or_404(get_user_model(), pk=pk, rol=rol, activo=True)

    def _coordinador(self, request):
        coordinador = self._usuario(request, Rol.COORDINADOR)
        zonas = [_zona(pk) for pk in request.POST.getlist('zonas')]
        pk = request.POST.get('distrito', '')
        if pk:
            distrito = _distrito(pk)
            ajenas = [z.nombre for z in zonas if z.distrito_id != distrito.pk]
            if ajenas:
                messages.error(request, f'{coordinador}: no se guardó. {", ".join(ajenas)} no es del distrito {distrito}.')
                return redirect('inventory:zonas')
        coordinador.zonas.set(zonas)
        detalle = ', '.join(z.nombre for z in zonas) or 'sin zona: ve todas'
        messages.success(request, f'{coordinador}: {detalle}.')
        return redirect('inventory:zonas')

    def _encargado(self, request):
        zona = _zona(request.POST.get('zona'))
        pk = request.POST.get('usuario', '')
        if pk and not pk.isdigit():
            raise Http404
        encargado = get_object_or_404(get_user_model(), pk=pk, rol__in=ROLES_ENCARGADO,
                                      activo=True, is_active=True) if pk else None
        detalle = ''
        with transaction.atomic():
            zona.encargado = encargado
            zona.save(update_fields=['encargado'])
            # Un coordinador limitado a otras zonas no vería los informes que debe firmar.
            # Sin ninguna zona ya ve todas: agregarle una lo limitaría.
            if encargado and encargado.rol == Rol.COORDINADOR:
                suyas = set(encargado.zonas.values_list('pk', flat=True))
                if suyas and zona.pk not in suyas:
                    encargado.zonas.add(zona)
                    detalle = ' También se le asignó la zona para que pueda ver sus informes.'
        nombre = f'encargado {encargado}' if encargado else 'sin encargado'
        messages.success(request, f'{zona.nombre}: {nombre}.{detalle}')
        return redirect('inventory:zonas')

    def _digito(self, request):
        zona = _zona(request.POST.get('zona'))
        digito = request.POST.get('digito', '').strip()
        if digito and digito not in '123456789' or len(digito) > 1:
            messages.error(request, 'El primer número del ticket es un número del 1 al 9.')
        else:
            zona.digito_ticket = digito
            zona.save(update_fields=['digito_ticket'])
            detalle = f'los tickets MC empiezan por {digito}' if digito else 'sin número de ticket'
            messages.success(request, f'{zona.nombre}: {detalle}.')
        return redirect('inventory:zonas')

    def _tecnico(self, request):
        tecnico = self._usuario(request, Rol.TECNICO)
        if tecnico not in _tecnicos_editables(request.user):
            raise PermissionDenied('No puedes cambiar la zona de este técnico.')
        valor = request.POST.get('zona', '')
        zona = _zona(valor) if valor else None
        if zona and not administra(request.user) and zona.pk not in zonas_visibles(request.user):
            raise PermissionDenied('Solo puedes asignar tu zona.')
        tecnico.zonas.set([zona] if zona else [])
        messages.success(request, f'{tecnico}: {zona.nombre if zona else "sin zona"}.')
        return redirect('inventory:zonas')

    def _tiendas(self, request, guardar):
        zona = _zona(request.POST.get('zona'))
        texto = request.POST.get('lista', '')
        if not texto.strip() or len(texto.splitlines()) > MAX_LINEAS:
            messages.error(request, f'Pega entre 1 y {MAX_LINEAS} tiendas, una por línea.')
            return redirect('inventory:zonas')
        if not guardar:
            return self._render(request, previa=buscar_tiendas(texto, zona))
        with transaction.atomic():
            resultado = buscar_tiendas(texto, zona)
            n = Tienda.objects.filter(pk__in=[t.pk for t in resultado['por_asignar']]).update(zona=zona)
        pendientes = len(resultado['no_encontradas']) + len(resultado['ambiguas'])
        messages.success(request, f'{n} tienda(s) asignada(s) a {zona.nombre}.'
                         + (f' {pendientes} línea(s) sin asignar.' if pendientes else ''))
        return redirect('inventory:zonas')
