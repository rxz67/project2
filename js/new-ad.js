
const $ = id => document.getElementById(id);
const form = $('ad-form');
const MAX_PHOTOS = 8;
const CHOICES = ['body_type', 'gearbox', 'fuel', 'drive'];   // списки приходят из справочников админки
let photos = [];
let brands = {};
const editId = new URLSearchParams(location.search).get('id');
let editing = null;
let published = false;

function showOnly(id) {
  ['loading', 'need-seller', 'need-phone', 'is-admin', 'done', 'form-box'].forEach(x => { $(x).hidden = x !== id; });
}

function showMsg(text, ok) {
  $('msg').textContent = text;
  $('msg').className = 'form-msg ' + (ok ? 'is-ok' : 'is-error');
}

(async () => {
  let user;
  try { user = await getCurrentUser(); } catch (e) { user = null; }
  if (!user) {                                   // гость → вход, потом обратно сюда
    location.replace('login.html?next=' + encodeURIComponent('new-ad.html' + location.search));
    return;
  }
  if (user.role === 'admin') return showOnly('is-admin');
  if (user.role === 'buyer') return showOnly('need-seller');
  if (!user.phone_verified) return askPhone(user);       // ТЗ: объявление — после подтверждения телефона
  $('c-name').value = user.name;
  $('c-phone').value = user.phone || '';
  showOnly('form-box');
  await loadDicts();
  if (editId) loadForEdit(user);
})();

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
  const pending = l.pending_change;       // неодобренная правка — показываем её, а не опубликованную версию
  if (pending) {
    Object.assign(l, pending.data);
    l.photos = pending.photos;
  }
  document.title = 'Редактирование — Форвард Авто';
  const set = (name, value) => { if (value !== null && value !== undefined) form[name].value = value; };
  // значение могло быть скрыто в справочнике после подачи — оставляем его в списке
  ['brand', 'city', ...CHOICES].forEach(n => keepOption(form[n], l[n]));
  set('brand', l.brand);
  fillModels();
  keepOption(form.model, l.model);
  ['model', 'generation', 'trim_level', 'vin', 'description', 'city'].forEach(n => set(n, l[n]));
  set('year', l.year);
  CHOICES.forEach(n => set(n, l[n]));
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
    published = true;
    $('form-title').textContent = 'Редактирование';
    note.textContent = pending && pending.status === 'rejected'
      ? 'Модератор отклонил изменения: ' + (pending.moderator_comment || 'без комментария') + '. Исправьте и отправьте снова — покупатели пока видят прежнюю версию.'
      : pending
        ? 'Изменения уже на проверке. Если поправите ещё раз, модератор увидит последнюю версию.'
        : 'Цена и город обновятся в каталоге сразу. Изменения характеристик, описания и фото уйдут на проверку — до одобрения покупатели видят прежнюю версию.';
    $('send-btn').textContent = 'Сохранить изменения';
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

$('to-seller').addEventListener('click', async () => {
  try {
    await api('role', { role: 'seller' });
    location.reload();
  } catch (e) {
    $('role-msg').textContent = e.message;
    $('role-msg').className = 'form-msg is-error';
  }
});

// Подтверждение телефона кодом (для аккаунтов, созданных до входа по телефону)
function askPhone(user) {
  $('np-phone').textContent = user.phone;
  showOnly('need-phone');
  const f = $('np-form');
  let sent = false;
  f.addEventListener('submit', async e => {
    e.preventDefault();
    $('np-btn').disabled = true;
    try {
      if (!sent) {
        const res = await api('auth/send-code', { phone: user.phone });
        sent = true;
        f.code.hidden = false;
        f.code.focus();
        $('np-btn').textContent = 'Подтвердить';
        $('np-test').hidden = !res.test_code;
        if (res.test_code) $('np-test').innerHTML = `Тестовый режим, SMS не отправлено. Ваш код: <b>${res.test_code}</b>`;
        $('np-msg').textContent = '';
      } else {
        await api('auth/verify', { phone: user.phone, code: f.code.value });
        location.reload();
      }
    } catch (err) {
      $('np-msg').textContent = err.message;
      $('np-msg').className = 'form-msg is-error';
    } finally { $('np-btn').disabled = false; }
  });
}

// Справочники: марки и модели, города, кузов, коробка, топливо, привод
async function loadDicts() {
  let d;
  try { d = await api('dictionaries'); } catch (e) { return showMsg('Не удалось загрузить списки: ' + e.message); }
  brands = d.brands;
  const opts = list => list.map(v => `<option>${esc(v)}</option>`).join('');
  form.brand.innerHTML = '<option value="">Выберите марку</option>' + opts(Object.keys(brands)) + `<option value="${OTHER}">Другая марка…</option>`;
  form.city.innerHTML = '<option value="">Выберите город</option>' + opts(d.city);
  CHOICES.forEach(n => { form[n].innerHTML = '<option value="">Выберите</option>' + opts(d[n]); });
  fillModels();
}
// Марки или модели нет в списке — продавец вписывает её сам (проверит модератор)
const OTHER = '__other';
function fillModels() {
  const models = brands[form.brand.value] || [];
  form.model.innerHTML = form.brand.value
    ? '<option value="">Выберите модель</option>' + models.map(m => `<option>${esc(m)}</option>`).join('') + `<option value="${OTHER}">Другая модель…</option>`
    : '<option value="">Сначала выберите марку</option>';
  form.model.disabled = !form.brand.value;
  toggleOther();
}
function toggleOther() {
  const newBrand = form.brand.value === OTHER;
  const newModel = newBrand || form.model.value === OTHER;
  form.brand_other.hidden = !newBrand;
  form.brand_other.required = newBrand;
  form.model.hidden = newBrand;
  form.model.required = !newBrand;
  form.model_other.hidden = !newModel;
  form.model_other.required = newModel;
}
function carName() {
  const newBrand = form.brand.value === OTHER;
  return {
    brand: (newBrand ? form.brand_other.value : form.brand.value).trim(),
    model: (newBrand || form.model.value === OTHER ? form.model_other.value : form.model.value).trim(),
  };
}
form.model.addEventListener('change', () => {
  toggleOther();
  if (form.model.value === OTHER) form.model_other.focus();
});
function keepOption(select, value) {
  if (value && ![...select.options].some(o => o.value === value)) select.insertAdjacentHTML('beforeend', `<option>${esc(value)}</option>`);
}
form.brand.addEventListener('change', () => { fillModels(); updateProgress(); if (form.brand.value === OTHER) form.brand_other.focus(); });
form.brand.addEventListener('input', () => { fillModels(); updateProgress(); });
// браузер мог сам подставить марку (возврат «назад», обновление страницы) — тогда подгружаем модели при нажатии на поле
['focus', 'mousedown'].forEach(ev => form.model.addEventListener(ev, () => {
  if (form.brand.value && form.model.options.length <= 1) fillModels();
}));
window.addEventListener('pageshow', () => { if (form.brand.value && form.model.options.length <= 1) fillModels(); });

const thisYear = new Date().getFullYear();
for (let y = thisYear + 1; y >= 1950; y--) form.year.insertAdjacentHTML('beforeend', `<option>${y}</option>`);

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

const SLOTS = 4;
function renderPhotos() {
  const add = $('add-photo');
  $('photos').querySelectorAll('.newad__photo, .newad__slot').forEach(el => el.remove());
  photos.forEach((src, i) => {
    add.insertAdjacentHTML('beforebegin', `
      <figure class="newad__photo">
        <img src="${src}" alt="Фото ${i + 1}">
        ${i === 0 ? '<span class="newad__main">Главное</span>' : `<button type="button" class="newad__photo-btn" data-main="${i}">Сделать главным</button>`}
        <button type="button" class="newad__remove" data-remove="${i}" aria-label="Удалить фото ${i + 1}">×</button>
        <span class="newad__move">
          <button type="button" data-move="${i}" data-dir="-1" aria-label="Сдвинуть фото ${i + 1} влево" ${i === 0 ? 'disabled' : ''}>←</button>
          <button type="button" data-move="${i}" data-dir="1" aria-label="Сдвинуть фото ${i + 1} вправо" ${i === photos.length - 1 ? 'disabled' : ''}>→</button>
        </span>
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
  const move = e.target.closest('[data-move]');
  if (move) {                       // поменять фото местами с соседним
    const i = +move.dataset.move, j = i + +move.dataset.dir;
    [photos[i], photos[j]] = [photos[j], photos[i]];
  }
  if (remove || main || move) renderPhotos();
  if (e.target.closest('.newad__slot')) $('photo-input').click();   // пустая ячейка тоже открывает выбор фото
});

function stepsDone() {
  return {
    car: !!(carName().brand && carName().model && form.year.value && form.mileage_km.value),
    specs: CHOICES.every(k => form[k].value),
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

function collect() {
  const f = new FormData(form);
  const num = name => (f.get(name) || '').replace(/\D/g, '');
  return {
    ...carName(), year: num('year'),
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

function firstProblem(draft) {
  const done = stepsDone();
  if (draft) {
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
  const problem = firstProblem(draft);
  if (problem) {
    const step = document.querySelector(`.newad__step[data-step="${problem}"]`);
    step.classList.add('is-error');
    step.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return showMsg(PROBLEM_TEXT[problem]);
  }
  const buttons = [$('send-btn'), $('draft-btn')];
  buttons.forEach(b => { b.disabled = true; });
  showMsg(draft ? 'Сохраняем черновик…' : 'Отправляем…', true);
  try {
    const body = { ...collect(), draft };
    const res = await api(editing ? 'listings/' + editing.id : 'listings', body);
    $('done-link').href = 'listing.html?id=' + res.id;
    document.querySelector('#done .btn-o[href="new-ad.html"]').hidden = !!editing;
    if (published && res.change === 'pending') {
      $('done-title').textContent = 'Изменения отправлены на проверку';
      $('done-text').textContent = 'Желаем быстрой и удачной продажи! Новая версия объявления появится сразу после проверки.';
    } else if (published) {
      $('done-title').textContent = 'Изменения сохранены';
      $('done-text').textContent = 'Желаем быстрой и удачной продажи!';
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

    const old = e.message === 'Доступ только для администратора' || e.message === 'Не найдено' || e.message === 'Неверный запрос';
    showMsg(old ? 'Сервер запущен со старой версией. Остановите его (Ctrl+C) и снова выполните py server.py' : e.message);
  } finally {
    buttons.forEach(b => { b.disabled = false; });
  }
}

form.addEventListener('submit', e => { e.preventDefault(); send(false); });
$('draft-btn').addEventListener('click', () => send(true));
