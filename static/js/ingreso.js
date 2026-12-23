/* Ingreso a SIGMA: al validar usuario y clave arranca un compresor de tornillo
   estrella-delta mientras una pinza multímetro mide el amperaje (290 A en
   estrella, corte, pico en delta y 148 A nominales), con sonido de contactor,
   motor y flujo de refrigerante. El sonido se puede silenciar y el navegador lo
   recuerda. Sin JavaScript el formulario funciona igual.
   La página de inicio se descarga mientras dura la animación (cabecera
   X-Sigma-Precarga, ver users/middleware.py); el pitido y «Sistema en línea»
   salen cuando ya está lista y se entra casi enseguida. */
(function () {
  'use strict';
  var form = document.getElementById('form-ingreso');

  /* ── Ver la contraseña solo mientras se mantiene presionado el ojo ──── */
  var ojo = document.getElementById('ver-clave');
  var clave = document.getElementById('id_password');
  if (ojo && clave) {
    var ver = function (si) {
      clave.type = si ? 'text' : 'password';
      ojo.classList.toggle('viendo', si);
      ojo.querySelector('i').className = 'bi ' + (si ? 'bi-eye-slash' : 'bi-eye');
    };
    var ocultar = function () { ver(false); };
    ojo.hidden = false;
    ojo.addEventListener('pointerdown', function (ev) {
      if (ev.button) return;  // solo el botón principal o el dedo
      ver(true);
    });
    // Sin esto el campo pierde el foco y en el celular se cierra el teclado.
    ojo.addEventListener('mousedown', function (ev) { ev.preventDefault(); });
    ojo.addEventListener('contextmenu', function (ev) { ev.preventDefault(); });
    ['pointerup', 'pointercancel', 'blur'].forEach(function (e) { window.addEventListener(e, ocultar); });
    ojo.addEventListener('pointerleave', ocultar);
    // Con teclado: se ve mientras se sostiene Espacio o Enter.
    ojo.addEventListener('keydown', function (ev) {
      if (ev.key === ' ' || ev.key === 'Enter') { ev.preventDefault(); ver(true); }
    });
    ojo.addEventListener('keyup', ocultar);
    ojo.addEventListener('blur', ocultar);
    document.addEventListener('visibilitychange', ocultar);
    if (form) form.addEventListener('submit', ocultar);
  }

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

  /* ── Modelo del arranque (único: de aquí salen sonido, dibujo y curva) ─ */
  // t en segundos desde el envío; tr = instante en que empieza la transición
  // a delta (null mientras se sigue en estrella).
  var NOMINAL = 148, PICO_ESTRELLA = 290, FINAL_ESTRELLA = 96, PICO_DELTA = 385;
  var MINIMO_ESTRELLA = 0.65, CORTE = 0.07, SUBIDA_DELTA = 0.04, ASIENTA = 0.45;
  // Tiempos del cierre: tope de la precarga, mínimo en movimiento reducido y
  // lo que se deja sonar el pitido antes de navegar.
  var TOPE_PRECARGA = 6, MINIMO_REDUCIDO = 0.35, SALIDA = 0.12;

  function suave(x) { x = Math.min(Math.max(x, 0), 1); return x * x * (3 - 2 * x); }
  function corrienteEstrella(t) {
    if (t < 0.06) return PICO_ESTRELLA * Math.max(t, 0) / 0.06;
    return FINAL_ESTRELLA + (PICO_ESTRELLA - FINAL_ESTRELLA) * Math.exp(-(t - 0.06) / 0.28) +
      1.5 * Math.sin(t * 13) * suave((t - 0.9) / 0.4);
  }
  function corriente(t, tr) {
    if (tr === null || t < tr) return corrienteEstrella(t);
    var v = t - tr - CORTE;
    if (v < 0) return 0;
    if (v < SUBIDA_DELTA) return PICO_DELTA * v / SUBIDA_DELTA;
    return NOMINAL + (PICO_DELTA - NOMINAL) * Math.exp(-(v - SUBIDA_DELTA) / 0.13);
  }
  // Velocidad del rotor: 0 a 0,8 en estrella, cae un poco en el corte y llega a 1.
  function velocidad(t, tr) {
    if (tr === null || t < tr) return 0.8 * suave(t / 0.8);
    var v0 = 0.8 * suave(tr / 0.8), u = t - tr;
    if (u < CORTE) return v0 * (1 - 0.08 * u / CORTE);
    return 1 - (1 - v0 * 0.92) * Math.exp(-(u - CORTE) / 0.13);
  }

  /* ── Sonido (sintetizado, sin archivos) ─────────────────────────────── */
  // Solo depende del contexto recibido y programa todo con ctx.currentTime, así
  // puede renderizarse también en un OfflineAudioContext.
  function crearSonido(ctx) {
    var t0 = ctx.currentTime + 0.01;
    var limitador = ctx.createDynamicsCompressor();
    limitador.threshold.value = -12;
    limitador.knee.value = 6;
    limitador.ratio.value = 12;
    limitador.attack.value = 0.003;
    limitador.release.value = 0.15;
    limitador.connect(ctx.destination);
    var maestro = ctx.createGain();
    maestro.gain.value = 0.9;
    maestro.connect(limitador);

    var n = Math.floor(ctx.sampleRate);
    var ruidoBlanco = ctx.createBuffer(1, n, ctx.sampleRate);
    var datos = ruidoBlanco.getChannelData(0);
    for (var i = 0; i < n; i++) datos[i] = Math.random() * 2 - 1;

    var fuentes = [];
    function ganancia(destino, valor) {
      var g = ctx.createGain();
      g.gain.value = valor;
      g.connect(destino);
      return g;
    }
    function oscilador(tipo, frecuencia, destino, cuando) {
      var o = ctx.createOscillator();
      o.type = tipo;
      o.frequency.setValueAtTime(frecuencia, cuando);
      o.connect(destino);
      o.start(cuando);
      return o;
    }

    // Contactor: golpe grave más un chasquido de ruido.
    function clac(cuando, fuerza) {
      var g = ganancia(maestro, 0);
      g.gain.setValueAtTime(0.0001, cuando);
      g.gain.linearRampToValueAtTime(0.32 * fuerza, cuando + 0.003);
      g.gain.exponentialRampToValueAtTime(0.0001, cuando + 0.055);
      var o = oscilador('sine', 150, g, cuando);
      o.frequency.exponentialRampToValueAtTime(60, cuando + 0.05);
      o.stop(cuando + 0.07);
      var banda = ctx.createBiquadFilter();
      banda.type = 'bandpass'; banda.frequency.value = 1800; banda.Q.value = 1;
      var r = ganancia(maestro, 0);
      r.gain.setValueAtTime(0.0001, cuando);
      r.gain.linearRampToValueAtTime(0.42 * fuerza, cuando + 0.002);
      r.gain.exponentialRampToValueAtTime(0.0001, cuando + 0.026);
      banda.connect(r);
      var s = ctx.createBufferSource();
      s.buffer = ruidoBlanco;
      s.connect(banda);
      s.start(cuando);
      s.stop(cuando + 0.035);
    }

    // Zumbido del motor (120 y 240 Hz): la ganancia sigue a la corriente.
    var zumbido = ganancia(maestro, 0.0001);
    fuentes.push(oscilador('sine', 120, zumbido, t0));
    fuentes.push(oscilador('sine', 240, ganancia(zumbido, 0.5), t0));
    var K = 0.0003; // ganancia por amperio

    // Silbido del tornillo (frecuencia de lóbulos) con armónicos x2 y x3.
    var silbido = ganancia(maestro, 0.0001);
    var tonos = [[1, 1], [2, 0.5], [3, 0.28]].map(function (arm) {
      var o = oscilador('sine', 50 * arm[0], ganancia(silbido, arm[1]), t0);
      fuentes.push(o);
      return { o: o, x: arm[0] };
    });
    // Ligera oscilación de tono y volumen para que no suene sintético.
    var vaiven = ganancia(silbido.gain, 0.004);
    var desafino = ctx.createGain();
    desafino.gain.value = 11;
    var lfo = oscilador('sine', 6.5, vaiven, t0);
    lfo.connect(desafino);
    tonos.forEach(function (tn) { desafino.connect(tn.o.detune); });
    fuentes.push(lfo);
    var G_SILBIDO = 0.045;

    // Flujo de refrigerante: ruido en banda muy suave.
    var flujo = ganancia(maestro, 0.0001);
    var pasaAlto = ctx.createBiquadFilter();
    pasaAlto.type = 'highpass'; pasaAlto.frequency.value = 900;
    var pasaBajo = ctx.createBiquadFilter();
    pasaBajo.type = 'lowpass'; pasaBajo.frequency.value = 2500;
    pasaAlto.connect(pasaBajo).connect(flujo);
    var gas = ctx.createBufferSource();
    gas.buffer = ruidoBlanco;
    gas.loop = true;
    gas.connect(pasaAlto);
    gas.start(t0);
    fuentes.push(gas);
    var G_FLUJO = 0.03;

    function tono(v) { return 50 + 190 * v / 0.8; }

    // Arranque en estrella.
    clac(t0, 0.8);
    zumbido.gain.setValueAtTime(0.0001, t0);
    zumbido.gain.linearRampToValueAtTime(K * PICO_ESTRELLA, t0 + 0.06);
    zumbido.gain.setTargetAtTime(K * FINAL_ESTRELLA, t0 + 0.06, 0.28);
    [silbido, flujo].forEach(function (g) { g.gain.setValueAtTime(0.0001, t0); });
    tonos.forEach(function (tn) { tn.o.frequency.setValueAtTime(50 * tn.x, t0); });
    [0.2, 0.4, 0.6, 0.8].forEach(function (s) {
      var v = velocidad(s, null);
      silbido.gain.linearRampToValueAtTime(G_SILBIDO * v / 0.8, t0 + s);
      flujo.gain.linearRampToValueAtTime(G_FLUJO * v, t0 + s);
      tonos.forEach(function (tn) { tn.o.frequency.linearRampToValueAtTime(tono(v) * tn.x, t0 + s); });
    });

    // Parte de los valores que corresponden al instante a (cancelAndHoldAtTime
    // no existe en Firefox): se calculan con el mismo modelo.
    function fijar(a) {
      var e = Math.max(a - t0, 0), v = velocidad(e, null);
      function clavar(param, valor) {
        param.cancelScheduledValues(a);
        param.setValueAtTime(Math.max(valor, 0.0001), a);
      }
      clavar(zumbido.gain, K * corrienteEstrella(e));
      clavar(silbido.gain, G_SILBIDO * v / 0.8);
      clavar(flujo.gain, G_FLUJO * v);
      tonos.forEach(function (tn) { clavar(tn.o.frequency, tono(v) * tn.x); });
      return v;
    }
    function detener(cuando) {
      fuentes.forEach(function (f) { f.stop(cuando); });
    }
    function desvanecer(desde, hasta) {
      maestro.gain.setValueAtTime(0.9, desde);
      maestro.gain.linearRampToValueAtTime(0.0001, hasta);
      detener(hasta + 0.05);
    }
    function pitido(cuando) {
      var g = ganancia(maestro, 0);
      g.gain.setValueAtTime(0.0001, cuando);
      g.gain.linearRampToValueAtTime(0.06, cuando + 0.006);
      g.gain.setValueAtTime(0.06, cuando + 0.055);
      g.gain.linearRampToValueAtTime(0.0001, cuando + 0.07);
      var o = oscilador('sine', 2100, g, cuando);
      o.stop(cuando + 0.08);
    }

    return {
      // Se llama al empezar la transición a delta y deja el motor estable
      // hasta enLinea(). Con corto (movimiento reducido) solo cierra.
      confirmar: function (corto) {
        var a = ctx.currentTime;
        var v = fijar(a);
        if (corto) {
          clac(a, 0.8);
          return;
        }
        var cierre = a + CORTE, pico = cierre + SUBIDA_DELTA;
        clac(a, 0.8);
        clac(cierre, 1.2);
        zumbido.gain.linearRampToValueAtTime(0.0001, a + 0.012);
        zumbido.gain.setValueAtTime(0.0001, cierre);
        zumbido.gain.linearRampToValueAtTime(K * PICO_DELTA, pico);
        zumbido.gain.setTargetAtTime(K * NOMINAL, pico, 0.13);
        silbido.gain.linearRampToValueAtTime(G_SILBIDO * v / 0.8 * 0.7, cierre);
        silbido.gain.setTargetAtTime(G_SILBIDO, cierre, 0.13);
        flujo.gain.linearRampToValueAtTime(G_FLUJO * v * 0.8, cierre);
        flujo.gain.setTargetAtTime(G_FLUJO, cierre, 0.13);
        tonos.forEach(function (tn) {
          tn.o.frequency.linearRampToValueAtTime(tono(v) * 0.9 * tn.x, cierre);
          tn.o.frequency.setTargetAtTime(296 * tn.x, cierre, 0.13);
        });
      },
      // La página de inicio ya está lista: pitido y apagado.
      enLinea: function () {
        var a = ctx.currentTime;
        pitido(a + 0.005);
        desvanecer(a, a + 0.25);
      },
      cancelar: function () {
        var a = ctx.currentTime;
        var v = fijar(a);
        clac(a, 1);
        zumbido.gain.linearRampToValueAtTime(0.0001, a + 0.02);
        silbido.gain.linearRampToValueAtTime(0.0001, a + 0.3);
        flujo.gain.linearRampToValueAtTime(0.0001, a + 0.25);
        tonos.forEach(function (tn) {
          tn.o.frequency.exponentialRampToValueAtTime(tono(v) * 0.35 * tn.x, a + 0.3);
        });
        detener(a + 0.35);
      },
    };
  }

  /* ── Dibujo: compresor de tornillo, pinza multímetro y devanados ────── */
  var PASO = 28; // paso axial de los rotores
  function n1(x) { return x.toFixed(1); }
  function rect(x, y, w, h, clase, rx) {
    return '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '"' +
      (rx ? ' rx="' + rx + '"' : '') + ' class="' + clase + '"/>';
  }
  function circulo(x, y, r, clase) {
    return '<circle cx="' + x + '" cy="' + y + '" r="' + r + '" class="' + clase + '"/>';
  }
  function trazo(d, clase) { return '<path d="' + d + '" class="' + clase + '"/>'; }

  // Filete helicoidal visto de lado: banda entre dos curvas coseno. sentido 1
  // baja hacia la derecha (macho), -1 sube (hembra).
  function filete(x0, cy, r, ancho, largo, sentido) {
    var ida = [], vuelta = [];
    for (var i = 0; i <= 12; i++) {
      var x = x0 + largo * i / 12, y = cy - sentido * r * Math.cos(Math.PI * i / 12);
      ida.push(n1(x) + ' ' + n1(y));
      vuelta.unshift(n1(x + ancho) + ' ' + n1(y));
    }
    return trazo('M' + ida.concat(vuelta).join(' L') + 'Z', 'filete');
  }
  function rotor(nombre, cy, r, ancho, sentido) {
    var x = 148, w = 96, filetes = '';
    for (var k = -3; k <= 4; k++) filetes += filete(x + k * PASO, cy, r, ancho, 22, sentido);
    return '<g class="rotor ' + nombre + '">' +
      '<clipPath id="clip-' + nombre + '"><rect x="' + x + '" y="' + (cy - r - 1) + '" width="' + w +
      '" height="' + (2 * r + 2) + '" rx="3"/></clipPath>' +
      rect(x - 8, cy - 5, w + 16, 10, 'eje') +
      '<g clip-path="url(#clip-' + nombre + ')">' +
      rect(x, cy - r + 4, w, 2 * r - 8, 'nucleo') +
      '<g class="giro">' + filetes + '</g>' +
      rect(x, cy - r + 5, w, 4, 'brillo') +
      rect(x, cy + r - 9, w, 10, 'sombra') +
      '</g>' +
      rect(x - 3, cy - r + 3, 3, 2 * r - 6, 'cara') + rect(x + w, cy - r + 3, 3, 2 * r - 6, 'cara') +
      '</g>';
  }
  function compresor() {
    var s = '';
    // Base y patas
    s += rect(14, 228, 256, 7, 'pieza', 1.5);
    s += trazo('M34 208 L58 208 L62 228 L30 228Z', 'pieza') + trazo('M214 212 L240 212 L246 228 L208 228Z', 'pieza');
    // Succión (arriba) y descarga (extremo), con bridas
    s += rect(150, 90, 22, 22, 'tubo') + rect(143, 85, 36, 7, 'pieza', 1.5);
    s += rect(258, 153, 22, 22, 'tubo') + rect(278, 145, 7, 38, 'pieza', 1.5);
    // Motor: tapa, cilindro con aletas y caja de bornes
    s += rect(12, 122, 14, 80, 'pieza', 4);
    s += circulo(19, 130, 2.4, 'perno') + circulo(19, 162, 2.4, 'perno') + circulo(19, 194, 2.4, 'perno');
    s += rect(24, 115, 96, 94, 'carcasa', 6);
    for (var x = 33; x <= 105; x += 12) s += rect(x, 110, 5, 104, 'aleta', 2);
    s += rect(44, 94, 50, 21, 'pieza', 3) + trazo('M44 101 H94', 'linea') +
      rect(73, 89, 14, 6, 'pieza', 1) + circulo(50, 108, 1.8, 'perno') + circulo(88, 108, 1.8, 'perno');
    // Carcasa de compresión y brida central
    s += rect(132, 109, 130, 108, 'carcasa', 12);
    s += rect(118, 104, 16, 118, 'pieza', 2);
    [112, 137, 163, 189, 214].forEach(function (y) { s += circulo(126, y, 3, 'perno'); });
    // Ventana en corte con los dos rotores engranados
    s += rect(137, 119, 119, 88, 'ventana', 8);
    // La hembra va primero: los lóbulos del macho engranan por encima.
    s += rotor('hembra', 180, 18, 9, -1) + rotor('macho', 144, 20, 15, 1);
    return s;
  }
  var SEGMENTOS = ['abcdef', 'bc', 'abged', 'abgcd', 'fgbc', 'afgcd', 'afgedc', 'abc', 'abcdefg', 'abcdfg'];
  function digito(x, y) {
    var formas = {
      a: '2,0 16,0 12.5,4 5.5,4', g: '2.5,16 5,14 13,14 15.5,16 13,18 5,18', d: '5.5,28 12.5,28 16,32 2,32',
      f: '1,1 4.5,5 4.5,13 1,15', b: '17,1 17,15 13.5,13 13.5,5', e: '1,17 4.5,19 4.5,27 1,31', c: '17,17 17,31 13.5,27 13.5,19',
    };
    var s = '<g class="digito" transform="translate(' + x + ' ' + y + ')">';
    'abcdefg'.split('').forEach(function (k) { s += '<polygon data-s="' + k + '" points="' + formas[k] + '"/>'; });
    return s + '</g>';
  }
  function brazoPinza(desde, hasta) {
    function p(g) {
      var a = g * Math.PI / 180;
      return n1(367 + 28 * Math.cos(a)) + ' ' + n1(48 + 28 * Math.sin(a));
    }
    var d = 'M' + p(desde) + ' A28 28 0 0 1 ' + p(hasta);
    return trazo(d, 'brazo-borde') + trazo(d, 'brazo');
  }
  function pinza() {
    var cable = 'M80 90 V60 Q80 48 92 48 H431';
    // El cable pasa por delante del brazo derecho y por detrás del izquierdo.
    var s = brazoPinza(-83, 80) + trazo(cable, 'cable-borde') + trazo(cable, 'cable') + brazoPinza(100, 263);
    s += trazo('M320 108 Q306 112 308 126 Q310 140 320 140Z', 'gatillo');
    s += trazo('M348 72 H386 L394 94 H340Z', 'cuello');
    s += rect(316, 92, 106, 156, 'cuerpo', 17);
    s += rect(321, 107, 96, 88, 'marco', 7);
    s += rect(324, 112, 90, 78, 'lcd', 3);
    s += digito(328, 119) + digito(348, 119) + digito(368, 119);
    s += '<text x="391" y="151" class="unidad">A</text><text x="391" y="132" class="unidad">~</text>';
    s += trazo('M329 185 H409', 'eje-curva') + '<polyline class="curva" points=""/>';
    s += circulo(369, 222, 17, 'perilla') + trazo('M369 222 L358 213', 'indicador');
    s += '<text x="344" y="210" class="rotulo">A~</text><text x="396" y="210" class="rotulo">V</text>' +
      '<text x="396" y="240" class="rotulo">&#937;</text><text x="338" y="240" class="rotulo">OFF</text>';
    return s;
  }
  // Devanado entre dos puntos, como en la placa del motor (Y / triángulo).
  function bobina(p, q) {
    return 'M' + n1(p[0]) + ' ' + n1(p[1]) + ' L' + n1(q[0]) + ' ' + n1(q[1]);
  }
  // m = 0 es estrella (Y), m = 1 es triángulo (delta).
  function devanados(m) {
    var centro = [39, 42], puntas = [[39, 10], [66.7, 58], [11.3, 58]];
    function mezcla(a, b) { return [a[0] + (b[0] - a[0]) * m, a[1] + (b[1] - a[1]) * m]; }
    return puntas.map(function (p, i) {
      return bobina(mezcla(centro, p), mezcla(p, puntas[(i + 1) % 3]));
    }).join(' ');
  }
  function equipo() {
    return '<svg viewBox="0 0 440 260" class="arranque-equipo" aria-hidden="true">' +
      compresor() + pinza() +
      '<g class="devanados"><path class="bobinas" d=""/>' +
      circulo(39, 10, 2.8, 'borne') + circulo(66.7, 58, 2.8, 'borne') + circulo(11.3, 58, 2.8, 'borne') +
      '<text x="39" y="77" class="conexion">Estrella</text></g>' +
      '</svg>';
  }

  /* ── Animación: un solo bucle mueve rotores, devanados, dígitos y curva ─ */
  function mostrar() {
    var capa = document.createElement('div');
    capa.className = 'arranque' + (reducido ? ' sin-movimiento' : '');
    capa.setAttribute('role', 'status');
    capa.innerHTML = equipo() +
      '<p class="arranque-nombre">SIGMA</p><p class="arranque-estado">' +
      (reducido ? 'Verificando…' : 'Arranque en estrella') + '</p>';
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
  function animar(capa) {
    var inicio = performance.now(), antes = 0, fase = 0, cuadro = null;
    var tr = null, tf = null, estado = null, lista = false;
    var giros = capa.querySelectorAll('.giro');
    var digitos = capa.querySelectorAll('.digito');
    var curva = capa.querySelector('.curva');
    var bobinas = capa.querySelector('.bobinas');
    var conexion = capa.querySelector('.conexion');
    var texto = capa.querySelector('.arranque-estado');

    function ahora() { return (performance.now() - inicio) / 1000; }
    function anunciar(mensaje) {
      if (estado === mensaje) return;
      estado = mensaje;
      texto.textContent = mensaje;
    }
    function lectura(amperios) {
      var cifras = String(Math.round(amperios));
      while (cifras.length < 3) cifras = ' ' + cifras;
      for (var i = 0; i < 3; i++) {
        var encendidos = cifras[i] === ' ' ? '' : SEGMENTOS[+cifras[i]];
        var segs = digitos[i].children;
        for (var j = 0; j < segs.length; j++) {
          segs[j].setAttribute('class', encendidos.indexOf(segs[j].getAttribute('data-s')) < 0 ? '' : 'on');
        }
      }
    }
    // La curva se recalcula con el modelo y el eje se ajusta para que quepa entera.
    function trazar(hasta, funcion, claves) {
      var total = Math.max(hasta, 1.7), tiempos = [];
      for (var i = 0; i <= 120; i++) tiempos.push(hasta * i / 120);
      claves.forEach(function (c) { if (c !== null && c <= hasta) tiempos.push(c); });
      tiempos.sort(function (a, b) { return a - b; });
      curva.setAttribute('points', tiempos.map(function (t) {
        return n1(329 + 80 * t / total) + ',' + n1(185 - 27 * Math.max(funcion(t), 0) / PICO_DELTA);
      }).join(' '));
    }
    function claves() {
      var c = [0.06];
      if (tr !== null) c.push(tr - 0.001, tr, tr + CORTE - 0.001, tr + CORTE, tr + CORTE + SUBIDA_DELTA);
      if (tf !== null) c.push(tf - 0.001, tf);
      return c;
    }
    function valor(t) { return tf !== null && t >= tf ? 0 : corriente(t, tr); }
    function pintarDevanados(m) {
      bobinas.setAttribute('d', devanados(m));
      conexion.textContent = m > 0.5 ? 'Delta' : 'Estrella';
    }
    function pintar() {
      var t = ahora(), dt = Math.min(t - antes, 0.05);
      antes = t;
      var vel = velocidad(t, tr);
      if (tf !== null) vel = velocidad(tf, tr) * Math.exp(-(t - tf) / 0.12);
      fase = (fase + vel * 2.2 * dt) % 1;
      for (var i = 0; i < giros.length; i++) giros[i].setAttribute('transform', 'translate(' + (fase * PASO).toFixed(2) + ' 0)');
      lectura(valor(t));
      trazar(t, valor, claves());
      pintarDevanados(tr === null ? 0 : suave((t - tr) / 0.16));
      if (tf === null && tr !== null && !lista) anunciar('Cambio a delta');
      cuadro = requestAnimationFrame(pintar);
    }
    // Movimiento reducido: dibujo quieto, ya en delta y con la corriente nominal.
    function quieto(amperios) {
      lectura(amperios);
      pintarDevanados(1);
      var tr0 = MINIMO_ESTRELLA, cierre = tr0 + CORTE;
      trazar(1.7, function (t) { return corriente(t, tr0); },
        [0.06, tr0 - 0.001, tr0, cierre - 0.001, cierre, cierre + SUBIDA_DELTA]);
    }

    if (reducido) quieto(NOMINAL);
    else pintar();

    return {
      transcurrido: ahora,
      aDelta: function () { tr = ahora(); },
      enLinea: function () {
        lista = true;
        capa.classList.add('listo');
        anunciar('Sistema en línea');
      },
      fallar: function () {
        tf = ahora();
        anunciar('Arranque detenido');
        capa.classList.add('falla');
        if (reducido) lectura(0);
      },
      parar: function () { if (cuadro !== null) cancelAnimationFrame(cuadro); },
    };
  }

  /* ── Envío ──────────────────────────────────────────────────────────── */
  function esperar(segundos) {
    return new Promise(function (listo) { setTimeout(listo, Math.max(segundos, 0) * 1000); });
  }
  // Descarga la página de inicio para que quede en la caché HTTP. Siempre se
  // resuelve: si falla o tarda demasiado, la navegación la pide normalmente.
  function precargar(url) {
    var descarga = fetch(url, { credentials: 'same-origin', headers: { 'X-Sigma-Precarga': '1' } })
      .then(function (r) { return r.text(); })
      .catch(function () {});
    return Promise.race([descarga, esperar(TOPE_PRECARGA)]);
  }

  var enviando = false;
  // Al volver con «atrás» la página puede salir de bfcache con la capa puesta.
  window.addEventListener('pageshow', function (ev) {
    if (ev.persisted && enviando) window.location.reload();
  });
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
    var arranque = animar(capa);
    fetch(form.action, {
      method: 'POST', body: new FormData(form), credentials: 'same-origin',
      headers: { 'X-Sigma-Ingreso': '1' },
    }).then(function (r) {
      var tipo = r.headers.get('Content-Type') || '';
      if (r.ok && tipo.indexOf('application/json') === 0) {
        return r.json().then(function (d) {
          var precarga = precargar(d.url), transicion;
          if (reducido) {
            if (sonido) sonido.confirmar(true);
            transicion = esperar(MINIMO_REDUCIDO - SALIDA);
          } else {
            // La estrella dura como mínimo MINIMO_ESTRELLA; sonido y dibujo
            // cambian a delta en el mismo instante.
            transicion = esperar(MINIMO_ESTRELLA - arranque.transcurrido()).then(function () {
              arranque.aDelta();
              if (sonido) sonido.confirmar();
              return esperar(ASIENTA);
            });
          }
          // Se entra cuando el motor ya asentó y la página está descargada.
          return Promise.all([transicion, precarga]).then(function () {
            arranque.enLinea();
            if (sonido) sonido.enLinea();
            setTimeout(function () { window.location.assign(d.url); }, SALIDA * 1000);
          });
        });
      }
      // Usuario o clave incorrectos (u otro error): abre el contactor y se muestra el error.
      return r.text().then(function (html) {
        if (sonido) sonido.cancelar();
        arranque.fallar();
        // El arranque vuelve a ser el panel y se muestra el error.
        capa.classList.add('cerrando');
        capa.style.clipPath = recortePanel();
        capa.classList.remove('activo');
        setTimeout(function () {
          arranque.parar();
          document.open(); document.write(html); document.close();
        }, reducido ? 0 : 320);
      });
    }).catch(function () {
      // Sin red o error inesperado: envío normal del formulario.
      HTMLFormElement.prototype.submit.call(form);
    });
  });
})();
