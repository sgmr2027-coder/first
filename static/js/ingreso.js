/* Ingreso a SIGMA: al validar usuario y clave, un manómetro arranca (la aguja
   sube, pasa un poco y se asienta en la franja verde) con sonido de arranque
   de compresor y un clic de confirmación. El sonido se puede silenciar y el
   navegador lo recuerda. Sin JavaScript el formulario funciona igual. */
(function () {
  'use strict';
  var form = document.getElementById('form-ingreso');
  if (!form || !window.fetch) return;
  var CLAVE = 'sigma-sonido';
  var boton = document.getElementById('sonido-ingreso');
  var reducido = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function sonidoActivo() { try { return localStorage.getItem(CLAVE) !== '0'; } catch (e) { return true; } }
  function pintarBoton() {
    if (!boton) return;
    var on = sonidoActivo();
    boton.setAttribute('aria-pressed', on ? 'false' : 'true');
    boton.setAttribute('aria-label', on ? 'Silenciar sonido de ingreso' : 'Activar sonido de ingreso');
    boton.title = on ? 'Sonido de ingreso activado' : 'Sonido de ingreso silenciado';
    boton.querySelector('i').className = 'bi ' + (on ? 'bi-volume-up' : 'bi-volume-mute');
  }
  if (boton) {
    pintarBoton();
    boton.addEventListener('click', function () {
      try { localStorage.setItem(CLAVE, sonidoActivo() ? '0' : '1'); } catch (e) {}
      pintarBoton();
    });
  }

  /* ── Sonido (sintetizado, sin archivos) ─────────────────────────────── */
  // El motor empieza con el clic (mientras se verifica la clave) y sube de
  // vueltas al confirmar el ingreso; si la clave es incorrecta se apaga.
  function crearSonido(ctx) {
    var t = ctx.currentTime + 0.01;
    var salida = ctx.createGain();
    salida.gain.value = 0.9;
    salida.connect(ctx.destination);
    var filtro = ctx.createBiquadFilter();
    filtro.type = 'lowpass';
    filtro.frequency.setValueAtTime(260, t);
    filtro.frequency.exponentialRampToValueAtTime(700, t + 0.6);
    var motor = ctx.createGain();
    motor.gain.setValueAtTime(0.0001, t);
    motor.gain.exponentialRampToValueAtTime(0.08, t + 0.2);
    filtro.connect(motor).connect(salida);
    var osciladores = [0, 7].map(function (desafino) {
      var o = ctx.createOscillator();
      o.type = 'sawtooth';
      o.detune.value = desafino;
      o.frequency.setValueAtTime(38, t);
      o.frequency.exponentialRampToValueAtTime(72, t + 0.6);
      o.connect(filtro);
      o.start(t);
      return o;
    });
    function apagar(en, duracion) {
      motor.gain.cancelScheduledValues(en);
      motor.gain.setValueAtTime(Math.max(motor.gain.value, 0.0001), en);
      motor.gain.exponentialRampToValueAtTime(0.0001, en + duracion);
      osciladores.forEach(function (o) { o.stop(en + duracion + 0.05); });
    }
    return {
      confirmar: function () {
        var a = ctx.currentTime;
        osciladores.forEach(function (o) {
          o.frequency.cancelScheduledValues(a);
          o.frequency.setValueAtTime(o.frequency.value, a);
          o.frequency.exponentialRampToValueAtTime(118, a + 0.35);
        });
        filtro.frequency.cancelScheduledValues(a);
        filtro.frequency.setValueAtTime(filtro.frequency.value, a);
        filtro.frequency.exponentialRampToValueAtTime(1500, a + 0.35);
        apagar(a + 0.32, 0.25);
        // Clic mecánico cuando la aguja se asienta.
        var n = Math.floor(ctx.sampleRate * 0.04);
        var buffer = ctx.createBuffer(1, n, ctx.sampleRate);
        var datos = buffer.getChannelData(0);
        for (var i = 0; i < n; i++) datos[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, 4);
        var ruido = ctx.createBufferSource();
        ruido.buffer = buffer;
        var banda = ctx.createBiquadFilter();
        banda.type = 'bandpass'; banda.frequency.value = 2600; banda.Q.value = 1.2;
        var clic = ctx.createGain(); clic.gain.value = 0.55;
        ruido.connect(banda).connect(clic).connect(salida);
        ruido.start(a + 0.36);
        // Confirmación: dos notas limpias, sistema en línea.
        [[880, 0.42, 0.12], [1318.5, 0.54, 0.3]].forEach(function (nota) {
          var o = ctx.createOscillator(), g = ctx.createGain();
          o.type = 'sine'; o.frequency.value = nota[0];
          g.gain.setValueAtTime(0.0001, a + nota[1]);
          g.gain.exponentialRampToValueAtTime(0.07, a + nota[1] + 0.015);
          g.gain.exponentialRampToValueAtTime(0.0001, a + nota[1] + nota[2]);
          o.connect(g).connect(salida);
          o.start(a + nota[1]); o.stop(a + nota[1] + nota[2] + 0.05);
        });
      },
      cancelar: function () { apagar(ctx.currentTime, 0.2); },
    };
  }

  /* ── Manómetro ──────────────────────────────────────────────────────── */
  function punto(angulo, r) {
    var a = angulo * Math.PI / 180;
    return [100 + r * Math.sin(a), 100 - r * Math.cos(a)];
  }
  function arco(desde, hasta, r) {
    var p = punto(desde, r), q = punto(hasta, r);
    return 'M' + p[0].toFixed(2) + ' ' + p[1].toFixed(2) + ' A' + r + ' ' + r + ' 0 ' +
      (hasta - desde > 180 ? 1 : 0) + ' 1 ' + q[0].toFixed(2) + ' ' + q[1].toFixed(2);
  }
  function manometro() {
    var marcas = '';
    for (var k = 0; k <= 24; k++) {
      var ang = -120 + k * 10, larga = k % 4 === 0;
      var a = punto(ang, 78), b = punto(ang, larga ? 66 : 71);
      marcas += '<line x1="' + a[0].toFixed(2) + '" y1="' + a[1].toFixed(2) + '" x2="' + b[0].toFixed(2) +
        '" y2="' + b[1].toFixed(2) + '" class="' + (larga ? 'larga' : '') + '"/>';
    }
    return '<svg viewBox="0 0 200 170" class="arranque-manometro" aria-hidden="true">' +
      '<path d="' + arco(-120, 120, 86) + '" class="pista"/>' +
      '<path d="' + arco(-120, -60, 86) + '" class="zona-rojo"/>' +
      '<path d="' + arco(40, 110, 86) + '" class="zona-verde"/>' +
      '<g class="marcas">' + marcas + '</g>' +
      '<g class="aguja"><path d="M100 104 L97.6 100 L100 30 L102.4 100 Z"/></g>' +
      '<circle cx="100" cy="100" r="7" class="eje"/><circle cx="100" cy="100" r="2.4" class="eje-centro"/>' +
      '</svg>';
  }
  function mostrar() {
    var capa = document.createElement('div');
    capa.className = 'arranque' + (reducido ? ' sin-movimiento' : '');
    capa.setAttribute('role', 'status');
    capa.innerHTML = manometro() +
      '<p class="arranque-nombre">SIGMA</p><p class="arranque-estado">Verificando…</p>';
    // Empieza recortada al tamaño del panel oscuro del ingreso y se expande.
    capa.style.clipPath = recortePanel();
    document.body.appendChild(capa);
    void capa.offsetWidth;
    capa.classList.add('activo');
    return capa;
  }
  function recortePanel() {
    var panel = document.querySelector('.ingreso-plano');
    if (!panel || reducido) return 'inset(0 0 0 0)';
    var r = panel.getBoundingClientRect();
    return 'inset(' + Math.max(r.top, 0) + 'px ' + Math.max(innerWidth - r.right, 0) + 'px ' +
      Math.max(innerHeight - r.bottom, 0) + 'px ' + Math.max(r.left, 0) + 'px)';
  }
  // Pasa a la animación siguiente partiendo de donde esté la aguja (sin saltos).
  function moverAguja(capa, clase) {
    var aguja = capa.querySelector('.aguja');
    aguja.style.transform = getComputedStyle(aguja).transform;
    capa.classList.remove('verificando');
    void aguja.offsetWidth;
    capa.classList.add(clase);
  }

  /* ── Envío ──────────────────────────────────────────────────────────── */
  var enviando = false;
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    if (enviando) return;
    enviando = true;
    form.querySelector('[type=submit]').disabled = true;
    // Arranca ya, mientras el servidor verifica la clave (eso toma un momento).
    var sonido = null;
    if (sonidoActivo()) {
      try {
        var ctx = new (window.AudioContext || window.webkitAudioContext)();
        ctx.resume();
        sonido = crearSonido(ctx);
      } catch (e) { sonido = null; }
    }
    var capa = mostrar();
    capa.classList.add('verificando');
    fetch(form.action, {
      method: 'POST', body: new FormData(form), credentials: 'same-origin',
      headers: { 'X-Sigma-Ingreso': '1' },
    }).then(function (r) {
      var tipo = r.headers.get('Content-Type') || '';
      if (r.ok && tipo.indexOf('application/json') === 0) {
        return r.json().then(function (d) {
          moverAguja(capa, 'listo');
          capa.querySelector('.arranque-estado').textContent = 'Sistema en línea';
          if (sonido) sonido.confirmar();
          setTimeout(function () { window.location.assign(d.url); }, reducido ? 350 : 850);
        });
      }
      // Usuario o clave incorrectos (u otro error): la aguja cae y se muestra el error.
      return r.text().then(function (html) {
        if (sonido) sonido.cancelar();
        moverAguja(capa, 'falla');
        // El manómetro vuelve a ser el panel y se muestra el error.
        capa.classList.add('cerrando');
        capa.style.clipPath = recortePanel();
        capa.classList.remove('activo');
        setTimeout(function () { document.open(); document.write(html); document.close(); }, reducido ? 0 : 320);
      });
    }).catch(function () {
      // Sin red o error inesperado: envío normal del formulario.
      HTMLFormElement.prototype.submit.call(form);
    });
  });
})();
