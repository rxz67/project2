
const $ = id => document.getElementById(id);
const form = $('ad-form');
const MAX_PHOTOS = 8;
const CITIES = ['Алматы', 'Астана', 'Шымкент', 'Караганда', 'Актобе', 'Атырау', 'Павлодар',
  'Усть-Каменогорск', 'Костанай', 'Тараз', 'Семей', 'Кызылорда', 'Уральск', 'Актау', 'Туркестан'];
const CHOICES = {
  body_type: ['Седан', 'Кроссовер', 'Внедорожник', 'Хэтчбек', 'Универсал', 'Минивэн', 'Купе', 'Пикап'],
  gearbox: ['Автомат', 'Механика', 'Вариатор', 'Робот'],
  fuel: ['Бензин', 'Дизель', 'Гибрид', 'Газ', 'Электро'],
  drive: ['Передний', 'Задний', 'Полный'],
};
let photos = [];        // фото в виде data:image/jpeg;base64,...
let brands = {};        // марка → модели (подсказки из каталога)
const editId = new URLSearchParams(location.search).get('id');   // new-ad.html?id=5 — редактирование
let editing = null;     // объявление, которое редактируем
let priceOnly = false;  // опубликованное: меняем только цену и город

function showOnly(id) {
  ['loading', 'need-seller', 'is-admin', 'done', 'form-box'].forEach(x => { $(x).hidden = x !== id; });
}

function showMsg(text, ok) {
  $('msg').textContent = text;
  $('msg').className = 'form-msg ' + (ok ? 'is-ok' : 'is-error');
}

// ---------- Кто зашёл ----------
(async () => {
  let user;
  try { user = await getCurrentUser(); } catch (e) { user = null; }
  if (!user) {                                   // гость → вход, потом обратно сюда
    location.replace('login.html?next=' + encodeURIComponent('new-ad.html' + location.search));
    return;
  }
  if (user.role === 'admin') return showOnly('is-admin');
  if (user.role === 'buyer') return showOnly('need-seller');
  $('c-name').value = user.name;
  $('c-phone').value = user.phone || '';
  showOnly('form-box');
  loadHints();
  if (editId) loadForEdit(user);
})();

// ---------- Редактирование ----------
async function loadForEdit(user) {
  showOnly('loading');
  let l;
  try { ({ listing: l } = await api('listings/' + encodeURIComponent(editId))); } catch (e) { l = null; }
  if (!l || l.user_id !== user.id) {
    $('loading').innerHTML = '<h2>Объявление не найдено</h2><p class="muted">Редактировать можно только свои объявления.</p><a href="seller.html" class="btn">В личный кабинет</a>';
    return;
  }
  if (!['draft', 'needs_fix', 'withdrawn', 'published'].includes(l.status)) {
    $('loading').innerHTML = '<h2>Сейчас это объявление нельзя редактировать</h2><p class="muted">Объявление на проверке, продано или заблокировано.</p><a href="seller.html" class="btn">В личный кабинет</a>';
    return;
  }
  editing = l;
  document.title = 'Редактирование — Форвард Авто';
  const set = (name, value) => { if (value !== null && value !== undefined) form[name].value = value; };
  ['brand', 'model', 'generation', 'trim_level', 'vin', 'description', 'city'].forEach(n => set(n, l[n]));
  set('year', l.year);
  ['body_type', 'gearbox', 'fuel', 'drive'].forEach(n => set(n, l[n]));
  if (l.color && ![...form.color.options].some(o => o.value === l.color)) form.color.insertAdjacentHTML('beforeend', `<option>${esc(l.color)}</option>`);
  set('color', l.color);
  const fmt = n => Number(n).toLocaleString('ru-RU').replace(/\s/g, ' ');
  form.mileage_km.value = fmt(l.mileage_km);
  form.price_kzt.value = fmt(l.price_kzt);
  const engine = l.engine || '';                      // «2,5 л, 181 л.с.» → 2,5 и 181
  form.volume.value = (engine.match(/([\d,.]+)\s*л(?!\.)/) || [])[1] || '';
  form.power.value = (engine.match(/(\d+)\s*л\.с\./) || [])[1] || '';
  form.bargain.checked = !!l.bargain;
  form.show_phone.checked = !!l.show_phone;
  form.show_vin.checked = !!l.show_vin;
  form.description.dispatchEvent(new Event('input'));
  photos = [...(l.photos || [])];
  renderPhotos();

  const note = $('edit-note');
  if (l.status === 'published') {
    priceOnly = true;
    $('form-title').textContent = 'Цена и город';
    note.textContent = 'Объявление опубликовано: цена и город обновятся в каталоге сразу. Чтобы изменить характеристики, описание или фото, снимите объявление с публикации — после правки оно уйдёт на повторную проверку.';
    document.querySelectorAll('.newad__step').forEach(step => { step.hidden = step.dataset.step !== 'price'; });
    form.bargain.closest('.check').hidden = true;
    form.description.closest('.field').hidden = true;
    $('desc-count').hidden = true;
    document.querySelector('.newad__aside').hidden = true;
    $('send-btn').textContent = 'Сохранить';
    $('draft-btn').hidden = true;
  } else {
    $('form-title').textContent = 'Редактирование';
    note.textContent = l.status === 'needs_fix' && l.moderator_comment
      ? 'Модератор вернул объявление. Что исправить: ' + l.moderator_comment
      : 'После отправки объявление снова пройдёт проверку модератора.';
  }
  note.hidden = false;
  showOnly('form-box');
  updateProgress();
}

// Покупатель → продавец, и остаёмся на этой странице
$('to-seller').addEventListener('click', async () => {
  try {
    await api('role', { role: 'seller' });
    location.reload();
  } catch (e) {
    $('role-msg').textContent = e.message;
    $('role-msg').className = 'form-msg is-error';
  }
});

// ---------- Подсказки и списки ----------
async function loadHints() {
  try {
    ({ brands } = await api('filters'));
    $('brands').innerHTML = Object.keys(brands).map(b => `<option value="${esc(b)}">`).join('');
  } catch (e) { /* без подсказок форма тоже работает */ }
}
form.brand.addEventListener('input', () => {
  const models = brands[form.brand.value.trim()] || [];
  $('models').innerHTML = models.map(m => `<option value="${esc(m)}">`).join('');
});

form.city.insertAdjacentHTML('beforeend', CITIES.map(c => `<option>${c}</option>`).join(''));

// Выпадающие списки: кузов, коробка, топливо, привод, год
document.querySelectorAll('select[data-choices]').forEach(sel => {
  sel.innerHTML = '<option value="">Выберите</option>' + CHOICES[sel.name].map(v => `<option>${v}</option>`).join('');
});
const thisYear = new Date().getFullYear();
for (let y = thisYear + 1; y >= 1950; y--) form.year.insertAdjacentHTML('beforeend', `<option>${y}</option>`);

// Пробел между разрядами: 12400000 → 12 400 000
document.querySelectorAll('[data-money]').forEach(input => {
  input.addEventListener('input', () => {
    const digits = input.value.replace(/\D/g, '');
    input.value = digits ? Number(digits).toLocaleString('ru-RU').replace(/\s/g, ' ') : '';
  });
});
form.vin.addEventListener('input', () => { form.vin.value = form.vin.value.toUpperCase().replace(/[^A-Z0-9]/g, ''); });
form.power.addEventListener('input', () => { form.power.value = form.power.value.replace(/\D/g, ''); });

form.description.addEventListener('input', () => {
  $('desc-count').textContent = `${form.description.value.length} / 3000`;
});

// ---------- Фото ----------
// Уменьшаем на телефоне/компьютере до 1600 px, чтобы загрузка была быстрой
function resize(file) {
  return new Promise((resolve, reject) => {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type)) return reject(new Error(`«${file.name}» — нужен JPG, PNG или WEBP`));
    if (file.size > 15 * 1024 * 1024) return reject(new Error(`«${file.name}» больше 15 МБ`));
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.width, img.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(img.width * k);
      canvas.height = Math.round(img.height * k);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      resolve(canvas.toDataURL('image/jpeg', 0.85));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error(`Не удалось открыть «${file.name}»`)); };
    img.src = url;
  });
}

$('photo-input').addEventListener('change', async e => {
  const files = [...e.target.files];
  e.target.value = '';
  for (const file of files) {
    if (photos.length >= MAX_PHOTOS) { showMsg(`Можно добавить до ${MAX_PHOTOS} фото`); break; }
    try { photos.push(await resize(file)); } catch (err) { showMsg(err.message); }
  }
  renderPhotos();
});

const SLOTS = 4;   // пустые ячейки, как в макете
function renderPhotos() {
  const add = $('add-photo');
  $('photos').querySelectorAll('.newad__photo, .newad__slot').forEach(el => el.remove());
  photos.forEach((src, i) => {
    add.insertAdjacentHTML('beforebegin', `
      <figure class="newad__photo">
        <img src="${src}" alt="Фото ${i + 1}">
        ${i === 0 ? '<span class="newad__main">Главное</span>' : `<button type="button" class="newad__photo-btn" data-main="${i}">Сделать главным</button>`}
        <button type="button" class="newad__remove" data-remove="${i}" aria-label="Удалить фото ${i + 1}">×</button>
      </figure>`);
  });
  for (let i = photos.length; i < SLOTS; i++) {
    add.insertAdjacentHTML('beforebegin',
      `<button type="button" class="newad__slot${i === 0 ? ' newad__slot--main' : ''}" aria-label="Добавить фото">${i === 0 ? '<span class="newad__main">Главное</span>' : `<span class="newad__slot-num">${i + 1}</span>`}</button>`);
  }
  add.hidden = photos.length >= MAX_PHOTOS;
  updateProgress();
}
renderPhotos();

$('photos').addEventListener('click', e => {
  const remove = e.target.closest('[data-remove]');
  const main = e.target.closest('[data-main]');
  if (remove) photos.splice(+remove.dataset.remove, 1);
  if (main) photos.unshift(photos.splice(+main.dataset.main, 1)[0]);
  if (remove || main) renderPhotos();
  if (e.target.closest('.newad__slot')) $('photo-input').click();   // пустая ячейка тоже открывает выбор фото
});

// ---------- Прогресс заполнения ----------
function stepsDone() {
  return {
    car: !!(form.brand.value.trim() && form.model.value.trim() && form.year.value && form.mileage_km.value),
    specs: Object.keys(CHOICES).every(k => form[k].value),
    photos: photos.length > 0,
    price: !!(form.price_kzt.value && form.city.value && form.description.value.trim()),
    contacts: true,
  };
}

function updateProgress() {
  const done = stepsDone();
  const count = Object.values(done).filter(Boolean).length;
  const percent = Math.round(count / 5 * 100);
  $('percent').textContent = percent + '%';
  $('bar').style.width = percent + '%';
  $('checklist').querySelectorAll('li').forEach(li => li.classList.toggle('is-done', done[li.dataset.step]));
  // шаг исправили — убираем красную рамку и ошибку
  document.querySelectorAll('.newad__step.is-error').forEach(step => {
    if (done[step.dataset.step]) { step.classList.remove('is-error'); $('msg').textContent = ''; }
  });
}
form.addEventListener('input', updateProgress);
form.addEventListener('change', updateProgress);

// ---------- Отправка ----------
function collect() {
  const f = new FormData(form);
  const num = name => (f.get(name) || '').replace(/\D/g, '');
  return {
    brand: f.get('brand').trim(), model: f.get('model').trim(), year: num('year'),
    mileage_km: num('mileage_km'), price_kzt: num('price_kzt'), city: f.get('city'),
    body_type: f.get('body_type'), gearbox: f.get('gearbox'), fuel: f.get('fuel'), drive: f.get('drive'),
    generation: f.get('generation').trim(), trim_level: f.get('trim_level').trim(),
    vin: f.get('vin').trim(), show_vin: f.get('show_vin') === 'on',
    volume: f.get('volume').trim(), power: num('power'), color: f.get('color'),
    description: f.get('description').trim(),
    bargain: f.get('bargain') === 'on', show_phone: f.get('show_phone') === 'on',
    photos,
  };
}

// Подсветить первый незаполненный шаг
function firstProblem(draft) {
  const done = stepsDone();
  if (draft) {   // для черновика описание и фото не обязательны
    if (!done.car) return 'car';
    if (!done.specs) return 'specs';
    if (!(form.price_kzt.value && form.city.value)) return 'price';
    return null;
  }
  const order = ['car', 'specs', 'photos', 'price'];
  return order.find(step => !done[step]);
}

const PROBLEM_TEXT = {
  car: 'Заполните марку, модель, год и пробег',
  specs: 'Выберите тип кузова, коробку, топливо и привод',
  photos: 'Добавьте хотя бы одно фото',
  price: 'Укажите цену, город и описание',
};

async function send(draft) {
  document.querySelectorAll('.newad__step.is-error').forEach(s => s.classList.remove('is-error'));
  const problem = priceOnly ? (form.price_kzt.value && form.city.value ? null : 'price') : firstProblem(draft);
  if (problem) {
    const step = document.querySelector(`.newad__step[data-step="${problem}"]`);
    step.classList.add('is-error');
    step.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return showMsg(priceOnly ? 'Укажите цену и город' : PROBLEM_TEXT[problem]);
  }
  const buttons = [$('send-btn'), $('draft-btn')];
  buttons.forEach(b => { b.disabled = true; });
  showMsg(draft ? 'Сохраняем черновик…' : 'Отправляем…', true);
  try {
    const body = priceOnly ? { price_kzt: form.price_kzt.value.replace(/\D/g, ''), city: form.city.value } : { ...collect(), draft };
    const res = await api(editing ? 'listings/' + editing.id : 'listings', body);
    $('done-link').href = 'listing.html?id=' + res.id;
    document.querySelector('#done .btn-o[href="new-ad.html"]').hidden = !!editing;
    if (priceOnly) {
      $('done-title').textContent = 'Цена и город обновлены';
      $('done-text').textContent = 'Изменения уже видны в каталоге.';
    } else if (editing && !draft) {
      $('done-title').textContent = 'Объявление отправлено на повторную проверку';
      $('done-text').textContent = 'Модератор проверит изменения. Статус видно в личном кабинете.';
    } else if (draft) {
      $('done-title').textContent = 'Черновик сохранён';
      $('done-text').textContent = 'Его видите только вы — объявление не попадёт в каталог и к модератору.';
    }
    showOnly('done');
    window.scrollTo({ top: 0 });
  } catch (e) {
    // старый сервер не знает этот запрос
    const old = e.message === 'Доступ только для администратора' || e.message === 'Не найдено' || e.message === 'Неверный запрос';
    showMsg(old ? 'Сервер запущен со старой версией. Остановите его (Ctrl+C) и снова выполните py server.py' : e.message);
  } finally {
    buttons.forEach(b => { b.disabled = false; });
  }
}

form.addEventListener('submit', e => { e.preventDefault(); send(false); });
$('draft-btn').addEventListener('click', () => send(true));
