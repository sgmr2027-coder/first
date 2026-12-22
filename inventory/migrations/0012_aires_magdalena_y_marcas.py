"""Activa el preventivo de aires en las zonas de Magdalena y carga las marcas de
aires comunes en Colombia. No crea zonas ni cambia las marcas de otros equipos."""
from django.db import migrations

from inventory import normalizacion as norm

MARCAS_AIRES = ['CARRIER', 'CONFORTFRESH', 'DAIKIN', 'LENNOX', 'LG', 'MIDEA', 'PANASONIC', 'SAMSUNG',
                'TRANE', 'YORK']


def activar_magdalena(apps, schema_editor):
    Zona = apps.get_model('inventory', 'Zona')
    ids = [z.pk for z in Zona.objects.all() if 'MAGDALENA' in norm.clave(z.nombre)]
    Zona.objects.filter(pk__in=ids).update(aires_activo=True)


def cargar_marcas(apps, schema_editor):
    Marca = apps.get_model('inventory', 'Marca')
    existentes = {norm.clave(m.nombre): m for m in Marca.objects.all()}
    for nombre in MARCAS_AIRES:
        marca = existentes.get(norm.clave(nombre))
        if marca is None:
            Marca.objects.create(nombre=nombre, tipo_equipo='aire', para_aires=True)
        else:  # ya estaba (p. ej. CARRIER como refrigeración): solo se marca también para aires
            marca.para_aires = True
            marca.save(update_fields=['para_aires'])


class Migration(migrations.Migration):

    dependencies = [('inventory', '0011_marca_para_aires_zona_aires_activo_and_more')]

    operations = [
        migrations.RunPython(activar_magdalena, migrations.RunPython.noop),
        migrations.RunPython(cargar_marcas, migrations.RunPython.noop),
    ]
