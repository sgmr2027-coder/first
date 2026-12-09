"""Asigna ticket MP-T a las órdenes existentes (orden cronológico) y vuelve el
campo obligatorio y único. También copia la tolerancia del plan a cada orden."""
from django.db import migrations, models

PREFIJO = 'MP-T'
DIGITOS = 6


def asignar_tickets(apps, schema_editor):
    Orden = apps.get_model('planning', 'OrdenPreventiva')
    Consecutivo = apps.get_model('planning', 'Consecutivo')
    contador, _ = Consecutivo.objects.get_or_create(prefijo=PREFIJO)
    n = contador.ultimo
    for orden in Orden.objects.select_related('plan').order_by('fecha_programada', 'id'):
        n += 1
        orden.ticket = f'{PREFIJO}{n:0{DIGITOS}d}'
        if orden.plan_id:
            orden.tolerancia_dias = orden.plan.tolerancia_dias
            orden.programada_por_id = orden.plan.creado_por_id
        orden.save(update_fields=['ticket', 'tolerancia_dias', 'programada_por'])
    contador.ultimo = n
    contador.save(update_fields=['ultimo'])


class Migration(migrations.Migration):

    dependencies = [
        ('planning', '0002_tickets_y_programacion_supervisor'),
    ]

    operations = [
        migrations.RunPython(asignar_tickets, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='ordenpreventiva',
            name='ticket',
            field=models.CharField(
                editable=False, max_length=20, unique=True,
                help_text='Consecutivo del preventivo (MP-T000001, MP-T000002, …).',
            ),
        ),
    ]
