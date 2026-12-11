// Formularios en pasos. Sin JavaScript se ven todos los pasos a la vez y funciona igual.
(() => {
  // Un campo obligatorio salvo que se marque otra casilla.
  document.querySelectorAll('[data-salvo]').forEach(i => {
    const casilla = i.form[i.dataset.salvo];
    const ajustar = () => { i.required = !casilla.checked; i.disabled = casilla.checked; };
    casilla.addEventListener('change', ajustar);
    addEventListener('pageshow', ajustar);
    ajustar();
  });

  const form = document.querySelector('form.pasos');
  if (!form) return;
  const $ = id => document.getElementById(id);
  const pasos = [...form.querySelectorAll('.paso')], ultimo = pasos.length - 1;
  let actual = 0;

  const mostrar = n => {
    actual = n;
    pasos.forEach((p, i) => { p.hidden = i !== n; });
    $('atras').hidden = n === 0;
    $('siguiente').hidden = n === ultimo;
    $('registrar').hidden = n !== ultimo;
    const que = n === ultimo && form.producto.value ? ': ' + form.producto.value : '';
    $('avance').querySelector('p').textContent = `Paso ${n + 1} de ${pasos.length} · ${pasos[n].dataset.titulo}${que}`;
    $('avance').querySelector('progress').value = n + 1;
  };
  const avanzar = n => {
    mostrar(n);
    $('avance').querySelector('p').focus({ preventScroll: true });
    scrollTo({ top: 0 });
  };
  // Dice qué falta en un paso. Devuelve si está completo.
  const completo = n => {
    const f = pasos[n].querySelector('.foto[data-obligatoria]');
    if (f && ![...f.querySelectorAll('input')].some(i => i.files.length)) {
      mostrar(n);
      f.classList.add('falta');
      f.querySelector('.foto-estado').textContent = 'Falta la foto.';
      return false;
    }
    const malo = [...pasos[n].querySelectorAll('input,select')].find(i => !i.checkValidity());
    if (malo) {
      mostrar(n);
      const plegado = malo.closest('details');
      if (plegado) plegado.open = true;
      malo.reportValidity();
    }
    return !malo;
  };
  const siguiente = () => { if (completo(actual)) avanzar(actual + 1); };

  form.noValidate = true;  // los campos de otros pasos están ocultos: se revisan aquí
  $('siguiente').onclick = siguiente;
  $('atras').onclick = () => avanzar(actual - 1);
  form.addEventListener('submit', e => {
    if (actual < ultimo) { e.preventDefault(); siguiente(); }  // tecla Enter
    else if (!pasos.every((_, i) => completo(i))) e.preventDefault();
  });

  const vence = () => {
    const obligatorio = form.categoria.selectedOptions[0]?.hasAttribute('data-vence') || false;
    form.fecha_vencimiento.required = obligatorio;
    $('nota-vence').textContent = obligatorio ? 'Está impreso en el empaque.' : 'Déjalo vacío si no tiene.';
  };
  // Si ya se ha recibido antes ese producto, se llena lo demás.
  form.producto.addEventListener('input', () => {
    const p = [...$('productos').options].find(o => o.value.toLowerCase() === form.producto.value.trim().toLowerCase());
    if (!p) return;
    form.categoria.value = p.dataset.categoria;
    form.unidad.value = p.dataset.unidad;
    form.tipo.checked = p.dataset.tipo === 'equipo';
    vence();
  });
  form.categoria.addEventListener('change', () => {
    form.tipo.checked = form.categoria.value === 'Equipos de rescate';
    vence();
  });

  $('avance').hidden = false;
  vence();
  mostrar(0);
})();
