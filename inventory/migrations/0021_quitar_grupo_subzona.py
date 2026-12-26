from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [('inventory', '0020_subzonas_con_principal')]

    operations = [
        migrations.RemoveField(model_name='zona', name='grupo'),
        migrations.RemoveField(model_name='zona', name='subzona'),
    ]
