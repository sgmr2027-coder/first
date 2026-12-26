from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from inventory.models import Zona
from planning.models import OrdenPreventiva
from users.mixins import RolRequiredMixin
from users.models import Rol
from users.zonas import limitar_a_zonas, zona_pedida, zona_visible

from . import services
from .acceso import disponible
from .forms import RevisionForm, TransporteForm
from .models import APRUEBAN, REGISTRAN, VEN_AUDITORIA, Estado, TipoRegistro, Transporte

ROLES_REGISTRAN = (Rol.TECNICO, Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL)
ROLES_BANDEJA = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE, Rol.PLANEACION)


def tipo_que_registra(user):
    for tipo, roles in REGISTRAN.items():
        if user.rol in roles:
            return tipo
    return None


def tipos_que_revisa(user):
    return [tipo for tipo, roles in APRUEBAN.items() if user.rol in roles]


def tipos_visibles(user):
    """Tipos de registro que el usuario ve en la bandeja."""
    if user.rol in (Rol.JEFE, Rol.PLANEACION):
        return [TipoRegistro.PARADA, TipoRegistro.VALE]  # el jefe audita también las rutas
    return tipos_que_revisa(user)


def puede_ver(user, t):
    return t.usuario_id == user.pk or t.tipo in tipos_visibles(user)


class ModuloMixin(RolRequiredMixin):
    """Solo para quien tiene el módulo disponible (todos, o los roles del piloto)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not disponible(request.user):
            raise Http404('El módulo de Transportes no está activo.')
        return super().dispatch(request, *args, **kwargs)


class MisTransportesView(ModuloMixin, View):
    roles_permitidos = ROLES_REGISTRAN

    def get(self, request):
        tipo = tipo_que_registra(request.user)
        registros = (Transporte.objects.filter(usuario=request.user, tipo=tipo)
                     .select_related('tienda').order_by('-fecha', 'hora', 'id')[:200])
        dias = []
        for t in registros:
            if not dias or dias[-1]['fecha'] != t.fecha:
                dias.append({'fecha': t.fecha, 'registros': [], 'total': 0})
            dias[-1]['registros'].append(t)
            if t.estado in (Estado.PENDIENTE, Estado.APROBADO):
                dias[-1]['total'] += t.valor_final
        devueltos = sum(1 for t in registros if t.estado == Estado.DEVUELTO)
        return render(request, 'transportes/mis_transportes.html', {
            'tipo': tipo, 'es_parada': tipo == TipoRegistro.PARADA, 'dias': dias, 'devueltos': devueltos,
        })


class RegistrarView(ModuloMixin, View):
    roles_permitidos = ROLES_REGISTRAN

    def _form(self, request, data=None):
        return TransporteForm(data, usuario=request.user, tipo=tipo_que_registra(request.user))

    def get(self, request):
        return self._render(request, self._form(request))

    def post(self, request):
        form = self._form(request, request.POST)
        if form.is_valid():
            t = services.registrar(request.user, form.tipo, form.datos())
            messages.success(request, f'{t.get_tipo_display()} enviada a revisión: {t.tienda} · $ {t.valor_reportado:,}'
                             .replace(',', '.'))
            return redirect('transportes:mis')
        return self._render(request, form)

    def _render(self, request, form, instancia=None):
        return render(request, 'transportes/registrar.html', {
            'form': form, 'es_parada': form.tipo == TipoRegistro.PARADA, 'instancia': instancia,
            'paradas_por_fecha': form.paradas_por_fecha(),
        })


class CorregirView(RegistrarView):
    def _obj(self, request, pk):
        t = get_object_or_404(Transporte, pk=pk)
        if not t.puede_corregir(request.user):
            raise PermissionDenied
        return t

    def get(self, request, pk):
        t = self._obj(request, pk)
        form = TransporteForm(usuario=request.user, tipo=t.tipo, instancia=t)
        return self._render(request, form, t)

    def post(self, request, pk):
        t = self._obj(request, pk)
        form = TransporteForm(request.POST, usuario=request.user, tipo=t.tipo, instancia=t)
        if form.is_valid():
            services.reenviar(t, request.user, form.datos())
            messages.success(request, 'Corregido y enviado de nuevo a revisión.')
            return redirect('transportes:mis')
        return self._render(request, form, t)


class BandejaView(ModuloMixin, View):
    roles_permitidos = ROLES_BANDEJA

    def get(self, request):
        user = request.user
        tipos = tipos_visibles(user)
        revisa = tipos_que_revisa(user)
        estado = request.GET.get('estado', Estado.PENDIENTE if revisa else Estado.APROBADO)
        tipo = request.GET.get('tipo', '')
        visibles = limitar_a_zonas(Transporte.objects.filter(tipo__in=tipos), user)
        qs = visibles.select_related('usuario', 'tienda', 'revisado_por')
        if estado in Estado.values:
            qs = qs.filter(estado=estado)
        if tipo in tipos:
            qs = qs.filter(tipo=tipo)
        zona = zona_pedida(request)
        if zona:
            qs = qs.filter(tienda__zona_id=zona)
        desde, hasta = request.GET.get('desde', ''), request.GET.get('hasta', '')
        for valor, filtro in ((desde, 'fecha__gte'), (hasta, 'fecha__lte')):
            try:
                qs = qs.filter(**{filtro: datetime.strptime(valor, '%Y-%m-%d').date()})
            except ValueError:
                pass
        usuario = request.GET.get('usuario', '')
        if usuario.isdigit():
            qs = qs.filter(usuario_id=usuario)
        registros = list(qs.order_by('fecha', 'usuario__first_name', 'hora', 'id')[:500])
        pendientes = (visibles.filter(tipo__in=revisa, estado=Estado.PENDIENTE)
                      .exclude(usuario=user).count()) if revisa else 0
        ids = visibles.values('usuario_id').distinct()
        usuarios = sorted(get_user_model().objects.filter(pk__in=ids), key=lambda u: u.nombre_visible.lower())
        return render(request, 'transportes/bandeja.html', {
            'registros': registros, 'total': sum(t.valor_final for t in registros),
            'estados': Estado.choices, 'f_estado': estado, 'f_tipo': tipo, 'f_desde': desde, 'f_hasta': hasta,
            'f_usuario': usuario, 'usuarios': usuarios, 'tipos': [(t, TipoRegistro(t).label) for t in tipos],
            'pendientes': pendientes, 'revisa': bool(revisa), 'f_zona': zona,
            'zonas': limitar_a_zonas(Zona.objects.filter(activo=True), user, 'pk'),
        })


class DetalleView(ModuloMixin, View):
    roles_permitidos = ROLES_REGISTRAN + ROLES_BANDEJA

    def _obj(self, request, pk):
        t = get_object_or_404(Transporte.objects.select_related('usuario', 'tienda', 'orden', 'revisado_por'), pk=pk)
        if not puede_ver(request.user, t):
            raise PermissionDenied
        # Lo ajeno en una tienda de otra zona no existe para un coordinador limitado.
        if t.usuario_id != request.user.pk and not zona_visible(request.user, t.tienda.zona_id):
            raise Http404
        return t

    def _render(self, request, t, error=''):
        user = request.user
        ctx = {'t': t, 'puede_revisar': t.puede_revisar(user), 'puede_corregir': t.puede_corregir(user),
               'error': error, 'es_parada': t.tipo == TipoRegistro.PARADA,
               'ver_orden': bool(t.orden_id) and limitar_a_zonas(
                   OrdenPreventiva.objects.filter(pk=t.orden_id), user).exists()}
        if user.rol in VEN_AUDITORIA:  # el técnico nunca recibe la línea de tiempo
            ctx['eventos'] = t.eventos.select_related('usuario')
        if t.tipo == TipoRegistro.PARADA:
            ruta = list(services.paradas_del_dia(t.usuario, t.fecha).select_related('tienda'))
            for p in ruta:  # las paradas de otras zonas se cuentan, pero sin sus datos
                p.oculta = p.usuario_id != user.pk and not zona_visible(user, p.tienda.zona_id)
            ctx['ruta'] = ruta
        return render(request, 'transportes/detalle.html', ctx)

    def get(self, request, pk):
        return self._render(request, self._obj(request, pk))

    def post(self, request, pk):
        t = self._obj(request, pk)
        form = RevisionForm(request.POST)
        if not form.is_valid():
            return self._render(request, t, 'Revisa el valor y el comentario.')
        accion, comentario = form.cleaned_data['accion'], form.cleaned_data['comentario'] or ''
        try:
            if accion == 'aprobar':
                services.aprobar(t, request.user, form.cleaned_data['valor'], comentario)
                messages.success(request, 'Aprobado.')
            elif accion == 'devolver':
                services.devolver(t, request.user, comentario)
                messages.success(request, f'Devuelto a {t.usuario} para corregir.')
            else:
                services.rechazar(t, request.user, comentario)
                messages.success(request, 'Rechazado.')
        except ValidationError as e:
            return self._render(request, t, e.messages[0])
        except PermissionDenied as e:
            return self._render(request, t, str(e))
        return redirect('transportes:bandeja')
