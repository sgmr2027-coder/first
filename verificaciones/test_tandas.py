"""Tandas: avance y estados, pantallas y permisos, y la migración que crea las iniciales."""
from datetime import date, timedelta
from importlib import import_module

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from inventory.models import Rack, Tienda, Zona
from users.models import Rol
from verificaciones import tandas
from verificaciones.models import Estado, Tanda, TandaTienda, Verificacion
from verificaciones.tests import HOY, Base, usuario

crear_tandas = import_module('verificaciones.migrations.0002_tandas_iniciales').crear_tandas


class AvanceTest(Base):

    def marcar(self, equipo, estado=Estado.APROBADA, hace=0, resultado='correcto'):
        from verificaciones.datos import tipo_de_equipo
        momento = timezone.now() - timedelta(days=hace)
        Verificacion.objects.create(
            tienda=equipo.tienda, tipo=tipo_de_equipo(equipo), equipo_id=equipo.pk, codigo=equipo.id_qr,
            tecnico=self.tec, estado=estado, resultado=resultado, enviada_en=momento,
            revisada_en=momento if estado == Estado.APROBADA else None)

    def fila(self, tanda, hoy=HOY):
        return tandas.avance(TandaTienda.objects.select_related('tienda__zona'), [tanda], hoy)[0]

    def test_cuenta_vigentes_de_antes_y_no_las_vencidas(self):
        tanda = self.tanda()
        self.marcar(self.rack, hace=30)          # de antes, vigente
        self.marcar(self.planta, hace=400)       # vencida
        self.marcar(self.aire, Estado.ENVIADA)
        self.marcar(self.trampa, Estado.DEVUELTA)
        self.marcar(self.nevera, resultado='no_esta')
        f = self.fila(tanda)
        self.assertEqual((f['equipos'], f['enviados'], f['aprobados']), (7, 2, 1))
        self.assertFalse(f['tiendas'][0]['terminada'])

    def test_terminada_y_tienda_sin_equipos(self):
        tanda = self.tanda()
        for equipo in self.todos:
            self.marcar(equipo)
        self.assertEqual(self.fila(tanda)['estado'], 'terminada')
        TandaTienda.objects.create(tanda=tanda, tienda=self.otra_tienda)  # no tiene equipos
        f = self.fila(tanda)
        self.assertEqual((f['estado'], [t['terminada'] for t in f['tiendas']]), ('a_tiempo', [True, False]))

    def test_estados_segun_el_limite_que_corresponde(self):
        inicio = date(2027, 1, 13)
        tanda = self.tanda(inicio=inicio)  # técnicos el 20, aprobación el 22

        def estado(dia):
            return self.fila(tanda, date(2027, 1, dia))['estado']

        self.assertEqual([estado(d) for d in (12, 13, 16, 17, 20, 21)],
                         ['sin_empezar', 'a_tiempo', 'a_tiempo', 'por_vencer', 'por_vencer', 'atrasada'])
        for equipo in self.todos:
            self.marcar(equipo, Estado.ENVIADA)
        self.assertEqual([estado(d) for d in (18, 19, 22, 23)], ['a_tiempo', 'por_vencer', 'por_vencer', 'atrasada'])

    def test_sin_tiendas(self):
        tanda = Tanda.objects.create(nombre='Vacía', inicio=HOY, limite_tecnicos=HOY, limite_aprobacion=HOY)
        self.assertEqual(self.fila(tanda)['estado'], 'sin_tiendas')


class PantallasTandaTest(Base):

    def datos(self, *tiendas, **cambios):
        return {'nombre': 'Nueva', 'inicio': '2027-05-03', 'limite_tecnicos': '2027-05-12',
                'limite_aprobacion': '2027-05-14', 'tiendas': [t.pk for t in tiendas], **cambios}

    def test_el_coordinador_solo_ve_sus_zonas(self):
        self.tanda()
        self.tanda(tienda=self.otra_tienda)
        self.client.force_login(self.coord)
        r = self.client.get(reverse('verificaciones:tandas'))
        self.assertEqual([t['tienda'] for f in r.context['filas'] for t in f['tiendas']], [self.tienda])
        self.assertNotContains(r, 'Tienda Beta')
        self.assertNotContains(r, 'Nueva tanda')
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('verificaciones:tandas'))
        self.assertEqual(len(r.context['filas']), 2)
        self.assertContains(r, 'Nueva tanda')

    def test_solo_jefe_y_transversal_crean_y_cambian(self):
        url = reverse('verificaciones:tanda_nueva')
        for quien in (self.coord, self.tec):
            self.client.force_login(quien)
            self.assertEqual(self.client.get(url).status_code, 302)
            self.client.post(url, self.datos(self.tienda))
        self.assertFalse(Tanda.objects.exists())
        self.client.force_login(self.tec)
        self.assertEqual(self.client.get(reverse('verificaciones:tandas')).status_code, 302)
        transversal = usuario('trans', Rol.COORDINADOR_TRANSVERSAL)
        for quien, nombre in ((self.jefe, 'A'), (transversal, 'B')):
            self.client.force_login(quien)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertRedirects(self.client.post(url, self.datos(nombre=nombre)), reverse('verificaciones:tandas'))

    def test_mover_una_tienda_avisa_y_quitar_la_deja_sin_tanda(self):
        vieja = self.tanda()
        self.client.force_login(self.jefe)
        self.assertContains(self.client.get(reverse('verificaciones:tanda_nueva')), f'en {vieja.nombre}')
        r = self.client.post(reverse('verificaciones:tanda_nueva'), self.datos(self.tienda, self.otra_tienda),
                             follow=True)
        self.assertContains(r, f'Tienda Alfa (estaba en {vieja.nombre})')
        nueva = Tanda.objects.get(nombre='Nueva')
        self.assertEqual(set(TandaTienda.objects.filter(tanda=nueva).values_list('tienda', flat=True)),
                         {self.tienda.pk, self.otra_tienda.pk})
        self.assertFalse(vieja.tiendas.exists())
        url = reverse('verificaciones:tanda_editar', args=[nueva.pk])
        self.client.post(url, self.datos(self.otra_tienda, inicio='2027-05-04'))
        nueva.refresh_from_db()
        self.assertEqual(nueva.inicio, date(2027, 5, 4))
        r = self.client.get(reverse('verificaciones:tandas'))
        self.assertIn(self.tienda, r.context['sin_tanda'])

    def test_fechas_en_desorden(self):
        self.client.force_login(self.jefe)
        r = self.client.post(reverse('verificaciones:tanda_nueva'), self.datos(limite_tecnicos='2027-05-01'))
        self.assertContains(r, 'No puede ser anterior al inicio')
        self.assertFalse(Tanda.objects.exists())

    def test_sin_consultas_por_tienda(self):
        tanda = self.tanda()
        self.client.force_login(self.jefe)
        url = reverse('verificaciones:tandas')
        with CaptureQueriesContext(connection) as antes:
            self.client.get(url)
        for n in range(5):
            t = Tienda.objects.create(nombre=f'X{n}', codigo=f'X{n}', zona=self.zona)
            Rack.objects.create(id_qr=f'RX{n}', tienda=t, compresores_media=1)
            TandaTienda.objects.create(tanda=tanda, tienda=t)
        with CaptureQueriesContext(connection) as despues:
            r = self.client.get(url)
        self.assertEqual(len(antes), len(despues))
        self.assertContains(r, '1 equipo ·')

    def test_tienda_sin_equipos_se_marca(self):
        self.tanda(tienda=self.otra_tienda)
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('verificaciones:tandas'))
        self.assertContains(r, 'Sin equipos registrados')
        self.assertNotContains(r, '>Terminada<')


class MigracionTest(TestCase):

    def correr(self):
        lineas = []
        crear_tandas(apps, None, escribir=lineas.append)
        return lineas

    def tiendas(self, zona, *codigos):
        z = Zona.objects.get_or_create(nombre=zona)[0] if zona else None
        for c in codigos:
            Tienda.objects.create(nombre=f'T{c}', codigo=str(c), zona=z)

    def codigos(self, tanda):
        return [a.tienda.codigo for a in tanda.tiendas.select_related('tienda').order_by('pk')]

    def test_sin_tiendas_o_con_tandas_no_hace_nada(self):
        self.assertEqual(self.correr(), [])
        self.assertFalse(Tanda.objects.exists())
        self.tiendas('Norte', 1544)
        Tanda.objects.create(nombre='Ya', inicio=HOY, limite_tecnicos=HOY, limite_aprobacion=HOY)
        self.assertEqual(self.correr(), [])
        self.assertEqual(Tanda.objects.count(), 1)

    def test_orden_grupos_y_fechas(self):
        self.tiendas(None, 7000)
        self.tiendas('Otra', 5000)
        self.tiendas('Magdalena', 1201)
        self.tiendas('Norte', *range(2000, 2012))
        self.tiendas('Sur-PDV', 3001, 3000)
        self.tiendas('Sur-CEDI', 4000, 9980)  # la ISO no se repite en CEDI
        self.tiendas('Norte', ' 1060 ', 1544)
        linea, = self.correr()
        self.assertIn('4 creada(s) con 21 tienda(s). Códigos ISO no encontrados: 1059, 1061.', linea)
        self.assertEqual(self.correr(), [])  # idempotente
        iso, cedi, tres, cuatro = Tanda.objects.order_by('inicio')
        self.assertEqual((iso.nombre, cedi.nombre, tres.nombre, cuatro.nombre),
                         ('Tanda 1 · Tiendas ISO', 'Tanda 2 · CEDI', 'Tanda 3', 'Tanda 4'))
        self.assertEqual([c.strip() for c in self.codigos(iso)], ['1060', '1544', '9980'])
        self.assertEqual(self.codigos(cedi), ['4000'])
        self.assertEqual(self.codigos(tres), ['3000', '3001', *map(str, range(2000, 2008))])
        self.assertEqual(self.codigos(cuatro), [*map(str, range(2008, 2012)), '1201', '5000', '7000'])
        self.assertEqual((iso.inicio, iso.limite_tecnicos, iso.limite_aprobacion),
                         (date(2027, 1, 13), date(2027, 1, 20), date(2027, 1, 22)))
        self.assertEqual((cuatro.inicio, cuatro.limite_tecnicos, cuatro.limite_aprobacion),
                         (date(2027, 2, 22), date(2027, 3, 3), date(2027, 3, 5)))

    def test_desde_la_septima_cada_dos_semanas_y_tanda_vacia_no_se_crea(self):
        self.tiendas('Norte', *range(100, 160))
        self.correr()
        self.assertFalse(Tanda.objects.filter(nombre__in=['Tanda 1 · Tiendas ISO', 'Tanda 2 · CEDI']).exists())
        self.assertEqual(TandaTienda.objects.count(), 60)
        siete = Tanda.objects.get(nombre='Tanda 7')
        ocho = Tanda.objects.get(nombre='Tanda 8')
        self.assertEqual((siete.inicio, siete.limite_tecnicos, siete.limite_aprobacion),
                         (date(2027, 4, 12), date(2027, 4, 21), date(2027, 4, 23)))
        self.assertEqual(ocho.inicio, date(2027, 4, 26))
        self.assertEqual(Tanda.objects.get(nombre='Tanda 6').inicio, date(2027, 3, 29))
