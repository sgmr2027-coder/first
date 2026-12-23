from django.db import migrations

from inventory import normalizacion as norm

NOMBRE = 'Roa Refrigeración'


def crear_roa(apps, schema_editor):
    """Contratista que reporta en su propia aplicación: se le asignan trabajos, pero no entra a SIGMA."""
    Empresa = apps.get_model('servicios', 'EmpresaContratista')
    clave = norm.clave(NOMBRE)
    if not Empresa.objects.filter(clave=clave).exists():
        Empresa.objects.create(nombre=NOMBRE, clave=clave, reporta_en_sigma=False)


class Migration(migrations.Migration):

    dependencies = [('servicios', '0002_empresacontratista_reporta_en_sigma_and_more')]

    # No se borra al revertir: la empresa puede tener trabajos.
    operations = [migrations.RunPython(crear_roa, migrations.RunPython.noop)]
