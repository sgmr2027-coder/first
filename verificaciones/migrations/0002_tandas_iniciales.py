"""Crea las tandas iniciales del inventario verificado (2027): las tiendas ISO, las de Sur-CEDI y
el resto de diez en diez. No hace nada si no hay tiendas o ya hay tandas. Luego se cambian desde
la pantalla de Tandas."""
import re
from datetime import date, timedelta

from django.db import migrations

ISO = ('1544', '1060', '1059', '1061', '9980')
# Inicio, límite de los técnicos y límite para aprobar de las tandas 1 a 6.
FECHAS = (
    (date(2027, 1, 13), date(2027, 1, 20), date(2027, 1, 22)),
    (date(2027, 1, 25), date(2027, 2, 3), date(2027, 2, 5)),
    (date(2027, 2, 8), date(2027, 2, 17), date(2027, 2, 19)),
    (date(2027, 2, 22), date(2027, 3, 3), date(2027, 3, 5)),
    (date(2027, 3, 8), date(2027, 3, 17), date(2027, 3, 19)),
    (date(2027, 3, 29), date(2027, 4, 7), date(2027, 4, 9)),
)
SEPTIMA = date(2027, 4, 12)
POR_TANDA = 10


def _clave(valor):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(valor or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def _fechas(numero):
    if numero <= len(FECHAS):
        return FECHAS[numero - 1]
    inicio = SEPTIMA + timedelta(days=14 * (numero - 7))
    return inicio, inicio + timedelta(days=9), inicio + timedelta(days=11)


def _grupo(zona):
    """Orden de las zonas en las tandas de diez."""
    if zona is None:
        return 4
    nombre = _clave(zona.nombre)
    if nombre == 'SURPDV':
        return 0
    if 'NORTE' in nombre:
        return 1
    return 2 if 'MAGDALENA' in nombre else 3


def _por_codigo(tienda):
    codigo = _clave(tienda.codigo)
    return (0, int(codigo), '') if codigo.isdecimal() else (1, 0, codigo or _clave(tienda.nombre))


def crear_tandas(apps, schema_editor, escribir=print):
    Tanda = apps.get_model('verificaciones', 'Tanda')
    TandaTienda = apps.get_model('verificaciones', 'TandaTienda')
    tiendas = list(apps.get_model('inventory', 'Tienda').objects.select_related('zona'))
    if not tiendas or Tanda.objects.exists():
        return

    iso = sorted((t for t in tiendas if _clave(t.codigo) in ISO), key=_por_codigo)
    resto = [t for t in tiendas if _clave(t.codigo) not in ISO]
    cedi = sorted((t for t in resto if t.zona_id and _clave(t.zona.nombre) == 'SURCEDI'), key=_por_codigo)
    en_cedi = {t.pk for t in cedi}
    demas = sorted((t for t in resto if t.pk not in en_cedi), key=lambda t: (_grupo(t.zona), _por_codigo(t)))

    grupos = [(1, 'Tanda 1 · Tiendas ISO', iso), (2, 'Tanda 2 · CEDI', cedi)]
    for i in range(0, len(demas), POR_TANDA):
        numero = 3 + i // POR_TANDA
        grupos.append((numero, f'Tanda {numero}', demas[i:i + POR_TANDA]))

    creadas = asignadas = 0
    for numero, nombre, grupo in grupos:
        if not grupo:
            continue
        inicio, tecnicos, aprobacion = _fechas(numero)
        tanda = Tanda.objects.create(nombre=nombre, inicio=inicio, limite_tecnicos=tecnicos,
                                     limite_aprobacion=aprobacion)
        TandaTienda.objects.bulk_create([TandaTienda(tanda=tanda, tienda=t) for t in grupo])
        creadas += 1
        asignadas += len(grupo)
    faltan = [c for c in ISO if c not in {_clave(t.codigo) for t in iso}]
    escribir(f'\n  Tandas del inventario: {creadas} creada(s) con {asignadas} tienda(s). '
             f'Códigos ISO no encontrados: {", ".join(faltan) or "ninguno"}.')


class Migration(migrations.Migration):

    dependencies = [('verificaciones', '0001_initial'), ('inventory', '0023_neveras_camaras')]

    operations = [migrations.RunPython(crear_tandas, migrations.RunPython.noop)]
