"""Informes de correctivos: ticket, permisos, finalizar, aprobar, devolver, firmas y carpetas."""
import importlib
from datetime import timedelta

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from firmas import documentos, services as firmas
from firmas.models import FirmaInforme, Metodo, Papel
from inventory.models import AireAcondicionado, CamaraFrigorifica, Nevera, PlantaElectrica, Rack, Tienda, Zona
from operations.models import FotoIntervencion
from operations.pruebas import cargar_fotos, registrar_firma
from users.models import Rol

from . import services
from .models import Carpeta, Estado, InformeCorrectivo

User = get_user_model()


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        def usuario(nombre, rol, *zonas):
            u = User.objects.create_user(username=nombre, password='clave-segura', rol=rol,
                                         first_name=nombre.title(), last_name='Prueba')
            u.zonas.set(zonas)
            return u

        cls.zona = Zona.objects.create(nombre='Magdalena', digito_ticket='3')
        cls.otra_zona = Zona.objects.create(nombre='Norte', digito_ticket='1')
        cls.tienda = Tienda.objects.create(nombre='Tienda Alfa', codigo='8001', direccion='Calle 1', zona=cls.zona)
        cls.tienda_norte = Tienda.objects.create(nombre='Tienda Beta', codigo='8002', zona=cls.otra_zona)
        cls.tecnico = usuario('tecnico', Rol.TECNICO)
        cls.otro_tecnico = usuario('otrotec', Rol.TECNICO)
        cls.coordinador = usuario('andres', Rol.COORDINADOR, cls.zona)
        cls.ajeno = usuario('omel', Rol.COORDINADOR, cls.otra_zona)
        cls.jefe = usuario('gustavo', Rol.JEFE)
        cls.planeacion = usuario('planea', Rol.PLANEACION)
        cls.rack = Rack.objects.create(id_qr='RACK-1', tienda=cls.tienda, compresores_media=1)
        cls.planta = PlantaElectrica.objects.create(id_qr='PLANTA-1', tienda=cls.tienda)
        cls.aire = AireAcondicionado.objects.create(tienda=cls.tienda, id_qr='AIRE-1', tipo='mini_split',
                                                    ubicacion='Oficina')
        cls.rack_norte = Rack.objects.create(id_qr='RACK-2', tienda=cls.tienda_norte, compresores_media=1)
        firmas.aceptar(cls.coordinador, documentos.OBLIGATORIOS)
        firmas.aceptar(cls.jefe, documentos.OBLIGATORIOS)

    def completo(self, **extra):
        hoy = timezone.localdate()
        return {'fecha_inicio': hoy, 'fecha_fin': hoy, 'tipo_servicio': 'refrigeracion', 'equipo': 'Rack RACK-1',
                'descripcion': 'No enfría', 'diagnostico': 'Fuga', 'trabajo': 'Se soldó', 'conclusiones': 'Quedó bien',
                'uso_materiales': False, 'paro': False, 'producto_perdido': False, **extra}

    def borrador(self, ticket='300001', tecnico=None, tienda=None, fotos=True, **extra):
        informe = services.crear(tecnico or self.tecnico, tienda or self.tienda, ticket)
        informe = services.guardar(informe, self.completo(**extra))
        if fotos:
            cargar_fotos(informe)
        return informe

    def enviado(self, ticket='300001', firmado=True, **extra):
        if firmado:
            registrar_firma(self.tecnico)
        return services.enviar(self.borrador(ticket, **extra), self.tecnico)

    def entrar(self, usuario):
        self.client.force_login(usuario)

    def ver(self, nombre, *args, **parametros):
        return self.client.get(reverse(f'correctivos:{nombre}', args=args), parametros)

    def enviar_form(self, informe, accion='guardar', **cambios):
        hoy = timezone.localdate().isoformat()
        datos = {'accion': accion, 'tienda': informe.tienda_id, 'ticket': informe.ticket[2:],
                 'equipo': f'rack:{self.rack.pk}', 'fecha_inicio': hoy, 'fecha_fin': hoy,
                 'tipo_servicio': 'electrico', 'descripcion': 'No enciende', 'diagnostico': 'Corto',
                 'trabajo': 'Cambio de cable', 'conclusiones': 'Operando', 'uso_materiales': 'si',
                 'mat_descripcion': ['Cable', ''], 'mat_cantidad': ['2,5', ''], 'mat_unidad': ['m', ''],
                 'paro': 'no', 'producto_perdido': 'no', **cambios}
        return self.client.post(reverse('correctivos:editar', args=[informe.pk]), datos)


class TicketTest(Base):

    def test_formatos_y_digito_de_la_zona(self):
        for texto in ('300001', 'mc 300001', 'MC300001'):
            self.assertEqual(services.validar_ticket(texto, self.tienda), 'MC300001')
        for texto in ('', '30001', 'MC3000012', 'OT300001', 'MC30000A'):
            with self.assertRaisesMessage(ValidationError, 'El ticket son 6 números después de MC.'):
                services.validar_ticket(texto, self.tienda)
        with self.assertRaisesMessage(ValidationError, 'Error: este código no es de esta zona. Los tickets de '
                                                      'Magdalena inician con el número 3.'):
            services.validar_ticket('100001', self.tienda)

    def test_sin_zona_o_sin_numero(self):
        suelta = Tienda.objects.create(nombre='Suelta', codigo='9')
        with self.assertRaisesMessage(ValidationError, 'no tiene zona'):
            services.validar_ticket('300001', suelta)
        suelta.zona = Zona.objects.create(nombre='Nueva')
        with self.assertRaisesMessage(ValidationError, 'no tiene número de ticket'):
            services.validar_ticket('300001', suelta)

    def test_un_ticket_un_informe(self):
        services.crear(self.tecnico, self.tienda, '300001')
        with self.assertRaisesMessage(ValidationError, 'Ya existe un informe con el ticket MC300001 (Tecnico Prueba).'):
            services.crear(self.otro_tecnico, self.tienda, 'MC300001')

    def test_cambiar_de_tienda_revalida_ticket_y_equipo(self):
        informe = self.borrador()
        with self.assertRaisesMessage(ValidationError, 'Los tickets de Norte inician con el número 1'):
            services.guardar(informe, {'tienda': self.tienda_norte, 'rack': None})
        with self.assertRaisesMessage(ValidationError, 'no es de este punto de venta'):
            services.guardar(informe, {'rack': self.rack_norte})


class FinalizarTest(Base):

    def test_equipos_de_la_tienda(self):
        self.assertEqual([v for v, _ in services.equipos_de(self.tienda)],
                         [f'rack:{self.rack.pk}', f'planta:{self.planta.pk}', f'aire:{self.aire.pk}'])

    def test_borrador_tolerante_y_finalizar_exige_todo(self):
        informe = services.crear(self.tecnico, self.tienda, '300001')
        with self.assertRaises(ValidationError) as error:
            services.enviar(informe, self.tecnico)
        faltan = error.exception.message_dict
        for campo in ('fecha_inicio', 'tipo_servicio', 'equipo', 'diagnostico', 'uso_materiales', 'paro',
                      'producto_perdido', 'fotos'):
            self.assertIn(campo, faltan)

    def test_reglas_de_fechas_materiales_paro_y_producto(self):
        manana = timezone.localdate() + timedelta(days=1)
        informe = self.borrador(fecha_fin=manana, uso_materiales=True,
                                materiales=[{'descripcion': 'Cable', 'cantidad': '0', 'unidad': 'm'}],
                                paro=True, paro_desde=timezone.now() - timedelta(hours=1),
                                paro_hasta=timezone.now() - timedelta(hours=2), producto_perdido=True)
        errores = services.errores_para_enviar(informe)
        self.assertEqual(set(errores), {'fecha_fin', 'materiales', 'paro_hasta', 'producto_detalle'})

    def test_fotos_obligatorias(self):
        informe = self.borrador(fotos=False)
        with self.assertRaisesMessage(ValidationError, 'Diagnóstico inicial, Trabajo realizado, Conclusión'):
            services.enviar(informe, self.tecnico)
        cargar_fotos(informe)
        self.assertEqual(services.enviar(informe, self.tecnico).estado, Estado.EN_REVISION)

    def test_solo_el_dueno_finaliza_y_firma_al_hacerlo(self):
        informe = self.borrador()
        with self.assertRaises(ValidationError):
            services.enviar(informe, self.otro_tecnico)
        registrar_firma(self.tecnico)
        informe = services.enviar(informe, self.tecnico)
        self.assertEqual(informe.firmas.get().papel, Papel.EJECUTA)
        self.assertEqual(informe.eventos.get().tipo, 'enviado')
        with self.assertRaisesMessage(ValidationError, 'no se puede editar'):
            services.guardar(informe, {'trabajo': 'otro'})

    def test_horas_fuera_de_servicio(self):
        ahora = timezone.now()
        informe = InformeCorrectivo(paro_desde=ahora - timedelta(minutes=150), paro_hasta=ahora)
        self.assertEqual(str(informe.horas_paro), '2.5')
        informe.paro_hasta = None
        self.assertIsNone(informe.horas_paro)


class EquiposDeFrioTest(Base):

    def setUp(self):
        comun = {'tienda': self.tienda, 'conexion': 'rack', 'rack': self.rack, 'defrost': 'resistencia'}
        self.nevera = Nevera.objects.create(id_qr='NEV-1', forma='mural', ubicacion='Carnes', **comun)
        self.camara = CamaraFrigorifica.objects.create(id_qr='CAM-1', temperatura='congelacion', **comun)

    def test_se_pueden_elegir(self):
        equipos = dict(services.equipos_de(self.tienda))
        self.assertEqual(equipos[f'nevera:{self.nevera.pk}'], 'Nevera NEV-1 · Carnes')
        self.assertEqual(equipos[f'camara:{self.camara.pk}'], 'Cámara frigorífica · Congelación CAM-1')

    def test_correctivo_con_nevera_y_con_camara(self):
        informe = self.borrador(fotos=False)
        self.entrar(self.tecnico)
        for campo, equipo, otro in (('nevera', self.nevera, 'camara'), ('camara', self.camara, 'nevera')):
            respuesta = self.enviar_form(informe, equipo=f'{campo}:{equipo.pk}')
            self.assertEqual(respuesta.status_code, 302)
            informe.refresh_from_db()
            self.assertEqual(getattr(informe, campo), equipo)
            self.assertIsNone(getattr(informe, otro))
            self.assertIsNone(informe.rack)
            self.assertIn(equipo.id_qr, informe.equipo)
            pagina = self.ver('editar', informe.pk)
            self.assertEqual(pagina.context['form'].initial['equipo'], f'{campo}:{equipo.pk}')

    def test_no_de_otra_tienda(self):
        informe = self.borrador(fotos=False)
        Nevera.objects.filter(pk=self.nevera.pk).update(tienda=self.tienda_norte)
        self.nevera.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'no es de este punto de venta'):
            services.guardar(informe, {'nevera': self.nevera})


class VistasTecnicoTest(Base):

    def test_nuevo_desde_la_ficha(self):
        self.entrar(self.tecnico)
        r = self.ver('nuevo', rack=self.rack.pk)
        self.assertContains(r, f'name="rack" value="{self.rack.pk}"')
        self.assertContains(r, 'En esta zona el número empieza por 3.')
        r = self.client.post(reverse('correctivos:nuevo'),
                             {'tienda': self.tienda.pk, 'ticket': '300001', 'rack': self.rack.pk})
        informe = InformeCorrectivo.objects.get()
        self.assertRedirects(r, reverse('correctivos:editar', args=[informe.pk]))
        self.assertEqual((informe.rack, informe.equipo), (self.rack, 'Rack RACK-1'))
        ficha = self.client.get(reverse('operations:ficha', args=[self.rack.pk]))
        self.assertContains(ficha, f"{reverse('correctivos:nuevo')}?rack={self.rack.pk}")

    def test_nuevo_con_ticket_de_otra_zona(self):
        self.entrar(self.tecnico)
        r = self.client.post(reverse('correctivos:nuevo'), {'tienda': self.tienda.pk, 'ticket': '100001'})
        self.assertContains(r, 'Los tickets de Magdalena inician con el número 3')
        self.assertFalse(InformeCorrectivo.objects.exists())

    def test_datos_de_la_tienda(self):
        self.entrar(self.tecnico)
        datos = self.ver('tienda', self.tienda.pk).json()
        self.assertEqual((datos['codigo'], datos['zona'], datos['digito'], datos['coordinador'], datos['jefe']),
                         ('8001', 'Magdalena', '3', 'Andres Prueba', 'Gustavo Prueba'))
        self.assertEqual(len(datos['equipos']), 3)
        self.entrar(self.jefe)
        self.assertEqual(self.ver('tienda', self.tienda.pk).status_code, 302)

    def test_guardar_y_finalizar_desde_el_formulario(self):
        informe = services.crear(self.tecnico, self.tienda, '300001')
        self.entrar(self.tecnico)
        self.assertContains(self.ver('editar', informe.pk), 'data-momento="diagnostico"')
        r = self.enviar_form(informe, diagnostico='a\r\n' * 3 + 'fin')
        self.assertRedirects(r, reverse('correctivos:editar', args=[informe.pk]))
        informe.refresh_from_db()
        self.assertEqual(informe.diagnostico, 'a\na\na\nfin')
        self.assertEqual(informe.materiales, [{'descripcion': 'Cable', 'cantidad': '2.5', 'unidad': 'm'}])
        self.assertEqual(informe.equipo, 'Rack RACK-1')

        r = self.enviar_form(informe, 'finalizar')  # sin fotos
        self.assertContains(r, 'Falta al menos una foto')
        informe.refresh_from_db()
        self.assertEqual(informe.estado, Estado.BORRADOR)

        cargar_fotos(informe)
        r = self.enviar_form(informe, 'finalizar', uso_materiales='no', equipo='otro', equipo_otro='Vitrina 2')
        self.assertRedirects(r, reverse('firmas:registrar'), fetch_redirect_response=False)
        informe.refresh_from_db()
        self.assertEqual((informe.estado, informe.equipo, informe.materiales, informe.rack),
                         (Estado.EN_REVISION, 'Vitrina 2', [], None))
        self.assertRedirects(self.ver('editar', informe.pk), reverse('correctivos:detalle', args=[informe.pk]),
                             fetch_redirect_response=False)

    def test_errores_de_forma(self):
        informe = services.crear(self.tecnico, self.tienda, '300001')
        self.entrar(self.tecnico)
        for cambios, texto in (({'descripcion': 'x' * 221}, 'Máximo 220'),
                               ({'trabajo': '\n'.join('abcdefghij')}, 'Máximo 8 saltos'),
                               ({'mat_cantidad': ['dos', '']}, 'La cantidad es un número'),
                               ({'equipo': f'rack:{self.rack_norte.pk}'}, 'no es de este punto de venta'),
                               ({'ticket': '100001'}, 'Los tickets de Magdalena inician con el número 3')):
            self.assertContains(self.enviar_form(informe, **cambios), texto)
        informe.refresh_from_db()
        self.assertEqual(informe.descripcion, '')

    def test_fotos_solo_del_dueno_y_abierto(self):
        informe = self.borrador()
        url = reverse('operations:subir_foto', args=['correctivo', informe.pk])
        self.entrar(self.otro_tecnico)
        self.assertEqual(self.client.post(url, {'momento': 'trabajo'}).status_code, 404)
        foto = informe.fotos.first()
        self.assertEqual(self.client.get(reverse('operations:foto', args=[foto.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[foto.pk])).status_code, 404)
        self.entrar(self.coordinador)  # el borrador es solo de su dueño
        self.assertEqual(self.client.get(reverse('operations:foto', args=[foto.pk])).status_code, 404)
        services.enviar(informe, self.tecnico)
        self.assertEqual(self.client.get(reverse('operations:foto', args=[foto.pk])).status_code, 200)
        self.entrar(self.tecnico)
        self.assertEqual(self.client.post(url, {'momento': 'trabajo'}).status_code, 404)
        self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[foto.pk])).status_code, 404)

    def test_eliminar_solo_borradores(self):
        informe = self.borrador()
        self.entrar(self.otro_tecnico)
        self.assertEqual(self.client.post(reverse('correctivos:eliminar', args=[informe.pk])).status_code, 404)
        self.entrar(self.tecnico)
        self.client.post(reverse('correctivos:eliminar', args=[informe.pk]))
        self.assertFalse(InformeCorrectivo.objects.exists())
        self.assertFalse(FotoIntervencion.objects.exists())
        with self.assertRaises(ValidationError):
            services.eliminar(self.enviado(), self.tecnico)


class PermisosTest(Base):

    def test_quien_ve_que(self):
        borrador = self.borrador()
        enviado = self.enviado('300002')
        casos = ((self.tecnico, 200, 200), (self.otro_tecnico, 404, 404), (self.coordinador, 404, 200),
                 (self.ajeno, 404, 404), (self.jefe, 404, 200), (self.planeacion, 404, 404))
        for usuario, del_borrador, del_enviado in casos:
            self.entrar(usuario)
            self.assertEqual(self.ver('detalle', borrador.pk).status_code, del_borrador, usuario)
            self.assertEqual(self.ver('detalle', enviado.pk).status_code, del_enviado, usuario)
            self.assertEqual(self.ver('pdf', enviado.pk).status_code, del_enviado, usuario)

    def test_pdf(self):
        informe = self.enviado()
        self.entrar(self.tecnico)
        r = self.ver('pdf', informe.pk)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertIn('Correctivo_MC300001', r['Content-Disposition'])
        self.assertTrue(r.content.startswith(b'%PDF'))


class AprobarTest(Base):

    def aprobar(self, informe, es_use='no', afecta='no', clave='clave-segura'):
        return self.client.post(reverse('correctivos:aprobar', args=[informe.pk]),
                                {'es_use': es_use, 'afecta_sgen': afecta, 'password': clave})

    def test_use_fuerza_sgen(self):
        informe = self.enviado()
        self.entrar(self.coordinador)
        self.assertContains(self.ver('detalle', informe.pk), 'modal-aprobar')
        self.assertRedirects(self.aprobar(informe, 'si', ''), reverse('correctivos:detalle', args=[informe.pk]))
        informe.refresh_from_db()
        self.assertEqual((informe.estado, informe.es_use, informe.afecta_sgen, informe.carpeta),
                         (Estado.APROBADO, True, True, Carpeta.USE))
        self.assertEqual(informe.aprobado_por, self.coordinador)
        firma = informe.firmas.get(papel=Papel.COORDINADOR)
        self.assertEqual(firma.metodo, Metodo.CONTRASENA)
        # Clasificar no cambia lo que el técnico firmó.
        self.assertEqual(firma.huella, informe.firmas.get(papel=Papel.EJECUTA).huella)
        self.assertIn('Carpeta USE', informe.eventos.get(tipo='aprobado').detalle)

    def test_la_base_impide_use_sin_sgen(self):
        informe = self.enviado()
        with self.assertRaises(IntegrityError), transaction.atomic():
            InformeCorrectivo.objects.filter(pk=informe.pk).update(estado=Estado.APROBADO, es_use=True,
                                                                   afecta_sgen=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InformeCorrectivo.objects.filter(pk=informe.pk).update(estado=Estado.APROBADO)

    def test_sin_responder_o_con_mala_clave_no_aprueba(self):
        informe = self.enviado()
        self.entrar(self.coordinador)
        for es_use, afecta in (('', ''), ('no', ''), ('', 'si')):
            self.assertContains(self.aprobar(informe, es_use, afecta), 'Responde si el equipo es USE')
        r = self.aprobar(informe, 'no', 'si', 'mala')
        self.assertContains(r, 'Contraseña incorrecta')
        self.assertEqual(r.context['eleccion'], {'es_use': 'no', 'afecta_sgen': 'si'})
        informe.refresh_from_db()
        self.assertEqual(informe.estado, Estado.EN_REVISION)

    def test_demasiados_intentos_cierran_la_sesion(self):
        informe = self.enviado()
        self.entrar(self.coordinador)
        for _ in range(4):
            self.aprobar(informe, clave='mala')
        self.assertRedirects(self.aprobar(informe, clave='mala'), reverse('users:login'),
                             fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_solo_el_coordinador_de_la_zona(self):
        informe = self.enviado()
        self.entrar(self.ajeno)
        self.assertEqual(self.aprobar(informe).status_code, 404)
        self.entrar(self.jefe)
        self.assertContains(self.ver('detalle', informe.pk), 'Lo aprueba Andres Prueba')
        self.aprobar(informe)
        for usuario in (self.ajeno, self.jefe, self.tecnico):
            with self.assertRaisesMessage(ValidationError, 'Solo el coordinador encargado'):
                services.aprobar(informe, usuario, False, False)
        informe.refresh_from_db()
        self.assertEqual(informe.estado, Estado.EN_REVISION)

    def test_sin_firma_del_tecnico(self):
        informe = self.enviado(firmado=False)
        with self.assertRaisesMessage(ValidationError, 'Falta la firma del técnico.'):
            services.aprobar(informe, self.coordinador, False, False)

    def test_si_el_coordinador_no_puede_firmar_no_queda_aprobado(self):
        informe = self.enviado()
        self.coordinador.aceptaciones.all().delete()
        with self.assertRaisesMessage(ValidationError, 'Primero acepta'):
            services.aprobar(informe, self.coordinador, False, True)
        informe.refresh_from_db()
        self.assertEqual((informe.estado, informe.es_use, informe.eventos.count()), (Estado.EN_REVISION, None, 1))

    def test_firmas_firmar_no_salta_la_clasificacion(self):
        informe = self.enviado()
        for usuario in (self.coordinador, self.jefe):
            self.entrar(usuario)
            r = self.client.post(reverse('firmas:firmar'),
                                 {'informe': f'correctivo:{informe.pk}', 'password': 'clave-segura'},
                                 HTTP_X_REQUESTED_WITH='fetch')
            self.assertEqual(r.json()['no_firmados'][0]['motivo'], 'Primero lo aprueba el coordinador.')
        self.assertEqual(informe.firmas.count(), 1)

    def test_jefe_firma_solo_lo_aprobado(self):
        informe = self.enviado()
        self.assertFalse(firmas.correctivos_pendientes_de(self.jefe).exists())
        fila = firmas.marcar_firmas([informe], self.jefe)[0]
        self.assertFalse(fila.puedo_firmar)
        self.assertFalse(firmas.marcar_firmas([informe], self.coordinador)[0].puedo_firmar)
        services.aprobar(informe, self.coordinador, False, False)
        informe.refresh_from_db()
        self.assertTrue(firmas.marcar_firmas([informe], self.jefe)[0].puedo_firmar)
        self.entrar(self.jefe)
        r = self.ver('lista', firma='pendiente')
        self.assertEqual([f.pk for f in r.context['filas']], [informe.pk])
        self.client.post(reverse('firmas:firmar'),
                         {'informe': f'correctivo:{informe.pk}', 'password': 'clave-segura'})
        self.assertTrue(informe.firmas.filter(papel=Papel.JEFE).exists())
        self.assertFalse(firmas.correctivos_pendientes_de(self.jefe).exists())

    def test_mi_firma_lista_lo_que_el_tecnico_no_firmo(self):
        informe = self.enviado(firmado=False)
        firmas.aceptar(self.tecnico, documentos.OBLIGATORIOS)
        self.entrar(self.tecnico)
        r = self.client.get(reverse('firmas:mi_firma'))
        self.assertEqual([p['valor'] for p in r.context['pendientes']], [f'correctivo:{informe.pk}'])


class DevolverTest(Base):

    def test_devolver_anula_la_firma_y_se_reenvia(self):
        informe = self.enviado()
        codigo = informe.firmas.get().huella[:12]
        self.entrar(self.coordinador)
        url = reverse('correctivos:devolver', args=[informe.pk])
        self.assertContains(self.client.post(url, {'motivo': 'corto'}), 'mínimo 10')
        self.client.post(url, {'motivo': 'Falta describir la fuga'})
        informe.refresh_from_db()
        self.assertEqual((informe.estado, informe.motivo_devolucion), (Estado.DEVUELTO, 'Falta describir la fuga'))
        self.assertFalse(FirmaInforme.objects.exists())
        self.assertIn(codigo, informe.eventos.get(tipo='devuelto').detalle)
        self.entrar(self.tecnico)
        self.assertContains(self.ver('editar', informe.pk), 'Falta describir la fuga')
        informe = services.enviar(informe, self.tecnico)
        self.assertEqual((informe.estado, informe.motivo_devolucion), (Estado.EN_REVISION, ''))
        self.assertEqual(informe.eventos.last().tipo, 'reenviado')
        self.assertEqual(informe.firmas.count(), 1)


class ListaTest(Base):

    def aprobado(self, ticket, es_use, afecta):
        informe = self.enviado(ticket)
        services.aprobar(informe, self.coordinador, es_use, afecta)
        return informe.pk

    def filas(self, **parametros):
        return [f.pk for f in self.ver('lista', **parametros).context['filas']]

    def test_carpetas_exclusivas_y_pestanas(self):
        use = self.aprobado('300001', True, True)
        sgen = self.aprobado('300002', False, True)
        general = self.aprobado('300003', False, False)
        revision = self.enviado('300004').pk
        borrador = self.borrador('300005').pk
        self.entrar(self.tecnico)
        self.assertEqual(self.filas(), [borrador])  # tiene algo por terminar
        for vista, pk in (('use', use), ('sgen', sgen), ('general', general), ('revision', revision)):
            self.assertEqual(self.filas(vista=vista), [pk], vista)
        r = self.ver('lista', vista='sgen')
        self.assertContains(r, 'data-carpeta="SGEn"')
        self.assertContains(r, f'value="correctivo:{sgen}"')
        self.entrar(self.coordinador)
        self.assertEqual(self.filas(), [revision])
        self.assertEqual(self.filas(vista='nada'), [revision])
        self.assertEqual(self.filas(vista='devueltos'), [])
        self.assertEqual(self.filas(vista='general', ticket='0003'), [general])
        self.assertEqual(self.filas(vista='general', zona=self.otra_zona.pk), [])
        self.entrar(self.ajeno)
        self.assertEqual(self.filas(vista='use'), [])
        self.entrar(self.planeacion)
        self.assertEqual(self.ver('lista').status_code, 302)

    def test_sin_borradores_el_tecnico_ve_en_revision(self):
        pk = self.enviado().pk
        self.entrar(self.tecnico)
        self.assertEqual(self.filas(), [pk])


class IndicadoresZonaTest(Base):

    def setUp(self):
        self.cedi = Zona.objects.create(nombre='Sur-CEDI', digito_ticket='2')
        self.pdv = Zona.objects.create(nombre='Sur-PDV', digito_ticket='2')
        self.t_cedi = Tienda.objects.create(nombre='Cedi', codigo='9001', zona=self.cedi)
        self.t_pdv = Tienda.objects.create(nombre='Punto Sur', codigo='9002', zona=self.pdv)

    def informe(self, ticket, tienda, estado=Estado.APROBADO, minutos=None, **campos):
        desde = timezone.now() - timedelta(days=1)
        if minutos is not None:
            campos.update(paro=True, paro_desde=desde, paro_hasta=desde + timedelta(minutes=minutos))
        return InformeCorrectivo.objects.create(ticket=f'MC{ticket}', tienda=tienda, tecnico=self.tecnico,
                                                estado=estado, **campos)

    def indicadores(self, usuario=None, **parametros):
        self.entrar(usuario or self.jefe)
        return self.ver('lista', **parametros).context['indicadores']

    def test_conteos_exclusivos_horas_y_zonas_separadas(self):
        self.informe('200001', self.t_cedi, es_use=True, afecta_sgen=True, minutos=90)
        self.informe('200002', self.t_cedi, es_use=False, afecta_sgen=True, minutos=45, producto_perdido=True)
        self.informe('200003', self.t_cedi, es_use=False, afecta_sgen=False, paro=True,
                     paro_desde=timezone.now())
        self.informe('200004', self.t_cedi, Estado.EN_REVISION, minutos=600, producto_perdido=True)
        self.informe('200005', self.t_cedi, Estado.DEVUELTO)
        self.informe('200006', self.t_pdv, es_use=False, afecta_sgen=False, minutos=60)
        datos = self.indicadores()
        claves = ('zona', 'aprobados', 'use', 'sgen', 'general', 'sin_aprobar', 'horas', 'siguen_fuera',
                  'con_producto')
        self.assertEqual([tuple(f[c] for c in claves) for f in datos['filas']], [
            ('Sur-CEDI', 3, 1, 1, 1, 2, '2,3', 1, 1),
            ('Sur-PDV', 1, 0, 0, 1, 0, '1,0', 0, 0),
        ])
        self.assertEqual(tuple(datos['total'][c] for c in claves[1:]), (4, 1, 1, 2, 2, '3,3', 1, 1))
        # La pestaña no cambia los indicadores; la zona sí, y el enlace conserva lo demás.
        con_pestana = self.indicadores(vista='use')
        self.assertEqual([(f['zona'], f['aprobados'], f['sin_aprobar']) for f in con_pestana['filas']],
                         [('Sur-CEDI', 3, 2), ('Sur-PDV', 1, 0)])
        self.assertEqual(con_pestana['total'], datos['total'])
        una = self.indicadores(zona=self.pdv.pk, vista='use')
        self.assertEqual([f['zona'] for f in una['filas']], ['Sur-PDV'])
        r = self.ver('lista', vista='use', ticket='MC2')
        self.assertContains(r, 'Indicadores por zona')
        self.assertContains(r, f'?vista=use&amp;ticket=MC2&amp;zona={self.cedi.pk}')

    def test_el_coordinador_solo_ve_su_zona_y_el_tecnico_ninguna(self):
        self.informe('300001', self.tienda, es_use=True, afecta_sgen=True)
        self.informe('200001', self.t_cedi, es_use=True, afecta_sgen=True)
        self.assertEqual([f['zona'] for f in self.indicadores(self.coordinador)['filas']], ['Magdalena'])
        self.assertEqual(self.indicadores(self.coordinador, zona=self.cedi.pk)['filas'], [])
        self.assertNotContains(self.ver('lista', zona=self.cedi.pk), 'Indicadores por zona')
        self.assertIsNone(self.indicadores(self.tecnico))
        self.assertIsNone(self.indicadores(self.jefe, firma='pendiente'))


class DigitosTest(TestCase):

    def test_la_migracion_pone_el_numero_por_nombre(self):
        nombres = {'Norte': '1', 'Magdalena': '3', 'Sur-CEDI': '2', 'Sur-PDV': '2', 'Cedi': '2', 'Centro': ''}
        for nombre in nombres:
            Zona.objects.create(nombre=nombre)
        puesta = Zona.objects.create(nombre='Norte 2', digito_ticket='7')
        migracion = importlib.import_module('inventory.migrations.0016_digitos_por_zona')
        for _ in range(2):
            migracion.poner_digitos(apps, None)
        for nombre, digito in nombres.items():
            self.assertEqual(Zona.objects.get(nombre=nombre).digito_ticket, digito, nombre)
        puesta.refresh_from_db()
        self.assertEqual(puesta.digito_ticket, '7')

    def test_la_pagina_de_zonas_lo_guarda(self):
        zona = Zona.objects.create(nombre='Centro')
        jefe = User.objects.create_user(username='j', password='x', rol=Rol.JEFE)
        self.client.force_login(jefe)
        for valor, queda in (('4', '4'), ('12', '4'), ('0', '4'), ('', '')):
            self.client.post(reverse('inventory:zonas'), {'accion': 'digito_ticket', 'zona': zona.pk, 'digito': valor})
            zona.refresh_from_db()
            self.assertEqual(zona.digito_ticket, queda, valor)
