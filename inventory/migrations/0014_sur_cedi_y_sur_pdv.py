"""Separa el Sur en dos subzonas (Sur-CEDI y Sur-PDV) y pone el encargado de las
zonas donde no hay duda. Se puede ejecutar varias veces sin cambiar el resultado."""
from django.db import migrations

from inventory import normalizacion as norm

CODIGOS = ('8001', '8005', '8024', '8029', '7018', '8045')
NOMBRES_SUR_PDV = {'SUR', 'ZONASUR', 'PDVSUR', 'ZONASURPDV', 'PUNTOSDEVENTASUR', 'PUNTOSDEVENTAZONASUR'}
NOMBRES_SUR_CEDI = {'CEDI', 'ZONACEDI', 'ZONASURCEDI', 'CEDISUR'}


def _buscar(Zona, clave, alternativas, nombre):
    """La zona que ya se llama así; si no, la única candidata, renombrada (así conserva
    coordinadores, técnicos y tiendas). Con cero o varias no se adivina."""
    zonas = list(Zona.objects.order_by('pk'))
    for zona in zonas:
        if norm.clave(zona.nombre) == clave:
            return zona
    candidatas = [z for z in zonas if norm.clave(z.nombre) in alternativas]
    if len(candidatas) != 1:
        return None
    candidatas[0].nombre = nombre
    candidatas[0].save(update_fields=['nombre'])
    return candidatas[0]


def _separar_sur(Zona, Tienda):
    ids = [t.pk for t in Tienda.objects.all() if norm.clave(t.codigo) in CODIGOS]
    if not ids:  # base vacía o de pruebas: no se inventan subzonas
        return
    pdv = _buscar(Zona, 'SURPDV', NOMBRES_SUR_PDV, 'Sur-PDV')
    cedi = _buscar(Zona, 'SURCEDI', NOMBRES_SUR_CEDI, 'Sur-CEDI')
    if cedi is None:
        cedi = Zona.objects.create(nombre='Sur-CEDI', activo=True,
                                   aires_activo=bool(pdv and pdv.aires_activo))
    Tienda.objects.filter(pk__in=ids).update(zona=cedi)


def _poner_encargados(Zona, Usuario):
    activos = Usuario.objects.filter(activo=True, is_active=True)
    for zona in Zona.objects.filter(encargado__isnull=True):
        if norm.clave(zona.nombre) == 'SURCEDI':
            posibles = activos.filter(rol='coordinador_transversal')
        else:
            posibles = activos.filter(rol='coordinador', zonas=zona)
        posibles = list(posibles[:2])
        if len(posibles) == 1:  # con cero o varios se elige a mano en la pantalla Zonas
            zona.encargado = posibles[0]
            zona.save(update_fields=['encargado'])


def separar_sur(apps, schema_editor):
    Zona = apps.get_model('inventory', 'Zona')
    _separar_sur(Zona, apps.get_model('inventory', 'Tienda'))
    _poner_encargados(Zona, apps.get_model('users', 'Tecnico'))


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0013_zona_encargado'),
        ('users', '0005_tecnico_empresa_alter_tecnico_rol'),
    ]

    # La reversa no hace nada: no se sabe cómo se llamaban las zonas ni de cuál venía
    # cada tienda, y deshacerlo pisaría cambios hechos después en la pantalla Zonas.
    operations = [migrations.RunPython(separar_sur, migrations.RunPython.noop)]
