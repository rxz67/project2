/* =====================================================================
   Форвард Авто — страница объявления
   listing.html?id=5 → данные из базы через /api/listings/5
   ===================================================================== */

const id = parseInt(new URLSearchParams(location.search).get('id'), 10);
const $ = sel => document.getElementById(sel);
const money = n => Number(n).toLocaleString('ru-RU').replace(/,/g, ' ');
const formatDate = s => new Date(s.replace(' ', 'T')).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });

function showMsg(text, ok) {
  $('msg').textContent = text;
  $('msg').className = 'form-msg ' + (ok ? 'is-ok' : 'is-error');
}

// Без входа — на страницу входа, потом обратно сюда
async function needLogin() {
  if (await getCurrentUser()) return false;
  location.href = 'login.html?next=' + encodeURIComponent('listing.html?id=' + id);
  return true;
}

// Кнопка «Назад»: вернуться к той же выдаче каталога (фильтры сохраняются в адресе)
if (document.referrer.includes('catalog.html')) {
  $('back').addEventListener('click', e => { e.preventDefault(); history.back(); });
}

function smallCard(l) {
  const photo = l.photo
    ? `<img src="${esc(l.photo)}" alt="${esc(l.title)}" class="car__img" loading="lazy" width="900" height="600">`
    : `<svg viewBox="0 0 200 80" stroke-width="2.5" aria-hidden="true"><use href="#i-car"/></svg>`;
  return `
    <a href="listing.html?id=${l.id}" class="card car">
      <div class="car__photo">${photo}</div>
      <div class="car__body">
        <div class="car__title">${esc(l.brand)} ${esc(l.model)}<span>${l.year}</span></div>
        <div class="car__price">${money(l.price_kzt)} ₸</div>
        <div class="car__city"><svg width="14" height="14" aria-hidden="true"><use href="#i-pin"/></svg>${esc(l.city)}</div>
      </div>
    </a>`;
}

function render(l, similar) {
  const sold = l.status === 'sold';
  document.title = `${l.title} — ${money(l.price_kzt)} ₸, ${l.city} — Форвард Авто`;
  $('title').textContent = l.title;
  $('price').textContent = money(l.price_kzt) + ' ₸';
  // Галерея: большое фото + миниатюры (если фото несколько)
  const photos = l.photos && l.photos.length ? l.photos : [];
  const showPhoto = src => {
    $('photo').innerHTML = (src
      ? `<img src="${esc(src)}" alt="${esc(l.title)}">`
      : `<svg viewBox="0 0 200 80" stroke-width="1.8" aria-hidden="true"><use href="#i-car"/></svg>`) +
      (sold ? '<span class="ad__sold">Продано</span>' : '');
  };
  showPhoto(photos[0]);
  if (photos.length > 1) {
    $('thumbs').innerHTML = photos.map((p, i) =>
      `<button type="button" class="ad__thumb${i ? '' : ' is-on'}" data-i="${i}" aria-label="Фото ${i + 1}"><img src="${esc(p)}" alt=""></button>`).join('');
    $('thumbs').hidden = false;
    $('thumbs').addEventListener('click', e => {
      const b = e.target.closest('.ad__thumb');
      if (!b) return;
      $('thumbs').querySelectorAll('.ad__thumb').forEach(x => x.classList.toggle('is-on', x === b));
      showPhoto(photos[+b.dataset.i]);
    });
  }

  // Своё объявление, которое ещё не опубликовано, видит только владелец (и админ)
  const STATUS_NOTE = {
    moderation: 'Объявление на проверке у модератора. Покупатели увидят его после публикации.',
    draft: 'Это черновик. Его видите только вы.',
    needs_fix: 'Модератор вернул объявление на исправление.',
    blocked: 'Объявление заблокировано модератором.',
  };
  if (STATUS_NOTE[l.status]) {
    $('status-note').textContent = STATUS_NOTE[l.status];
    $('status-note').hidden = false;
  }

  const tags = [];
  const STATUS_TAG = { moderation: 'На модерации', draft: 'Черновик', needs_fix: 'На исправлении', blocked: 'Заблокировано' };
  if (sold) tags.push('<span class="tag ad__tag-sold">Продано</span>');
  else if (STATUS_TAG[l.status]) tags.push(`<span class="tag">${STATUS_TAG[l.status]}</span>`);
  else tags.push('<span class="tag tag--accent">Проверено</span>');
  if (l.bargain && !sold) tags.push('<span class="tag">Торг</span>');
  tags.push(`<span class="tag">${esc(l.city)}</span>`);
  $('tags').innerHTML = tags.join('');

  const specs = [
    ['Год', l.year], ['Пробег', l.mileage_km != null ? money(l.mileage_km) + ' км' : null],
    ['Кузов', l.body_type], ['Коробка', l.gearbox], ['Топливо', l.fuel], ['Привод', l.drive],
    ['Двигатель', l.engine], ['Цвет', l.color], ['Поколение', l.generation], ['Комплектация', l.trim_level], ['VIN', l.vin]
  ].filter(([, v]) => v);
  $('specs').innerHTML = specs.map(([k, v]) => `<div class="ad__spec"><span>${k}</span><strong>${esc(v)}</strong></div>`).join('');

  $('description').textContent = l.description || 'Продавец не добавил описание.';
  $('meta').textContent = `Объявление № ${l.id}` + (l.published_at ? ` · опубликовано ${formatDate(l.published_at)}` : '') +
    ` · ${l.views_count} просмотров`;

  $('seller-name').textContent = l.seller;
  $('seller-avatar').textContent = (l.seller || '?')[0].toUpperCase();

  // Телефон: по нажатию; у проданного скрыт (требование ТЗ)
  if (sold) {
    $('phone-box').innerHTML = '<p class="ad__note">Автомобиль продан, контакты продавца скрыты.</p>';
  } else if (l.status !== 'published') {
    $('phone-box').innerHTML = '<p class="ad__note">Телефон появится после публикации.</p>';
  } else if (!l.phone_available) {
    $('phone-box').innerHTML = '<p class="ad__note">Продавец скрыл номер телефона.</p>';
  } else {
    $('phone-box').innerHTML = '<button class="btn ad__call" type="button" id="show-phone">Показать телефон</button>';
    $('show-phone').addEventListener('click', async () => {
      try {
        const { phone } = await api(`listings/${id}/phone`);
        const pretty = phone.replace(/^\+7(\d{3})(\d{3})(\d{2})(\d{2})$/, '+7 ($1) $2-$3-$4');
        $('phone-box').innerHTML = `<a class="btn ad__call" href="tel:${esc(phone)}">${esc(pretty)} · Позвонить</a>`;
      } catch (e) { showMsg(e.message); }
    });
  }

  setFav(l.is_favorite);
  $('ad').hidden = false;

  if (similar.length) {
    $('similar').innerHTML = similar.map(smallCard).join('');
    $('similar-box').hidden = false;
  }
}

function setFav(on) {
  $('fav').textContent = on ? '★ В избранном' : '☆ В избранное';
  $('fav').setAttribute('aria-pressed', on);
  $('fav').classList.toggle('is-on', on);
}

// Избранное — хранится в базе у пользователя
$('fav').addEventListener('click', async () => {
  if (await needLogin()) return;
  try {
    const { is_favorite } = await api(`favorites/${id}`, {});
    setFav(is_favorite);
    showMsg(is_favorite ? 'Добавлено в избранное' : 'Убрано из избранного', true);
  } catch (e) { showMsg(e.message); }
});

// Жалоба — только после входа
$('complain-btn').addEventListener('click', async () => {
  if (await needLogin()) return;
  $('complaint').hidden = !$('complaint').hidden;
});
$('complaint').addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api('complaints', { listing_id: id, reason: f.get('reason'), comment: f.get('comment') });
    e.target.reset();
    e.target.hidden = true;
    showMsg('Жалоба отправлена. Модератор её рассмотрит.', true);
  } catch (err) { showMsg(err.message); }
});

// Загрузка объявления
(async () => {
  if (!id) { $('not-found').hidden = false; return; }
  try {
    const { listing, similar } = await api('listings/' + id);
    render(listing, similar);
  } catch (e) {
    // Старый сервер не знает этот адрес и отвечает просто «Не найдено»
    if (e.message === 'Не найдено' || e.message === 'Доступ только для администратора') {
      $('not-found').querySelector('h2').textContent = 'Сервер нужно перезапустить';
      $('not-found').querySelector('p').textContent =
        'Сервер запущен со старой версией файлов. Остановите его (Ctrl+C) и снова выполните py server.py.';
    } else if (e.message && !e.message.includes('не найдено')) {
      $('not-found').querySelector('p').textContent = e.message;
    }
    $('not-found').hidden = false;
  }
})();
