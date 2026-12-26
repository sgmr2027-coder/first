"""PDF del informe técnico de un correctivo: el mismo formato del informe de las OS de CRP.

Hoja 1: el informe escrito (cabe en una hoja con los textos al máximo).
Hoja 2: la evidencia fotográfica, en el orden diagnóstico, trabajo y conclusión.
"""
import base64
import io
from decimal import Decimal
from xml.sax.saxutils import escape

from django.conf import settings
from django.utils import timezone
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Image, KeepInFrame, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from firmas.services import cajas_pdf

AZUL = colors.HexColor('#1a3f8f')
ROJO = colors.HexColor('#c81e2c')
GRIS_CLARO = colors.HexColor('#f2f2f2')
GRIS_TEXTO = colors.HexColor('#374151')
NEGRO = colors.black
MARGEN = 1.2 * cm
ANCHO = letter[0] - 2 * MARGEN
ARRIBA, ABAJO = 0.8 * cm, 1.2 * cm
FILAS_MINIMAS_MATERIALES = 4
LOGO = settings.BASE_DIR / 'static' / 'image' / 'logo_olimpica.jpg'


def _estilo(nombre, **extra):
    return ParagraphStyle(nombre, **{'fontName': 'Helvetica', 'fontSize': 8, 'leading': 10, **extra})


NEGRITA = {'fontName': 'Helvetica-Bold'}
st_titulo = _estilo('titulo', **NEGRITA, fontSize=18, leading=22, alignment=TA_CENTER)
st_sub = _estilo('sub', fontSize=9, leading=11, alignment=TA_CENTER, textColor=GRIS_TEXTO)
st = _estilo('normal')
st_b = _estilo('negrita', **NEGRITA)
st_th = _estilo('encabezado', **NEGRITA, textColor=colors.white, alignment=TA_CENTER)
st_der = _estilo('derecha', alignment=TA_RIGHT)
st_centro = _estilo('centro', **NEGRITA, alignment=TA_CENTER)
st_mini = _estilo('mini', fontSize=6.8, leading=8.2, textColor=GRIS_TEXTO)

CAJA = ('BOX', (0, 0), (-1, -1), 1, NEGRO)
REJILLA = ('INNERGRID', (0, 0), (-1, -1), 0.5, NEGRO)
RELLENO = [('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
           ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]

SECCIONES_FOTOS = (
    ('diagnostico', '1. DIAGNÓSTICO INICIAL — CÓMO SE ENCONTRÓ'),
    ('trabajo', '2. TRABAJO REALIZADO — PROCESO DE EJECUCIÓN'),
    ('conclusion', '3. CONCLUSIÓN — CÓMO QUEDÓ EL EQUIPO'),
)


def _t(texto):
    """Texto del usuario: se escapa, se respetan los saltos de línea y se quitan los emojis (la letra no los trae)."""
    texto = ''.join(c for c in str(texto or '') if ord(c) < 0x10000 and c != '\ufe0f')
    return escape(texto.strip() or '—').replace('\n', '<br/>')


def _fecha(valor):
    return f'{valor:%d/%m/%Y}' if valor else '—'


def _momento(valor):
    return f'{timezone.localtime(valor):%d/%m/%Y %H:%M}' if valor else '—'


def cantidad(valor):
    """3.20 → 3,2 · 1500 → 1.500"""
    texto = f'{Decimal(str(valor)):,.2f}'.rstrip('0').rstrip('.')
    return texto.translate(str.maketrans(',.', '.,'))


def _qr(url):
    lado = 1.9 * cm
    widget = QrCodeWidget(url, barLevel='M', barBorder=0)
    x1, y1, x2, y2 = widget.getBounds()
    dibujo = Drawing(lado, lado, transform=[lado / (x2 - x1), 0, 0, lado / (y2 - y1), 0, 0])
    dibujo.add(widget)
    return dibujo


def _logo():
    if not LOGO.exists():
        return ''
    logo = Image(str(LOGO))
    logo._restrictSize(3 * cm, 1.6 * cm)
    logo.hAlign = 'LEFT'
    return logo


def _encabezado(informe, url, subtitulo=''):
    consecutivo = Table(
        [[Paragraph('CONSECUTIVO', _estilo('k', **NEGRITA, fontSize=7, alignment=TA_CENTER))],
         [Paragraph(_t(informe.ticket), _estilo('n', **NEGRITA, fontSize=12, leading=15, alignment=TA_CENTER))]],
        colWidths=[2.8 * cm],
        style=TableStyle([CAJA, REJILLA, ('BACKGROUND', (0, 0), (0, 0), GRIS_CLARO)] + RELLENO))
    centro = [Paragraph('INFORME TÉCNICO', st_titulo)]
    if subtitulo:
        centro += [Spacer(1, 2), Paragraph(subtitulo, st_sub)]
    sin_borde = [('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                 ('RIGHTPADDING', (0, 0), (-1, -1), 0)]
    derecha = Table([[_qr(url), consecutivo]], colWidths=[2.1 * cm, 2.8 * cm], style=TableStyle(sin_borde))
    return Table([[_logo(), centro, derecha]], colWidths=[3.4 * cm, ANCHO - 8.3 * cm, 4.9 * cm],
                 style=TableStyle(sin_borde))


def _ficha(pares, anchos):
    return Table([[Paragraph(k, st_b), Paragraph(_t(v), st)] for k, v in pares], colWidths=anchos,
                 style=TableStyle([CAJA] + RELLENO))


def _partes(informe):
    tienda = informe.tienda
    izquierda = _ficha((('CONTRATISTA:', 'Mantenimiento Olímpica'), ('NIT:', ''),
                        ('CONTACTO:', informe.tecnico.nombre_visible)), [2.7 * cm, 6.4 * cm])
    derecha = _ficha((('NEGOCIO:', tienda.codigo), ('NOMBRE:', tienda.nombre), ('UBICACIÓN:', tienda.direccion),
                      ('RADICADO:', informe.ticket), ('EQUIPO:', informe.equipo)),
                     [2.2 * cm, ANCHO - 11.5 * cm])
    return Table([[izquierda, derecha]], colWidths=[9.3 * cm, ANCHO - 9.3 * cm],
                 style=TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                   ('RIGHTPADDING', (0, 0), (-1, -1), 0), ('TOPPADDING', (0, 0), (-1, -1), 0),
                                   ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))


def _casilla(marcada):
    return Table([[Paragraph('X' if marcada else '', st_centro)]], colWidths=[0.55 * cm], rowHeights=[0.5 * cm],
                 style=TableStyle([CAJA, ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))


def _tipo_y_fechas(informe):
    tipo = Table(
        [[Paragraph('TIPO DE<br/>DOCUMENTO', st_b), Paragraph('O. Servicio', st), _casilla(True),
          Paragraph('O. Compra', st), _casilla(False), Paragraph('TIPO DE<br/>SERVICIO', st_b),
          Paragraph(f'<b>{_t(informe.get_tipo_servicio_display())}</b>', st)]],
        colWidths=[2.3 * cm, 1.9 * cm, 1.1 * cm, 1.9 * cm, 1.5 * cm, 2.2 * cm, ANCHO - 10.9 * cm],
        style=TableStyle([CAJA] + RELLENO))
    fechas = _tabla(('FECHA DE INICIO', 'FECHA DE FIN', 'DESCRIPCIÓN GENERAL'),
                    (_fecha(informe.fecha_inicio), _fecha(informe.fecha_fin), informe.descripcion),
                    [3 * cm, 3 * cm, ANCHO - 6 * cm])
    return [tipo, Spacer(1, 4), fechas]


def _tabla(titulos, valores, anchos):
    return Table([[Paragraph(x, st_b) for x in titulos], [Paragraph(_t(v), st) for v in valores]], colWidths=anchos,
                 style=TableStyle([CAJA, REJILLA, ('BACKGROUND', (0, 0), (-1, 0), GRIS_CLARO)] + RELLENO))


def _parada(informe):
    if not informe.paro:
        return 'No paró'
    if not informe.paro_hasta:
        return f'Desde {_momento(informe.paro_desde)}. Sigue fuera de servicio'
    return f'{cantidad(informe.horas_paro)} h ({_momento(informe.paro_desde)} a {_momento(informe.paro_hasta)})'


def _afectacion(informe):
    producto = (informe.producto_detalle or 'Sí') if informe.producto_perdido else 'No hubo'
    carpeta = informe.carpeta
    return _tabla(('TIEMPO FUERA DE SERVICIO', 'PRODUCTO PERDIDO', 'CLASIFICACIÓN'),
                  (_parada(informe), producto, carpeta.label if carpeta else 'Pendiente'),
                  [6.6 * cm, ANCHO - 10 * cm, 3.4 * cm])


def _seccion(titulo, texto, letra):
    estilo = _estilo('texto', fontSize=letra, leading=letra * 1.27)
    return Table([[Paragraph(titulo, st_b)], [Paragraph(_t(texto), estilo)]], colWidths=[ANCHO],
                 style=TableStyle([CAJA, ('LINEBELOW', (0, 0), (-1, 0), 0.5, NEGRO),
                                   ('BACKGROUND', (0, 0), (-1, 0), GRIS_CLARO), ('TOPPADDING', (0, 0), (-1, -1), 2),
                                   ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))


def _materiales(informe):
    filas = [[Paragraph(h, st_th) for h in ('#', 'DESCRIPCIÓN DEL MATERIAL', 'CANT.', 'UNIDAD')]]
    for i, m in enumerate(informe.materiales or [], 1):
        filas.append([Paragraph(str(i), st), Paragraph(_t(m['descripcion']), st),
                      Paragraph(cantidad(m['cantidad']), st_der), Paragraph(_t(m.get('unidad')), st)])
    if len(filas) == 1:
        filas.append(['', Paragraph('<i>No se utilizaron materiales en este servicio.</i>', st), '', ''])
    while len(filas) < FILAS_MINIMAS_MATERIALES + 1:
        filas.append([''] * 4)
    titulo = Table([[Paragraph('3. MATERIALES USADOS', st_b)]], colWidths=[ANCHO],
                   style=TableStyle([CAJA, ('BACKGROUND', (0, 0), (-1, -1), GRIS_CLARO)] + RELLENO))
    tabla = Table(filas, colWidths=[0.8 * cm, ANCHO - 5.8 * cm, 2 * cm, 3 * cm],
                  style=TableStyle([CAJA, ('GRID', (0, 0), (-1, -1), 0.5, NEGRO),
                                    ('BACKGROUND', (0, 0), (-1, 0), AZUL), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                                    ('TOPPADDING', (0, 0), (-1, -1), 1), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5)]))
    return [titulo, tabla]


def _firmas(informe):
    celdas = []
    for titulo, caja in zip(('TÉCNICO / CONTRATISTA', 'COORDINADOR', 'JEFE'), cajas_pdf(informe)):
        if caja.get('imagen'):
            datos = base64.b64decode(caja['imagen'].partition(',')[2])
            firma = Image(io.BytesIO(datos), width=float(caja['ancho_cm']) * cm, height=float(caja['alto_cm']) * cm)
        else:
            firma = Paragraph('Firmado electrónicamente' if caja['firmada'] else '<i>Pendiente de firma</i>', st_mini)
        # Alto fijo: el informe ocupa lo mismo con firma o sin ella.
        hueco = Table([[firma]], colWidths=[ANCHO / 3 - 12], rowHeights=[1.2 * cm],
                      style=TableStyle([('ALIGN', (0, 0), (-1, -1), 'LEFT'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]
                                       + [(p, (0, 0), (-1, -1), 0)
                                          for p in ('TOPPADDING', 'BOTTOMPADDING', 'LEFTPADDING', 'RIGHTPADDING')]))
        pie = f"{_momento(caja['fecha'])} · Código {caja['codigo']}" if caja['firmada'] else '&nbsp;'
        if caja.get('alterado'):
            pie += '<br/><font color="#c81e2c"><b>El informe cambió después de esta firma</b></font>'
        celdas.append([Paragraph(titulo, st_b), hueco, Paragraph(f"<b>{_t(caja['nombre'])}</b>", st), Paragraph(pie, st_mini)])
    return Table([celdas], colWidths=[ANCHO / 3] * 3,
                 style=TableStyle([CAJA, REJILLA, ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))


def _hoja_fotos(informe, url, fotos):
    ancho_foto, alto_foto = (ANCHO - 0.7 * cm) / 2, 170
    elementos = [PageBreak(), _encabezado(informe, url, 'EVIDENCIA FOTOGRÁFICA'), Spacer(1, 10)]
    for momento, titulo in SECCIONES_FOTOS:
        celdas = []
        for foto in [f for f in fotos if f.momento == momento][:2]:
            escala = min(ancho_foto / foto.ancho, alto_foto / foto.alto)
            celdas.append(Image(io.BytesIO(bytes(foto.imagen)), width=foto.ancho * escala, height=foto.alto * escala))
        if not celdas:
            continue
        celdas += [''] * (2 - len(celdas))
        elementos += [Table(
            [[Paragraph(titulo, st_b), ''], celdas], colWidths=[ANCHO / 2] * 2,
            style=TableStyle([('SPAN', (0, 0), (-1, 0)), CAJA, ('LINEBELOW', (0, 0), (-1, 0), 0.5, NEGRO),
                              ('BACKGROUND', (0, 0), (-1, 0), GRIS_CLARO), ('VALIGN', (0, 1), (-1, 1), 'MIDDLE'),
                              ('ALIGN', (0, 1), (-1, 1), 'CENTER'), ('TOPPADDING', (0, 1), (-1, 1), 5),
                              ('BOTTOMPADDING', (0, 1), (-1, 1), 5)])), Spacer(1, 8)]
    return elementos


def _hoja_escrita(informe, url):
    """El informe en una sola hoja: con textos muy largos, su letra baja lo justo para que quepa."""
    alto = letter[1] - ARRIBA - ABAJO - 12  # 12 pt: margen interno del marco
    for letra in (8.3, 7.6, 7, 6.4):
        e = Spacer(1, 4)
        hoja = [
            _encabezado(informe, url), Spacer(1, 6), _partes(informe), e, *_tipo_y_fechas(informe), e,
            _afectacion(informe), e,
            _seccion('1. DIAGNÓSTICO INICIAL (ESTADO EN QUE SE ENCONTRÓ EL EQUIPO)', informe.diagnostico, letra), e,
            _seccion('2. TRABAJO REALIZADO', informe.trabajo, letra), e, *_materiales(informe), e,
            _seccion('4. CONCLUSIONES (ESTADO FINAL DEL EQUIPO)', informe.conclusiones, letra), e, _firmas(informe),
        ]
        if sum(parte.wrap(ANCHO, alto)[1] for parte in hoja) <= alto:
            return hoja
    return [KeepInFrame(ANCHO, alto, hoja, mode='shrink')]


def generar(informe, url):
    """Los bytes del PDF. `url`: dirección completa del informe en SIGMA, para el código QR."""
    fotos = list(informe.fotos.order_by('creada', 'pk'))

    def marco(canvas, doc):
        canvas.saveState()
        if not informe.aprobado:
            canvas.saveState()
            canvas.setFillColor(ROJO)
            canvas.setFillAlpha(0.12)
            canvas.setFont('Helvetica-Bold', 44)
            canvas.translate(letter[0] / 2, letter[1] / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, 'BORRADOR — SIN APROBAR')
            canvas.restoreState()
        canvas.setFont('Helvetica', 6.5)
        canvas.setFillColor(GRIS_TEXTO)
        if doc.page == 1 and fotos:
            canvas.drawString(MARGEN, 0.85 * cm, 'La evidencia fotográfica va en la hoja siguiente.')
        canvas.drawString(MARGEN, 0.55 * cm, f'Informe técnico {informe.ticket} · Consultar en SIGMA: {url}')
        canvas.drawRightString(letter[0] - MARGEN, 0.55 * cm, f'Página {doc.page}')
        canvas.restoreState()

    elementos = _hoja_escrita(informe, url)
    if fotos:
        elementos += _hoja_fotos(informe, url, fotos)
    salida = io.BytesIO()
    SimpleDocTemplate(
        salida, pagesize=letter, topMargin=ARRIBA, bottomMargin=ABAJO, leftMargin=MARGEN, rightMargin=MARGEN,
        title=f'Informe técnico {informe.ticket}', author='SIGMA',
    ).build(elementos, onFirstPage=marco, onLaterPages=marco)
    return salida.getvalue()
