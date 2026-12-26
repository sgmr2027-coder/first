import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('inventory', '0018_distrito_costa_1')]

    operations = [
        migrations.AddField(
            model_name='zona',
            name='tiene_subzonas',
            field=models.BooleanField(default=False, help_text='Sus tiendas van en las subzonas.', verbose_name='Tiene subzonas'),
        ),
        migrations.AddField(
            model_name='zona',
            name='principal',
            field=models.ForeignKey(blank=True, help_text='Solo para subzonas: la zona a la que pertenece. Toma su distrito.', limit_choices_to={'tiene_subzonas': True}, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='subzonas', to='inventory.zona', verbose_name='Subzona de'),
        ),
    ]
