"""Agrega la marca FROZZ (fabricante de unidades 1 a 1) al listado."""
from django.db import migrations

from inventory import normalizacion as norm


def agregar_frozz(apps, schema_editor):
    Marca = apps.get_model('inventory', 'Marca')
    if not any(norm.clave(nombre) == 'FROZZ' for nombre in Marca.objects.values_list('nombre', flat=True)):
        Marca.objects.create(nombre='FROZZ', tipo_equipo='rack')


class Migration(migrations.Migration):

    dependencies = [('inventory', '0009_unidad_1a1')]

    operations = [migrations.RunPython(agregar_frozz, migrations.RunPython.noop)]
