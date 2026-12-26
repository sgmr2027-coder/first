// Listados de informes (Reportes y Correctivos): vista previa, selección, descarga masiva y firma.
// Sin JavaScript cada icono sigue siendo un enlace al PDF.
(function () {
  'use strict';

  const PDFJS = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/legacy/build/';
  const JSZIP = 'https://cdn.jsdelivr.net/npm/jszip@3.10.1/dist/jszip.min.js';
  const MAXIMO_FIRMA = 50;

  const porId = (id) => document.getElementById(id);
  const caja = porId('historial');
  if (!caja || !window.bootstrap) return;

  // Al volver de firmar se cae en el listado: el resultado se muestra ahí, no arriba.
  if (location.hash === '#historial') {
    const avisos = document.querySelectorAll('.app-content > .alert');
    avisos.forEach((a) => a.classList.add('m-3'));
    caja.querySelector('.gold-accent-line').after(...avisos);
    caja.scrollIntoView({ behavior: 'instant' });
  }

  const casillas = Array.from(caja.querySelectorAll('.sel-informe'));
  const todos = porId('sel-todos');
  const barra = porId('barra-seleccion');
  const aviso = porId('sel-aviso');
  let descarga = null;  // AbortController de la descarga masiva en curso

  // ── Utilidades ────────────────────────────────────────────────────────────

  const plural = (n) => n + (n === 1 ? ' informe' : ' informes');

  function nombreArchivo(respuesta) {
    const cabecera = respuesta.headers.get('Content-Disposition') || '';
    const hallado = /filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i.exec(cabecera);
    if (!hallado) return 'informe.pdf';
    let nombre = hallado[2];
    if (hallado[1]) {
      try { nombre = decodeURIComponent(hallado[1]); } catch (e) { nombre = hallado[1]; }
    }
    return nombre.replace(/[\\/]/g, '_');
  }

  // Una sesión vencida responde con la página de ingreso: eso no es un informe.
  async function bajarPdf(url, senal) {
    const r = await fetch(url, { credentials: 'same-origin', signal: senal });
    const tipo = r.headers.get('Content-Type') || '';
    if (!r.ok || !tipo.startsWith('application/pdf')) throw new Error('no es un informe');
    return { blob: await r.blob(), nombre: nombreArchivo(r) };
  }

  function guardar(blob, nombre) {
    const url = URL.createObjectURL(blob);
    const enlace = document.createElement('a');
    enlace.href = url;
    enlace.download = nombre;
    document.body.append(enlace);
    enlace.click();
    enlace.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  // ── Vista previa ──────────────────────────────────────────────────────────

  const modalEl = porId('modal-informe');
  const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  const cuerpo = porId('visor-cuerpo');
  const paginas = porId('visor-paginas');
  const cargando = porId('visor-cargando');
  const error = porId('visor-error');
  const botonDescargar = porId('visor-descargar');
  const botonFirmar = porId('visor-firmar');
  let pdfjs = null;
  let vista = null;  // el informe abierto: { enlace, control, ... }
  let visible = false;
  let alMostrar = [];

  modalEl.addEventListener('shown.bs.modal', () => {
    visible = true;
    alMostrar.forEach((seguir) => seguir());
    alMostrar = [];
  });

  // El ancho del modal solo se puede medir cuando ya se ve.
  const modalVisible = () => visible ? Promise.resolve() : new Promise((seguir) => alMostrar.push(seguir));

  async function cargarPdfjs() {
    if (!pdfjs) {
      const modulo = await import(PDFJS + 'pdf.min.mjs');
      modulo.GlobalWorkerOptions.workerSrc = PDFJS + 'pdf.worker.min.mjs';
      pdfjs = modulo;
    }
    return pdfjs;
  }

  function soltar() {
    if (!vista) return;
    vista.control.abort();
    if (vista.observador) vista.observador.disconnect();
    vista.tareas.forEach((t) => t.cancel());
    if (vista.carga) vista.carga.destroy();
    if (vista.urlBlob) URL.revokeObjectURL(vista.urlBlob);
    vista = null;
    paginas.replaceChildren();
  }

  function fallar(actual) {
    if (actual !== vista) return;  // se cerró o se abrió otro
    if (actual.observador) actual.observador.disconnect();
    paginas.replaceChildren();
    cargando.hidden = true;
    error.hidden = false;
  }

  async function dibujar(actual, doc, numero, hueco) {
    const pagina = await doc.getPage(numero);
    if (actual !== vista) return;
    const base = pagina.getViewport({ scale: 1 });
    const densidad = Math.min(window.devicePixelRatio || 1, 2);
    // En celular se dibuja más grande de lo que se ve, para poder ampliar con los dedos.
    const escala = Math.max((hueco.clientWidth || base.width) * densidad, 1400) / base.width;
    const marco = pagina.getViewport({ scale: escala });
    const lienzo = document.createElement('canvas');
    lienzo.width = Math.floor(marco.width);
    lienzo.height = Math.floor(marco.height);
    lienzo.setAttribute('role', 'img');
    lienzo.setAttribute('aria-label', 'Página ' + numero + ' de ' + doc.numPages);
    const tarea = pagina.render({ canvasContext: lienzo.getContext('2d'), viewport: marco });
    actual.tareas.push(tarea);
    await tarea.promise;
    if (actual !== vista) return;
    hueco.style.aspectRatio = '';
    hueco.replaceChildren(lienzo);
  }

  async function cargar(actual) {
    cargando.hidden = false;
    error.hidden = true;
    try {
      const { blob, nombre } = await bajarPdf(actual.url, actual.control.signal);
      if (actual !== vista) return;
      actual.urlBlob = URL.createObjectURL(blob);
      botonDescargar.href = actual.urlBlob;
      botonDescargar.download = nombre;

      const lib = await cargarPdfjs();
      const datos = await blob.arrayBuffer();
      if (actual !== vista) return;
      actual.carga = lib.getDocument({ data: datos, isEvalSupported: false });
      const doc = await actual.carga.promise;
      const primera = (await doc.getPage(1)).getViewport({ scale: 1 });
      await modalVisible();
      if (actual !== vista) return;

      const huecos = [];
      for (let n = 1; n <= doc.numPages; n++) {
        const hueco = document.createElement('div');
        hueco.className = 'visor-pagina';
        hueco.style.aspectRatio = primera.width + ' / ' + primera.height;
        hueco.dataset.pagina = n;
        huecos.push(hueco);
      }
      paginas.replaceChildren(...huecos);
      cargando.hidden = true;

      if (doc.numPages > 3 && 'IntersectionObserver' in window) {
        actual.observador = new IntersectionObserver((entradas) => {
          entradas.filter((e) => e.isIntersecting).forEach((e) => {
            actual.observador.unobserve(e.target);
            dibujar(actual, doc, Number(e.target.dataset.pagina), e.target).catch(() => fallar(actual));
          });
        }, { root: cuerpo, rootMargin: '400px 0px' });
        huecos.forEach((h) => actual.observador.observe(h));
      } else {
        for (let n = 1; n <= doc.numPages; n++) {
          await dibujar(actual, doc, n, huecos[n - 1]);
          if (actual !== vista) return;
        }
      }
    } catch (e) {
      fallar(actual);
    }
  }

  function abrir(enlace) {
    soltar();
    const url = enlace.dataset.informe;
    vista = { enlace: enlace, url: url, control: new AbortController(), tareas: [] };
    porId('modal-informe-titulo').textContent = 'Informe: ' + enlace.dataset.titulo;
    porId('visor-abrir').href = url;
    botonDescargar.href = url + '?descargar=1';
    botonDescargar.removeAttribute('download');
    botonFirmar.hidden = enlace.dataset.firmable !== '1';
    cuerpo.scrollTop = 0;
    modal.show();
    cargar(vista);
  }

  caja.addEventListener('click', (evento) => {
    const enlace = evento.target.closest('a[data-informe]');
    // Con Ctrl, Cmd o Mayúsculas se respeta abrir en otra pestaña.
    if (!enlace || evento.button !== 0 || evento.ctrlKey || evento.metaKey || evento.shiftKey) return;
    evento.preventDefault();
    abrir(enlace);
  });

  porId('visor-reintentar').addEventListener('click', () => { if (vista) abrir(vista.enlace); });
  modalEl.addEventListener('hidden.bs.modal', () => { visible = false; alMostrar = []; soltar(); });

  // ── Selección ─────────────────────────────────────────────────────────────

  const marcadas = () => casillas.filter((c) => c.checked);
  const firmables = () => marcadas().filter((c) => c.dataset.firmable === '1');

  function actualizar() {
    const n = marcadas().length;
    const aFirmar = firmables().length;
    if (todos) {
      todos.disabled = !casillas.length;
      todos.checked = n > 0 && n === casillas.length;
      todos.indeterminate = n > 0 && n < casillas.length;
    }
    barra.hidden = !n && !descarga;
    document.body.classList.toggle('con-seleccion', !barra.hidden);
    porId('sel-conteo').textContent = n + (n === 1 ? ' seleccionado' : ' seleccionados');
    const firmar = porId('sel-firmar');
    firmar.hidden = !aFirmar;
    firmar.lastChild.textContent = ' Firmar (' + aFirmar + ')';
    porId('sel-descargar').disabled = !!descarga || !n;
    porId('sel-cancelar').hidden = !descarga;
    porId('sel-quitar').disabled = !!descarga;
  }

  casillas.forEach((c) => c.addEventListener('change', () => { aviso.textContent = ''; actualizar(); }));
  if (todos) {
    todos.addEventListener('change', () => {
      casillas.forEach((c) => { c.checked = todos.checked; });
      aviso.textContent = '';
      actualizar();
    });
  }
  porId('sel-quitar').addEventListener('click', () => {
    casillas.forEach((c) => { c.checked = false; });
    aviso.textContent = '';
    actualizar();
  });

  // ── Descarga masiva ───────────────────────────────────────────────────────

  const enlaceDe = (casilla) => casilla.closest('tr').querySelector('a[data-informe]');

  let jszip = null;
  function cargarJsZip() {
    if (window.JSZip) return Promise.resolve(window.JSZip);
    if (!jszip) {
      jszip = new Promise((listo, fallo) => {
        const s = document.createElement('script');
        s.src = JSZIP;
        s.onload = () => listo(window.JSZip);
        s.onerror = () => { jszip = null; s.remove(); fallo(new Error('sin JSZip')); };
        document.head.append(s);
      });
    }
    return jszip;
  }

  function sinRepetir(nombre, usados) {
    const punto = nombre.lastIndexOf('.');
    const base = punto > 0 ? nombre.slice(0, punto) : nombre;
    const extension = punto > 0 ? nombre.slice(punto) : '';
    let libre = nombre;
    for (let n = 2; usados.has(libre.toLowerCase()); n++) libre = base + '_' + n + extension;
    usados.add(libre.toLowerCase());
    return libre;
  }

  async function descargar() {
    const enlaces = marcadas().map(enlaceDe);
    if (!enlaces.length || descarga) return;
    const control = new AbortController();
    descarga = control;
    actualizar();
    const faltaron = [];
    try {
      if (enlaces.length === 1) {
        aviso.textContent = 'Preparando el informe…';
        try {
          const uno = await bajarPdf(enlaces[0].dataset.informe, control.signal);
          guardar(uno.blob, uno.nombre);
          aviso.textContent = 'Informe descargado.';
        } catch (e) {
          if (control.signal.aborted) throw e;
          aviso.textContent = 'No se pudo descargar: ' + enlaces[0].dataset.titulo + '.';
        }
        return;
      }
      aviso.textContent = 'Preparando…';
      const Zip = await cargarJsZip();
      const zip = new Zip();
      const usados = new Set();
      let listos = 0;
      // De a uno: cada PDF se genera en el servidor.
      for (let i = 0; i < enlaces.length; i++) {
        if (control.signal.aborted) throw new Error('cancelada');
        aviso.textContent = 'Preparando ' + (i + 1) + ' de ' + enlaces.length;
        try {
          const pdf = await bajarPdf(enlaces[i].dataset.informe, control.signal);
          // Con data-carpeta (correctivos aprobados) va en esa carpeta; el nombre no se repite en ella.
          const carpeta = enlaces[i].dataset.carpeta;
          const ruta = carpeta ? carpeta + '/' + pdf.nombre : pdf.nombre;
          zip.file(sinRepetir(ruta, usados), pdf.blob, { compression: 'STORE' });
          listos++;
        } catch (e) {
          if (control.signal.aborted) throw e;
          faltaron.push(enlaces[i].dataset.titulo);
        }
      }
      if (!listos) {
        aviso.textContent = 'No se pudo descargar ningún informe. Recarga la página e intenta de nuevo.';
        return;
      }
      const contenido = await zip.generateAsync({ type: 'blob', compression: 'STORE' });
      if (control.signal.aborted) throw new Error('cancelada');
      const hoy = new Date();
      const fecha = [hoy.getFullYear(), hoy.getMonth() + 1, hoy.getDate()]
        .map((v) => String(v).padStart(2, '0')).join('');
      guardar(contenido, 'informes_sigma_' + fecha + '.zip');
      aviso.textContent = faltaron.length
        ? 'Se descargaron ' + listos + ' de ' + enlaces.length + '. Faltaron: ' + faltaron.join('; ') + '.'
        : 'Se descargaron ' + plural(listos) + '.';
    } catch (e) {
      aviso.textContent = control.signal.aborted
        ? 'Descarga cancelada.'
        : 'No se pudo preparar la descarga. Revisa la conexión e intenta de nuevo.';
    } finally {
      descarga = null;
      actualizar();
    }
  }

  porId('sel-descargar').addEventListener('click', descargar);
  porId('sel-cancelar').addEventListener('click', () => { if (descarga) descarga.abort(); });

  // ── Firma ─────────────────────────────────────────────────────────────────

  const modalFirmarEl = porId('modal-firmar');
  const modalFirmar = bootstrap.Modal.getOrCreateInstance(modalFirmarEl);
  const formulario = porId('form-firmar');
  const enviar = porId('firmar-enviar');

  function pedirFirma(valores) {
    porId('firmar-ocultos').replaceChildren(...valores.map((valor) => {
      const campo = document.createElement('input');
      campo.type = 'hidden';
      campo.name = 'informe';
      campo.value = valor;
      return campo;
    }));
    porId('firmar-cuantos').textContent = plural(valores.length);
    porId('firmar-next').value = location.pathname + location.search + '#historial';
    enviar.disabled = false;
    modalFirmar.show();
  }

  porId('sel-firmar').addEventListener('click', () => {
    const valores = firmables().map((c) => c.value);
    if (!valores.length) return;
    if (valores.length > MAXIMO_FIRMA) {
      aviso.textContent = 'Puedes firmar máximo ' + MAXIMO_FIRMA + ' informes por vez. Tienes ' + valores.length +
        ' para firmar: quita algunos de la selección.';
      return;
    }
    pedirFirma(valores);
  });

  botonFirmar.addEventListener('click', () => {
    if (!vista) return;
    const valor = vista.enlace.dataset.valor;
    // Bootstrap no apila modales: primero se cierra la vista previa.
    modalEl.addEventListener('hidden.bs.modal', () => pedirFirma([valor]), { once: true });
    modal.hide();
  });

  modalFirmarEl.addEventListener('shown.bs.modal', () => porId('firmar-clave').focus());
  modalFirmarEl.addEventListener('hidden.bs.modal', () => { porId('firmar-clave').value = ''; });
  formulario.addEventListener('submit', () => { enviar.disabled = true; });

  // Al volver con «atrás», el navegador puede conservar casillas marcadas.
  window.addEventListener('pageshow', () => { enviar.disabled = false; actualizar(); });
  actualizar();
})();
