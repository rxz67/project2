const ROLES = {
  buyer:  { name: 'Покупатель',    page: 'buyer.html' },
  seller: { name: 'Продавец',      page: 'seller.html' },
  admin:  { name: 'Администратор', page: 'index.html' }
};

//Роль админа
const DEFAULT_USERS = [
  { name: 'Администратор', phone: '+77009999999', email: 'admin@forward.kz', role: 'admin',
    passHash: '41e5653fc7aeb894026d6bb7b2db7f65902b454945fa8fd65a6327047b5277fb' }
];

function getUsers() {
  try { return JSON.parse(localStorage.getItem('fa_users')) || DEFAULT_USERS.slice(); }
  catch (e) { return DEFAULT_USERS.slice(); }
}
function saveUsers(list) { localStorage.setItem('fa_users', JSON.stringify(list)); }
function getCurrentUser() {
  try { return JSON.parse(localStorage.getItem('fa_current')); } catch (e) { return null; }
}
function setCurrentUser(u) {
  const { passHash, ...safe } = u;
  localStorage.setItem('fa_current', JSON.stringify(safe));
}
function logout() { localStorage.removeItem('fa_current'); location.href = 'index.html'; }

async function hashPassword(password) {
  const bytes = new TextEncoder().encode(password);
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
}
const normalizePhone = p => p.replace(/[^\d+]/g, '');

//Регистрация
async function register({ name, phone, email, password, role }) {
  if (!['buyer', 'seller'].includes(role)) throw new Error('Выберите роль: покупатель или продавец');
  const users = getUsers();
  phone = normalizePhone(phone);
  email = email.trim().toLowerCase();
  if (users.some(u => u.phone === phone)) throw new Error('Этот телефон уже зарегистрирован');
  if (users.some(u => u.email === email)) throw new Error('Этот email уже зарегистрирован');
  const user = { name: name.trim(), phone, email, role, passHash: await hashPassword(password),
                 createdAt: new Date().toISOString() };
  users.push(user);
  saveUsers(users);
  setCurrentUser(user);
  return user;
}

//Вход
async function login(loginValue, password) {
  const value = loginValue.trim().toLowerCase();
  const phone = normalizePhone(value);
  const user = getUsers().find(u => u.email === value || u.phone === phone);
  if (!user || user.passHash !== await hashPassword(password)) throw new Error('Неверный логин или пароль');
  setCurrentUser(user);
  return user;
}

//Доступ к странице от выбранной роли
function requireRole(...allowed) {
  const user = getCurrentUser();
  if (!user) { location.replace('login.html'); return null; }
  if (!allowed.includes(user.role)) { location.replace(ROLES[user.role].page); return null; }
  return user;
}

//Выбор продавца
function switchRole(newRole) {
  const user = getCurrentUser();
  const users = getUsers();
  const stored = users.find(u => u.email === user.email);
  if (stored) { stored.role = newRole; saveUsers(users); setCurrentUser(stored); }
  location.href = ROLES[newRole].page;
}
function becomeSeller() { switchRole('seller'); }   // покупатель → продавец
function becomeBuyer()  { switchRole('buyer'); }    // продавец → покупатель (объявления сохраняются)

//Шапка
function renderHeader() {
  const user = getCurrentUser();
  const box = document.querySelector('.header__actions');
  if (!user || !box) return;
  const role = ROLES[user.role];
  const cabinetLink = role.page !== 'index.html' ? `<a href="${role.page}" role="menuitem">Личный кабинет</a>` : '';
  box.innerHTML = `
    <span class="role-badge role-badge--${user.role}">${role.name}</span>
    <div class="profile">
      <button class="profile__btn" type="button" aria-haspopup="menu" aria-expanded="false">
        <span class="avatar">${user.name[0].toUpperCase()}</span>
        <span class="profile__name">${user.name}</span>
        <svg class="profile__arrow" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </button>
      <div class="profile__menu" role="menu" hidden>
        <div class="profile__info"><strong>${user.name}</strong><span>${user.phone || user.email}</span></div>
        ${cabinetLink}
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

//Функции для заполнения данных 
function fillUser(user) {
  document.querySelectorAll('[data-user-name]').forEach(el => el.textContent = user.name);
  document.querySelectorAll('[data-user-phone]').forEach(el => el.textContent = user.phone);
  document.querySelectorAll('[data-user-email]').forEach(el => el.textContent = user.email);
  document.querySelectorAll('[data-user-avatar]').forEach(el => el.textContent = user.name[0].toUpperCase());
  document.querySelectorAll('[data-logout]').forEach(el => el.addEventListener('click', e => { e.preventDefault(); logout(); }));
}

document.addEventListener('DOMContentLoaded', renderHeader);
