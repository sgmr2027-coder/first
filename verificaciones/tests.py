"""Verificación del inventario: envío por tipo, propuestas, fotos, bloqueo del preventivo y
lectura/aplicación de datos."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from inventory.models import (
    AireAcondicionado, CamaraFrigorifica, Compresor, Evaporador, Marca, ModuloNevera, Nevera, PlantaElectrica,
    Rack, RegistroPlanta, Tienda, Zona,
)
from operations import services as campo
from operations.models import RegistroActividad, VisitaAires
from operations.test_fotos import imagen
from servicios.models import TrampaGrasa
from users.models import Rol
from verificaciones import datos, services
from verificaciones.models import (
    Estado, FotoVerificacion, Resultado, Tanda, TandaTienda, Verificacion,
)

HOY = timezone.localdate()
SIN_CORTE = override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=HOY + timedelta(days=400))


def usuario(nombre, rol, *zonas):
    u = get_user_model().objects.create_user(username=nombre, password=None, rol=rol, first_name=nombre.title())
    u.zonas.set(zonas)
    return u


@SIN_CORTE
class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.zona = Zona.objects.create(nombre='Norte', aires_activo=True)
        cls.otra_zona = Zona.objects.create(nombre='Lejana')
        cls.tienda = Tienda.objects.create(nombre='Tienda Alfa', codigo='1544', zona=cls.zona)
        cls.otra_tienda = Tienda.objects.create(nombre='Tienda Beta', codigo='1060', zona=cls.otra_zona)
        cls.tec = usuario('tecuno', Rol.TECNICO, cls.zona)
        cls.tec2 = usuario('tecdos', Rol.TECNICO, cls.otra_zona)
        cls.coord = usuario('coord', Rol.COORDINADOR, cls.zona)
        cls.coord_ajeno = usuario('coordajeno', Rol.COORDINADOR, cls.otra_zona)
        cls.jefe = usuario('jefe', Rol.JEFE)
        cls.rack = Rack.objects.create(id_qr='RACK-A', tienda=cls.tienda, marca='HUSSMANN', modelo='M1',
                                       serie='S1', refigerante='R-404A', compresores_media=1, compresores_baja=1)
        Compresor.objects.create(rack=cls.rack, numero=1, temperatura='media', modelo='C1', serie='CS1')
        Compresor.objects.create(rack=cls.rack, numero=2, temperatura='baja', modelo='C2')
        cls.unidad = Rack.objects.create(id_qr='UND-A', tienda=cls.tienda, clase='unidad', marca='COPELAND',
                                         modelo='U1', serie='US1', refigerante='R-404A', compresores_media=1,
                                         potencia_hp=5, corriente_nominal=10)
        Compresor.objects.create(rack=cls.unidad, numero=1, temperatura='media', modelo='ZB')
        cls.planta = PlantaElectrica.objects.create(id_qr='PL-A', tienda=cls.tienda, marca='CUMMINS', modelo='P1',
                                                    serie='PS1', capacidad_kva=100)
        cls.aire = AireAcondicionado.objects.create(id_qr='AIRE-A', tienda=cls.tienda, tipo='mini_split',
                                                    marca='LG', modelo='A1', serie='AS1', ubicacion='Oficina')
        cls.trampa = TrampaGrasa.objects.create(id_qr='TG-A', tienda=cls.tienda, ubicacion='Cocina')
        cls.nevera = Nevera.objects.create(id_qr='NEV-A', tienda=cls.tienda, marca='HUSSMANN', modelo='N1',
                                           serie='NS1', conexion='rack', rack=cls.rack, defrost='resistencia',
                                           forma='mural')
        ModuloNevera.objects.create(nevera=cls.nevera, numero=1, medida_m='2.5', motores=2, vatiaje=12,
                                    voltaje='115 V')
        cls.camara = CamaraFrigorifica.objects.create(
            id_qr='CAM-A', tienda=cls.tienda, marca='HUSSMANN', modelo='K1', serie='KS1', conexion='unidad',
            rack=cls.unidad, defrost='gas_caliente', temperatura='congelacion')
        Evaporador.objects.create(camara=cls.camara, numero=1, medida_m=3, motores=0)
        cls.todos = [cls.rack, cls.unidad, cls.planta, cls.aire, cls.trampa, cls.nevera, cls.camara]

    def setUp(self):
        self.client.force_login(self.tec)

    def empezar(self, equipo, tecnico=None):
        return services.iniciar(tecnico or self.tec, equipo)

    def subir(self, v, momento, archivo=None):
        return self.client.post(reverse('verificaciones:subir_foto', args=[v.pk]),
                                {'momento': momento, 'foto': archivo or imagen(60, 40)})

    def fotos(self, v, *momentos):
        for momento in momentos or (('equipo',) if v.tipo == 'trampa' else ('placa', 'equipo')):
            self.assertEqual(self.subir(v, momento).status_code, 200)

    def post(self, v, accion='enviar', **datos_post):
        return self.client.post(reverse('verificaciones:detalle', args=[v.pk]), {'accion': accion, **datos_post})

    def enviada(self, v):
        v.refresh_from_db()
        return v.estado == Estado.ENVIADA

    def tanda(self, inicio=HOY, tienda=None):
        t = Tanda.objects.create(nombre=f'T{Tanda.objects.count()}', inicio=inicio,
                                 limite_tecnicos=inicio + timedelta(days=7),
                                 limite_aprobacion=inicio + timedelta(days=9))
        TandaTienda.objects.create(tanda=t, tienda=tienda or self.tienda)
        return t

    def nevera_post(self, **cambios):
        return {'resultado': 'nuevo', 'marca': 'marca rara', 'modelo': 'x1', 'serie': 'z9', 'ubicacion': ' Carnes ',
                'forma': 'otra', 'forma_otra': 'ISLA  grande', 'conexion': 'autocontenida', 'defrost': 'aire_forzado',
                'compresor_marca': 'embraco', 'compresor_modelo': 'ff1', 'compresor_rla': '4.5',
                'compresor_lra': '21', 'compresor_voltaje': '115 V', 'cantidad': '1', 'modulo-1-medida_m': '2,5',
                'modulo-1-motores': '2', 'modulo-1-vatiaje': '12', 'modulo-1-voltaje': '115 V', **cambios}


class LeerAplicarTest(Base):

    def test_ida_y_vuelta_no_cambia_nada(self):
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                antes = datos.leer(equipo)
                datos.aplicar(equipo, antes)
                equipo.refresh_from_db()
                self.assertEqual(datos.leer(equipo), antes)

    def test_el_formulario_devuelve_lo_mismo_que_leer(self):
        """Lo que se pinta y se envía sin tocar no aparece como cambio."""
        from verificaciones.forms import formulario_de
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                antes = datos.leer(equipo)
                tipo = datos.tipo_de_equipo(equipo)
                pintado = formulario_de(tipo)(tienda=equipo.tienda, datos=antes)
                post = {n: ('' if pintado[n].value() is None else pintado[n].value()) for n in pintado.fields}
                for f in pintado.filas_previas():
                    prefijo = {'rack': 'comp', 'nevera': 'modulo', 'camara': 'evaporador'}[tipo]
                    post.update({f"{prefijo}-{f['numero']}-{k}": v for k, v in f.items() if k != 'numero'})
                form = formulario_de(tipo)(post, tienda=equipo.tienda)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.datos(), antes)

    def test_aplica_cambios_sin_tocar_codigo_ni_tienda(self):
        nuevos = {**datos.leer(self.nevera), 'modelo': 'N2', 'id_qr': 'OTRO', 'tienda': self.otra_tienda.pk,
                  'modulos': [{'numero': 1, 'medida_m': '4.00', 'motores': 0, 'vatiaje': None, 'voltaje': ''},
                              {'numero': 2, 'medida_m': '1.00', 'motores': 1, 'vatiaje': '9.00', 'voltaje': '115 V'}]}
        datos.aplicar(self.nevera, nuevos)
        self.nevera.refresh_from_db()
        self.assertEqual((self.nevera.id_qr, self.nevera.tienda, self.nevera.modelo), ('NEV-A', self.tienda, 'N2'))
        self.assertEqual([str(m.medida_m) for m in self.nevera.modulos.all()], ['4.00', '1.00'])

    def test_equipo_nuevo_conectado_a_propuesta_exige_aprobarla(self):
        rack = services.proponer_nuevo(self.tec, self.tienda, 'rack')
        propuesta = {**datos.leer(self.nevera), 'rack': None, 'rack_propuesto': rack.pk}
        nueva = datos.nuevo_equipo('nevera', self.tienda, 'NEV-NUEVA')
        with self.assertRaises(ValidationError):
            datos.aplicar(nueva, propuesta)
        self.assertFalse(Nevera.objects.filter(id_qr='NEV-NUEVA').exists())
        Verificacion.objects.filter(pk=rack.pk).update(estado=Estado.APROBADA, equipo_id=self.rack.pk)
        datos.aplicar(nueva, propuesta)
        self.assertEqual((nueva.rack, nueva.modulos.count()), (self.rack, 1))


class EnvioTest(Base):

    def test_correcto_en_cada_tipo(self):
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                v = self.empezar(equipo)
                self.fotos(v)
                self.post(v, resultado='correcto')
                self.assertTrue(self.enviada(v))
                self.assertEqual(v.datos_tecnico, v.datos_antes)
                self.assertIsNotNone(v.enviada_en)

    def test_corregir_en_cada_tipo(self):
        cambios = {
            'RACK-A': {'marca': 'nueva marca', 'modelo': 'm2', 'serie': 's2', 'refigerante': 'R-404A',
                       'compresores_media': '1', 'compresores_baja': '0', 'comp-1-modelo': 'cx'},
            'UND-A': {'marca': 'x', 'modelo': 'm', 'serie': 's', 'refigerante': 'R-404A', 'temperatura': 'baja',
                      'compresor_modelo': 'cx'},
            'PL-A': {'marca': 'x', 'modelo': 'm', 'serie': 's', 'capacidad_kva': '150'},
            'AIRE-A': {'tipo': 'cassette', 'marca': 'x', 'modelo': 'm', 'serie': 's', 'ubicacion': 'Cajas'},
            'TG-A': {'ubicacion': 'Panadería', 'capacidad_litros': '40'},
            'NEV-A': self.nevera_post(conexion='rack', rack=f'r{self.rack.pk}'),
            'CAM-A': {'marca': 'x', 'modelo': 'm', 'serie': 's', 'temperatura': 'conservacion', 'conexion': 'rack',
                      'rack': f'r{self.rack.pk}', 'defrost': 'resistencia', 'cantidad': '1',
                      'evaporador-1-medida_m': '2', 'evaporador-1-motores': '0'},
        }
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                antes = datos.leer(equipo)
                v = self.empezar(equipo)
                self.fotos(v)
                r = self.post(v, **{**cambios[equipo.id_qr], 'resultado': 'corregir'})
                self.assertEqual(r.status_code, 302, r.context and r.context.get('form') and r.context['form'].errors)
                self.assertTrue(self.enviada(v))
                self.assertNotEqual(v.datos_tecnico, v.datos_antes)
                equipo.refresh_from_db()
                self.assertEqual(datos.leer(equipo), antes)  # el inventario no cambia
        self.assertFalse(Marca.objects.filter(nombre='NUEVA MARCA').exists())
        self.assertEqual(Verificacion.objects.get(codigo='RACK-A').datos_tecnico['marca'], 'NUEVA MARCA')

    def test_sin_placa_permite_dejar_vacios_y_no_pide_su_foto(self):
        v = self.empezar(self.planta)
        self.fotos(v, 'equipo')
        self.post(v, resultado='corregir', sin_placa='1', capacidad_kva='100')
        self.assertTrue(self.enviada(v))
        self.assertTrue(v.sin_placa)
        self.assertEqual(v.datos_tecnico['serie'], '')

    def test_sin_datos_de_placa_no_envia(self):
        v = self.empezar(self.planta)
        self.fotos(v)
        r = self.post(v, resultado='corregir', capacidad_kva='100')
        self.assertContains(r, 'No se envió')
        self.assertFalse(self.enviada(v))
        self.assertEqual(v.datos_tecnico['capacidad_kva'], '100.00')  # lo escrito se guarda

    def test_correcto_exige_datos_de_placa(self):
        Rack.objects.filter(pk=self.rack.pk).update(serie='')
        v = self.empezar(self.rack)
        self.fotos(v)
        self.assertContains(self.post(v, resultado='correcto'), 'hay que corregir')
        self.assertFalse(self.enviada(v))
        self.fotos_quitar(v, 'placa')
        self.post(v, resultado='correcto', sin_placa='1')
        self.assertTrue(self.enviada(v))

    def fotos_quitar(self, v, momento):
        foto = v.fotos.get(momento=momento)
        self.client.post(reverse('verificaciones:eliminar_foto', args=[foto.pk]))

    def test_no_esta_sin_fotos(self):
        v = self.empezar(self.nevera)
        self.post(v, resultado='no_esta', observacion='La retiraron')
        self.assertTrue(self.enviada(v))
        self.assertEqual(v.datos_tecnico, {})
        self.nevera.refresh_from_db()
        self.assertTrue(self.nevera.activo)

    def test_falta_una_foto(self):
        v = self.empezar(self.rack)
        self.fotos(v, 'placa')
        self.assertContains(self.post(v, resultado='correcto'), 'foto del equipo')
        self.assertFalse(self.enviada(v))
        self.assertIsNone(v.enviada_en)

    def test_sin_elegir_resultado_no_envia(self):
        v = self.empezar(self.rack)
        self.assertContains(self.post(v), 'Elige qué pasa')
        self.assertFalse(self.enviada(v))

    def test_codigo_y_tienda_del_post_se_ignoran(self):
        v = self.empezar(self.planta)
        self.fotos(v)
        self.post(v, resultado='corregir', marca='x', modelo='m', serie='s', capacidad_kva='1',
                  id_qr='HACK', codigo='HACK', tienda=self.otra_tienda.pk, equipo_id=999, tipo='rack')
        v.refresh_from_db()
        self.assertEqual((v.codigo, v.tienda, v.equipo_id, v.tipo), ('PL-A', self.tienda, self.planta.pk, 'planta'))
        self.assertNotIn('id_qr', v.datos_tecnico)
        self.planta.refresh_from_db()
        self.assertEqual((self.planta.id_qr, self.planta.tienda), ('PL-A', self.tienda))

    def test_no_se_envia_dos_veces(self):
        v = self.empezar(self.planta)
        self.post(v, resultado='no_esta')
        v.refresh_from_db()
        primera = v.enviada_en
        r = self.post(v, resultado='correcto')
        self.assertRedirects(r, reverse('verificaciones:tienda', args=[self.tienda.pk]))
        with self.assertRaises(services.NoDisponible):
            services.guardar(v.pk, self.tec, {'resultado': 'correcto'}, enviar=True)
        v.refresh_from_db()
        self.assertEqual((v.resultado, v.enviada_en), ('no_esta', primera))
        self.assertContains(self.client.get(reverse('verificaciones:detalle', args=[v.pk])), 'Por aprobar')

    def test_devuelta_se_retoma_y_se_reenvia(self):
        v = self.empezar(self.planta)
        Verificacion.objects.filter(pk=v.pk).update(estado=Estado.DEVUELTA, motivo='Falta el serial',
                                                    enviada_en=timezone.now())
        self.assertContains(self.client.get(reverse('verificaciones:detalle', args=[v.pk])), 'Falta el serial')
        self.fotos(v)
        self.post(v, resultado='correcto')
        self.assertTrue(self.enviada(v))


class PropuestaTest(Base):

    def nuevo(self, tipo='nevera', tienda=None):
        r = self.client.post(reverse('verificaciones:nuevo', args=[(tienda or self.tienda).pk]), {'tipo': tipo})
        return Verificacion.objects.get(pk=int(r.url.rstrip('/').split('/')[-1]))

    def test_nevera_nueva_con_marca_fuera_del_catalogo(self):
        v = self.nuevo()
        self.assertEqual((v.codigo, v.resultado, v.equipo_id), ('NEV-1544-01', Resultado.NUEVO, None))
        self.fotos(v)
        r = self.post(v, **self.nevera_post())
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.enviada(v))
        d = v.datos_tecnico
        self.assertEqual((d['marca'], d['forma_otra'], d['ubicacion'], d['compresor_rla']),
                         ('MARCA RARA', 'Isla grande', 'Carnes', '4.50'))
        self.assertEqual(d['modulos'][0]['medida_m'], '2.50')
        self.assertEqual(Nevera.objects.count(), 1)
        self.assertFalse(Marca.objects.filter(nombre='MARCA RARA').exists())

    def test_codigo_libre_en_inventario_y_en_propuestas(self):
        Nevera.objects.filter(pk=self.nevera.pk).update(id_qr='NEV-1544-01', clave_qr='NEV154401')
        primero = self.nuevo()
        self.assertEqual(primero.codigo, 'NEV-1544-02')
        segundo = services.proponer_nuevo(self.tec2, self.tienda, 'nevera')
        self.assertEqual(segundo.codigo, 'NEV-1544-03')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Verificacion.objects.create(tienda=self.tienda, tipo='nevera', codigo=primero.codigo, tecnico=self.tec)

    def test_doble_toque_no_crea_dos(self):
        self.assertEqual(self.nuevo().pk, self.nuevo().pk)

    def test_aire_solo_en_zonas_con_aires(self):
        r = self.client.post(reverse('verificaciones:nuevo', args=[self.otra_tienda.pk]), {'tipo': 'aire'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Verificacion.objects.exists())

    def test_conexion_a_un_rack_todavia_propuesto(self):
        rack = self.nuevo('rack')
        v = self.nuevo('camara')
        self.assertContains(self.client.get(reverse('verificaciones:detalle', args=[v.pk])),
                            f'value="v{rack.pk}" data-clase="rack"')
        self.fotos(v)
        self.post(v, resultado='nuevo', marca='x', modelo='m', serie='s', temperatura='conservacion',
                  conexion='rack', rack=f'v{rack.pk}', defrost='resistencia', cantidad='1',
                  **{'evaporador-1-medida_m': '2', 'evaporador-1-motores': '0'})
        self.assertTrue(self.enviada(v))
        self.assertEqual((v.datos_tecnico['rack'], v.datos_tecnico['rack_propuesto'],
                          v.datos_tecnico['rack_codigo']), (None, rack.pk, rack.codigo))
        self.post(rack, 'descartar')
        self.assertTrue(Verificacion.objects.filter(pk=rack.pk).exists())

    def test_rack_de_otra_tienda_no_sirve(self):
        ajeno = Rack.objects.create(id_qr='RACK-B', tienda=self.otra_tienda, compresores_media=1)
        v = self.nuevo()
        self.fotos(v)
        r = self.post(v, **self.nevera_post(conexion='rack', rack=f'r{ajeno.pk}'))
        self.assertContains(r, 'no está disponible')
        self.assertFalse(self.enviada(v))

    def test_descartar_borrador(self):
        v = self.nuevo('planta')
        self.fotos(v)
        self.post(v, 'descartar')
        self.assertFalse(Verificacion.objects.exists())
        self.assertFalse(FotoVerificacion.objects.exists())

    def test_borrador_conserva_lo_escrito_a_medias(self):
        v = self.nuevo('rack')
        self.post(v, 'guardar', resultado='nuevo', marca='x', compresores_media='2', **{'comp-2-modelo': 'abc'})
        v.refresh_from_db()
        self.assertEqual((v.estado, v.datos_tecnico['marca']), (Estado.BORRADOR, 'X'))
        r = self.client.get(reverse('verificaciones:detalle', args=[v.pk]))
        self.assertEqual(r.context['filas'][1]['modelo'], 'ABC')


class PermisosTest(Base):

    def test_una_sola_abierta_por_equipo(self):
        v = self.empezar(self.rack)
        self.assertEqual(self.empezar(self.rack).pk, v.pk)
        with self.assertRaisesMessage(services.NoDisponible, 'Tecuno'):
            self.empezar(self.rack, self.tec2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Verificacion.objects.create(tienda=self.tienda, tipo='rack', equipo_id=self.rack.pk, codigo='x',
                                        tecnico=self.tec2)
        Verificacion.objects.filter(pk=v.pk).update(estado=Estado.APROBADA)
        self.assertNotEqual(self.empezar(self.rack, self.tec2).pk, v.pk)

    def test_otro_tecnico_no_la_ve_ni_la_edita(self):
        v = self.empezar(self.rack)
        self.client.force_login(self.tec2)
        for respuesta in (self.client.get(reverse('verificaciones:detalle', args=[v.pk])),
                          self.post(v, resultado='no_esta'), self.post(v, 'descartar')):
            self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.subir(v, 'placa').status_code, 404)
        v.refresh_from_db()
        self.assertEqual((v.estado, v.resultado), (Estado.BORRADOR, ''))
        r = self.client.get(reverse('verificaciones:equipo', args=['rack', self.rack.pk]))
        self.assertContains(r, 'Tecuno')
        self.assertContains(self.client.get(reverse('verificaciones:tienda', args=[self.tienda.pk])), 'La tiene Tecuno')

    def test_solo_tecnicos_en_las_pantallas(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse('verificaciones:tiendas'))
        self.assertEqual(r.status_code, 302)

    def test_fotos_autor_y_gestion_de_la_zona(self):
        v = self.empezar(self.rack)
        self.fotos(v)
        foto = v.fotos.get(momento='placa')
        url = reverse('verificaciones:foto', args=[foto.pk])
        for quien, codigo in ((self.tec, 200), (self.coord, 200), (self.jefe, 200), (self.coord_ajeno, 404),
                              (self.tec2, 404)):
            self.client.force_login(quien)
            r = self.client.get(url)
            self.assertEqual(r.status_code, codigo, quien.username)
        self.client.force_login(self.tec)
        r = self.client.get(url)
        self.assertEqual((r['Cache-Control'], r['X-Content-Type-Options']), ('private', 'nosniff'))
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_otro_tecnico_continua_un_borrador_nunca_enviado(self):
        v = self.empezar(self.rack)
        self.fotos(v)
        self.post(v, 'guardar', resultado='corregir', marca='x', modelo='m')
        self.client.force_login(self.tec2)
        url = reverse('verificaciones:tomar', args=[v.pk])
        for pantalla in (reverse('verificaciones:equipo', args=['rack', self.rack.pk]),
                         reverse('verificaciones:tienda', args=[self.tienda.pk])):
            self.assertContains(self.client.get(pantalla), url)
        self.assertEqual(self.client.get(url).status_code, 405)  # en el GET no cambia de dueño
        v.refresh_from_db()
        self.assertEqual(v.tecnico, self.tec)
        self.assertRedirects(self.client.post(url), reverse('verificaciones:detalle', args=[v.pk]))
        v.refresh_from_db()
        self.assertEqual((v.tecnico, v.datos_tecnico['modelo'], v.fotos.count()), (self.tec2, 'M', 2))
        with self.assertRaises(services.NoDisponible):
            services.guardar(v.pk, self.tec, {}, enviar=False)

    def test_un_equipo_nuevo_en_borrador_tambien_se_continua(self):
        v = services.proponer_nuevo(self.tec, self.tienda, 'planta')
        self.client.force_login(self.tec2)
        self.assertContains(self.client.get(reverse('verificaciones:tienda', args=[self.tienda.pk])),
                            reverse('verificaciones:tomar', args=[v.pk]))
        self.assertEqual(services.tomar(v.pk, self.tec2).tecnico, self.tec2)

    def test_lo_enviado_o_devuelto_no_se_toma(self):
        v = self.empezar(self.rack)
        for estado, enviada_en in ((Estado.ENVIADA, timezone.now()), (Estado.DEVUELTA, timezone.now()),
                                   (Estado.APROBADA, timezone.now()), (Estado.BORRADOR, timezone.now())):
            Verificacion.objects.filter(pk=v.pk).update(estado=estado, enviada_en=enviada_en)
            with self.assertRaises(services.NoDisponible):
                services.tomar(v.pk, self.tec2)
        v.refresh_from_db()
        self.assertEqual(v.tecnico, self.tec)

    def test_una_foto_por_momento_y_no_cambian_al_enviar(self):
        v = self.empezar(self.rack)
        self.fotos(v)
        self.assertEqual(self.subir(v, 'placa').status_code, 400)
        self.assertEqual(self.subir(v, 'antes').status_code, 400)
        self.post(v, resultado='correcto')
        foto = v.fotos.first()
        self.assertEqual(self.subir(v, 'placa').status_code, 404)
        self.assertEqual(self.client.post(reverse('verificaciones:eliminar_foto', args=[foto.pk])).status_code, 404)
        self.assertEqual(v.fotos.count(), 2)

    def test_trampa_no_tiene_foto_de_placa(self):
        v = self.empezar(self.trampa)
        self.assertEqual(self.subir(v, 'placa').status_code, 400)


class PantallasTest(Base):

    def test_tiendas_con_tanda_primero_y_zona_solo_orienta(self):
        self.tanda(tienda=self.otra_tienda)
        url = reverse('verificaciones:tiendas')
        r = self.client.get(url)
        self.assertEqual(r.context['zona'], str(self.zona.pk))
        self.assertEqual(r.context['otras'], [self.tienda])
        r = self.client.get(url, {'zona': ''})
        self.assertEqual((r.context['con_tanda'], r.context['otras']), ([self.otra_tienda], [self.tienda]))
        self.assertContains(r, 'Inventario de la tienda')

    def test_lista_avance_y_sin_consultas_por_equipo(self):
        url = reverse('verificaciones:tienda', args=[self.tienda.pk])
        self.post(self.empezar(self.planta), resultado='no_esta')
        self.empezar(self.rack)
        with CaptureQueriesContext(connection) as antes:
            r = self.client.get(url)
        self.assertEqual((r.context['hechos'], len(r.context['equipos'])), (1, 7))
        for n in range(5):
            otro = Nevera.objects.create(id_qr=f'NEV-X{n}', tienda=self.tienda, conexion='rack', rack=self.rack,
                                         defrost='resistencia', forma='mural')
            self.empezar(otro, self.tec2)
        with CaptureQueriesContext(connection) as despues:
            self.client.get(url)
        self.assertEqual(len(antes), len(despues))

    def test_pantallas_de_cada_tipo(self):
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                tipo = datos.tipo_de_equipo(equipo)
                url = reverse('verificaciones:equipo', args=[tipo, equipo.pk])
                self.assertContains(self.client.get(url), equipo.id_qr)
                r = self.client.post(url)
                pantalla = self.client.get(r.url)
                self.assertContains(pantalla, 'Código del equipo')
                self.assertContains(pantalla, 'class="fotos"')
                self.assertNotContains(pantalla, 'name="id_qr"')
                self.assertNotContains(pantalla, 'name="tienda"')


class BloqueoTest(Base):

    def iniciar_rack(self, rack=None, tipo='preventivo'):
        return self.client.post(reverse('operations:iniciar', args=[(rack or self.rack).pk]),
                                {'tipo_actividad': tipo})

    def iniciar_planta(self):
        return self.client.post(reverse('operations:iniciar_planta', args=[self.planta.pk]))

    def enviar_no_esta(self, equipo):
        v = self.empezar(equipo)
        services.guardar(v.pk, self.tec, {'resultado': 'no_esta'}, enviar=True)
        return v

    def test_sin_tanda_o_antes_de_su_inicio_no_bloquea(self):
        self.assertFalse(services.pendiente_obligatoria(self.rack))
        self.tanda(inicio=HOY + timedelta(days=1))
        self.assertFalse(services.pendiente_obligatoria(self.rack))
        self.assertEqual(self.iniciar_rack().status_code, 302)
        self.assertEqual(self.iniciar_planta().status_code, 302)
        self.assertTrue(campo.iniciar_visita_aires(self.tec, self.tienda))

    def test_bloquea_el_mismo_dia_y_el_mensaje_enlaza(self):
        self.tanda()
        r = self.iniciar_rack()
        self.assertContains(r, 'envía la verificación de datos de: RACK-A')
        self.assertContains(r, reverse('verificaciones:equipo', args=['rack', self.rack.pk]))
        self.assertContains(self.iniciar_rack(self.unidad), 'UND-A')
        self.assertContains(self.iniciar_planta(), reverse('verificaciones:equipo', args=['planta', self.planta.pk]))
        self.assertFalse(RegistroActividad.objects.exists())
        self.assertFalse(RegistroPlanta.objects.exists())
        r = self.client.post(reverse('operations:iniciar_aires', args=[self.tienda.pk]))
        self.assertContains(r, 'envía la verificación de datos de: AIRE-A')
        self.assertContains(r, reverse('verificaciones:equipo', args=['aire', self.aire.pk]))
        self.assertFalse(VisitaAires.objects.exists())

    def test_correctivo_y_emergencia_no_se_bloquean(self):
        self.tanda()
        for tipo in ('correctivo', 'emergencia'):
            self.assertEqual(self.iniciar_rack(tipo=tipo).status_code, 302)
            RegistroActividad.objects.update(cerrado=True, hora_fin=timezone.now())

    def test_retomar_lo_abierto_no_se_bloquea(self):
        self.iniciar_planta()
        visita = campo.iniciar_visita_aires(self.tec, self.tienda)
        self.tanda()
        self.assertEqual(self.iniciar_planta().status_code, 302)
        self.assertEqual(campo.iniciar_visita_aires(self.tec, self.tienda), visita)

    def test_basta_haberla_enviado_aunque_la_devuelvan(self):
        self.tanda()
        v = self.enviar_no_esta(self.rack)
        self.assertFalse(services.pendiente_obligatoria(self.rack))
        for estado in (Estado.DEVUELTA, Estado.APROBADA):
            Verificacion.objects.filter(pk=v.pk).update(estado=estado)
            self.assertFalse(services.pendiente_obligatoria(self.rack))
        self.assertEqual(self.iniciar_rack().status_code, 302)

    def test_un_borrador_no_basta_y_la_visita_exige_todos_los_aires(self):
        otro = AireAcondicionado.objects.create(id_qr='AIRE-B', tienda=self.tienda, tipo='otro', ubicacion='Cajas')
        self.tanda()
        self.empezar(self.aire)
        self.assertTrue(services.pendiente_obligatoria(self.aire))
        self.enviar_no_esta(otro)
        with self.assertRaisesMessage(services.VerificacionPendiente, 'AIRE-A'):
            campo.iniciar_visita_aires(self.tec, self.tienda)
        services.guardar(self.empezar(self.aire).pk, self.tec, {'resultado': 'no_esta'}, enviar=True)
        self.assertEqual(campo.iniciar_visita_aires(self.tec, self.tienda).revisiones.count(), 2)

    def test_fichas_enlazan_la_verificacion(self):
        for url, tipo, equipo in (('operations:ficha', 'rack', self.rack),
                                  ('operations:ficha_planta', 'planta', self.planta)):
            r = self.client.get(reverse(url, args=[equipo.pk]))
            self.assertContains(r, reverse('verificaciones:equipo', args=[tipo, equipo.pk]))
        self.tanda()
        r = self.client.get(reverse('operations:ficha_aires', args=[self.tienda.pk]))
        self.assertContains(r, 'Falta verificar sus datos')


class MarcaYTandaTest(TestCase):

    def test_marcas_de_frio_incluyen_las_de_aires(self):
        Marca.objects.get_or_create(nombre='LG', defaults={'tipo_equipo': 'aire'})
        self.assertIn('LG', Marca.para('frio').values_list('nombre', flat=True))

    def test_orden_de_las_fechas(self):
        Tanda(nombre='a', inicio=HOY, limite_tecnicos=HOY, limite_aprobacion=HOY).full_clean()
        for tecnicos, aprobacion in ((-1, 1), (2, 1)):
            with self.assertRaises(ValidationError):
                Tanda(nombre='b', inicio=HOY, limite_tecnicos=HOY + timedelta(days=tecnicos),
                      limite_aprobacion=HOY + timedelta(days=aprobacion)).full_clean()
