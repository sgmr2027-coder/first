# Regenera los PNG/ICO del logo: python static/icons/generar_iconos.py static/icons
"""Dibuja el logo SGMR (mismo diseño que sgmr-logo.svg) en PNG/ICO con Pillow."""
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
    a, b = (0x2A, 0x6F, 0xD6), (0x00, 0x34, 0x8A)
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
    rr(13, 17, 38, 34, 6, '#FFFFFF')
    rr(13, 17, 38, 10, 6, '#D6E4FA')
    d.rectangle([u(13 + o), u(22 + o), u(51 + o) - 1, u(27 + o) - 1], fill='#D6E4FA')
    rr(21, 11, 5, 11, 2.5, '#E0B43C')
    rr(38, 11, 5, 11, 2.5, '#E0B43C')
    puntos = [(u(22 + o), u(38.5 + o)), (u(29 + o), u(45 + o)), (u(42.5 + o), u(32 + o))]
    ancho = u(5)
    d.line(puntos, fill='#0047BB', width=ancho, joint='curve')
    for x, y in (puntos[0], puntos[-1]):
        d.ellipse([x - ancho / 2, y - ancho / 2, x + ancho / 2, y + ancho / 2], fill='#0047BB')
    return img

base = dibujar()
for nombre, tam in [('favicon-32.png', 32), ('favicon-16.png', 16), ('apple-touch-icon.png', 180),
                    ('icon-192.png', 192), ('icon-512.png', 512)]:
    im = base.resize((tam, tam), Image.LANCZOS)
    if nombre == 'apple-touch-icon.png':  # iOS no admite transparencia: fondo azul
        fondo = Image.new('RGBA', im.size, (0x15, 0x52, 0xB0, 255))
        fondo.alpha_composite(im)
        im = fondo.convert('RGB')
    im.save(DEST / nombre, optimize=True)
dibujar(margen=10).resize((512, 512), Image.LANCZOS).save(DEST / 'icon-maskable-512.png', optimize=True)
base.resize((256, 256), Image.LANCZOS).save(DEST / 'favicon.ico', sizes=[(16, 16), (32, 32), (48, 48)])
print('ok')
