/* Fotos de la intervención: cada una se reduce en el teléfono y se sube de inmediato. */
(function () {
  'use strict';

  const raiz = document.querySelector('.fotos');
  if (!raiz) return;

  const LADO = 1600;
  const PESO_MAXIMO = 12 * 1024 * 1024;  // el mismo límite del servidor
  const ESPERA_RED = 60000;
  const SESION = 'Tu sesión venció. Recarga la página, inicia sesión y vuelve a agregar la foto.';
  const faltanServidor = raiz.querySelector('.fotos-faltan');
  let ultimaApertura = 0;   // evita abrir dos veces con un doble toque
  const aviso = raiz.querySelector('.fotos-aviso');
  let enCurso = 0;          // subidas pendientes
  let confirmado = false;   // ya aceptó seguir sin las fotos con error
  let cola = Promise.resolve();  // de a una: no agota la memoria del teléfono

  function crear(etiqueta, clase, texto) {
    const el = document.createElement(etiqueta);
    if (clase) el.className = clase;
    if (texto) el.textContent = texto;
    return el;
  }

  function actualizar(seccion) {
    const maximo = Number(seccion.dataset.maximo);
    const items = seccion.querySelectorAll('.foto-item');
    const subidas = seccion.querySelectorAll('.foto-item[data-eliminar]').length;
    seccion.querySelector('.fotos-contador').textContent = subidas + ' de ' + maximo;
    seccion.querySelector('.fotos-botones').hidden = items.length >= maximo;
    if ('falta' in seccion.dataset && subidas) {
      delete seccion.dataset.falta;
      mensaje(seccion, '');
    }
    if (faltanServidor && !sinFoto().length) faltanServidor.hidden = true;
  }

  function sinFoto() {
    return Array.from(raiz.querySelectorAll('.fotos-seccion[data-obligatoria]')).filter(function (s) {
      return !s.querySelector('.foto-item[data-eliminar]');
    });
  }

  function mensaje(seccion, texto) {
    const p = seccion.querySelector('.fotos-mensaje');
    p.textContent = texto;
    p.hidden = !texto;
  }

  function leerImagen(url) {
    return new Promise(function (resolver, rechazar) {
      const img = new Image();
      img.onload = function () { if (img.naturalWidth) resolver(img); else rechazar(new Error()); };
      img.onerror = function () { rechazar(new Error()); };
      img.src = url;
    });
  }

  // La reduce en el teléfono y respeta la orientación. Si no se puede, va la original (el servidor reduce).
  async function comprimir(archivo) {
    if (!archivo.size) throw new Error('La foto llegó vacía. Vuelve a tomarla o elige otra.');
    const url = URL.createObjectURL(archivo);
    let mapa = null;
    try {
      const img = await leerImagen(url);
      const reduccion = Math.min(1, LADO / Math.max(img.naturalWidth, img.naturalHeight));
      let fuente = img;
      if (reduccion < 1 && window.createImageBitmap) {
        try {  // decodifica ya reducida: menos memoria con fotos muy grandes
          mapa = await createImageBitmap(archivo, {
            imageOrientation: 'from-image', resizeQuality: 'high',
            resizeWidth: Math.max(1, Math.round(img.naturalWidth * reduccion)),
          });
          // Si el navegador no aplicó la orientación, la foto saldría girada o deformada: se usa la normal.
          const proporcion = (mapa.width / mapa.height) / (img.naturalWidth / img.naturalHeight);
          if (Math.abs(proporcion - 1) < 0.02) fuente = mapa;
        } catch (e) { /* navegador sin esas opciones */ }
      }
      const escala = Math.min(1, LADO / Math.max(fuente.width, fuente.height));
      const lienzo = document.createElement('canvas');
      lienzo.width = Math.max(1, Math.round(fuente.width * escala));
      lienzo.height = Math.max(1, Math.round(fuente.height * escala));
      const ctx = lienzo.getContext('2d');
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, lienzo.width, lienzo.height);
      ctx.drawImage(fuente, 0, 0, lienzo.width, lienzo.height);
      const blob = await new Promise(function (resolver) { lienzo.toBlob(resolver, 'image/jpeg', 0.8); });
      lienzo.width = lienzo.height = 0;
      if (!blob) throw new Error();
      return blob;
    } catch (e) {
      const admitida = /^image\/(p?jpe?g|png|webp)$/.test(archivo.type) ||
        (!archivo.type && /\.(jpe?g|png|webp)$/i.test(archivo.name));
      if (admitida && archivo.size <= PESO_MAXIMO) return archivo;
      throw new Error('No se pudo leer esta imagen (puede ser HEIC). Usa «Tomar foto» o elige una JPG o PNG.');
    } finally {
      if (mapa) mapa.close();
      URL.revokeObjectURL(url);
    }
  }

  async function enviar(url, cuerpo) {
    const control = window.AbortController ? new AbortController() : null;
    const reloj = control && setTimeout(function () { control.abort(); }, ESPERA_RED);
    let respuesta;
    let datos = null;
    try {
      respuesta = await fetch(url, {
        method: 'POST',
        body: cuerpo,
        headers: { 'X-CSRFToken': raiz.dataset.csrf },
        credentials: 'same-origin',
        signal: control ? control.signal : undefined,
      });
      try { datos = await respuesta.json(); } catch (e) { if (control && control.signal.aborted) throw e; }
    } catch (e) {
      throw new Error(control && control.signal.aborted
        ? 'La conexión tardó demasiado. Revisa la señal e inténtalo de nuevo.'
        : 'Sin conexión. Revisa la señal.');
    } finally {
      clearTimeout(reloj);
    }
    // Sin sesión, Django redirige al inicio de sesión (o rechaza el token con un 403 sin JSON).
    if (respuesta.redirected || respuesta.status === 401 || (respuesta.status === 403 && !datos)) {
      throw new Error(SESION);
    }
    if (!respuesta.ok || !datos || !datos.ok) {
      throw new Error((datos && datos.error) || 'No se pudo completar. Recarga la página e intenta de nuevo.');
    }
    return datos;
  }

  function botonQuitar() {
    const boton = crear('button', 'foto-quitar', '×');
    boton.type = 'button';
    boton.setAttribute('aria-label', 'Quitar foto');
    return boton;
  }

  function subir(seccion, item, archivo) {
    enCurso += 1;
    item.classList.remove('con-error');
    item.replaceChildren(crear('span', 'foto-estado', 'Subiendo…'));
    cola = cola.then(async function () {
      try {
        const blob = await comprimir(archivo);
        const cuerpo = new FormData();
        cuerpo.append('momento', seccion.dataset.momento);
        cuerpo.append('foto', blob, 'foto.jpg');
        const datos = await enviar(raiz.dataset.url, cuerpo);
        const img = crear('img');
        img.src = datos.url;
        img.alt = seccion.querySelector('h3').textContent;
        item.dataset.eliminar = datos.url_eliminar;
        item.replaceChildren(img, botonQuitar());
      } catch (error) {
        const reintentar = crear('button', 'foto-reintentar', 'Reintentar');
        reintentar.type = 'button';
        reintentar.addEventListener('click', function (event) {
          event.stopPropagation();
          confirmado = false;
          subir(seccion, item, archivo);
        });
        item.classList.add('con-error');
        item.replaceChildren(crear('span', 'foto-estado', error.message), reintentar, botonQuitar());
      } finally {
        enCurso -= 1;
        if (!enCurso) aviso.hidden = true;
        actualizar(seccion);
      }
    });
  }

  async function quitar(seccion, item) {
    mensaje(seccion, '');
    if (item.dataset.eliminar) {
      if (item.dataset.quitando || !confirm('¿Quitar esta foto?')) return;
      item.dataset.quitando = '1';
      try {
        await enviar(item.dataset.eliminar, new FormData());
      } catch (error) {
        delete item.dataset.quitando;
        mensaje(seccion, error.message);
        return;
      }
    }
    item.remove();
    actualizar(seccion);
  }

  // Borrador de lo escrito: Android puede cerrar la pestaña mientras la cámara está abierta.
  // Guarda por campo [valor que puso el servidor, valor escrito] y solo restaura si el primero no cambió.
  const formulario = raiz.closest('form');
  const clave = 'sigma-borrador:' + location.pathname + '|' + raiz.dataset.url;
  let base = null;

  function campos() {
    const cuenta = {};
    return Array.from(formulario.elements).filter(function (el) {
      return el.name && el.name !== 'csrfmiddlewaretoken' && !/^(hidden|file|password|submit|button|reset)$/.test(el.type);
    }).map(function (el) {
      cuenta[el.name] = (cuenta[el.name] || 0) + 1;
      return [el.name + '#' + cuenta[el.name], el];
    });
  }

  function marcable(el) { return el.type === 'checkbox' || el.type === 'radio'; }
  function valor(el) { return marcable(el) ? el.checked : el.value; }

  function guardarBorrador() {
    if (!base) return;
    const cambios = {};
    campos().forEach(function (par) {
      const k = par[0], v = valor(par[1]);
      if (k in base && v !== base[k]) cambios[k] = [base[k], v];
    });
    try {
      if (Object.keys(cambios).length) sessionStorage.setItem(clave, JSON.stringify(cambios));
      else sessionStorage.removeItem(clave);
    } catch (e) { /* modo privado o sin espacio */ }
  }

  function iniciarBorrador() {
    if (!formulario) return;
    base = {};
    campos().forEach(function (par) { base[par[0]] = valor(par[1]); });
    let borrador = null;
    try {
      const navegacion = performance.getEntriesByType('navigation')[0];
      // Respuesta recién enviada por el servidor: lo que muestra manda sobre el borrador.
      if (raiz.hasAttribute('data-procesado') && (!navegacion || navegacion.type === 'navigate')) {
        sessionStorage.removeItem(clave);
      } else {
        borrador = JSON.parse(sessionStorage.getItem(clave));
      }
    } catch (e) { /* sin borrador */ }
    if (borrador) {
      campos().forEach(function (par) {
        const dato = borrador[par[0]], el = par[1];
        if (!dato || dato[0] !== valor(el)) return;
        if (marcable(el)) el.checked = dato[1];
        else el.value = dato[1];
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        const bloque = el.closest('details');
        if (bloque) bloque.open = true;
      });
    }
    formulario.addEventListener('input', guardarBorrador);
    formulario.addEventListener('change', guardarBorrador);
    window.addEventListener('pagehide', guardarBorrador);
    guardarBorrador();
  }

  // Cuando ya corrieron los scripts de la página (progreso, acordeones).
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciarBorrador);
  else iniciarBorrador();

  raiz.querySelectorAll('.fotos-seccion').forEach(function (seccion) {
    const lista = seccion.querySelector('.fotos-lista');

    ['camara', 'galeria'].forEach(function (origen) {
      const entrada = seccion.querySelector('.entrada-' + origen);

      seccion.querySelector('.fotos-' + origen).addEventListener('click', function () {
        if (Date.now() - ultimaApertura < 800) return;
        ultimaApertura = Date.now();
        guardarBorrador();
        entrada.click();
      });

      entrada.addEventListener('change', function () {
        const archivos = Array.from(entrada.files);
        entrada.value = '';  // permite volver a elegir la misma foto
        if (!archivos.length) return;  // canceló
        const maximo = Number(seccion.dataset.maximo);
        const libres = maximo - lista.querySelectorAll('.foto-item').length;
        mensaje(seccion, archivos.length > libres ? 'Esta sección admite máximo ' + maximo + ' fotos.' : '');
        archivos.slice(0, Math.max(0, libres)).forEach(function (archivo) {
          const item = crear('li', 'foto-item');
          lista.appendChild(item);
          subir(seccion, item, archivo);
        });
        confirmado = false;
        actualizar(seccion);
      });
    });

    lista.addEventListener('click', function (event) {
      const boton = event.target.closest('.foto-quitar');
      if (boton) quitar(seccion, boton.closest('.foto-item'));
    });
  });

  // El servidor no cerró por falta de fotos: lleva a la persona hasta el aviso.
  if (faltanServidor) {
    window.addEventListener('load', function () {
      setTimeout(function () { faltanServidor.scrollIntoView({ block: 'center', behavior: 'instant' }); }, 100);
    });
  }

  // En captura sobre document: corre antes que las validaciones propias de cada formulario.
  document.addEventListener('submit', function (event) {
    if (!event.target.hasAttribute('data-esperar-fotos')) return;
    const detener = function () {
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    if (enCurso) {
      detener();
      aviso.textContent = 'Espera a que terminen de subir las fotos y vuelve a enviar.';
      aviso.hidden = false;
      aviso.scrollIntoView({ block: 'center', behavior: 'smooth' });
      return;
    }
    if (event.target.hasAttribute('data-exigir-fotos')) {
      const faltan = sinFoto();
      faltan.forEach(function (seccion) {
        seccion.dataset.falta = '';
        mensaje(seccion, 'Falta la foto. Agrégala para cerrar el informe.');
      });
      if (faltan.length) {
        detener();
        faltan[0].scrollIntoView({ block: 'center', behavior: 'smooth' });
        return;
      }
    }
    if (!confirmado && raiz.querySelector('.foto-item.con-error')) {
      if (confirm('Hay fotos que no se subieron. ¿Continuar sin ellas?')) confirmado = true;
      else detener();
    }
  }, true);
})();
