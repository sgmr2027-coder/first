"""Zonas con subzonas: migraciones, reglas, filtros, permisos y pantalla Zonas."""
from importlib import import_module

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from analytics.views import _calcular_cobertura_preventivos
from correctivos.models import Estado as EstadoInforme
from correctivos.models import InformeCorrectivo
from planning import services
from planning.forms import ProgramacionMasivaForm
from transportes.models import TipoRegistro, Transporte
from users.models import Rol
from users.zonas import zona_visible, zonas_para_filtro, zonas_visibles

from .models import Distrito, Rack, Tienda, Zona

User = get_user_model()
SANGRIA = '\u00a0\u00a0\u00a0'


class MigracionTests(TransactionTestCase):
    """Se crean los datos con el esquema de 0019 (todavía con `grupo`) y se migra."""

    def setUp(self):
        self.apps = self.migrar('0019_zona_principal_tiene_subzonas')

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def migrar(self, destino):
        executor = MigrationExecutor(connection)
        executor.migrate([('inventory', destino)])
        executor.loader.build_graph()
        # Todo lo que no depende de lo posterior a `destino` (otras apps pueden depender de inventory nuevo).
        grafo = executor.loader.graph
        despues = set(grafo.backwards_plan(('inventory', destino))) - {('inventory', destino)}
        return executor.loader.project_state([n for n in grafo.nodes if n not in despues]).apps

    def modelos(self):
        return (self.apps.get_model('inventory', 'Zona'), self.apps.get_model('inventory', 'Tienda'),
                self.apps.get_model('users', 'Tecnico'))

    def convertir(self):
        import_module('inventory.migrations.0020_subzonas_con_principal').usar_principal(self.apps, None)

    def foto(self):
        Zona, _, _ = self.modelos()
        return list(Zona.objects.order_by('pk').values())

    def produccion(self):
        Zona, Tienda, Usuario = self.modelos()
        d = self.apps.get_model('inventory', 'Distrito').objects.create(nombre='Costa 1')
        norte = Zona.objects.create(nombre='COSTA 1 - NORTE', distrito=d)
        sur = Zona.objects.create(nombre='COSTA 1 - SUR', distrito=d, digito_ticket='8', aires_activo=True)
        Zona.objects.create(nombre='MAGDALENA', distrito=d)
        cedi = Zona.objects.create(nombre='Sur-CEDI', distrito=d, grupo='Sur', subzona='CEDI')
        for zona, n, base in ((norte, 47, 100), (sur, 52, 200), (cedi, 6, 300)):
            Tienda.objects.bulk_create(Tienda(nombre=f'T{base + i}', codigo=str(base + i), zona=zona)
                                       for i in range(n))
        coordinador = Usuario.objects.create(username='c', rol='coordinador')
        coordinador.zonas.add(sur)
        return sur

    def test_datos_de_produccion(self):
        sur = self.produccion()
        self.convertir()
        Zona, Tienda, _ = self.modelos()
        pdv = Zona.objects.get(pk=sur.pk)
        principal = Zona.objects.get(nombre='COSTA 1 - SUR')
        cedi = Zona.objects.get(nombre='Sur-CEDI')
        self.assertEqual(pdv.nombre, 'Sur-PDV')
        self.assertEqual((pdv.principal_id, cedi.principal_id), (principal.pk, principal.pk))
        self.assertEqual((principal.tiene_subzonas, principal.distrito_id, principal.digito_ticket,
                          principal.aires_activo, principal.activo, principal.encargado_id),
                         (True, pdv.distrito_id, '8', True, True, None))
        self.assertEqual(Tienda.objects.filter(zona=pdv).count(), 52)
        self.assertEqual(Tienda.objects.filter(zona=cedi).count(), 6)
        self.assertFalse(Tienda.objects.filter(zona=principal).exists())
        self.assertEqual(pdv.usuarios.count(), 1)
        self.assertEqual(principal.usuarios.count(), 0)
        self.assertEqual(pdv.encargado.username, 'c')
        self.assertEqual(Zona.objects.count(), 5)
        antes = self.foto()
        self.convertir()
        self.assertEqual(self.foto(), antes)

    def test_la_migracion_completa(self):
        self.produccion()
        self.migrar('0022_tiendas_magdalena')
        self.assertEqual(sorted(Zona.objects.get(nombre='COSTA 1 - SUR').subzonas.values_list('nombre', flat=True)),
                         ['Sur-CEDI', 'Sur-PDV'])

    def test_base_vacia(self):
        self.convertir()
        Zona, _, _ = self.modelos()
        self.assertFalse(Zona.objects.exists())

    def test_varias_candidatas_no_adivina(self):
        Zona, _, _ = self.modelos()
        Zona.objects.create(nombre='Sur')
        Zona.objects.create(nombre='Zona Sur')
        Zona.objects.create(nombre='Sur-CEDI', grupo='Sur', subzona='CEDI')
        self.convertir()
        self.assertEqual(Zona.objects.count(), 3)
        self.assertFalse(Zona.objects.filter(principal__isnull=False).exists())

    def test_con_pdv_crea_o_usa_la_principal(self):
        Zona, _, _ = self.modelos()
        cedi = Zona.objects.create(nombre='Sur-CEDI', grupo='Sur', subzona='CEDI')
        pdv = Zona.objects.create(nombre='Sur-PDV', grupo='Sur', subzona='Puntos de venta')
        self.convertir()
        sur = Zona.objects.get(nombre='Sur')
        self.assertEqual({z.pk for z in sur.subzonas.all()}, {cedi.pk, pdv.pk})
        antes = self.foto()
        self.convertir()
        self.assertEqual(self.foto(), antes)

    def test_otro_grupo_crea_su_principal(self):
        Zona, _, _ = self.modelos()
        hija = Zona.objects.create(nombre='Frío', grupo='Planta', subzona='Frío')
        self.convertir()
        self.assertEqual(Zona.objects.get(pk=hija.pk).principal.nombre, 'Planta')


class MagdalenaTests(TestCase):
    migracion = import_module('inventory.migrations.0022_tiendas_magdalena')

    def asignar(self):
        lineas = []
        self.migracion.asignar_magdalena(apps, None, escribir=lineas.append)
        return lineas

    def test_son_30(self):
        self.assertEqual(len(set(self.migracion.CODIGOS)), 30)

    def test_solo_las_de_la_lista_y_se_puede_repetir(self):
        magdalena = Zona.objects.create(nombre='MAGDALENA')
        norte = Zona.objects.create(nombre='Norte')
        a = Tienda.objects.create(nombre='A', codigo='1201', zona=norte)
        b = Tienda.objects.create(nombre='B', codigo='1754')
        parecida = Tienda.objects.create(nombre='C', codigo='12011', zona=norte)
        otra = Tienda.objects.create(nombre='D', codigo='1213')
        lineas = self.asignar()
        self.assertIn('2 tienda(s)', lineas[0])
        self.assertIn('1202', lineas[0])
        for tienda, zona in ((a, magdalena), (b, magdalena), (parecida, norte), (otra, None)):
            tienda.refresh_from_db()
            self.assertEqual(tienda.zona, zona)
        self.assertIn('0 tienda(s)', self.asignar()[0])
        self.assertEqual(Tienda.objects.filter(zona=magdalena).count(), 2)
        self.assertEqual(Tienda.objects.count(), 4)

    def test_sin_zona_o_con_varias_no_hace_nada(self):
        tienda = Tienda.objects.create(nombre='A', codigo='1201')
        self.assertEqual(self.asignar(), [])
        Zona.objects.create(nombre='Magdalena')
        Zona.objects.create(nombre='Zona Magdalena')
        self.assertEqual(self.asignar(), [])
        tienda.refresh_from_db()
        self.assertIsNone(tienda.zona)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.distrito = Distrito.objects.create(nombre='Costa 1')
        cls.sur = Zona.objects.create(nombre='COSTA 1 - SUR', distrito=cls.distrito, tiene_subzonas=True)
        cls.cedi = Zona.objects.create(nombre='Sur-CEDI', principal=cls.sur)
        cls.pdv = Zona.objects.create(nombre='Sur-PDV', principal=cls.sur)
        cls.norte = Zona.objects.create(nombre='Norte', distrito=cls.distrito)
        cls.tc = Tienda.objects.create(nombre='Bodega', codigo='C1', zona=cls.cedi)
        cls.tp = Tienda.objects.create(nombre='Punto', codigo='P1', zona=cls.pdv)
        cls.tn = Tienda.objects.create(nombre='Norteña', codigo='N1', zona=cls.norte)
        cls.racks = {t.codigo: Rack.objects.create(id_qr=f'R-{t.codigo}', tienda=t, compresores_media=1)
                     for t in (cls.tc, cls.tp, cls.tn)}
        cls.jefe = cls.usuario('jefe', Rol.JEFE)
        cls.tecnico = cls.usuario('tec', Rol.TECNICO)

    @staticmethod
    def usuario(username, rol, *zonas):
        u = User.objects.create_user(username=username, password='x', rol=rol, first_name=username)
        u.zonas.set(zonas)
        return u


class ReglasTests(Base):
    def test_distrito_heredado(self):
        self.assertEqual(self.cedi.distrito, self.distrito)
        otro = Distrito.objects.create(nombre='Andes')
        self.sur.distrito = otro
        self.sur.save(update_fields=['distrito'])
        self.assertEqual(set(Zona.objects.filter(principal=self.sur).values_list('distrito', flat=True)), {otro.pk})

    def test_un_solo_nivel(self):
        casos = [Zona(nombre='x', principal=self.cedi), Zona(nombre='x', principal=self.norte),
                 Zona(nombre='x', principal=self.sur, tiene_subzonas=True)]
        self.sur.tiene_subzonas = False
        casos.append(self.sur)
        for zona in casos:
            with self.assertRaises(ValidationError):
                zona.clean()
        self.norte.principal = self.norte
        with self.assertRaises(ValidationError):
            self.norte.clean()
        self.assertEqual(set(Zona.objects.get(pk=self.sur.pk).ids_con_subzonas()),
                         {self.sur.pk, self.cedi.pk, self.pdv.pk})

    def test_no_se_ponen_tiendas_en_la_principal(self):
        self.tn.zona = self.sur
        with self.assertRaises(ValidationError):
            self.tn.full_clean()
        Tienda.objects.filter(pk=self.tn.pk).update(zona=self.sur)
        self.tn.full_clean()  # la que ya estaba se puede seguir editando

    def test_formulario_del_listado_del_admin(self):
        modelo_admin = admin.site._registry[Tienda]
        request = RequestFactory().get('/')
        request.user = self.jefe
        clase = modelo_admin.get_changelist_formset(request).form
        self.assertFalse(clase({'zona': self.sur.pk}, instance=Tienda.objects.get(pk=self.tn.pk)).is_valid())
        self.assertTrue(clase({'zona': self.cedi.pk}, instance=Tienda.objects.get(pk=self.tn.pk)).is_valid())

    def test_listados_del_admin(self):
        self.client.force_login(User.objects.create_superuser('root', 'r@x.co', 'x'))
        r = self.client.get(reverse('admin:inventory_zona_changelist'))
        totales = {z.nombre: admin.site._registry[Zona].total_tiendas(z) for z in r.context['cl'].result_list}
        self.assertEqual((totales['COSTA 1 - SUR'], totales['Sur-CEDI']), (2, 1))
        r = self.client.get(reverse('admin:inventory_tienda_changelist'), {'zona__id__exact': self.sur.pk})
        self.assertEqual(set(r.context['cl'].result_list), {self.tc, self.tp})


class PermisosTests(Base):
    def test_con_la_principal_ve_las_subzonas(self):
        coord = self.usuario('c', Rol.COORDINADOR, self.sur)
        self.assertEqual(zonas_visibles(coord), {self.sur.pk, self.cedi.pk, self.pdv.pk})
        self.assertTrue(zona_visible(coord, self.cedi.pk))
        self.assertFalse(zona_visible(coord, self.norte.pk))

    def test_opciones_de_los_selectores(self):
        etiquetas = lambda u: [z.etiqueta for z in zonas_para_filtro(u)]
        self.assertEqual(etiquetas(self.jefe), ['COSTA 1 - SUR (todas)', SANGRIA + 'Sur-CEDI',
                                                SANGRIA + 'Sur-PDV', 'Norte'])
        self.assertEqual(etiquetas(self.usuario('c', Rol.COORDINADOR, self.cedi)), ['Sur-CEDI'])
        self.assertEqual(etiquetas(self.usuario('d', Rol.COORDINADOR, self.cedi, self.pdv))[0],
                         'COSTA 1 - SUR (todas)')


class FiltrosTests(Base):
    def setUp(self):
        self.client.force_login(self.jefe)
        hoy = timezone.localdate()
        for t in (self.tc, self.tp, self.tn):
            services.crear_orden_puntual(self.racks[t.codigo], hoy, self.jefe, tecnico=self.tecnico)
            Transporte.objects.create(usuario=self.tecnico, tienda=t, fecha=hoy, hora=timezone.localtime().time(),
                                      tipo=TipoRegistro.values[0])
            InformeCorrectivo.objects.create(ticket=f'MC-{t.codigo}', tienda=t, tecnico=self.tecnico,
                                             estado=EstadoInforme.EN_REVISION, fecha_inicio=hoy)

    def get(self, url, zona, **extra):
        return self.client.get(reverse(url), {'zona': zona.pk, **extra})

    def comprobar(self, obtener):
        for zona, esperadas in ((self.sur, {'C1', 'P1'}), (self.cedi, {'C1'})):
            self.assertEqual(set(obtener(zona)), esperadas, zona.nombre)

    def test_equipos(self):
        self.comprobar(lambda z: [e.tienda.codigo for e in self.get('inventory:equipos', z).context['pagina']])

    def test_analitica(self):
        def tiendas(zona):
            return [t.codigo for t in self.get('analytics:dashboard', zona).context['tiendas']]
        self.comprobar(tiendas)

    def test_cobertura(self):
        hoy = timezone.localdate()
        for zona, esperadas in ((self.sur, ['Sur-CEDI', 'Sur-PDV']), (self.cedi, ['Sur-CEDI'])):
            r = _calcular_cobertura_preventivos(self.jefe, hoy, hoy, zona_id=str(zona.pk))
            self.assertEqual([f['zona'] for f in r['cobertura_por_zona']], esperadas)

    def test_correctivos(self):
        self.comprobar(lambda z: [i.tienda.codigo for i in self.get('correctivos:lista', z).context['filas']])
        r = self.client.get(reverse('correctivos:lista'))
        self.assertIn(self.sur, r.context['zonas'])
        self.assertEqual([f['zona'] for f in r.context['indicadores']['filas']], ['Norte', 'Sur-CEDI', 'Sur-PDV'])

    def test_transportes(self):
        self.comprobar(lambda z: [t.tienda.codigo for t in self.get(
            'transportes:bandeja', z, estado='').context['registros']])

    def test_planes_y_linea_de_tiempo(self):
        from planning.models import PlanMantenimiento, Frecuencia
        for rack in self.racks.values():
            PlanMantenimiento.objects.create(rack=rack, frecuencia=Frecuencia.MENSUAL,
                                             fecha_inicio=timezone.localdate(), creado_por=self.jefe)
        self.comprobar(lambda z: [p.tienda.codigo for p in self.get('planning:planes', z).context['planes']])
        self.comprobar(lambda z: [e.orden.tienda.codigo for e in self.get(
            'planning:linea_tiempo', z).context['pagina'] if e.orden])

    def test_cumplimiento(self):
        self.comprobar(lambda z: [self.codigo(f['nombre']) for f in self.get(
            'planning:cumplimiento', z).context['por_zona']])

    def codigo(self, zona):
        return {'Sur-CEDI': 'C1', 'Sur-PDV': 'P1', 'Norte': 'N1'}[zona]

    def test_programacion_masiva(self):
        from planning.models import OrdenPreventiva, PlanMantenimiento
        OrdenPreventiva.objects.all().delete()
        PlanMantenimiento.objects.all().delete()
        self.comprobar(lambda z: [e.tienda.codigo for e in services.equipos_sin_plan(zona=z)])
        form = ProgramacionMasivaForm(usuario=self.jefe)
        self.assertEqual(form.fields['zona'].choices[1][1], 'COSTA 1 - SUR (todas)')

    def test_servicios_y_calendario(self):
        for url in ('servicios:lista', 'planning:calendario'):
            r = self.get(url, self.sur)
            self.assertContains(r, 'COSTA 1 - SUR (todas)')

    def test_escaner(self):
        self.client.force_login(self.tecnico)
        zonas = self.client.get(reverse('operations:scanner')).context['zonas_data']
        principal = next(z for z in zonas if z['id'] == self.sur.pk)
        self.assertEqual(principal['incluye'], [self.sur.pk, self.cedi.pk, self.pdv.pk])


class PantallaTests(Base):
    def post(self, **datos):
        self.client.force_login(self.jefe)
        r = self.client.post(reverse('inventory:zonas'), datos)
        return ' '.join(str(m) for m in get_messages(r.wsgi_request))

    def ver(self):
        self.client.force_login(self.jefe)
        return self.client.get(reverse('inventory:zonas'))

    def test_tarjetas_con_tiendas(self):
        r = self.ver()
        principal = next(z for z in r.context['zonas'] if z == self.sur)
        self.assertEqual((principal.n_tiendas, [h.nombre for h in principal.hijas]), (2, ['Sur-CEDI', 'Sur-PDV']))
        self.assertContains(r, 'C1 · Bodega')
        self.assertContains(r, 'Crear subzona de COSTA 1 - SUR')
        self.assertContains(r, '<optgroup label="COSTA 1 - SUR">')
        self.assertNotContains(r, f'aria-label="Encargado de {self.sur.nombre}"')
        self.assertContains(r, 'No hay tiendas repetidas')
        self.assertEqual([z.pk for _, lista in r.context['opciones_zona'] for z in lista],
                         [self.cedi.pk, self.pdv.pk, self.norte.pk])

    def test_crear_marcar_mover_y_renombrar(self):
        self.post(accion='crear_zona', nombre='Sur-Frío', principal=self.sur.pk)
        self.assertEqual(Zona.objects.get(nombre='Sur-Frío').distrito, self.distrito)
        self.assertIn('Ya existe', self.post(accion='crear_zona', nombre='sur cedi'))
        self.assertIn('Ya existe', self.post(accion='renombrar', zona=self.norte.pk, nombre='SUR - PDV'))
        self.post(accion='renombrar', zona=self.norte.pk, nombre='Costa Norte')
        self.post(accion='principal', zona=self.norte.pk, principal=self.sur.pk)
        self.norte.refresh_from_db()
        self.assertEqual((self.norte.nombre, self.norte.principal), ('Costa Norte', self.sur))
        self.assertIn('todavía tiene subzonas', self.post(accion='tiene_subzonas', zona=self.sur.pk, activar='0'))
        self.post(accion='principal', zona=self.norte.pk, principal='')
        self.assertIn('1 tienda(s) sin subzona', self.post(accion='tiene_subzonas', zona=self.norte.pk, activar='1'))
        self.tn.refresh_from_db()
        self.assertEqual(self.tn.zona, self.norte)
        self.assertContains(self.ver(), '1 tienda sin subzona')

    def test_no_se_asigna_nada_a_la_principal(self):
        self.assertIn('tiene subzonas', self.post(accion='tiendas_guardar', zona=self.sur.pk, lista='N1'))
        self.assertIn('tiene subzonas', self.post(accion='tecnico', usuario=self.tecnico.pk, zona=self.sur.pk))
        self.tn.refresh_from_db()
        self.assertEqual(self.tn.zona, self.norte)
        self.assertFalse(self.tecnico.zonas.exists())

    def test_distrito_de_una_subzona_no_se_cambia(self):
        otro = Distrito.objects.create(nombre='Andes')
        self.assertIn('usa el distrito', self.post(accion='distrito_zona', zona=self.cedi.pk, distrito=otro.pk))

    def test_coordinador_con_la_principal_no_la_pierde(self):
        coord = self.usuario('c', Rol.COORDINADOR, self.sur)
        self.assertContains(self.ver(), 'Toda la zona')
        self.post(accion='coordinador', usuario=coord.pk, distrito=self.distrito.pk, zonas=[self.sur.pk])
        self.assertEqual(list(coord.zonas.all()), [self.sur])

    def test_tiendas_repetidas(self):
        Tienda.objects.create(nombre='Otra', codigo='c-1', zona=self.pdv)
        Tienda.objects.create(nombre='PUNTO', codigo='P9', zona=self.norte)
        r = self.ver()
        self.assertEqual([g['coinciden'] for g in r.context['repetidas']], [['código'], ['nombre']])
        self.assertContains(r, 'c-1 · Otra — Sur-PDV')

    def test_sin_consultas_por_zona(self):
        self.client.force_login(self.jefe)
        with CaptureQueriesContext(connection) as antes:
            self.client.get(reverse('inventory:zonas'))
        for i in range(5):
            zona = Zona.objects.create(nombre=f'Extra {i}', principal=self.sur)
            Tienda.objects.create(nombre=f'E{i}', codigo=f'E{i}', zona=zona)
        with self.assertNumQueries(len(antes)):
            self.client.get(reverse('inventory:zonas'))
