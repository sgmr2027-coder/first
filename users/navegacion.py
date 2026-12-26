"""Navegación de SIGMA en dos niveles: áreas arriba y, debajo, las funciones del
área actual como pestañas siempre visibles. Todo con texto y con clic (sin
menús que dependan de pasar el cursor), pensado para leerse de un vistazo.

Cada función lista las vistas que la marcan como activa (por ejemplo, el
detalle de una orden mantiene seleccionado el Calendario).
"""
from django.urls import reverse

from users.correo import requiere as requiere_correo
from users.models import Rol
from users.zonas import limitar_a_zonas


def _item(etiqueta, icono, vista, activas=(), visible=True, ancla='', pendientes=0):
    return {'etiqueta': etiqueta, 'icono': icono, 'vista': vista, 'ancla': ancla,
            'activas': (vista, *activas) if not ancla else (), 'visible': visible, 'pendientes': pendientes}


def _por_aprobar(user):
    """Verificaciones de inventario esperando aprobación en las zonas del usuario."""
    from verificaciones.models import Estado, Verificacion
    return limitar_a_zonas(Verificacion.objects.filter(estado=Estado.ENVIADA), user).count()


def _transportes(user):
    """Área de Transportes según el rol (solo si el módulo está activo)."""
    from transportes.acceso import disponible
    if not disponible(user):
        return []
    registra = user.rol in (Rol.TECNICO, Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL)
    es_tecnico = user.rol == Rol.TECNICO
    items = [
        _item('Mi ruta' if es_tecnico else 'Mis vales', 'bi-signpost-split', 'transportes:mis',
              ('transportes:corregir',), visible=registra),
        _item('Registrar parada' if es_tecnico else 'Registrar vale', 'bi-plus-circle', 'transportes:registrar',
              visible=registra),
        _item('Registros' if user.rol == Rol.PLANEACION else 'Por aprobar', 'bi-check2-square',
              'transportes:bandeja', ('transportes:detalle',), visible=not es_tecnico),
    ]
    return [('Transportes', 'bi-truck', items)]


def _areas(user):
    if user.rol == Rol.PLANEACION:
        return _transportes(user)
    if user.rol == Rol.CONTRATISTA:
        return [('Mi trabajo', 'bi-tools', [
            _item('Mis trabajos', 'bi-clipboard-check', 'servicios:mis',
                  ('servicios:orden', 'servicios:informe')),
        ])]
    if user.is_gestion:
        return [
            ('Seguimiento', 'bi-graph-up-arrow', [
                _item('Reportes', 'bi-file-earmark-text', 'analytics:dashboard'),
                _item('Historial de visitas (PDF)', 'bi-file-earmark-pdf', 'analytics:dashboard', ancla='#historial'),
                _item('Cumplimiento', 'bi-graph-up-arrow', 'planning:cumplimiento'),
                _item('Correctivos', 'bi-wrench-adjustable', 'correctivos:lista', ('correctivos:detalle',)),
            ]),
            ('Programación', 'bi-calendar3', [
                _item('Calendario', 'bi-calendar3', 'planning:calendario', ('planning:orden',)),
                _item('Planes recurrentes', 'bi-arrow-repeat', 'planning:planes',
                      ('planning:plan_nuevo', 'planning:plan_editar')),
                _item('Programación masiva', 'bi-grid-3x3-gap', 'planning:masiva', visible=user.puede_programar),
                _item('Aires por tienda', 'bi-thermometer-snow', 'planning:programar_aires',
                      visible=user.puede_programar),
                _item('Preventivo puntual', 'bi-plus-square', 'planning:orden_puntual', visible=user.puede_programar),
                _item('Frecuencias', 'bi-sliders', 'planning:frecuencias', visible=user.puede_definir_frecuencias),
                _item('Línea de tiempo', 'bi-clock-history', 'planning:linea_tiempo'),
                _item('Aceite y trampas', 'bi-droplet-half', 'servicios:lista',
                      ('servicios:orden', 'servicios:planes', 'servicios:plan_editar')),
                _item('Programar aceite y trampas', 'bi-funnel', 'servicios:programar',
                      visible=user.puede_programar_servicios),
                _item('Contratistas', 'bi-person-badge', 'servicios:contratistas', ('servicios:contratista',),
                      visible=user.puede_programar_servicios),
            ]),
            ('Equipos', 'bi-hdd-stack', [
                _item('Inventario', 'bi-hdd-stack', 'inventory:equipos'),
                _item('Registrar equipo', 'bi-plus-circle', 'inventory:registrar'),
                _item('Por aprobar', 'bi-clipboard2-check', 'verificaciones:por_aprobar',
                      ('verificaciones:revisar', 'verificaciones:devolver'), pendientes=_por_aprobar(user)),
                _item('Tandas', 'bi-calendar-range', 'verificaciones:tandas',
                      ('verificaciones:tanda_nueva', 'verificaciones:tanda_editar')),
                _item('Marcas', 'bi-tags', 'inventory:marcas', visible=user.puede_programar or user.is_superuser),
                _item('Zonas', 'bi-geo-alt', 'inventory:zonas'),
            ]),
        ] + _transportes(user)
    return [
        ('Mi trabajo', 'bi-tools', [
            _item('Iniciar trabajo', 'bi-play-circle', 'operations:scanner',
                  ('operations:ficha', 'operations:ficha_planta', 'operations:checkin', 'operations:checkout',
                   'operations:revision_planta', 'operations:ficha_aires', 'operations:visita_aires')),
            _item('Mi agenda', 'bi-calendar-check', 'planning:mi_agenda', ('servicios:orden', 'servicios:informe')),
            _item('Tiendas del mes', 'bi-shop', 'operations:mis_intervenciones'),
            _item('Inventario de la tienda', 'bi-clipboard2-check', 'verificaciones:tiendas',
                  ('verificaciones:tienda', 'verificaciones:equipo', 'verificaciones:detalle')),
            _item('Correctivos', 'bi-wrench-adjustable', 'correctivos:lista',
                  ('correctivos:nuevo', 'correctivos:editar', 'correctivos:detalle')),
        ]),
        ('Equipos', 'bi-hdd-stack', [
            _item('Inventario', 'bi-hdd-stack', 'inventory:equipos'),
        ]),
    ] + _transportes(user)


def menu(request):
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {}
    actual = request.resolver_match.view_name if request.resolver_match else ''
    areas, area_actual = [], None
    for titulo, icono, items in _areas(user):
        visibles = []
        for it in items:
            if not it['visible']:
                continue
            visibles.append({**it, 'url': reverse(it['vista']) + it['ancla'], 'activo': actual in it['activas']})
        if not visibles:
            continue
        area = {'titulo': titulo, 'icono': icono, 'items': visibles, 'url': visibles[0]['url'], 'id': f'area-{len(areas)}',
                'activa': any(i['activo'] for i in visibles)}
        areas.append(area)
        if area['activa'] and area_actual is None:
            area_actual = area
    # Barra inferior del celular para técnicos: sus cuatro accesos directos, con texto.
    inferior = []
    if user.rol == Rol.TECNICO:
        cortos = {'operations:scanner': 'Iniciar', 'planning:mi_agenda': 'Agenda',
                  'operations:mis_intervenciones': 'Tiendas', 'transportes:mis': 'Ruta'}
        for a in areas:
            for it in a['items']:
                if it['vista'] in cortos:
                    inferior.append({**it, 'etiqueta': cortos[it['vista']]})
    return {'menu_areas': areas, 'menu_area': area_actual, 'menu_inferior': inferior,
            'pide_correo': requiere_correo(user)}
