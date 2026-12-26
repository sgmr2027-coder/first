"""Pasa a la tienda 7018 el rack que quedó en una tienda que no existe («CUARTO RACKS — Rack
Aprovechamiento»), con sus órdenes de preventivo. Se puede ejecutar varias veces."""
import re

from django.db import migrations

CODIGO_TIENDA = '7018'
# El equipo se muestra como «código — tienda» o «tienda — código» según la pantalla.
NOMBRES = {('CUARTORACKS', 'RACKAPROVECHAMIENTO'), ('RACKAPROVECHAMIENTO', 'CUARTORACKS')}


def _clave(valor):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(valor or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def mover_rack(apps, schema_editor, escribir=print):
    tiendas = [t for t in apps.get_model('inventory', 'Tienda').objects.all() if _clave(t.codigo) == CODIGO_TIENDA]
    if len(tiendas) != 1:  # base de pruebas
        return
    destino = tiendas[0]
    racks = [r for r in apps.get_model('inventory', 'Rack').objects.select_related('tienda')
             if (_clave(r.id_qr), _clave(r.tienda.nombre)) in NOMBRES and r.tienda_id != destino.pk]
    if len(racks) != 1:
        escribir(f'\n  Rack Aprovechamiento: {len(racks)} equipos por mover; no se cambió nada.')
        return
    rack = racks[0]
    # La tienda entra en la huella de la firma: moverlo haría ver como alterados los informes firmados.
    if apps.get_model('firmas', 'FirmaInforme').objects.filter(registro_rack__rack_id=rack.pk).exists():
        escribir(f'\n  {rack.id_qr}: tiene informes firmados; no se cambió nada.')
        return
    rack.tienda = destino
    rack.save(update_fields=['tienda'])
    n = apps.get_model('planning', 'OrdenPreventiva').objects.filter(rack_id=rack.pk).update(tienda=destino)
    escribir(f'\n  {rack.id_qr}: pasó a {destino.codigo} {destino.nombre} con {n} orden(es).')


class Migration(migrations.Migration):

    dependencies = [
        ('planning', '0008_alter_planmantenimiento_options_and_more'),
        ('operations', '0007_remove_fotointervencion_foto_de_un_solo_registro_and_more'),
        ('firmas', '0002_remove_firmainforme_firma_de_un_solo_registro_and_more'),
    ]

    operations = [migrations.RunPython(mover_rack, migrations.RunPython.noop)]
