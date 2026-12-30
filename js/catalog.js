
const form = document.getElementById('filters');
const sortSelect = document.getElementById('sort');
const FIELDS = ['brand', 'model', 'city', 'price_from', 'price_to', 'year_from', 'year_to', 'km_to', 'fuel', 'drive'];
const CHIP_GROUPS = ['body', 'gearbox'];
const LABELS = { price_from: 'от', price_to: 'до', year_from: 'с', year_to: 'по', km_to: 'до' };
let filterData = { brands: {} };

const money = n => Number(n).toLocaleString('ru-RU').replace(/,/g, ' ');

// ---------- заполнить списки фильтров из базы ----------
function fillSelect(select, values, placeholder) {
  select.innerHTML = `<option value="">${placeholder}</option>` +
    values.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
}
function fillChips(box, values) {
  box.innerHTML = values.map(v => `<button class="chip" type="button" data-value="${esc(v)}" aria-pressed="false">${esc(v)}</button>`).join('');
  box.querySelectorAll('.chip').forEach(chip => chip.addEventListener('click', () => {
    const on = chip.getAttribute('aria-pressed') !== 'true';
    chip.setAttribute('aria-pressed', on);
    chip.classList.toggle('is-on', on);
  }));
}
function fillModels(brand) {
  const select = document.getElementById('f-model');
  const models = filterData.brands[brand] || [];
  fillSelect(select, models, brand ? 'Все модели' : 'Сначала выберите марку');
  select.disabled = !brand;
}

// ---------- URL ⇄ форма ----------
function readUrl() {
  const p = new URLSearchParams(location.search);
  FIELDS.forEach(name => { form.elements[name].value = p.get(name) || ''; });
  if (p.get('brand')) {                              // модели зависят от марки
    fillModels(p.get('brand'));
    form.elements.model.value = p.get('model') || '';
  }
  CHIP_GROUPS.forEach(name => {
    const chosen = (p.get(name) || '').split(',');
    document.querySelectorAll(`[data-name="${name}"] .chip`).forEach(chip => {
      const on = chosen.includes(chip.dataset.value);
      chip.classList.toggle('is-on', on);
      chip.setAttribute('aria-pressed', on);
    });
  });
  sortSelect.value = p.get('sort') || 'date';
  return p;
}
function formToParams(page) {
  const p = new URLSearchParams();
  FIELDS.forEach(name => { const v = form.elements[name].value.trim(); if (v) p.set(name, v); });
  CHIP_GROUPS.forEach(name => {
    const on = [...document.querySelectorAll(`[data-name="${name}"] .chip.is-on`)].map(c => c.dataset.value);
    if (on.length) p.set(name, on.join(','));
  });
  if (sortSelect.value !== 'date') p.set('sort', sortSelect.value);
  if (page > 1) p.set('page', page);
  return p;
}
function go(page = 1) {
  const p = formToParams(page);
  history.pushState(null, '', p.toString() ? '?' + p : location.pathname);
  load();
}

// ---------- выдача ----------
function card(l, favs) {
  const photo = l.photo
    ? `<img src="${esc(l.thumb || l.photo)}" alt="${esc(l.title)}" class="car__img" loading="lazy" width="900" height="600">`
    : `<svg viewBox="0 0 200 80" stroke-width="2.5" aria-hidden="true"><use href="#i-car"/></svg>`;
  return `
    <div class="car-wrap"><a href="listing.html?id=${l.id}" class="card car">
      <div class="car__photo">${photo}</div>
      <div class="car__body">
        <div class="car__title">${esc(l.brand)} ${esc(l.model)}<span>${l.year}</span></div>
        <div class="car__price">${money(l.price_kzt)} ₸</div>
        <div class="car__tags"><span class="tag">${money(l.mileage_km)} км</span><span class="tag">${esc(l.gearbox)}</span><span class="tag">${esc(l.fuel)}</span></div>
        <div class="car__city"><svg width="14" height="14" aria-hidden="true"><use href="#i-pin"/></svg>${esc(l.city)}</div>
      </div>
    </a>${favStar(l.id, favs.has(l.id))}</div>`;
}
function plural(n) {
  const a = n % 10, b = n % 100;
  if (a === 1 && b !== 11) return 'объявление';
  if (a >= 2 && a <= 4 && (b < 12 || b > 14)) return 'объявления';
  return 'объявлений';
}
function renderPagination(page, pages) {
  const nav = document.getElementById('pagination');
  if (pages <= 1) { nav.innerHTML = ''; return; }
  let html = `<button type="button" data-page="${page - 1}" ${page === 1 ? 'disabled' : ''} aria-label="Предыдущая">←</button>`;
  for (let i = 1; i <= pages; i++) {
    html += `<button type="button" data-page="${i}" class="${i === page ? 'is-active' : ''}" ${i === page ? 'aria-current="page"' : ''}>${i}</button>`;
  }
  html += `<button type="button" data-page="${page + 1}" ${page === pages ? 'disabled' : ''} aria-label="Следующая">→</button>`;
  nav.innerHTML = html;
  nav.querySelectorAll('button:not([disabled])').forEach(b => b.addEventListener('click', () => {
    go(+b.dataset.page);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }));
}
function renderActive(p) {
  const box = document.getElementById('active');
  const items = [];
  FIELDS.forEach(name => {
    if (!p.get(name)) return;
    const text = LABELS[name] ? `${LABELS[name]} ${p.get(name)}` : p.get(name);
    items.push(`<button class="chip" type="button" data-remove="${name}">${esc(text)} ✕</button>`);
  });
  CHIP_GROUPS.forEach(name => (p.get(name) || '').split(',').filter(Boolean).forEach(v =>
    items.push(`<button class="chip" type="button" data-remove="${name}" data-value="${esc(v)}">${esc(v)} ✕</button>`)));
  box.innerHTML = items.join('');
  box.querySelectorAll('[data-remove]').forEach(chip => chip.addEventListener('click', () => {
    const name = chip.dataset.remove;
    if (CHIP_GROUPS.includes(name)) {
      const target = document.querySelector(`[data-name="${name}"] .chip[data-value="${CSS.escape(chip.dataset.value)}"]`);
      target?.classList.remove('is-on');
    } else {
      form.elements[name].value = '';
      if (name === 'brand') fillModels('');
    }
    go(1);
  }));
}

async function load() {
  const p = readUrl();
  renderActive(p);
  const brand = p.get('brand');
  document.getElementById('title').textContent = brand ? (p.get('model') ? `${brand} ${p.get('model')}` : brand) : 'Все автомобили';
  document.title = (brand ? brand + ' — ' : '') + 'Каталог автомобилей — Форвард Авто';
  const results = document.getElementById('results');
  results.setAttribute('aria-busy', 'true');
  try {
    const data = await api('listings?' + p.toString());
    const favs = await getFavoriteIds();
    results.innerHTML = data.items.map(l => card(l, favs)).join('');
    document.getElementById('found').textContent = `${data.total} ${plural(data.total)}`;
    document.getElementById('empty').hidden = data.total > 0;
    renderPagination(data.page, data.pages);
  } catch (e) {
    results.innerHTML = `<p class="form-msg is-error">${esc(e.message)}</p>`;
  }
  results.removeAttribute('aria-busy');
}

// ---------- события ----------
form.addEventListener('submit', e => { e.preventDefault(); go(1); });
sortSelect.addEventListener('change', () => go(1));
document.getElementById('f-brand').addEventListener('change', e => fillModels(e.target.value));
document.querySelectorAll('[data-reset]').forEach(b => b.addEventListener('click', () => {
  history.pushState(null, '', location.pathname);
  load();
}));
window.addEventListener('popstate', load);   // кнопка «Назад» в браузере

// ---------- старт ----------
(async () => {
  try {
    filterData = await api('filters');
    fillSelect(document.getElementById('f-brand'), Object.keys(filterData.brands), 'Любая');
    fillSelect(document.getElementById('f-city'), filterData.cities, 'Весь Казахстан');
    fillSelect(document.getElementById('f-fuel'), filterData.fuels, 'Любое');
    fillSelect(document.getElementById('f-drive'), filterData.drives, 'Любой');
    fillChips(document.getElementById('f-body'), filterData.body_types);
    fillChips(document.getElementById('f-gearbox'), filterData.gearboxes);
  } catch (e) { /* сообщение об ошибке покажет load() */ }
  load();
})();

// На телефоне фильтры свёрнуты в кнопку, после «Показать» сворачиваются снова
const filtersToggle = document.querySelector('.filters__toggle');
function openFilters(open) {
  form.classList.toggle('is-open', open);
  filtersToggle.setAttribute('aria-expanded', open);
}
filtersToggle.addEventListener('click', () => openFilters(!form.classList.contains('is-open')));
form.addEventListener('submit', () => openFilters(false));
