/* Add / edit listing: show the fields that fit the listing type, and the map pin. */
(function () {
  'use strict';
  const form = document.getElementById('listing-form');
  if (!form) return;

  form.querySelectorAll('.lf-type input, input[type=checkbox]').forEach(i => i.classList.remove('form-control'));
  form.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=hidden]), textarea, select')
    .forEach(i => i.classList.add('form-control'));

  const period = form.querySelector('[name=price_period]');
  const allowed = { short_stay: ['night', 'week', 'month'], rent: ['month', 'week', 'year'], sale: ['total'] };
  const apply = () => {
    const picked = form.querySelector('[name=listing_type]:checked');
    const type = picked ? picked.value : 'rent';
    form.querySelectorAll('[data-show]').forEach(el => { el.hidden = !el.dataset.show.split(' ').includes(type); });
    if (!period) return;
    [...period.options].forEach(o => { o.hidden = o.disabled = !allowed[type].includes(o.value); });
    if (!allowed[type].includes(period.value)) period.value = allowed[type][0];
  };
  form.querySelectorAll('[name=listing_type]').forEach(r => r.addEventListener('change', apply));
  apply();

  // Photos: preview what was chosen or dropped.
  const input = form.querySelector('[name=photos]'), drop = document.getElementById('lf-drop');
  const preview = document.getElementById('lf-preview');
  if (input && drop) {
    const show = () => {
      preview.textContent = '';
      [...input.files].forEach(file => {
        const img = document.createElement('img');
        img.alt = file.name;
        img.src = URL.createObjectURL(file);
        preview.appendChild(img);
      });
    };
    input.addEventListener('change', show);
    ['dragover', 'dragleave', 'drop'].forEach(type => drop.addEventListener(type, e => {
      e.preventDefault();
      drop.classList.toggle('over', type === 'dragover');
      if (type === 'drop' && e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); }
    }));
  }

  const el = document.getElementById('lf-map');
  if (!el || !window.L) return;
  const lat = form.querySelector('[name=latitude]'), lng = form.querySelector('[name=longitude]');
  const status = document.getElementById('lf-status');
  const saved = lat.value && lng.value ? [parseFloat(lat.value), parseFloat(lng.value)] : null;
  const map = L.map(el).setView(saved || [-1.2864, 36.8172], saved ? 15 : 11);
  const key = el.dataset.carto;
  L.tileLayer('https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png' + (key ? '?key=' + encodeURIComponent(key) : ''),
    { subdomains: 'abcd', maxZoom: 19, attribution: '&copy; OpenStreetMap &copy; CARTO' }).addTo(map);
  let marker = null;
  const place = at => {
    lat.value = at[0].toFixed(6);
    lng.value = at[1].toFixed(6);
    if (marker) marker.setLatLng(at);
    else {
      marker = L.marker(at, { draggable: true }).addTo(map);
      marker.on('dragend', () => pick(marker.getLatLng()));
    }
  };
  if (saved) place(saved);

  const fill = (name, value) => {
    const field = form.querySelector('[name=' + name + ']');
    if (field && value && !field.value.trim()) field.value = value;
  };
  async function pick(point) {
    place([point.lat, point.lng]);
    try {
      const data = await (await fetch(el.dataset.reverse + '?lat=' + lat.value + '&lon=' + lng.value)).json();
      if (data.error) return;
      fill('address', data.address || data.display_name);
      fill('city', data.city);
      fill('state', data.county || data.state);
      status.textContent = 'Pin placed: ' + (data.display_name || data.address || '');
    } catch (e) { status.textContent = 'Pin placed.'; }
  }
  map.on('click', e => pick(e.latlng));

  // Typing the town is enough to put a first pin on the map.
  const town = form.querySelector('[name=city]');
  if (town) town.addEventListener('change', () => {
    if (!lat.value && town.value.trim()) { document.getElementById('lf-search').value = town.value.trim(); find(); }
  });

  const search = document.getElementById('lf-search');
  async function find() {
    const q = search.value.trim();
    if (!q) return;
    status.textContent = 'Searching…';
    try {
      const data = await (await fetch(el.dataset.geocode + '?address=' + encodeURIComponent(q))).json();
      if (data.error) { status.textContent = data.error; return; }
      const at = [parseFloat(data.lat), parseFloat(data.lon)];
      map.setView(at, 15);
      pick({ lat: at[0], lng: at[1] });
    } catch (e) { status.textContent = 'Address lookup is unavailable right now.'; }
  }
  document.getElementById('lf-find').addEventListener('click', find);
  search.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); find(); } });
  document.getElementById('lf-here').addEventListener('click', () => navigator.geolocation && navigator.geolocation.getCurrentPosition(p => {
    map.setView([p.coords.latitude, p.coords.longitude], 16);
    pick({ lat: p.coords.latitude, lng: p.coords.longitude });
  }, () => { status.textContent = 'Could not read your location.'; }));
})();
