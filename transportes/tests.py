from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inventory.models import Rack, Tienda, Zona
from planning import services as planning
from users.models import Rol

from . import services
from .letras import pesos_en_letras
from .models import Accion, Estado, TipoRegistro, Transporte


class LetrasTest(TestCase):
    def test_formula_de_los_vales(self):
        casos = {
            0: 'Cero pesos COP (moneda legal colombiana)', 1: 'Un peso COP (moneda legal colombiana)', 21: 'Veintiún pesos COP (moneda legal colombiana)', 100: 'Cien pesos COP (moneda legal colombiana)',
            101: 'Ciento un pesos COP (moneda legal colombiana)', 10000: 'Diez mil pesos COP (moneda legal colombiana)', 21000: 'Veintiún mil pesos COP (moneda legal colombiana)',
            31500: 'Treinta y un mil quinientos pesos COP (moneda legal colombiana)', 1000000: 'Un millón de pesos COP (moneda legal colombiana)',
            2000000: 'Dos millones de pesos COP (moneda legal colombiana)', 1250000: 'Un millón doscientos cincuenta mil pesos COP (moneda legal colombiana)',
        }
        for valor, texto in casos.items():
            self.assertEqual(pesos_en_letras(valor), texto)


@override_settings(TRANSPORTES_ACTIVO=True)
class TransportesTest(TestCase):
    def setUp(self):
        U = get_user_model()
        self.tec = U.objects.create_user('tec', password='x', rol=Rol.TECNICO, first_name='Tomás', last_name='Técnico')
        self.tec2 = U.objects.create_user('tec2', password='x', rol=Rol.TECNICO)
        self.coord = U.objects.create_user('coord', password='x', rol=Rol.COORDINADOR, first_name='Carla')
        self.coord2 = U.objects.create_user('coord2', password='x', rol=Rol.COORDINADOR)
        self.jefe = U.objects.create_user('jefe', password='x', rol=Rol.JEFE)
        self.plan = U.objects.create_user('plan', password='x', rol=Rol.PLANEACION)
        self.t1 = Tienda.objects.create(nombre='Olímpica 72', codigo='T72')
        self.t2 = Tienda.objects.create(nombre='Olímpica Centro', codigo='TC')
        self.hoy = timezone.localdate()
        self.ayer = self.hoy - timedelta(days=1)  # horas fijas sin chocar con "no después de ahora"

    def _parada(self, usuario=None, hora='08:00', valor=5000, tienda=None, fecha=None, ticket='MC-1001', tipo='MC'):
        self.client.force_login(usuario or self.tec)
        return self.client.post(reverse('transportes:registrar'), {
            'fecha': (fecha or self.ayer).isoformat(), 'hora': hora, 'tienda': (tienda or self.t1).pk,
            'tipo_ticket': tipo, 'numero_ticket': ticket, 'motivo': '', 'valor': valor,
        })

    def _vale(self, usuario=None, valor=10000, ticket='', motivo='Supervisión de obra'):
        self.client.force_login(usuario or self.coord)
        return self.client.post(reverse('transportes:registrar'), {
            'fecha': self.hoy.isoformat(), 'tienda': self.t2.pk, 'tipo_ticket': 'MC' if ticket else '',
            'numero_ticket': ticket, 'motivo': motivo, 'valor': valor,
        })

    def test_bandeja_filtra_por_zona_sin_salirse_del_limite(self):
        cedi, pdv = Zona.objects.create(nombre='Sur-CEDI'), Zona.objects.create(nombre='Sur-PDV')
        Tienda.objects.filter(pk=self.t1.pk).update(zona=cedi)
        Tienda.objects.filter(pk=self.t2.pk).update(zona=pdv)
        self._parada(hora='07:00', valor=1000)
        self._parada(hora='09:00', valor=7000, tienda=self.t2)

        def bandeja(usuario, zona):
            self.client.force_login(usuario)
            r = self.client.get(reverse('transportes:bandeja'), {'zona': zona})
            return [t.tienda_id for t in r.context['registros']], r.context['total']

        self.assertEqual(bandeja(self.coord, pdv.pk), ([self.t2.pk], 7000))
        self.coord.zonas.add(cedi)
        self.coord = get_user_model().objects.get(pk=self.coord.pk)
        self.assertEqual(bandeja(self.coord, pdv.pk), ([], 0))

    # Registro ----------------------------------------------------------------
    def test_primera_parada_del_dia_va_en_cero_y_la_segunda_cobra(self):
        self._parada(hora='07:30', valor=9000)
        self._parada(hora='09:00', valor=7000, tienda=self.t1)  # vuelve a la misma tienda: también cobra
        p1, p2 = Transporte.objects.order_by('secuencia')
        self.assertEqual((p1.secuencia, p1.valor_reportado, p1.valor_letras), (1, 0, 'Cero pesos COP (moneda legal colombiana)'))
        self.assertEqual((p2.secuencia, p2.valor_reportado), (2, 7000))
        self.assertEqual(p2.valor_letras, 'Siete mil pesos COP (moneda legal colombiana)')
        self.assertEqual(p2.eventos.get().accion, Accion.CREADO)

    def test_ruta_solo_ida_no_acepta_una_hora_anterior(self):
        self._parada(hora='10:00')
        r = self._parada(hora='09:00')
        self.assertContains(r, 'debe ser después de las 10:00')
        self.assertEqual(Transporte.objects.count(), 1)

    def test_mp_c_bloqueado(self):
        r = self._parada(ticket='MP-C000123', tipo='MC')
        self.assertContains(r, 'MP-C (preventivo de contratistas) no se registran')
        self.assertFalse(Transporte.objects.exists())

    def test_mp_t_debe_existir_en_sigma_y_se_normaliza(self):
        r = self._parada(ticket='999', tipo='MP-T')
        self.assertContains(r, 'No existe el preventivo MP-T000999')
        rack = Rack.objects.create(id_qr='R-1', tienda=self.t1, marca='HUSSMANN')
        orden = planning.crear_orden_puntual(rack, self.hoy + timedelta(days=2), self.coord, tecnico=self.tec)
        numero = int(orden.ticket.replace('MP-T', ''))
        self._parada(ticket=f'mpt {numero}', tipo='MP-T')
        t = Transporte.objects.get()
        self.assertEqual((t.numero_ticket, t.orden), (orden.ticket, orden))

    def test_hora_de_hoy_no_puede_ser_futura(self):
        mas_tarde = (timezone.localtime() + timedelta(hours=2)).time().replace(second=0, microsecond=0)
        if mas_tarde < timezone.localtime().time():
            self.skipTest('Cerca de medianoche')
        self.assertContains(self._parada(fecha=self.hoy, hora=mas_tarde.strftime('%H:%M')), 'posterior a la hora actual')

    def test_ventana_de_tres_dias_y_sin_fechas_futuras(self):
        self.assertContains(self._parada(fecha=self.hoy - timedelta(days=4)), 'hasta 3 días atrás')
        self.assertContains(self._parada(fecha=self.hoy + timedelta(days=1)), 'fechas futuras')
        self._parada(fecha=self.hoy - timedelta(days=3), hora='06:00')
        self.assertEqual(Transporte.objects.count(), 1)

    def test_vale_exige_ticket_o_motivo_y_guarda_letras(self):
        self.assertContains(self._vale(motivo=''), 'escribe el motivo operativo')
        self._vale(valor=10000)
        v = Transporte.objects.get()
        self.assertEqual((v.tipo, v.valor_letras), (TipoRegistro.VALE, 'Diez mil pesos COP (moneda legal colombiana)'))

    def test_jefe_y_planeacion_no_registran(self):
        for u in (self.jefe, self.plan):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('transportes:registrar')).status_code, 302)

    # Aprobación ----------------------------------------------------------------
    def test_coordinador_aprueba_paradas_y_el_jefe_los_vales(self):
        self._parada(hora='07:00')
        self._parada(hora='08:00', valor=6000)
        parada = Transporte.objects.get(secuencia=2)
        self._vale()
        vale = Transporte.objects.get(tipo=TipoRegistro.VALE)
        self.assertTrue(parada.puede_revisar(self.coord))
        self.assertFalse(vale.puede_revisar(self.coord))   # su propio vale
        self.assertFalse(vale.puede_revisar(self.coord2))  # el de otro coordinador: lo aprueba el Jefe
        self.assertFalse(parada.puede_revisar(self.jefe))
        self.assertTrue(vale.puede_revisar(self.jefe))
        with self.assertRaises(PermissionDenied):
            services.aprobar(vale, self.coord2)
        services.aprobar(vale, self.jefe)
        vale.refresh_from_db()
        self.assertEqual((vale.estado, vale.valor_aprobado, vale.revisado_por), (Estado.APROBADO, 10000, self.jefe))

    def test_ajustar_valor_exige_motivo_y_conserva_el_reportado(self):
        self._parada(hora='07:00')
        self._parada(hora='08:00', valor=9000)
        p = Transporte.objects.get(secuencia=2)
        with self.assertRaises(ValidationError):
            services.aprobar(p, self.coord, valor=6000)
        services.aprobar(p, self.coord, valor=6000, comentario='Tarifa de bus')
        p.refresh_from_db()
        self.assertEqual((p.valor_reportado, p.valor_aprobado, p.valor_letras), (9000, 6000, 'Seis mil pesos COP (moneda legal colombiana)'))
        self.assertEqual(list(p.eventos.values_list('accion', flat=True)),
                         [Accion.CREADO, Accion.VALOR_AJUSTADO, Accion.APROBADO])

    def test_parada_inicial_no_se_puede_aprobar_con_valor(self):
        self._parada(hora='07:00')
        with self.assertRaises(ValidationError):
            services.aprobar(Transporte.objects.get(), self.coord, valor=3000, comentario='x')

    def test_devolver_con_comentario_y_corregir(self):
        self._parada(hora='07:00')
        self._parada(hora='08:00', valor=90000)
        p = Transporte.objects.get(secuencia=2)
        # Pendiente: el técnico no lo puede editar.
        self.client.force_login(self.tec)
        self.assertEqual(self.client.get(reverse('transportes:corregir', args=[p.pk])).status_code, 403)
        with self.assertRaises(ValidationError):
            services.devolver(p, self.coord, '')
        services.devolver(p, self.coord, 'Sobra un cero')
        r = self.client.get(reverse('transportes:mis'))
        self.assertContains(r, 'Sobra un cero')
        r = self.client.post(reverse('transportes:corregir', args=[p.pk]), {
            'fecha': self.ayer.isoformat(), 'hora': '08:00', 'tienda': self.t1.pk, 'tipo_ticket': 'MC',
            'numero_ticket': 'MC-1001', 'motivo': '', 'valor': 9000,
        })
        self.assertRedirects(r, reverse('transportes:mis'))
        p.refresh_from_db()
        self.assertEqual((p.estado, p.valor_reportado, p.secuencia), (Estado.PENDIENTE, 9000, 2))
        self.assertEqual(p.eventos.last().accion, Accion.REENVIADO)
        # Otro técnico no puede corregir lo ajeno.
        services.devolver(p, self.coord, 'Falta el ticket')
        self.client.force_login(self.tec2)
        self.assertEqual(self.client.get(reverse('transportes:corregir', args=[p.pk])).status_code, 403)

    def test_rechazo_es_final(self):
        self._vale()
        v = Transporte.objects.get()
        services.rechazar(v, self.jefe, 'No corresponde')
        v.refresh_from_db()
        self.assertFalse(v.puede_corregir(self.coord))
        self.assertFalse(v.puede_revisar(self.jefe))

    def test_revision_desde_la_pantalla(self):
        self._vale(valor=12000)
        v = Transporte.objects.get()
        self.client.force_login(self.jefe)
        r = self.client.post(reverse('transportes:detalle', args=[v.pk]),
                             {'accion': 'devolver', 'comentario': '', 'valor': 12000})
        self.assertContains(r, 'Escribe por qué lo devuelves')
        r = self.client.post(reverse('transportes:detalle', args=[v.pk]), {'accion': 'aprobar', 'valor': 12000})
        self.assertRedirects(r, reverse('transportes:bandeja'))
        self.assertEqual(Transporte.objects.get().estado, Estado.APROBADO)

    # Visibilidad -----------------------------------------------------------------
    def test_tecnico_no_recibe_la_linea_de_tiempo(self):
        self._parada(hora='07:00')
        p = Transporte.objects.get()
        self.client.force_login(self.tec)
        r = self.client.get(reverse('transportes:detalle', args=[p.pk]))
        self.assertNotIn('eventos', r.context)
        self.assertNotContains(r, 'Línea de tiempo')
        self.client.force_login(self.coord)
        r = self.client.get(reverse('transportes:detalle', args=[p.pk]))
        self.assertContains(r, 'Línea de tiempo')

    def test_cada_quien_ve_lo_suyo(self):
        self._parada(hora='07:00')
        self._vale()
        parada, vale = Transporte.objects.get(tipo='parada'), Transporte.objects.get(tipo='vale')
        self.client.force_login(self.tec2)
        self.assertEqual(self.client.get(reverse('transportes:detalle', args=[parada.pk])).status_code, 403)
        self.client.force_login(self.coord2)
        self.assertEqual(self.client.get(reverse('transportes:detalle', args=[vale.pk])).status_code, 403)
        r = self.client.get(reverse('transportes:bandeja'))
        self.assertEqual([t.pk for t in r.context['registros']], [parada.pk])
        self.client.force_login(self.plan)
        r = self.client.get(reverse('transportes:bandeja'), {'estado': 'todos'})
        self.assertEqual(len(r.context['registros']), 2)

    def test_planeacion_entra_a_transportes_y_no_a_preventivos(self):
        self.client.force_login(self.plan)
        r = self.client.get(reverse('planning:calendario'))
        self.assertRedirects(r, reverse('transportes:bandeja'))
        r = self.client.get(reverse('transportes:bandeja'))
        self.assertEqual([a['titulo'] for a in r.context['menu_areas']], ['Transportes'])

    def test_menu_por_rol(self):
        self.client.force_login(self.tec)
        r = self.client.get(reverse('transportes:mis'))
        self.assertIn('Transportes', [a['titulo'] for a in r.context['menu_areas']])
        self.assertIn('Ruta', [i['etiqueta'] for i in r.context['menu_inferior']])
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('transportes:bandeja'))
        transportes = [a for a in r.context['menu_areas'] if a['titulo'] == 'Transportes'][0]
        self.assertEqual([i['etiqueta'] for i in transportes['items']], ['Por aprobar'])


@override_settings(TRANSPORTES_ACTIVO=False, TRANSPORTES_ROLES_PILOTO=['coordinador_transversal', 'jefe'])
class PilotoTest(TestCase):
    def _menu(self, usuario, vista='planning:calendario'):
        self.client.force_login(usuario)
        r = self.client.get(reverse(vista))
        return [a['titulo'] for a in r.context['menu_areas']]

    def test_solo_el_transversal_y_el_jefe_lo_ven(self):
        U = get_user_model()
        transversal = U.objects.create_user('t', password='x', rol=Rol.COORDINADOR_TRANSVERSAL)
        self.assertIn('Transportes', self._menu(transversal))
        self.assertEqual(self.client.get(reverse('transportes:mis')).status_code, 200)
        self.assertEqual(self.client.get(reverse('transportes:registrar')).status_code, 200)
        jefe = U.objects.create_user('j', password='x', rol=Rol.JEFE)
        self.assertIn('Transportes', self._menu(jefe))
        self.assertEqual(self.client.get(reverse('transportes:bandeja')).status_code, 200)
        coord = U.objects.create_user('c', password='x', rol=Rol.COORDINADOR)
        self.assertNotIn('Transportes', self._menu(coord))
        self.assertEqual(self.client.get(reverse('transportes:bandeja')).status_code, 404)
        tec = U.objects.create_user('tec', password='x', rol=Rol.TECNICO)
        self.assertNotIn('Transportes', self._menu(tec, 'operations:scanner'))
        self.assertEqual(self.client.get(reverse('transportes:mis')).status_code, 404)

    @override_settings(TRANSPORTES_ROLES_PILOTO=[])
    def test_apagado_no_aparece_ni_responde(self):
        u = get_user_model().objects.create_user('c', password='x', rol=Rol.COORDINADOR_TRANSVERSAL)
        self.assertNotIn('Transportes', self._menu(u))
        self.assertEqual(self.client.get(reverse('transportes:mis')).status_code, 404)
