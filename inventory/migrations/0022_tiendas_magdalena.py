"""Asigna a la zona Magdalena sus 30 tiendas, por código exacto. Se puede ejecutar varias veces."""
import re

from django.db import migrations

CODIGOS = tuple(str(n) for n in (
    *range(1201, 1213), *range(1214, 1219), *range(1221, 1224), *range(1225, 1231), 1701, 1702, 1704, 1754))
NOMBRES_ZONA = {'MAGDALENA', 'ZONAMAGDALENA', 'COSTA1MAGDALENA', 'COSTA1ZONAMAGDALENA'}


def _clave(valor):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(valor or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def asignar_magdalena(apps, schema_editor, escribir=print):
    Zona = apps.get_model('inventory', 'Zona')
    Tienda = apps.get_model('inventory', 'Tienda')
    zonas = [z for z in Zona.objects.all() if _clave(z.nombre) in NOMBRES_ZONA]
    if len(zonas) != 1:  # con cero o varias no se adivina
        return
    encontradas = {}
    for tienda in Tienda.objects.all():
        if _clave(tienda.codigo) in CODIGOS:
            encontradas[tienda.pk] = _clave(tienda.codigo)
    if not encontradas:  # base de pruebas: no se ensucia la salida
        return
    n = Tienda.objects.filter(pk__in=encontradas).exclude(zona=zonas[0]).update(zona=zonas[0])
    faltan = [c for c in CODIGOS if c not in encontradas.values()]
    escribir(f'\n  {zonas[0].nombre}: {n} tienda(s) asignada(s). '
             f'Códigos no encontrados: {", ".join(faltan) or "ninguno"}.')


class Migration(migrations.Migration):

    dependencies = [('inventory', '0021_quitar_grupo_subzona')]

    operations = [migrations.RunPython(asignar_magdalena, migrations.RunPython.noop)]
