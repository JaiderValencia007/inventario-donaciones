// «Quiero donar»: elegir un producto sugerido y mostrar solo los datos que pide cada forma de entrega.
(() => {
  const form = document.getElementById('quiero');
  if (!form) return;
  const producto = form.producto, recoger = document.getElementById('datos-recoger');
  document.querySelectorAll('.chip[data-producto]').forEach(b => b.addEventListener('click', () => {
    producto.value = b.dataset.producto;
    document.querySelectorAll('.chip').forEach(x => x.setAttribute('aria-pressed', x === b));
    form.categoria.focus();
  }));
  const ajustar = () => {
    const r = form.modo.value === 'recoger';
    recoger.hidden = !r;
    form.direccion.required = form.telefono.required = form.cuando.required = r;
    document.getElementById('cuando-titulo').textContent = r ? 'Cuándo pueden pasar' : 'Cuándo la llevarías (opcional)';
    const nota = document.getElementById('nota-llevar');
    if (nota) nota.hidden = r;
  };
  form.querySelectorAll('[name=modo]').forEach(x => x.addEventListener('change', ajustar));
  ajustar();
})();
