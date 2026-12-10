/* =====================================================================
   Форвард Авто — вход, регистрация и роли
   Все данные хранятся на сервере в базе SQLite (server.py).
   Браузер только отправляет запросы /api/... и показывает ответ.
   Сайт нужно открывать через сервер: http://localhost:8000
   ===================================================================== */

const ROLES = {
  buyer:  { name: 'Покупатель',    page: 'buyer.html' },
  seller: { name: 'Продавец',      page: 'seller.html' },
  admin:  { name: 'Администратор', page: 'admin.html' }
};

// Запрос к серверу. Ответ — JSON; при ошибке бросает исключение с текстом сервера
async function api(path, data) {
  const options = data === undefined
    ? { credentials: 'same-origin' }
    : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) };
  if (location.protocol === 'file:') throw new Error('Сайт открыт как файл. Запустите сервер (python server.py) и откройте http://localhost:8000');
  let res;
  try { res = await fetch('/api/' + path, options); }
  catch (e) { throw new Error('Нет связи с сервером. Запустите python server.py и откройте http://localhost:8000'); }
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.error || 'Ошибка сервера');
  return json;
}

// Защита от HTML в именах (данные приходят из общей базы)
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// Текущий пользователь (один запрос на страницу)
let currentUserPromise = null;
function getCurrentUser() {
  if (!currentUserPromise) currentUserPromise = api('me').then(r => r.user).catch(() => null);
  return currentUserPromise;
}

// Регистрация
async function register(fields) {
  return (await api('register', fields)).user;
}

// Вход
async function login(loginValue, password) {
  return (await api('login', { login: loginValue, password })).user;
}

// Выход
async function logout() {
  await api('logout', {}).catch(() => {});
  location.href = 'index.html';
}

// Доступ к странице только для нужной роли (сервер тоже проверяет роль)
async function requireRole(...allowed) {
  const user = await getCurrentUser();
  if (!user) { location.replace('login.html'); return null; }
  if (!allowed.includes(user.role)) { location.replace(ROLES[user.role].page); return null; }
  return user;
}

// Смена роли покупатель ↔ продавец
async function switchRole(newRole) {
  try {
    const { user } = await api('role', { role: newRole });
    location.href = ROLES[user.role].page;
  } catch (e) { alert(e.message); }
}
function becomeSeller() { switchRole('seller'); }   // покупатель → продавец
function becomeBuyer()  { switchRole('buyer'); }    // продавец → покупатель

// Шапка: роль, имя и меню профиля
async function renderHeader() {
  const box = document.querySelector('.header__actions');
  if (!box) return;
  const user = await getCurrentUser();
  if (!user) return;
  const role = ROLES[user.role];
  box.innerHTML = `
    <span class="role-badge role-badge--${user.role}">${role.name}</span>
    <div class="profile">
      <button class="profile__btn" type="button" aria-haspopup="menu" aria-expanded="false">
        <span class="avatar">${esc(user.name[0].toUpperCase())}</span>
        <span class="profile__name">${esc(user.name)}</span>
        <svg class="profile__arrow" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </button>
      <div class="profile__menu" role="menu" hidden>
        <div class="profile__info"><strong>${esc(user.name)}</strong><span>${esc(user.phone || user.email)}</span></div>
        <a href="${role.page}" role="menuitem">Личный кабинет</a>
        <a href="#" role="menuitem">Уведомления <span class="counter">2</span></a>
        <a href="#" role="menuitem">Профиль и пароль</a>
        ${user.role === 'seller' ? '<button type="button" role="menuitem" class="profile__switch" onclick="becomeBuyer()">Режим покупателя</button>' : ''}
        ${user.role === 'buyer' ? '<button type="button" role="menuitem" class="profile__switch" onclick="becomeSeller()">Режим продавца</button>' : ''}
        <button type="button" role="menuitem" class="profile__logout" onclick="logout()">Выйти</button>
      </div>
    </div>`;

  // открыть / закрыть меню профиля
  const btn = box.querySelector('.profile__btn');
  const menu = box.querySelector('.profile__menu');
  const setOpen = open => { menu.hidden = !open; btn.setAttribute('aria-expanded', open); };
  btn.addEventListener('click', e => { e.stopPropagation(); setOpen(menu.hidden); });
  document.addEventListener('click', e => { if (!box.contains(e.target)) setOpen(false); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') setOpen(false); });
}

// Заполнить имя, телефон и аватар в кабинете
function fillUser(user) {
  document.querySelectorAll('[data-user-name]').forEach(el => el.textContent = user.name);
  document.querySelectorAll('[data-user-phone]').forEach(el => el.textContent = user.phone);
  document.querySelectorAll('[data-user-email]').forEach(el => el.textContent = user.email);
  document.querySelectorAll('[data-user-avatar]').forEach(el => el.textContent = user.name[0].toUpperCase());
  document.querySelectorAll('[data-logout]').forEach(el => el.addEventListener('click', e => { e.preventDefault(); logout(); }));
}

document.addEventListener('DOMContentLoaded', renderHeader);
