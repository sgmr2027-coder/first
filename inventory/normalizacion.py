"""
Estandarización de los datos de equipos.

Regla general: marca, modelo, serial, código QR y refrigerante se guardan
SIEMPRE en mayúsculas y sin espacios sobrantes, para que "carrier ",
"Carrier" y "CARRIER" sean lo mismo y no se dupliquen equipos.
"""
import re

# Refrigerantes estándar (designación ASHRAE). Valor guardado = etiqueta.
REFRIGERANTES = [
    'R-22', 'R-134A', 'R-290', 'R-404A', 'R-407A', 'R-407C', 'R-407F', 'R-410A',
    'R-422D', 'R-427A', 'R-438A', 'R-442A', 'R-448A', 'R-449A', 'R-450A', 'R-452A',
    'R-507A', 'R-513A', 'R-600A', 'R-717', 'R-744', 'R-1234YF', 'R-1234ZE',
]
REFRIGERANTE_CHOICES = [(r, r + {'R-717': ' (amoníaco)', 'R-744': ' (CO₂)', 'R-290': ' (propano)',
                                  'R-600A': ' (isobutano)'}.get(r, '')) for r in REFRIGERANTES]
_ALIAS_REFRIGERANTE = {
    'CO2': 'R-744', 'DIOXIDODECARBONO': 'R-744',
    'NH3': 'R-717', 'AMONIACO': 'R-717',
    'PROPANO': 'R-290', 'ISOBUTANO': 'R-600A',
}


def texto(valor):
    """Mayúsculas, sin espacios al inicio/fin ni dobles espacios."""
    return re.sub(r'\s+', ' ', str(valor or '')).strip().upper()


def frase(valor):
    """Texto descriptivo (ubicación): sin espacios sobrantes, conserva mayúsculas/minúsculas."""
    return re.sub(r'\s+', ' ', str(valor or '')).strip()


def oracion(valor):
    """Sin espacios sobrantes, en minúscula y con la primera letra en mayúscula: '  mosTRador' → 'Mostrador'."""
    t = frase(valor).lower()
    return t[:1].upper() + t[1:]


def clave(valor):
    """Clave de comparación: solo letras y números. 'AB-12 3' == 'ab123'."""
    return re.sub(r'[^0-9A-Z]', '', texto(valor).translate(str.maketrans('ÁÉÍÓÚÜÑ', 'AEIOUUN')))


def refrigerante(valor):
    """Lleva cualquier escritura a la designación estándar: 'r404a', '404A', 'R 404-A' → 'R-404A'.
    Si no se reconoce, devuelve el texto en mayúsculas (para revisarlo)."""
    if not valor or not str(valor).strip():
        return ''
    k = clave(valor)
    if k in _ALIAS_REFRIGERANTE:
        return _ALIAS_REFRIGERANTE[k]
    m = re.fullmatch(r'R?(\d{2,4})([A-Z]{0,2})', k)
    if m:
        candidato = f'R-{m.group(1)}{m.group(2)}'
        if candidato in REFRIGERANTES:
            return candidato
    return texto(valor)
