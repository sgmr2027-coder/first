"""Pone el primer número del ticket MC según el nombre de la zona. Las que ya tienen uno no
se tocan, así que se puede ejecutar varias veces."""
import re

from django.db import migrations

# En este orden: gana el primero que aparezca en el nombre.
DIGITOS = (('NORTE', '1'), ('MAGDALENA', '3'), ('SUR', '2'), ('CEDI', '2'))


def _clave(nombre):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(nombre or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def poner_digitos(apps, schema_editor):
    Zona = apps.get_model('inventory', 'Zona')
    for zona in Zona.objects.filter(digito_ticket=''):
        nombre = _clave(zona.nombre)
        digito = next((d for texto, d in DIGITOS if texto in nombre), '')
        if digito:
            zona.digito_ticket = digito
            zona.save(update_fields=['digito_ticket'])


class Migration(migrations.Migration):

    dependencies = [('inventory', '0015_zona_digito_ticket')]

    operations = [migrations.RunPython(poner_digitos, migrations.RunPython.noop)]
