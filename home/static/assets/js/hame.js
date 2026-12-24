/* 2Hame front end: navigation, slideshows, saving, gallery and maps. */
(function () {
  'use strict';
  const $ = (s, c = document) => c.querySelector(s);
  const $$ = (s, c = document) => [...c.querySelectorAll(s)];
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, ch => '&#' + ch.charCodeAt(0) + ';');
  const jsonFrom = id => { const el = document.getElementById(id); return el ? JSON.parse(el.textContent) : []; };

  // header + drawer
  const header = $('.x-header');
  if (header) {
    const onScroll = () => header.classList.toggle('scrolled', scrollY > 8);
    addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }
  const drawer = $('.x-drawer');
  $$('[data-drawer]').forEach(b => b.addEventListener('click', () => {
    const open = drawer.classList.toggle('open');
    document.body.style.overflow = open ? 'hidden' : '';
  }));
  drawer && $$('a', drawer).forEach(a => a.addEventListener('click', () => {
    drawer.classList.remove('open');
    document.body.style.overflow = '';
  }));

  // slideshows
  $$('[data-slideshow]').forEach(box => {
    const slides = $$('.x-slide', box), dots = $('.x-dots', box);
    if (slides.length < 2) return;
    let i = 0, timer;
    const go = n => {
      slides[i].classList.remove('on');
      dots && dots.children[i].classList.remove('on');
      i = (n + slides.length) % slides.length;
      slides[i].classList.add('on');
      dots && dots.children[i].classList.add('on');
      clearInterval(timer);
      timer = setInterval(() => go(i + 1), 7000);
    };
    dots && slides.forEach((_, n) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('aria-label', 'Slide ' + (n + 1));
      b.onclick = () => go(n);
      dots.appendChild(b);
    });
    go(0);
  });


  // save a listing
  const signedIn = ($('#user-auth-status') || {}).value === 'true';
  const token = () => ($('[name=csrfmiddlewaretoken]') || {}).value || '';
  const paint = (b, on) => { b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); };
  if (signedIn && $('[data-save]')) {
    fetch('/api/saved-properties/', { credentials: 'same-origin' }).then(r => r.json()).then(d => {
      const ids = new Set((d.properties || []).map(p => String(p.id)));
      $$('[data-save]').forEach(b => paint(b, ids.has(b.dataset.save)));
    }).catch(() => {});
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-save]');
    if (!b) return;
    e.preventDefault();
    if (!signedIn) { location.href = '/users/login/?next=' + encodeURIComponent(location.pathname); return; }
    fetch('/api/save-property/', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token() },
      body: JSON.stringify({ property_id: b.dataset.save })
    }).then(r => r.json()).then(d => { if (d.success) paint(b, d.saved); }).catch(() => {});
  });

  // photo lightbox
  const box = $('.x-lightbox');
  if (box) {
    const photos = jsonFrom('gallery-data'), img = $('img', box), count = $('span', box);
    let k = 0;
    const show = n => {
      if (!photos.length) return;
      k = (n + photos.length) % photos.length;
      img.src = photos[k].url; img.alt = photos[k].caption;
      count.textContent = (k + 1) + ' / ' + photos.length;
      box.classList.add('open');
    };
    const close = () => box.classList.remove('open');
    $$('[data-lb]').forEach(b => b.addEventListener('click', () => show(+b.dataset.lb)));
    $('.x-x', box).onclick = close;
    $('.x-prev', box).onclick = () => show(k - 1);
    $('.x-next', box).onclick = () => show(k + 1);
    box.addEventListener('click', e => { if (e.target === box) close(); });
    addEventListener('keydown', e => {
      if (!box.classList.contains('open')) return;
      if (e.key === 'Escape') close();
      if (e.key === 'ArrowLeft') show(k - 1);
      if (e.key === 'ArrowRight') show(k + 1);
    });
  }

  // ---- maps ----
  if (!window.L) return;
  const NAIROBI = [-1.2864, 36.8172];
  const isKenya = p => p.lat > -5 && p.lat < 5.5 && p.lng > 33.5 && p.lng < 42;
  const KENYA_BOUNDS = L.latLngBounds([-5, 33.5], [5.5, 42]);
  const tiles = map => {
    const key = document.body.dataset.cartoKey;
    L.tileLayer('https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png' + (key ? '?key=' + encodeURIComponent(key) : ''), {
      subdomains: 'abcd', maxZoom: 19, attribution: '&copy; OpenStreetMap &copy; CARTO'
    }).addTo(map);
  };
  const icon = html => L.divIcon({ className: '', iconSize: [0, 0], html });
  const pin = p => L.marker([p.lat, p.lng], { icon: icon('<div class="x-pin" data-slug="' + esc(p.slug) + '">' + esc(p.short) + '</div>'), title: p.name, riseOnHover: true })
    .bindPopup('<div class="x-pop">' + (p.img ? '<img src="' + esc(p.img) + '" alt="">' : '') + '<div><b>' + esc(p.name) + '</b><small>' + esc(p.loc) + ' · ' + esc(p.beds) +
      '</small><strong>' + esc(p.price) + '</strong> · <a href="' + esc(p.url) + '">View →</a></div></div>', { closeButton: false, offset: [0, -12], className: 'x-popup' });

  // one listing on its own map
  // Open the map on Kenya: one listing with a stray coordinate shouldn't zoom it out to the world.
  const framing = points => {
    const local = points.filter(isKenya);
    return L.latLngBounds((local.length ? local : points).map(p => [p.lat, p.lng]));
  };
  $$('[data-pin-map]').forEach(el => {
    const at = [parseFloat(el.dataset.lat), parseFloat(el.dataset.lng)];
    if (at.some(Number.isNaN)) return;
    const map = L.map(el, { scrollWheelZoom: false }).setView(at, 15);
    tiles(map);
    L.marker(at, { icon: icon('<div class="x-pin">' + esc(el.dataset.pinMap) + '</div>') }).addTo(map);
    map.on('click', () => map.scrollWheelZoom.enable());
  });

  // search explorer
  const explorer = $('#explorer-map');
  if (explorer) {
    // Only plot listings with real Kenya coordinates - a bad geocode (eg. 0,0) must not
    // put a pin in the ocean or let the map zoom/pan out to show it.
    const data = jsonFrom('map-points').filter(isKenya);
    const map = L.map(explorer, {
      zoomControl: false, zoomSnap: .5, minZoom: 6, maxBounds: KENYA_BOUNDS.pad(.2), maxBoundsViscosity: 1
    }).setView(NAIROBI, 7);
    L.control.zoom({ position: 'bottomright' }).addTo(map);
    tiles(map);
    const markers = {}, group = L.featureGroup().addTo(map);
    data.forEach(p => {
      const m = pin(p).addTo(group);
      markers[p.slug] = m;
      m.on('click', () => {
        const card = $('.x-card[data-slug="' + CSS.escape(p.slug) + '"]');
        if (!card) return;
        card.scrollIntoView({ block: 'center', behavior: 'smooth' });
        card.classList.add('hl');
        setTimeout(() => card.classList.remove('hl'), 2200);
      });
    });
    // Always frame the actual listings (not a hardcoded point) so the map reads as "all of
    // Nairobi's properties at once" by default, the way realtyboris.com's does - not a
    // close-up of one street that happens to be empty today. Unfiltered, frame only the
    // Nairobi-metro cluster (where almost every listing actually is) so the odd stray/bad
    // geocode out past Nakuru or the coast can't blow the view out to all of East Africa;
    // an actual search still fits to its real results, wherever those are.
    const NAIROBI_METRO = L.latLngBounds([-1.5, 36.55], [-1.05, 37.05]);
    const query = new URLSearchParams(location.search);
    const narrowed = ['q', 'location', 'property_type', 'bedrooms', 'max_price', 'guests', 'amenities', 'listing'].some(k => query.get(k));
    const fit = () => {
      map.invalidateSize();
      if (!data.length) { map.setView(NAIROBI, 11); return; }
      const metro = data.filter(p => NAIROBI_METRO.contains([p.lat, p.lng]));
      const toFit = narrowed || !metro.length ? data : metro;
      map.fitBounds(framing(toFit).pad(.15), { maxZoom: 14 });
    };
    fit();
    addEventListener('load', fit);
    if (window.ResizeObserver) new ResizeObserver(() => map.invalidateSize()).observe(explorer);
    const pinEl = slug => { const m = markers[slug]; return m && m.getElement() && m.getElement().querySelector('.x-pin'); };
    $$('.x-card[data-slug]').forEach(card => {
      const toggle = on => { const el = pinEl(card.dataset.slug); el && el.classList.toggle('hl', on); markers[card.dataset.slug] && markers[card.dataset.slug].setZIndexOffset(on ? 1000 : 0); };
      card.addEventListener('mouseenter', () => toggle(true));
      card.addEventListener('mouseleave', () => toggle(false));
    });
    const only = $('#in-view'), count = $('#in-view-count');
    const refresh = () => {
      const b = map.getBounds(), inside = new Set(data.filter(p => b.contains([p.lat, p.lng])).map(p => p.slug));
      count.textContent = inside.size + ' in view';
      $$('.x-card[data-slug]').forEach(card => { card.style.display = !only.checked || inside.has(card.dataset.slug) ? '' : 'none'; });
    };
    map.on('moveend', refresh);
    only.addEventListener('change', refresh);
    refresh();
    const locate = $('#locate');
    locate && locate.addEventListener('click', () => navigator.geolocation && navigator.geolocation.getCurrentPosition(
      p => map.flyTo([p.coords.latitude, p.coords.longitude], 14)));
    const viewToggle = $('.x-viewtoggle');
    const showMap = on => {
      document.body.classList.toggle('show-map', on);
      viewToggle.textContent = on ? 'Show list' : 'Show map';
      setTimeout(fit, 60);
    };
    viewToggle.addEventListener('click', () => showMap(!document.body.classList.contains('show-map')));
    if (location.hash === '#map') showMap(true);
  }

  // filters: submit on change (desktop), slide-up sheet (mobile)
  const form = $('#ex-form');
  if (form) {
    const small = matchMedia('(max-width:900px)'), sheet = $('.x-sheet', form), open = $('.x-fbtn', form);
    $$('select', form).forEach(s => s.addEventListener('change', () => { if (!small.matches) form.submit(); }));
    const set = on => { sheet.classList.toggle('open', on); open.setAttribute('aria-expanded', on); };
    open.addEventListener('click', () => set(true));
    $('.x-sheet-close', form).addEventListener('click', () => set(false));
    addEventListener('keydown', e => { if (e.key === 'Escape') set(false); });
  }

  // landing map: one bubble per town when zoomed out, price pins when zoomed in
  const homeEl = $('#home-map');
  if (homeEl) {
    // Same rule as the explorer map: a bad geocode must never pull this view out to the world.
    const points = jsonFrom('map-points').filter(isKenya);
    if (!points.length) return;
    const PINS_FROM = 13;
    const map = L.map(homeEl, {
      scrollWheelZoom: false, zoomControl: false, zoomSnap: .5, minZoom: 6, maxBounds: KENYA_BOUNDS.pad(.2), maxBoundsViscosity: 1
    });
    L.control.zoom({ position: 'topright' }).addTo(map);
    tiles(map);
    const areas = new Map();
    points.forEach(p => { const key = p.loc || 'Other'; areas.has(key) || areas.set(key, []); areas.get(key).push(p); });
    const list = [...areas].map(([name, items]) => ({
      name, items,
      at: [items.reduce((s, p) => s + p.lat, 0) / items.length, items.reduce((s, p) => s + p.lng, 0) / items.length]
    })).sort((a, b) => b.items.length - a.items.length);
    const bounds = framing(points);
    const pins = L.layerGroup(points.map(pin));
    const bar = $('#map-areas'), cards = $('#map-cards'), more = $('#map-more'), base = more.getAttribute('href');
    const show = area => {
      cards.innerHTML = (area ? area.items : points).slice(0, 4).map(p => '<a class="x-mcard" data-slug="' + esc(p.slug) + '" href="' + esc(p.url) + '">' +
        (p.img ? '<img src="' + esc(p.img) + '" alt="" loading="lazy">' : '<span></span>') +
        '<div><strong>' + esc(p.price) + '</strong><b>' + esc(p.name) + '</b><small>' + esc(p.loc) + ' · ' + esc(p.beds) + '</small></div></a>').join('');
      more.href = area ? base + '?q=' + encodeURIComponent(area.name) : base;
      more.textContent = area ? 'View all ' + area.items.length + ' in ' + area.name + ' →' : 'Open map search →';
      $$('button', bar).forEach(b => b.classList.toggle('on', b.dataset.name === (area ? area.name : '')));
    };
    const overview = () => { show(null); map.fitBounds(bounds.pad(.2), { maxZoom: PINS_FROM - 1 }); };
    const go = area => { show(area); map.flyTo(area.at, PINS_FROM + 1, { duration: 1 }); };
    const bubbles = L.layerGroup(list.map(a => L.marker(a.at, {
      title: a.name + ': ' + a.items.length + ' listings',
      icon: icon('<div class="x-area"><b>' + a.items.length + '</b><span>' + esc(a.name) + '</span></div>')
    }).on('click', () => go(a))));
    [{ name: 'All areas', items: points, all: true }, ...list].forEach(a => {
      const b = document.createElement('button');
      b.type = 'button';
      b.innerHTML = esc(a.name) + ' <em>' + a.items.length + '</em>';
      b.dataset.name = a.all ? '' : a.name;
      b.onclick = () => a.all ? overview() : go(a);
      bar.appendChild(b);
    });
    const swap = () => {
      const near = map.getZoom() >= PINS_FROM;
      map.removeLayer(near ? bubbles : pins);
      map.addLayer(near ? pins : bubbles);
    };
    map.on('zoomend', swap);
    map.on('click', () => map.scrollWheelZoom.enable());
    overview();
    swap();
  }
})();
