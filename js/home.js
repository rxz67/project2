/* =====================================================================
   Форвард Авто — главная: свежие объявления из базы
   Если сервер не запущен, остаются карточки из HTML.
   ===================================================================== */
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
    box.innerHTML = items.map(l => `
      <a href="listing.html?id=${l.id}" class="card car">
        <div class="car__photo">
          ${l.photo ? `<img src="${esc(l.photo)}" alt="${esc(l.title)}" class="car__img" loading="lazy" width="900" height="600">`
                    : '<svg viewBox="0 0 200 80" stroke-width="2.5" aria-hidden="true"><use href="#i-car"/></svg>'}
          <span class="tag tag--accent car__when">${when(l.published_at)}</span>
        </div>
        <div class="car__body">
          <div class="car__title">${esc(l.brand)} ${esc(l.model)}<span>${l.year}</span></div>
          <div class="car__price">${money(l.price_kzt)} ₸</div>
          <div class="car__tags"><span class="tag">${money(l.mileage_km)} км</span><span class="tag">${esc(l.gearbox)}</span><span class="tag">${esc(l.fuel)}</span></div>
          <div class="car__city"><svg width="14" height="14" aria-hidden="true"><use href="#i-pin"/></svg>${esc(l.city)}</div>
        </div>
      </a>`).join('');
  } catch (e) {
    // сервер недоступен — карточки из HTML ведут в каталог
    box.querySelectorAll('a.car[href="#"]').forEach(a => { a.href = 'catalog.html'; });
  }
})();
