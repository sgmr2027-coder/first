# Regenera los PNG/ICO del logo: python scripts/generar_iconos.py static/icons
"""Dibuja el logo SIGMA (mismo diseño que static/icons/sigma-logo.svg) en PNG/ICO con Pillow."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

DEST = Path(sys.argv[1])
S = 32  # supermuestreo: lienzo de 64 unidades × 32 = 2048 px

def u(v): return round(v * S)

def dibujar(margen=0):
    """margen: unidades extra alrededor (para el ícono 'maskable' de Android)."""
    total = 64 + 2 * margen
    img = Image.new('RGBA', (u(total), u(total)), (0, 0, 0, 0))
    # Fondo con degradado diagonal
    grad = Image.new('RGBA', img.size)
    a, b = (0xE8, 0x10, 0x1F), (0xA8, 0x00, 0x0E)  # rojo Olímpica
    w = img.size[0]
    px = grad.load()
    for y in range(w):
        for x in range(0, w):
            t = (x + y) / (2 * (w - 1))
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new('L', img.size, 0)
    md = ImageDraw.Draw(mask)
    if margen:
        md.rectangle([0, 0, w, w], fill=255)  # maskable: fondo completo, Android recorta
    else:
        md.rounded_rectangle([0, 0, w - 1, w - 1], radius=u(14), fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    o = margen
    def rr(x, y, ww, hh, r, color):
        d.rounded_rectangle([u(x + o), u(y + o), u(x + o + ww) - 1, u(y + o + hh) - 1], radius=u(r), fill=color)
    AZUL, ROJO, BLANCO = '#1D4FA3', '#D7101E', '#FFFFFF'
    # Calendario
    rr(10, 16, 38, 33, 6, BLANCO)
    rr(10, 16, 38, 10, 6, AZUL)
    d.rectangle([u(10 + o), u(21 + o), u(48 + o) - 1, u(26 + o) - 1], fill=AZUL)
    rr(18, 10, 5, 11, 2.5, BLANCO)
    rr(35, 10, 5, 11, 2.5, BLANCO)

    def trazo(puntos, ancho, color):
        pts = [(u(x + o), u(y + o)) for x, y in puntos]
        w = u(ancho)
        d.line(pts, fill=color, width=w, joint='curve')
        for x, y in pts:
            d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=color)

    def circulo(cx, cy, r, color):
        d.ellipse([u(cx - r + o), u(cy - r + o), u(cx + r + o), u(cy + r + o)], fill=color)

    # Verificación (preventivo cumplido)
    trazo([(18, 37), (24.5, 43), (36, 31.5)], 5, ROJO)
    # Insignia de mantenimiento: llave
    circulo(47, 47, 13 + 1.25, BLANCO)
    circulo(47, 47, 13 - 1.25, AZUL)
    trazo([(41.5, 52.5), (49.5, 44.5)], 3.4, BLANCO)
    circulo(51, 43, 4.4, BLANCO)
    circulo(53.2, 40.8, 2, AZUL)
    return img

base = dibujar()
for nombre, tam in [('favicon-32.png', 32), ('favicon-16.png', 16), ('apple-touch-icon.png', 180),
                    ('icon-192.png', 192), ('icon-512.png', 512)]:
    im = base.resize((tam, tam), Image.LANCZOS)
    if nombre == 'apple-touch-icon.png':  # iOS no admite transparencia: fondo azul
        fondo = Image.new('RGBA', im.size, (0xC8, 0x08, 0x16, 255))
        fondo.alpha_composite(im)
        im = fondo.convert('RGB')
    im.save(DEST / nombre, optimize=True)
dibujar(margen=10).resize((512, 512), Image.LANCZOS).save(DEST / 'icon-maskable-512.png', optimize=True)
base.resize((256, 256), Image.LANCZOS).save(DEST / 'favicon.ico', sizes=[(16, 16), (32, 32), (48, 48)])
print('ok')
