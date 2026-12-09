"""Roles nuevos: Coordinador, Coordinador transversal y Jefe.
Los supervisores existentes pasan a Coordinador."""
from django.db import migrations, models


def supervisor_a_coordinador(apps, schema_editor):
    apps.get_model('users', 'Tecnico').objects.filter(rol='supervisor').update(rol='coordinador')


def coordinador_a_supervisor(apps, schema_editor):
    apps.get_model('users', 'Tecnico').objects.exclude(rol='tecnico').update(rol='supervisor')


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='tecnico',
            name='rol',
            field=models.CharField(
                choices=[
                    ('tecnico', 'Técnico'),
                    ('coordinador', 'Coordinador'),
                    ('coordinador_transversal', 'Coordinador transversal'),
                    ('jefe', 'Jefe'),
                ],
                default='tecnico', max_length=30,
            ),
        ),
        migrations.RunPython(supervisor_a_coordinador, coordinador_a_supervisor),
        migrations.AlterModelOptions(
            name='tecnico',
            options={'verbose_name': 'Usuario', 'verbose_name_plural': 'Usuarios'},
        ),
    ]
