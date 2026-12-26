"""Convierte el texto «Subzona de» en una zona principal de verdad y pone el encargado donde no
hay duda. Se puede ejecutar varias veces sin cambiar el resultado; ante un caso raro no adivina."""
import re

from django.db import migrations

# Claves del nombre de la zona que hoy reúne al Sur (p. ej. «COSTA 1 - SUR»).
NOMBRES_SUR = {'SUR', 'ZONASUR', 'COSTA1SUR', 'COSTA1ZONASUR'}


def _clave(nombre):
    """Copia congelada de inventory.normalizacion.clave."""
    sin_tildes = str(nombre or '').upper().translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN'))
    return re.sub(r'[^0-9A-Z]', '', sin_tildes)


def _libre(zona):
    """Ni es subzona ni tiene ya las suyas."""
    return zona.principal_id is None and not zona.tiene_subzonas


def _colgar(zonas, principal):
    """Deja `zonas` como subzonas de `principal`, con su mismo distrito."""
    if not principal.tiene_subzonas:
        principal.tiene_subzonas = True
        principal.save(update_fields=['tiene_subzonas'])
    for zona in zonas:
        if principal.distrito_id is None and zona.distrito_id is not None:
            principal.distrito_id = zona.distrito_id
            principal.save(update_fields=['distrito'])
        zona.principal = principal
        zona.distrito_id = principal.distrito_id
        zona.save(update_fields=['principal', 'distrito'])


def _sur(Zona):
    """Sur-CEDI y los puntos de venta. Devuelve los id que no deben pasar a la regla general."""
    zonas = list(Zona.objects.order_by('pk'))
    cedis = [z for z in zonas if _clave(z.nombre) == 'SURCEDI']
    pdvs = [z for z in zonas if _clave(z.nombre) == 'SURPDV']
    if len(cedis) != 1 or len(pdvs) > 1 or not _libre(cedis[0]):
        return set()
    cedi = cedis[0]
    candidatas = [z for z in zonas
                  if _clave(z.nombre) in NOMBRES_SUR and not z.grupo and z.principal_id is None]

    if not pdvs:
        if len(candidatas) > 1:
            return {cedi.pk}
        if not candidatas or not _libre(candidatas[0]):
            return set()
        pdv, nombre = candidatas[0], candidatas[0].nombre
        if _clave(cedi.grupo) not in ('', 'SUR', _clave(nombre)):
            return set()
        # La fila actual son los puntos de venta: se renombra para que conserve tiendas, personas,
        # encargado, ticket y aires, y su nombre pasa a una zona principal nueva.
        pdv.nombre = 'Sur-PDV'
        pdv.save(update_fields=['nombre'])
        principal = Zona.objects.create(
            nombre=nombre, tiene_subzonas=True, distrito_id=pdv.distrito_id,
            digito_ticket=pdv.digito_ticket, activo=pdv.activo, aires_activo=pdv.aires_activo)
        _colgar([cedi, pdv], principal)
        return set()

    pdv = pdvs[0]
    if not _libre(pdv) or len(candidatas) > 1:
        return {cedi.pk, pdv.pk}
    if candidatas:
        principal = candidatas[0]
    elif any(_clave(z.nombre) == 'SUR' for z in zonas):
        return {cedi.pk, pdv.pk}
    else:
        principal = Zona.objects.create(nombre='Sur', tiene_subzonas=True, distrito_id=pdv.distrito_id)
    _colgar([cedi, pdv], principal)
    return set()


def _demas_grupos(Zona, excluidas):
    grupos = {}
    for zona in Zona.objects.exclude(grupo='').order_by('pk'):
        if _libre(zona) and zona.pk not in excluidas and _clave(zona.grupo):
            grupos.setdefault(_clave(zona.grupo), []).append(zona)
    for clave, hijas in grupos.items():
        iguales = [z for z in Zona.objects.order_by('pk') if _clave(z.nombre) == clave]
        if not iguales:
            principal = Zona.objects.create(nombre=hijas[0].grupo, tiene_subzonas=True,
                                            distrito_id=hijas[0].distrito_id)
        elif len(iguales) == 1 and iguales[0].principal_id is None and not iguales[0].grupo:
            principal = iguales[0]
        else:
            continue
        _colgar(hijas, principal)


def _poner_encargados(Zona, Usuario):
    activos = Usuario.objects.filter(activo=True, is_active=True, rol='coordinador')
    for zona in Zona.objects.filter(encargado__isnull=True, tiene_subzonas=False):
        posibles = list(activos.filter(zonas=zona)[:2])
        if len(posibles) == 1:  # con cero o varios se elige a mano en la pantalla Zonas
            zona.encargado = posibles[0]
            zona.save(update_fields=['encargado'])


def usar_principal(apps, schema_editor):
    Zona = apps.get_model('inventory', 'Zona')
    if not Zona.objects.exists():  # base vacía o de pruebas: no se inventa nada
        return
    _demas_grupos(Zona, _sur(Zona))
    _poner_encargados(Zona, apps.get_model('users', 'Tecnico'))


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0019_zona_principal_tiene_subzonas'),
        ('users', '0005_tecnico_empresa_alter_tecnico_rol'),
    ]

    operations = [migrations.RunPython(usar_principal, migrations.RunPython.noop)]
