"""Textos legales de SIGMA. Único punto donde se escriben.

SIGMA no crea una política de datos propia: aplica la que Olímpica S.A. ya tiene
publicada y solo informa lo específico de esta aplicación.

Al cambiar un texto hay que subir su `version`: SIGMA vuelve a pedir la
aceptación y conserva la versión anterior con quienes la aceptaron.

Base legal (Colombia): Ley 1581 de 2012 (arts. 5, 6, 8, 9, 12, 14, 15 y 17),
Decreto 1377 de 2013 (arts. 5 a 9, 13 a 15 y 25), Ley 527 de 1999 (art. 7) y
Decreto 2364 de 2012 (arts. 1, 3, 4, 6 y 7), compilados en el Decreto 1074 de 2015.
"""
import hashlib
from dataclasses import dataclass

POLITICA_OLIMPICA = 'https://www.olimpica.com/politica-de-privacidad'
CORREO_DATOS = 'habeasdata@olimpica.com.co'

DATOS, CONDICIONES, DIBUJO = 'datos', 'condiciones', 'dibujo'


@dataclass(frozen=True)
class Documento:
    tipo: str
    version: str
    titulo: str
    casilla: str      # lo que la persona declara al marcar la casilla
    secciones: tuple  # ((título, (párrafos...)), ...)

    @property
    def texto(self):
        """El texto completo tal como se guarda y se le calcula la huella."""
        partes = [self.titulo, f'Versión {self.version}']
        for titulo, parrafos in self.secciones:
            partes += [titulo, *parrafos]
        return '\n\n'.join([*partes, f'Declaración: {self.casilla}'])

    @property
    def huella(self):
        return hashlib.sha256(self.texto.encode('utf-8')).hexdigest()


_DATOS = Documento(
    DATOS, '1.0', 'Aviso de privacidad y autorización de datos personales',
    'Leí el aviso de privacidad y autorizo el tratamiento de mis datos personales para las finalidades '
    'que describe.',
    (
        ('Quién responde por tus datos', (
            'Supertiendas y Droguerías Olímpica S.A., NIT 890.107.487, Calle 53 No. 46-192, Barranquilla '
            '(Atlántico), teléfono 31770100.',
            f'Área que atiende consultas y reclamos: Habeas Data, piso 3 de la misma dirección, {CORREO_DATOS}.',
            f'SIGMA aplica la política de tratamiento de datos de Olímpica, publicada en {POLITICA_OLIMPICA}. '
            'Este aviso explica solo lo propio de esta aplicación.',
        )),
        ('Qué datos usa SIGMA', (
            'Tu nombre, usuario, correo si está registrado, cargo, zona y, si eres contratista, tu empresa.',
            'Los trabajos que haces: tiendas, equipos, fechas, horas de inicio y fin, observaciones y fotos.',
            'Las aceptaciones y firmas electrónicas que registras, con su fecha y hora.',
            'SIGMA no guarda la ubicación que traen las fotos: la borra al recibirlas.',
        )),
        ('Para qué se usan', (
            'Darte acceso y proteger tu cuenta.',
            'Programar, ejecutar y supervisar el mantenimiento de los equipos.',
            'Elaborar los informes y dejar constancia de quién los hizo, revisó y aprobó.',
            'Atender auditorías, garantías, obligaciones legales y reclamos relacionados con esos trabajos.',
            'No se usan para publicidad ni se venden.',
        )),
        ('Quién los ve y dónde están', (
            'Los ven las personas de Olímpica que supervisan el mantenimiento, según su rol y su zona. Los '
            'informes pueden entregarse a auditores y autoridades que tengan derecho a pedirlos.',
            'SIGMA funciona en servidores de un proveedor de nube que pueden estar fuera de Colombia. Ese '
            'proveedor solo los almacena por cuenta del responsable.',
        )),
        ('Cuánto tiempo se conservan', (
            'Mientras tu usuario esté activo y, después, durante el tiempo en que deban conservarse los '
            'informes de mantenimiento en los que participaste.',
        )),
        ('Tus derechos', (
            'Conocer, actualizar y corregir tus datos; pedir prueba de esta autorización; saber qué uso se les '
            'ha dado; consultarlos gratis; y pedir que se supriman o retirar la autorización, salvo que un '
            'deber legal o contractual obligue a conservarlos.',
            f'Escribe a {CORREO_DATOS}. Las consultas se responden en máximo 10 días hábiles, prorrogables '
            'por 5; los reclamos, en máximo 15, prorrogables por 8.',
            'Si no te responden o no estás de acuerdo, puedes acudir a la Superintendencia de Industria y '
            'Comercio.',
        )),
    ),
)

_CONDICIONES = Documento(
    CONDICIONES, '1.0', 'Condiciones de uso y acuerdo de firma electrónica',
    'Acepto las condiciones de uso y acepto firmar electrónicamente los informes en SIGMA.',
    (
        ('Uso de tu cuenta', (
            'Tu usuario y tu contraseña son personales. No los compartas ni uses los de otra persona.',
            'Registra información verdadera y completa, y usa SIGMA solo para tu trabajo.',
            'En las fotos muestra los equipos y el trabajo. Evita que salgan personas o documentos ajenos.',
        )),
        ('Cómo se firma en SIGMA', (
            'Técnicos y contratistas firman cuando ingresan con su usuario y contraseña y finalizan el informe.',
            'El coordinador encargado de la zona y el jefe firman cuando, después de revisar el informe, '
            'escriben su contraseña y confirman.',
            'Cada firma guarda el nombre, el cargo, la fecha, la hora y una huella del contenido. Si el '
            'informe cambia después, SIGMA lo advierte.',
            'Nadie puede firmar por otra persona y SIGMA no firma por nadie automáticamente.',
        )),
        ('Qué valor tiene', (
            'Aceptamos este mecanismo como firma electrónica para los informes de mantenimiento, según el '
            'artículo 7 de la Ley 527 de 1999 y el Decreto 2364 de 2012. Tiene los mismos efectos que la '
            'firma manuscrita para ese fin.',
            'No sirve para contratos, asuntos laborales ni documentos distintos de esos informes.',
        )),
        ('Tu deber de cuidado', (
            'Cierra la sesión en equipos compartidos.',
            'Si crees que alguien conoce tu contraseña o firmó por ti, avisa de inmediato a tu coordinador y '
            'pide que la cambien.',
        )),
        ('Cambios', (
            'Si estas condiciones cambian, SIGMA te mostrará la nueva versión y te pedirá aceptarla.',
        )),
    ),
)

_DIBUJO = Documento(
    DIBUJO, '1.0', 'Autorización para usar mi firma dibujada (opcional)',
    'Autorizo de forma expresa que SIGMA guarde la imagen de mi firma y la muestre en los informes que yo firme.',
    (
        ('Es opcional', (
            'Tratamos la imagen de tu firma como un dato sensible. No estás obligado a autorizarla, y no '
            'hacerlo no tiene ninguna consecuencia: puedes usar SIGMA y firmar igual. En ese caso el informe '
            'muestra tu nombre, la fecha y la hora, sin la imagen.',
        )),
        ('Para qué se usa', (
            'Únicamente para mostrarla en los informes de mantenimiento que tú firmes. No se usa para '
            'reconocerte ni se analizan sus rasgos, y no se copia en ningún otro documento.',
        )),
        ('Cómo retirarla', (
            'Puedes quitarla cuando quieras en «Mi firma». Desde ese momento no se usa en informes nuevos. En '
            'los que ya firmaste se conserva, porque hacen parte del soporte del trabajo realizado.',
            f'También puedes ejercer tus derechos en {CORREO_DATOS}. Responsable: Supertiendas y Droguerías '
            f'Olímpica S.A., NIT 890.107.487. Política completa: {POLITICA_OLIMPICA}.',
        )),
    ),
)

DOCUMENTOS = {d.tipo: d for d in (_DATOS, _CONDICIONES, _DIBUJO)}
OBLIGATORIOS = (DATOS, CONDICIONES)
# Cambia si cambia cualquiera de los obligatorios: se compara con lo guardado en la sesión.
VIGENTE = '|'.join(f'{t}:{DOCUMENTOS[t].version}:{DOCUMENTOS[t].huella[:12]}' for t in OBLIGATORIOS)
