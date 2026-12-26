"""Pone las zonas existentes en el distrito Costa 1 y marca Sur-CEDI y Sur-PDV como subzonas
del Sur. Lo que ya tenga valor no se toca, así que se puede ejecutar varias veces."""
import re

from django.db import migrations

# Clave del nombre de la zona → (zona principal, subzona).
SUBZONAS = {'SURCEDI': ('Sur', 'CEDI'), 'SURPDV': ('Sur', 'Puntos de venta')}


def _clave(nombre):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(nombre or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def agrupar_zonas(apps, schema_editor):
    Zona = apps.get_model('inventory', 'Zona')
    if not Zona.objects.exists():  # base vacía o de pruebas: no se inventa nada
        return
    distrito, _ = apps.get_model('inventory', 'Distrito').objects.get_or_create(nombre='Costa 1')
    Zona.objects.filter(distrito__isnull=True).update(distrito=distrito)
    for zona in Zona.objects.filter(grupo='', subzona=''):
        grupo, subzona = SUBZONAS.get(_clave(zona.nombre), ('', ''))
        if grupo:
            zona.grupo, zona.subzona = grupo, subzona
            zona.save(update_fields=['grupo', 'subzona'])


class Migration(migrations.Migration):

    dependencies = [('inventory', '0017_distrito_zona')]

    operations = [migrations.RunPython(agrupar_zonas, migrations.RunPython.noop)]
