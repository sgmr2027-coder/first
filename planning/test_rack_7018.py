"""Migración 0010: el rack de Aprovechamiento pasa de la tienda 8005 a la 7018."""
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from firmas.models import FirmaInforme, VersionDocumento
from inventory.models import Rack, Tienda
from operations.models import RegistroActividad

from .models import OrdenPreventiva

mover_rack = import_module('planning.migrations.0010_aprovechamiento_de_8005_a_7018').mover_rack


@override_settings(EXIGIR_ACEPTACION=False)
class MoverRackTests(TestCase):
    def setUp(self):
        self.destino = Tienda.objects.create(nombre='Tienda destino', codigo='7018')
        self.origen = Tienda.objects.create(nombre='CD', codigo='8005')
        self.rack = Rack.objects.create(id_qr='CUARTO RACKS — Rack Aprovechamiento', tienda=self.origen)
        self.otro = Rack.objects.create(id_qr='OTRO', tienda=self.origen)
        hoy = timezone.localdate()
        self.orden = OrdenPreventiva.objects.create(
            rack=self.rack, tienda=self.origen, fecha_original=hoy, fecha_programada=hoy, fecha_limite=hoy)
        self.salida = []

    def mover(self):
        mover_rack(apps, None, self.salida.append)
        for objeto in (self.rack, self.otro, self.orden):
            objeto.refresh_from_db()

    def test_mueve_el_rack_y_sus_ordenes(self):
        self.mover()
        self.assertEqual((self.rack.tienda, self.orden.tienda), (self.destino, self.destino))
        self.assertEqual(self.otro.tienda, self.origen)
        self.mover()
        self.assertEqual(self.rack.tienda, self.destino)

    def test_lo_reconoce_por_la_ubicacion(self):
        Rack.objects.filter(pk=self.rack.pk).update(id_qr='R1', ubicacion='CUARTO RACKS — Rack Aprovechamiento')
        self.mover()
        self.assertEqual(self.rack.tienda, self.destino)

    def test_con_dos_parecidos_no_adivina(self):
        Rack.objects.filter(pk=self.otro.pk).update(ubicacion='Aprovechamiento 2')
        self.mover()
        self.assertEqual((self.rack.tienda, self.otro.tienda), (self.origen, self.origen))
        self.assertIn('OTRO', self.salida[0])

    def test_con_informe_firmado_no_se_mueve(self):
        usuario = get_user_model().objects.create_user('tec')
        registro = RegistroActividad.objects.create(rack=self.rack, tecnico=usuario, hora_inicio=timezone.now())
        acuerdo = VersionDocumento.objects.create(tipo='condiciones', version='1', huella='x', texto='x')
        FirmaInforme.objects.create(registro_rack=registro, papel='ejecuta', usuario=usuario, nombre='T', cargo='T',
                                    metodo='sesion', huella='x', esquema=1, acuerdo=acuerdo)
        self.mover()
        self.assertEqual((self.rack.tienda, self.orden.tienda), (self.origen, self.origen))
        self.assertIn('firmados', self.salida[0])

    def test_sin_la_7018_no_hace_nada(self):
        Tienda.objects.filter(pk=self.destino.pk).update(codigo='7019')
        self.mover()
        self.assertEqual((self.rack.tienda, self.salida), (self.origen, []))
