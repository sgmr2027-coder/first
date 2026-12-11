from django.db import migrations

from transportes.letras import pesos_en_letras


def recalcular(apps, schema_editor):
    """Pasa los valores en letras ya guardados de 'M/CTE' a 'COP (moneda legal colombiana)'."""
    Transporte = apps.get_model('transportes', 'Transporte')
    cambios = []
    for t in Transporte.objects.only('id', 'valor_reportado', 'valor_aprobado'):
        t.valor_letras = pesos_en_letras(t.valor_aprobado if t.valor_aprobado is not None else t.valor_reportado)
        cambios.append(t)
    Transporte.objects.bulk_update(cambios, ['valor_letras'], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [('transportes', '0001_initial')]
    operations = [migrations.RunPython(recalcular, migrations.RunPython.noop)]
