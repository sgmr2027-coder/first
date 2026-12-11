"""Valor en letras para vales y paradas, indicando que es peso colombiano, la moneda legal:
10000 → 'Diez mil pesos COP (moneda legal colombiana)'. Sin centavos.

La misma lógica existe en static/js/letras.js para mostrarlo mientras se
digita; lo que se guarda siempre lo calcula el servidor.
"""

_UNIDADES = ('', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve',
             'diez', 'once', 'doce', 'trece', 'catorce', 'quince', 'dieciséis', 'diecisiete',
             'dieciocho', 'diecinueve', 'veinte', 'veintiuno', 'veintidós', 'veintitrés',
             'veinticuatro', 'veinticinco', 'veintiséis', 'veintisiete', 'veintiocho', 'veintinueve')
_DECENAS = ('', '', '', 'treinta', 'cuarenta', 'cincuenta', 'sesenta', 'setenta', 'ochenta', 'noventa')
_CENTENAS = ('', 'ciento', 'doscientos', 'trescientos', 'cuatrocientos', 'quinientos',
             'seiscientos', 'setecientos', 'ochocientos', 'novecientos')


def _hasta_999(n):
    if n == 100:
        return 'cien'
    c, resto = divmod(n, 100)
    partes = [_CENTENAS[c]] if c else []
    if resto < 30:
        if resto:
            partes.append(_UNIDADES[resto])
    else:
        d, u = divmod(resto, 10)
        partes.append(_DECENAS[d] + (f' y {_UNIDADES[u]}' if u else ''))
    return ' '.join(partes)


def _apocopar(texto):
    """'uno' → 'un' delante de mil/millones/pesos ('veintiuno' → 'veintiún')."""
    if texto.endswith('veintiuno'):
        return texto[:-len('veintiuno')] + 'veintiún'
    if texto.endswith('uno'):
        return texto[:-3] + 'un'
    return texto


def _hasta_999999(n):
    miles, resto = divmod(n, 1000)
    partes = []
    if miles == 1:
        partes.append('mil')
    elif miles:
        partes.append(_apocopar(_hasta_999(miles)) + ' mil')
    if resto:
        partes.append(_hasta_999(resto))
    return ' '.join(partes)


def numero_a_letras(n):
    """Entero no negativo en palabras (minúsculas), forma apocopada al final."""
    n = int(n)
    if n < 0:
        raise ValueError('El valor no puede ser negativo.')
    if n == 0:
        return 'cero'
    millones, resto = divmod(n, 1_000_000)
    partes = []
    if millones == 1:
        partes.append('un millón')
    elif millones:
        partes.append(_apocopar(_hasta_999999(millones)) + ' millones')
    if resto:
        partes.append(_hasta_999999(resto))
    return _apocopar(' '.join(partes))


def pesos_en_letras(valor):
    """10000 → 'Diez mil pesos COP (moneda legal colombiana)'; 1000000 → 'Un millón de pesos COP (moneda legal colombiana)'."""
    valor = int(valor or 0)
    texto = numero_a_letras(valor)
    if valor and valor % 1_000_000 == 0:
        texto += ' de'
    texto = f'{texto} {"peso" if valor == 1 else "pesos"} COP (moneda legal colombiana)'
    return texto[0].upper() + texto[1:]
