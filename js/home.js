
(async () => {
  const box = document.querySelector('.cars');
  if (!box) return;
  const money = n => Number(n).toLocaleString('ru-RU').replace(/,/g, ' ');
  const when = s => {
    const days = Math.floor((Date.now() - new Date(s.replace(' ', 'T'))) / 86400000);
    return days <= 0 ? 'Сегодня' : days === 1 ? 'Вчера' : `${days} дн. назад`;
  };
  try {
    const { items } = await api('listings?per_page=8');
    if (!items.length) return;
    const favs = await getFavoriteIds();
    box.innerHTML = items.map(l => `
      <div class="car-wrap"><a href="listing.html?id=${l.id}" class="card car">
        <div class="car__photo">
          ${l.photo ? `<img src="${esc(l.thumb || l.photo)}" alt="${esc(l.title)}" class="car__img" loading="lazy" width="900" height="600">`
                    : '<svg viewBox="0 0 200 80" stroke-width="2.5" aria-hidden="true"><use href="#i-car"/></svg>'}
          <span class="tag tag--accent car__when">${when(l.published_at)}</span>
        </div>
        <div class="car__body">
          <div class="car__title">${esc(l.brand)} ${esc(l.model)}<span>${l.year}</span></div>
          <div class="car__price">${money(l.price_kzt)} ₸</div>
          <div class="car__tags"><span class="tag">${money(l.mileage_km)} км</span><span class="tag">${esc(l.gearbox)}</span><span class="tag">${esc(l.fuel)}</span></div>
          <div class="car__city"><svg width="14" height="14" aria-hidden="true"><use href="#i-pin"/></svg>${esc(l.city)}</div>
        </div>
      </a>${favStar(l.id, favs.has(l.id))}</div>`).join('');
  } catch (e) {
    // сервер недоступен — карточки из HTML ведут в каталог
    box.querySelectorAll('a.car[href="#"]').forEach(a => { a.href = 'catalog.html'; });
  }
})();

// Быстрый поиск на главной: марки, модели и города из опубликованных объявлений
(async () => {
  const form = document.querySelector('form.search');
  if (!form) return;
  let data;
  try { data = await api('filters'); } catch (e) { return; }     // без сервера остаются марки из HTML
  const opts = (list, first) => `<option value="">${first}</option>` + list.map(v => `<option>${esc(v)}</option>`).join('');
  form.brand.innerHTML = opts(Object.keys(data.brands).sort(), 'Любая');
  form.city.innerHTML = opts(data.cities, 'Весь Казахстан');
  const fillModels = () => {
    const models = data.brands[form.brand.value] || [];
    form.model.innerHTML = opts(models, form.brand.value ? 'Все модели' : 'Сначала выберите марку');
    form.model.disabled = !form.brand.value;
  };
  form.brand.addEventListener('change', fillModels);
  form.brand.addEventListener('input', fillModels);
  fillModels();
  // пустые поля не тащим в адрес каталога
  form.addEventListener('submit', () => {
    [...form.elements].forEach(el => { if (el.name && !el.value) el.disabled = true; });
  });
  window.addEventListener('pageshow', () => { [...form.elements].forEach(el => { el.disabled = false; }); fillModels(); });
})();
