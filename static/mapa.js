// Mapa de emergencias. Los puntos salen de los elementos con data-lat que ya están en la página.
(() => {
  const $ = id => document.getElementById(id);
  const PAMPALINDA = [3.4025, -76.5486];
  const CADA = 30000;

  // ------------------------------------------------------------ mapa
  let mapa = null, capa = null, yo = null;
  if ($('mapa') && window.L) {
    mapa = L.map('mapa').setView(PAMPALINDA, 14);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(mapa);
    capa = L.layerGroup().addTo(mapa);
  }

  const metros = (a, b, c, d) => {
    const r = Math.PI / 180;
    const h = Math.sin((c - a) * r / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin((d - b) * r / 2) ** 2;
    return 12742000 * Math.asin(Math.sqrt(h));
  };
  const puntos = () => [...document.querySelectorAll('[data-lat]')];
  const distanciaA = (p, lat, lng) => metros(lat, lng, +p.dataset.lat, +p.dataset.lng);

  function pintar(encuadrar) {
    const todos = puntos();
    if (mapa) {
      capa.clearLayers();
      todos.forEach(p => {
        const m = L.circleMarker([p.dataset.lat, p.dataset.lng], {
          radius: 11, color: '#fff', weight: 2, fillColor: p.dataset.color, fillOpacity: .95,
        }).addTo(capa);
        const a = document.createElement('a');
        a.href = p.dataset.url;
        a.textContent = p.dataset.titulo;
        m.bindPopup(a);
      });
      if (encuadrar && todos.length) {
        mapa.fitBounds(todos.map(p => [p.dataset.lat, p.dataset.lng]), { maxZoom: 16, padding: [40, 40] });
      }
    }
    if (yo) todos.forEach(p => {
      const d = distanciaA(p, yo[0], yo[1]), s = p.querySelector('.distancia');
      if (s) s.textContent = ' · a ' + (d < 1000 ? Math.round(d / 10) * 10 + ' m' : (d / 1000).toFixed(1) + ' km') + ' de ti';
    });
  }
  pintar(true);

  // ------------------------------------------------------------ ubicación
  function ubicarme(bien, mal) {
    if (!navigator.geolocation) return mal('Este dispositivo no tiene GPS.');
    navigator.geolocation.getCurrentPosition(
      p => bien(p.coords),
      e => mal(e.code === 1 ? 'No diste permiso para usar tu ubicación.' : 'No pudimos obtener tu ubicación.'),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 },
    );
  }

  const cerca = $('cerca');
  if (cerca) cerca.onclick = () => ubicarme(c => {
    yo = [c.latitude, c.longitude];  // se queda en el teléfono: no se envía al servidor
    if (mapa) L.circleMarker(yo, { radius: 7, color: '#fff', weight: 2, fillColor: '#1d4ed8', fillOpacity: 1 }).addTo(mapa).bindPopup('Estás aquí');
    pintar();
    cerca.hidden = true;
  }, texto => { cerca.textContent = texto; });

  // ------------------------------------------------------------ lista que se actualiza sola
  const lista = $('lista');
  if (lista && lista.dataset.url) {
    let anterior = null;
    setInterval(async () => {
      if (document.hidden) return;
      try {
        const r = await fetch(lista.dataset.url, { headers: { 'X-Requested-With': 'fetch' } });
        if (r.redirected) return location.reload();  // se venció la sesión
        if (!r.ok) throw 0;
        const html = await r.text();
        if (anterior !== null && html !== anterior) { lista.innerHTML = html; pintar(); }
        anterior = html;
        $('sin-conexion').hidden = true;
      } catch { $('sin-conexion').hidden = false; }
    }, CADA);
  }

  // ------------------------------------------------------------ detalle: avisa si hay novedades sin borrar lo que se escribe
  const novedades = $('novedades');
  if (novedades) setInterval(async () => {
    if (document.hidden) return;
    try {
      const r = await fetch(novedades.dataset.url);
      if (r.ok && !r.redirected && await r.text() !== novedades.dataset.version) novedades.hidden = false;
    } catch { /* se intenta otra vez */ }
  }, CADA);

  // ------------------------------------------------------------ mi zona
  const zona = $('zona');
  if (zona) {
    let circulo = null;
    const dibujar = encuadrar => {
      $('zona-mapa').hidden = !zona.km.value;
      if (!mapa || !zona.km.value) return;
      mapa.invalidateSize();
      if (!zona.lat.value) return;
      const centro = [+zona.lat.value, +zona.lng.value];
      if (!circulo) circulo = L.circle(centro, { color: '#3f9c2a', weight: 2 }).addTo(mapa);
      circulo.setLatLng(centro).setRadius(zona.km.value * 1000);
      $('estado-zona').textContent = 'Este es el área de la que te avisaremos. Toca otro punto para moverla.';
      if (encuadrar) mapa.fitBounds(circulo.getBounds(), { padding: [10, 10] });
    };
    const poner = (lat, lng) => { zona.lat.value = lat.toFixed(3); zona.lng.value = lng.toFixed(3); dibujar(true); };
    if (mapa) mapa.on('click', e => poner(e.latlng.lat, e.latlng.lng));
    zona.km.onchange = () => dibujar(true);
    $('gps-zona').onclick = () => ubicarme(c => poner(c.latitude, c.longitude), t => { $('estado-zona').textContent = t + ' Toca el mapa.'; });
    zona.addEventListener('submit', e => {
      if (zona.km.value && !zona.lat.value) { e.preventDefault(); $('estado-zona').textContent = 'Falta tocar el mapa en el centro de tu zona.'; }
    });
    dibujar(true);
  }

  // ------------------------------------------------------------ reportar
  const form = $('reportar');
  if (form) {
    let pin = null;
    const estado = $('estado-ubicacion'), aviso = $('aviso-cerca');

    function marcar(lat, lng, precision) {
      form.lat.value = lat.toFixed(6);
      form.lng.value = lng.toFixed(6);
      form.precision.value = precision ? Math.round(precision) : '';
      estado.textContent = precision ? `Ubicación tomada del GPS (±${Math.round(precision)} m). Puedes mover el pin.` : 'Ubicación marcada en el mapa.';
      if (mapa) {
        if (!pin) {
          pin = L.marker([lat, lng], { draggable: true }).addTo(mapa);
          pin.on('dragend', () => { const p = pin.getLatLng(); marcar(p.lat, p.lng); });
        }
        pin.setLatLng([lat, lng]);
        if (precision) mapa.setView([lat, lng], 17);
      }
      const proximos = puntos().filter(p => distanciaA(p, lat, lng) < +form.dataset.radio);
      aviso.hidden = !proximos.length;
      form.confirmo.required = proximos.length > 0;
      if (!proximos.length) form.confirmo.checked = false;
      puntos().forEach(p => { p.hidden = !proximos.includes(p); });
    }

    const gps = () => {
      estado.textContent = 'Buscando tu ubicación…';
      ubicarme(c => marcar(c.latitude, c.longitude, c.accuracy), t => {
        if (!form.lat.value) estado.textContent = t + ' Toca el mapa en el punto de la emergencia.';
      });
    };
    $('gps').onclick = gps;
    if (mapa) mapa.on('click', e => marcar(e.latlng.lat, e.latlng.lng));
    if (form.lat.value) {
      marcar(+form.lat.value, +form.lng.value, +form.precision.value);
      if (mapa) mapa.setView([form.lat.value, form.lng.value], 16);
    } else gps();

    form.addEventListener('submit', e => {
      if (!form.lat.value) {
        e.preventDefault();
        estado.textContent = 'Falta la ubicación: toca el mapa en el punto de la emergencia.';
        estado.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    });
  }
})();
