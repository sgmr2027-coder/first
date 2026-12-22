/* Fotos de la intervención: cada una se reduce en el teléfono y se sube de inmediato. */
(function () {
  'use strict';

  const raiz = document.querySelector('.fotos');
  if (!raiz) return;

  const LADO = 1600;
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
    seccion.querySelector('.fotos-agregar').hidden = items.length >= maximo;
  }

  function mensaje(seccion, texto) {
    const p = seccion.querySelector('.fotos-mensaje');
    p.textContent = texto;
    p.hidden = !texto;
  }

  function comprimir(archivo) {
    return new Promise(function (resolver) {
      const url = URL.createObjectURL(archivo);
      const img = new Image();
      const terminar = function (resultado) {
        URL.revokeObjectURL(url);
        resolver(resultado);
      };
      img.onerror = function () { terminar(archivo); };
      img.onload = function () {
        try {
          const escala = Math.min(1, LADO / Math.max(img.naturalWidth, img.naturalHeight));
          const lienzo = document.createElement('canvas');
          lienzo.width = Math.max(1, Math.round(img.naturalWidth * escala));
          lienzo.height = Math.max(1, Math.round(img.naturalHeight * escala));
          const ctx = lienzo.getContext('2d');
          ctx.fillStyle = '#fff';
          ctx.fillRect(0, 0, lienzo.width, lienzo.height);
          ctx.drawImage(img, 0, 0, lienzo.width, lienzo.height);
          lienzo.toBlob(function (blob) { terminar(blob || archivo); }, 'image/jpeg', 0.8);
        } catch (e) {
          terminar(archivo);
        }
      };
      img.src = url;
    });
  }

  async function enviar(url, cuerpo) {
    let respuesta;
    try {
      respuesta = await fetch(url, {
        method: 'POST',
        body: cuerpo,
        headers: { 'X-CSRFToken': raiz.dataset.csrf },
        credentials: 'same-origin',
      });
    } catch (e) {
      throw new Error('Sin conexión. Revisa la señal.');
    }
    let datos = null;
    try { datos = await respuesta.json(); } catch (e) { /* no era JSON */ }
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
      if (!confirm('¿Quitar esta foto?')) return;
      try {
        await enviar(item.dataset.eliminar, new FormData());
      } catch (error) {
        mensaje(seccion, error.message);
        return;
      }
    }
    item.remove();
    actualizar(seccion);
  }

  raiz.querySelectorAll('.fotos-seccion').forEach(function (seccion) {
    const entrada = seccion.querySelector('input[type="file"]');
    const lista = seccion.querySelector('.fotos-lista');

    seccion.querySelector('.fotos-agregar').addEventListener('click', function () { entrada.click(); });

    entrada.addEventListener('change', function () {
      const maximo = Number(seccion.dataset.maximo);
      const libres = maximo - lista.querySelectorAll('.foto-item').length;
      const archivos = Array.from(entrada.files);
      entrada.value = '';  // permite volver a elegir la misma foto
      mensaje(seccion, archivos.length > libres ? 'Esta sección admite máximo ' + maximo + ' fotos.' : '');
      archivos.slice(0, Math.max(0, libres)).forEach(function (archivo) {
        const item = crear('li', 'foto-item');
        lista.appendChild(item);
        subir(seccion, item, archivo);
      });
      confirmado = false;
      actualizar(seccion);
    });

    lista.addEventListener('click', function (event) {
      const boton = event.target.closest('.foto-quitar');
      if (boton) quitar(seccion, boton.closest('.foto-item'));
    });
  });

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
    if (!confirmado && raiz.querySelector('.foto-item.con-error')) {
      if (confirm('Hay fotos que no se subieron. ¿Continuar sin ellas?')) confirmado = true;
      else detener();
    }
  }, true);
})();
