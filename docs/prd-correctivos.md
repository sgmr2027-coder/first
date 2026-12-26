# PRD — Correctivos en SIGMA: informe técnico con ticket MC

| | |
|---|---|
| Estado | **Borrador 2, para tu aprobación.** No se ha construido nada |
| Fecha | 26/12/2026 |
| Modelo a copiar | Informe técnico de las OS de CRP (formulario y PDF) |

Lo marcado **[Propuesta]** lo completé yo y puedes cambiarlo. Lo demás lo pediste tú.

## 1. Qué es

Un formulario donde el técnico llena el informe técnico de un correctivo. El formulario y el PDF son los de CRP. El coordinador lo aprueba o lo devuelve, y al aprobarlo responde si el equipo es USE y si afecta el SGEn. Con esas respuestas, el informe queda en una de tres carpetas.

**Por qué:** hoy el botón «Correctivo» de SIGMA pide los datos de un preventivo, solo sirve para racks y unidades, y no tiene ticket, diagnóstico, trabajo realizado ni materiales.

**Funciona si, al primer mes,** todos los informes aprobados tienen ticket válido y carpeta, y el 90 % se aprueba o devuelve en 3 días. **[Propuesta]**

## 2. Diferencias con CRP

| Tema | CRP | SIGMA |
|---|---|---|
| Quién genera el informe | El proveedor | El técnico |
| Ticket | Viene de la cotización | Lo escribe el técnico |
| Punto de venta | Viene de la orden | Lo elige el técnico; el resto se llena solo |
| Equipo | No existe | Se indica en el informe |
| Al aprobar | Solo aprueba | Responde USE y SGEn |
| Firmas | Elaboró y Revisión CRP | Técnico/Contratista, Coordinador y Jefe |

## 3. Flujo

```
Técnico llena y finaliza (firma) ─► En revisión ─► coordinador aprueba, responde y firma ─► Aprobado ─► firma el jefe
        ▲                               │
        └────── Devuelto con motivo ◄───┘
```

## 4. Requisitos

### R1. Punto de venta y ticket
- [ ] El punto de venta se elige en un desplegable con búsqueda por código o nombre.
- [ ] Al elegirlo se llenan solos nombre, dirección, zona, coordinador y jefe. No se pueden editar.
- [ ] El ticket es `MC` y 6 números. `MC` ya aparece escrito.
- [ ] El primer número debe ser el de la zona del punto de venta. Si no coincide, lo dice y no deja finalizar.

| Zona | Primer número | Ejemplo |
|---|---|---|
| Norte | 1 | MC123456 |
| Sur (Sur-PDV y Sur-CEDI) | 2 | MC223456 |
| Magdalena | 3 | MC323456 |

- [ ] Un ticket tiene un solo informe. Si ya existe, avisa. **[Propuesta]**
- [ ] Si la tienda no tiene zona, avisa que el coordinador debe asignársela. **[Propuesta]**

### R2. Formulario

| Campo | Regla (la de CRP) |
|---|---|
| Fecha de inicio y de fin | Obligatorias; no futuras; el fin no es anterior al inicio |
| Tipo de servicio | Eléctrico, refrigeración, proceso, mecánico, metalmecánico, hidrosanitario, especial, infraestructura o gasodomésticos |
| Descripción general | Obligatoria. En CRP viene de la orden; aquí la escribe el técnico |
| 1. Diagnóstico inicial | Obligatorio, máximo 600 caracteres |
| 2. Trabajo realizado | Obligatorio, máximo 1.500 caracteres |
| 3. Materiales usados | Sí o No; con Sí, de 1 a 8 filas: descripción, cantidad y unidad |
| 4. Conclusiones | Obligatorias, máximo 600 caracteres |
| Fotos | Diagnóstico, trabajo y conclusión: 1 obligatoria y 1 opcional en cada una |

Se suma lo que pediste antes y CRP no tiene:

- **Equipo:** de la lista de esa tienda, u «Otro» escrito a mano. **[Propuesta: la opción «Otro»]**
- **Tiempo fuera de servicio:** si el equipo paró, cuándo paró y cuándo volvió.
- **Producto perdido:** Sí o No; con Sí, qué y cuánto.

- [ ] El informe a medias queda como borrador, con sus fotos. **[Propuesta]**
- [ ] Las fotos salen de la cámara o de la galería.

### R3. Aprobar o devolver
Lo hace el coordinador encargado de la zona.

- [ ] **Devolver** exige un motivo. El técnico lo ve, corrige, firma otra vez y reenvía.
- [ ] **Aprobar** abre este cuadro:

```
┌─ Aprobar informe MC223456 ──────────────────────┐
│  ¿Seguro que quieres aprobar este informe?      │
│  Después no se puede editar.                    │
│                                                 │
│  ¿El equipo es un USE?        ( ) Sí   ( ) No   │
│  ¿Afecta el SGEn?             ( ) Sí   ( ) No   │
│                                                 │
│  Tu contraseña  [____________]                  │
│                 [Cancelar]  [Aprobar y firmar]  │
└─────────────────────────────────────────────────┘
```

- [ ] Si USE es **Sí**, SGEn queda en **Sí** y no se puede cambiar.
- [ ] Si USE es **No**, el coordinador responde SGEn.
- [ ] No viene nada marcado, y sin responder no deja aprobar.
- [ ] Se guarda quién respondió y cuándo.

### R4. Tres carpetas
Cada informe aprobado está en una sola carpeta:

| ¿Es USE? | ¿Afecta el SGEn? | Carpeta |
|---|---|---|
| Sí | Sí, automático | **USE** |
| No | Sí | **SGEn** |
| No | No | **General** |

- [ ] Los de USE no se repiten en SGEn, aunque también lo afecten.
- [ ] Lo que falta por aprobar aparece en «En revisión» o «Devueltos», sin carpeta.
- [ ] Filtros por zona, punto de venta, técnico, fechas y ticket.
- [ ] Descarga uno por uno, o varios en un ZIP con esas mismas carpetas. **[Propuesta]**
- [ ] El técnico ve los suyos; el coordinador, los de sus zonas; el jefe y el transversal, todos.

### R5. PDF
El de CRP: hoja 1, el informe; hoja 2, las fotos. Mismos recuadros, orden y colores. Solo cambia esto:

- [ ] CONSECUTIVO y RADICADO llevan el ticket MC, y ORDEN pasa a ser EQUIPO. **[Propuesta]**
- [ ] CONTRATISTA dice «Mantenimiento Olímpica», con el técnico como contacto. NIT muestra «—». **[Propuesta]**
- [ ] Las tres firmas reemplazan ELABORÓ y REVISIÓN CRP.
- [ ] Una fila nueva lleva tiempo fuera de servicio, producto perdido y carpeta. **[Propuesta]**
- [ ] Se quita la nota de facturación, y el QR abre el informe en SIGMA. **[Propuesta]**
- [ ] Sin aprobar, sale con la marca de agua «BORRADOR».
- [ ] Con todos los textos al máximo, el escrito cabe en una hoja.

### R6. Firmas
- [ ] El técnico firma al finalizar. Si no ha registrado su firma, la app lo lleva a hacerlo.
- [ ] El coordinador firma al aprobar.
- [ ] El jefe firma después, solo informes aprobados. Puede firmar varios a la vez.

### R7. Botón «Correctivo» actual **[Propuesta]**
- [ ] En la ficha de un equipo, abre este formulario con la tienda y el equipo ya puestos.
- [ ] Los correctivos viejos y «Emergencia» quedan igual.

## 5. Segunda entrega

Al cerrar un preventivo, la app pregunta si hay algo por corregir. Con Sí, la novedad queda para que el encargado de la zona la asigne a quien hará el informe.

## 6. Fuera de alcance

- Informes hechos por contratistas: usan CRP o su propia app. **[Propuesta]**
- Costos, conexión con CRP, reportes hechos por la tienda y avisos por correo o WhatsApp.

## 7. Cómo construirlo

| Camino | Por qué sí o no |
|---|---|
| **Módulo propio que usa las firmas y fotos de SIGMA** (recomendado) | No toca los preventivos y admite cualquier equipo |
| Ampliar el correctivo actual | Ese registro exige un rack; no sirve para plantas, aires ni vitrinas |
| Hacerlo dentro de CRP | Dos ingresos y dos listas de usuarios |

El PDF de CRP se puede adaptar casi directo: SIGMA ya tiene la librería que usa.

## 8. Por confirmar

El número del Sur: en tu mensaje salió una comilla (") y entendí **2**, también para el CEDI.
