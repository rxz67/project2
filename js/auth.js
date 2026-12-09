const ROLES = {
  buyer:  { name: 'Покупатель',    page: 'index.html' },
  seller: { name: 'Продавец',      page: 'index.html' },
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
function becomeSeller() {
  const user = getCurrentUser();
  const users = getUsers();
  const stored = users.find(u => u.email === user.email);
  if (stored) { stored.role = 'seller'; saveUsers(users); setCurrentUser(stored); }
  location.href = 'seller.html';
}

//Шапка
function renderHeader() {
  const user = getCurrentUser();
  const box = document.querySelector('.header__actions');
  if (!user || !box) return;
  const role = ROLES[user.role];
  const addBtn = '';
  box.innerHTML = `
    <span class="role-badge role-badge--${user.role}">${role.name}</span>
    ${addBtn}
    <span class="user-link"><span class="avatar">${user.name[0].toUpperCase()}</span>${user.name}</span>
    <button class="btn-o btn-sm" type="button" onclick="logout()">Выйти</button>`;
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
