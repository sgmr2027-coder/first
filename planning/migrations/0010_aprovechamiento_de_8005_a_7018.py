"""Pasa de la tienda 8005 a la 7018 el rack de Aprovechamiento, con sus órdenes de preventivo.
(La 0009 lo buscaba en otra tienda y no lo encontró.) Se puede ejecutar varias veces."""
import re

from django.db import migrations

ORIGEN, DESTINO, TEXTO = '8005', '7018', 'APROVECHAMIENTO'


def _clave(valor):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(valor or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def mover_rack(apps, schema_editor, escribir=print):
    tiendas = {}
    for t in apps.get_model('inventory', 'Tienda').objects.all():
        tiendas.setdefault(_clave(t.codigo), []).append(t)
    if len(tiendas.get(ORIGEN, [])) != 1 or len(tiendas.get(DESTINO, [])) != 1:  # base de pruebas
        return
    origen, destino = tiendas[ORIGEN][0], tiendas[DESTINO][0]
    en_origen = list(apps.get_model('inventory', 'Rack').objects.filter(tienda=origen))
    racks = [r for r in en_origen if TEXTO in _clave(r.id_qr) or TEXTO in _clave(r.ubicacion)]
    if len(racks) != 1:
        lista = '; '.join(f'{r.id_qr} ({r.ubicacion or "sin ubicación"})' for r in racks or en_origen)
        escribir(f'\n  Aprovechamiento: {len(racks)} equipos por mover; no se cambió nada. En {ORIGEN}: {lista}')
        return
    rack = racks[0]
    # La tienda entra en la huella de la firma: moverlo haría ver como alterados los informes firmados.
    if apps.get_model('firmas', 'FirmaInforme').objects.filter(registro_rack__rack_id=rack.pk).exists():
        escribir(f'\n  {rack.id_qr}: tiene informes firmados; no se cambió nada.')
        return
    rack.tienda = destino
    rack.save(update_fields=['tienda'])
    n = apps.get_model('planning', 'OrdenPreventiva').objects.filter(rack_id=rack.pk).update(tienda=destino)
    escribir(f'\n  {rack.id_qr}: pasó de {origen.codigo} a {destino.codigo} {destino.nombre} con {n} orden(es).')


class Migration(migrations.Migration):

    dependencies = [('planning', '0009_rack_aprovechamiento_7018')]

    operations = [migrations.RunPython(mover_rack, migrations.RunPython.noop)]
