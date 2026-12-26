/* Muestra solo lo que pide cada resultado: datos (corregir o nuevo), fotos (salvo «no está»). */
(function () {
  'use strict';
  var form = document.getElementById('form-equipo');
  if (!form) return;
  function resultado() {
    var elegido = form.querySelector('input[name="resultado"]:checked, input[type="hidden"][name="resultado"]');
    return elegido ? elegido.value : '';
  }
  function ajustar() {
    var r = resultado();
    form.querySelectorAll('[data-ver]').forEach(function (bloque) {
      bloque.hidden = bloque.dataset.ver.split(' ').indexOf(r) === -1;
    });
  }
  form.addEventListener('change', ajustar);
  ajustar();
})();
