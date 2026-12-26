"""El PDF del informe: hojas, contenido y marca de borrador."""
import io
import re
from datetime import timedelta

from django.utils import timezone
from pypdf import PdfReader

from . import pdf, services
from .models import LIMITES, MAX_MATERIALES, MAX_SALTOS
from .tests import Base

URL = 'https://sigma.test/correctivos/1/'


def _al_maximo(limite):
    """Texto ancho con todas las letras y los saltos de línea permitidos."""
    texto = list(('Compresor WMW con presión baja & fuga <b> ' * 60)[:limite])
    for i in range(1, MAX_SALTOS + 1):
        texto[i * limite // (MAX_SALTOS + 1)] = '\n'
    return ''.join(texto)


class PDFTest(Base):

    def leer(self, informe):
        hojas = PdfReader(io.BytesIO(pdf.generar(informe, URL))).pages
        return len(hojas), re.sub(r'\s+', ' ', ' '.join(h.extract_text() for h in hojas))

    def test_al_maximo_cabe_en_una_hoja_y_la_de_fotos(self):
        ahora = timezone.now()
        textos = {campo: _al_maximo(limite) for campo, limite in LIMITES.items()}
        informe = self.borrador(
            **textos, equipo='W' * 120, uso_materiales=True,
            materiales=[{'descripcion': 'M W' * 33, 'cantidad': '999999.99', 'unidad': 'W' * 20}] * MAX_MATERIALES,
            paro=True, paro_desde=ahora - timedelta(days=90), paro_hasta=ahora,
            producto_perdido=True, producto_detalle='Lácteos W ' * 15)
        hojas, texto = self.leer(informe)
        self.assertEqual(hojas, 2)
        self.assertIn('EVIDENCIA FOTOGRÁFICA', texto)
        self.assertIn('fuga <b>', texto)  # lo escrito se ve tal cual, no como formato

    def test_sin_fotos_ni_datos(self):
        hojas, texto = self.leer(services.crear(self.tecnico, self.tienda, '300001'))
        self.assertEqual(hojas, 1)
        self.assertNotIn('EVIDENCIA', texto)
        self.assertIn('BORRADOR', texto)

    def test_borrador_hasta_que_se_aprueba(self):
        informe = self.enviado()
        self.assertIn('BORRADOR', self.leer(informe)[1])
        texto = self.leer(services.aprobar(informe, self.coordinador, True, True))[1]
        self.assertNotIn('BORRADOR', texto)
        for esperado in ('MC300001', 'Tienda Alfa', '8001', 'USE', 'Tecnico Prueba', 'Andres Prueba', 'Gustavo Prueba'):
            self.assertIn(esperado, texto)

    def test_sigue_fuera_de_servicio(self):
        informe = self.borrador(paro=True, paro_desde=timezone.now() - timedelta(hours=5))
        self.assertIn('Sigue fuera de servicio', self.leer(informe)[1])
