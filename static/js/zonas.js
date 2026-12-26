// Zonas de cada coordinador: se ven las del distrito elegido y las subzonas van bajo su zona
// principal. Sin JavaScript se ven todas y el servidor revisa el distrito.
(function () {
  'use strict';

  document.querySelectorAll('.form-coordinador').forEach((formulario) => {
    const distrito = formulario.querySelector('select[name="distrito"]');
    const bloques = Array.from(formulario.querySelectorAll('[data-distrito]'));

    // Al cargar no se desmarca ni se esconde nada marcado; solo al cambiar de distrito.
    function filtrar(desmarcar) {
      bloques.forEach((bloque) => {
        const ajeno = !!distrito && !!distrito.value && bloque.dataset.distrito !== distrito.value;
        if (ajeno && desmarcar) bloque.querySelectorAll('input').forEach((c) => { c.checked = false; });
        bloque.hidden = ajeno && !bloque.querySelector('input:checked');
      });
    }

    const grupos = bloques.filter((b) => b.querySelector('.casilla-grupo')).map((bloque) => {
      const principal = bloque.querySelector('.casilla-grupo');
      const lista = bloque.querySelector('.subzonas');
      const hijas = Array.from(lista.querySelectorAll('input'));
      const actualizar = () => {
        principal.checked = hijas.some((c) => c.checked);
        lista.hidden = !principal.checked;
      };
      principal.hidden = false;
      principal.addEventListener('change', () => {
        hijas.forEach((c) => { c.checked = principal.checked; });
        actualizar();
      });
      lista.addEventListener('change', actualizar);
      actualizar();
      return actualizar;
    });

    if (distrito) {
      distrito.addEventListener('change', () => {
        filtrar(true);
        grupos.forEach((actualizar) => actualizar());
      });
    }
    filtrar(false);
  });
})();
