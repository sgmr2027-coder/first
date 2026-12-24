"""Historial de Reportes: icono del informe, selección, firmas y filtro «Pendientes de mi firma»."""
from datetime import date, timedelta

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from firmas import documentos, services
from firmas.models import Metodo
from inventory.models import Zona
from users.models import Rol, Tecnico

from .tests import Base

# Los informes de estas pruebas tienen fechas anteriores a las firmas.
DESDE_SIEMPRE = override_settings(FIRMAS_DESDE=date(2020, 1, 1))


class BaseListado(Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.coordinador_sur = Tecnico.objects.create(username='coordsur', first_name='Sergio', rol=Rol.COORDINADOR)
        cls.coordinador_sur.zonas.add(cls.sur)
        cls.apoyo = Tecnico.objects.create(username='apoyo', first_name='Apoyo', rol=Rol.COORDINADOR)
        cls.apoyo.zonas.add(cls.norte)
        Zona.objects.filter(pk=cls.norte.pk).update(encargado=cls.coordinador)
        Zona.objects.filter(pk=cls.sur.pk).update(encargado=cls.coordinador_sur)

    def filas(self, respuesta):
        return [(type(f).__name__, f.pk) for f in respuesta.context['historial']]


@DESDE_SIEMPRE
class IconoYSeleccionTest(BaseListado):

    def test_icono_con_datos_y_sin_javascript_abre_el_pdf(self):
        r = self.ver()
        url = reverse('operations:pdf_rack', args=[self.v_ana.pk])
        self.assertContains(r, f'href="{url}"')
        self.assertContains(r, f'data-informe="{url}"')
        self.assertContains(r, f'data-valor="rack:{self.v_ana.pk}"')
        self.assertContains(r, 'aria-label="Ver informe de RACK-N1, Tienda Norte Uno,')
        self.assertContains(r, f'data-informe="{reverse("servicios:pdf", args=[self.interna.pk])}"')
        self.assertNotContains(r, '> PDF')

    def test_casillas_solo_en_filas_con_informe(self):
        abierta = self.visita(self.t_norte, self.ana, self.ahora, minutos=5)
        abierta.cerrado, abierta.hora_fin = False, None
        abierta.save()
        r = self.ver()
        self.assertContains(r, 'form-check-input sel-informe', count=3)
        for valor in (f'rack:{self.v_ana.pk}', f'rack:{self.v_beto.pk}', f'servicio:{self.interna.pk}'):
            self.assertContains(r, f'value="{valor}"')
        for valor in (f'rack:{abierta.pk}', f'servicio:{self.hecha.pk}'):
            self.assertNotContains(r, f'value="{valor}"')
        self.assertContains(r, 'En curso')
        self.assertContains(r, 'Ficha')

    def test_formulario_de_firma_y_aviso_de_los_cien(self):
        r = self.ver()
        self.assertContains(r, f'action="{reverse("firmas:firmar")}"')
        self.assertContains(r, 'autocomplete="current-password"')
        self.assertNotContains(r, 'Se muestran los 100 más recientes')
        for n in range(100):
            self.visita(self.t_norte, self.ana, self.ahora - timedelta(minutes=n), minutos=1)
        self.assertContains(self.ver(), 'Se muestran los 100 más recientes')

    def test_marcas_de_firma(self):
        services.aceptar(self.jefe, documentos.OBLIGATORIOS)
        services.firmar(self.v_ana, self.jefe, Metodo.CONTRASENA)
        r = self.ver()
        fila = next(f for f in r.context['historial'] if f.pk == self.v_ana.pk and f.tipo_informe == 'rack')
        self.assertEqual([(m['papel'], m['firmada']) for m in fila.firmas_estado],
                         [('ejecuta', False), ('coordinador', False), ('jefe', True)])
        self.assertFalse(fila.puedo_firmar)
        self.assertContains(r, 'Jefe: Jefa firmó el ')
        self.assertContains(r, 'Coordinador: pendiente')


@DESDE_SIEMPRE
class PendientesTest(BaseListado):

    def pendientes(self, usuario, **params):
        r = self.ver(usuario, firma='pendiente', **params)
        self.assertEqual(r.context['firma_seleccionada'], 'pendiente')
        return r

    def test_coordinador_encargado(self):
        r = self.pendientes(self.coordinador)
        self.assertEqual(self.filas(r), [('RegistroActividad', self.v_ana.pk), ('OrdenServicio', self.interna.pk)])
        self.assertEqual(r.context['pendientes_mios'], 2)
        self.assertContains(r, 'Pendientes de mi firma (2)')
        self.assertContains(r, 'name="firma" value="pendiente"')
        self.assertContains(r, 'Quitar filtro de firma')
        self.assertContains(r, 'data-firmable="1"')
        self.assertNotContains(r, 'data-firmable="0"')

    def test_jefe_y_sale_de_la_lista_al_firmar(self):
        self.assertEqual(self.pendientes(self.jefe).context['pendientes_mios'], 3)
        services.aceptar(self.jefe, documentos.OBLIGATORIOS)
        services.firmar(self.v_ana, self.jefe, Metodo.CONTRASENA)
        r = self.pendientes(self.jefe)
        self.assertEqual(self.filas(r), [('OrdenServicio', self.interna.pk), ('RegistroActividad', self.v_beto.pk)])
        self.assertEqual(r.context['pendientes_mios'], 2)

    def test_coordinador_de_otra_zona_y_no_encargado(self):
        r = self.pendientes(self.coordinador_sur)
        self.assertEqual(self.filas(r), [('RegistroActividad', self.v_beto.pk)])
        r = self.pendientes(self.apoyo)
        self.assertEqual((self.filas(r), r.context['pendientes_mios']), ([], 0))

    def test_se_combina_y_el_conteo_no_depende_de_las_fechas(self):
        r = self.pendientes(self.jefe, fecha_inicio=self.hoy - timedelta(days=30),
                            fecha_fin=self.hoy - timedelta(days=10))
        self.assertEqual(self.filas(r), [('RegistroActividad', self.v_beto.pk)])
        self.assertEqual((r.context['visitas_conteo'], r.context['pendientes_mios']), (1, 3))
        self.assertIn('firma=pendiente', r.context['query_filtros'])

    def test_valor_basura_se_ignora(self):
        for valor in ('x', '1', 'PENDIENTE', ''):
            r = self.ver(firma=valor)
            self.assertEqual((r.context['firma_seleccionada'], r.context['visitas_conteo']), ('', 4), valor)

    def test_csv_igual(self):
        antes = self.csv()
        services.aceptar(self.jefe, documentos.OBLIGATORIOS)
        services.firmar(self.v_ana, self.jefe, Metodo.CONTRASENA)
        self.assertEqual(self.csv(), antes)
        self.assertEqual(len(antes[0]), 8)
        self.assertEqual(len(self.csv(firma='pendiente')), 3)  # cabecera y las dos que faltan

    def test_consultas_constantes_al_crecer_las_filas(self):
        def consultas():
            self.client.force_login(self.jefe)
            cuentas = []
            for params in ({}, {'firma': 'pendiente'}):
                with CaptureQueriesContext(connection) as ctx:
                    self.client.get(reverse('analytics:dashboard'), params)
                cuentas.append(len(ctx))
            return cuentas

        services.aceptar(self.jefe, documentos.OBLIGATORIOS)
        services.firmar(self.v_ana, self.jefe, Metodo.CONTRASENA)
        antes = consultas()
        for n in range(5):
            visita = self.visita(self.t_norte, self.ana, self.ahora - timedelta(hours=n), minutos=5)
            services.firmar(visita, self.jefe, Metodo.CONTRASENA)
            self.visita(self.t_sur, self.beto, self.ahora - timedelta(hours=n, minutes=1), minutos=5)
        self.assertEqual(consultas(), antes)
