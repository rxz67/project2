"""
Форвард Авто — сервер сайта с базой данных SQLite.

Запуск (из папки проекта):   python server.py
Сайт откроется по адресу:     http://localhost:8000

Сервер делает две вещи:
  1) отдаёт страницы сайта (HTML, CSS, JS, картинки);
  2) принимает запросы /api/... и работает с базой database/avtomarket.db.
Нужен только Python 3 — сторонние библиотеки не используются.
"""

import hashlib
import hmac
import json
import mimetypes
import secrets
import sqlite3
from datetime import datetime, timedelta
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'database' / 'avtomarket.db'
SCHEMA_PATH = ROOT / 'database' / 'schema.sql'
PORT = 8000
SESSION_DAYS = 7
PBKDF2_ITERATIONS = 600_000

# Эти файлы и папки сервер никому не отдаёт (база, код сервера, git)
PRIVATE = ('database', '.git', 'server.py')


# ===================== Пароли =====================

def hash_password(password: str) -> str:
    """Хеш пароля: PBKDF2-SHA256, случайная соль, 600 000 итераций."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), PBKDF2_ITERATIONS).hex()
    return f'pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}'


def check_password(password: str, stored: str) -> bool:
    """Считает хеш введённого пароля с той же солью и сравнивает."""
    try:
        _, iterations, salt, digest = stored.split('$')
    except ValueError:
        return False
    test = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), int(iterations)).hex()
    return hmac.compare_digest(test, digest)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ===================== База данных =====================

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_db():
    """Создаёт таблицы из schema.sql и заполняет тестовые данные при первом запуске."""
    first_run = not DB_PATH.exists()
    with db() as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))
        if not first_run:
            return
        # Администратор (зарегистрироваться админом через сайт нельзя)
        users = [
            ('Администратор', '+77009999999', 'admin@forward.kz', 'admin12345', 'admin'),
            ('Ерлан',   '+77000000001', 'erlan@forward.kz',   'demo12345', 'seller'),
            ('Айгерим', '+77000000002', 'aigerim@forward.kz', 'demo12345', 'seller'),
            ('Данияр',  '+77000000003', 'daniyar@forward.kz', 'demo12345', 'seller'),
            ('Сергей',  '+77000000004', 'sergey@forward.kz',  'demo12345', 'seller'),
        ]
        for name, phone, email, password, role in users:
            conn.execute('INSERT INTO users (name, phone, email, password_hash, role) VALUES (?, ?, ?, ?, ?)',
                         (name, phone, email, hash_password(password), role))
        ids = {row['name']: row['id'] for row in conn.execute('SELECT id, name FROM users')}
        # Объявления в очереди модерации
        listings = [
            ('Ерлан',   'Hyundai Tucson, 2021',  13900000,  41000, 'Астана',   'img/tucson.jpg',  0, None),
            ('Ерлан',   'Toyota Camry, 2019',    12400000,  78000, 'Алматы',   'img/camry.jpg',   1,
             'Фото: +2 новых\nОписание: «Один владелец.» → «Один владелец, все чеки на руках.»'),
            ('Айгерим', 'Hyundai Elantra, 2019',  8700000,  93000, 'Павлодар', 'img/elantra.jpg', 0, None),
            ('Данияр',  'Volkswagen Polo, 2020',  7400000,  65000, 'Астана',   'img/polo.jpg',    0, None),
            ('Сергей',  'Toyota Prado, 2015',    19800000, 187000, 'Актобе',   'img/prado.jpg',   1,
             'Цена: 20 500 000 ₸ → 19 800 000 ₸'),
        ]
        for owner, title, price, km, city, photo, is_change, note in listings:
            conn.execute('''INSERT INTO listings (user_id, title, price_kzt, mileage_km, city, photo, is_change, change_note)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                         (ids[owner], title, price, km, city, photo, is_change, note))
    print('База данных создана:', DB_PATH)


def public_user(row):
    return {'id': row['id'], 'name': row['name'], 'phone': row['phone'], 'email': row['email'], 'role': row['role']}


# ===================== HTTP =====================

class Handler(BaseHTTPRequestHandler):

    # ---------- ответы ----------
    def send_json(self, data, status=200, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for key, value in (extra_headers or []):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def error(self, message, status=400):
        self.send_json({'error': message}, status)

    def read_json(self):
        length = int(self.headers.get('Content-Length') or 0)
        if length > 100_000:
            return None
        try:
            return json.loads(self.rfile.read(length) or b'{}')
        except json.JSONDecodeError:
            return None

    # ---------- текущий пользователь по cookie ----------
    def session_token(self):
        jar = cookies.SimpleCookie(self.headers.get('Cookie', ''))
        return jar['session'].value if 'session' in jar else None

    def current_user(self, conn):
        token = self.session_token()
        if not token:
            return None
        return conn.execute('''SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
                               WHERE s.token_hash = ? AND s.expires_at > datetime('now', 'localtime')
                                 AND u.is_blocked = 0''', (token_hash(token),)).fetchone()

    def start_session(self, conn, user_id):
        token = secrets.token_urlsafe(32)
        expires = (datetime.now() + timedelta(days=SESSION_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
        conn.execute('INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)',
                     (token_hash(token), user_id, expires))
        return ('Set-Cookie', f'session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}')

    # ---------- маршруты ----------
    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.api('GET', path)
        self.serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.api('POST', path)
        self.error('Не найдено', 404)

    def api(self, method, path):
        with db() as conn:
            user = self.current_user(conn)
            data = self.read_json() if method == 'POST' else {}
            if data is None:
                return self.error('Неверный запрос')

            # --- регистрация ---
            if (method, path) == ('POST', '/api/register'):
                name = (data.get('name') or '').strip()
                phone = ''.join(ch for ch in data.get('phone') or '' if ch.isdigit() or ch == '+')
                email = (data.get('email') or '').strip().lower()
                password = data.get('password') or ''
                role = data.get('role')
                if role not in ('buyer', 'seller'):
                    return self.error('Выберите роль: покупатель или продавец')
                if not name or len(phone) < 11 or '@' not in email:
                    return self.error('Заполните имя, телефон и email')
                if len(password) < 8:
                    return self.error('Пароль должен быть не короче 8 символов')
                if conn.execute('SELECT 1 FROM users WHERE phone = ?', (phone,)).fetchone():
                    return self.error('Этот телефон уже зарегистрирован')
                if conn.execute('SELECT 1 FROM users WHERE email = ?', (email,)).fetchone():
                    return self.error('Этот email уже зарегистрирован')
                cur = conn.execute('INSERT INTO users (name, phone, email, password_hash, role) VALUES (?, ?, ?, ?, ?)',
                                   (name, phone, email, hash_password(password), role))
                row = conn.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone()
                return self.send_json({'user': public_user(row)}, 201, [self.start_session(conn, row['id'])])

            # --- вход ---
            if (method, path) == ('POST', '/api/login'):
                login = (data.get('login') or '').strip().lower()
                phone = ''.join(ch for ch in login if ch.isdigit() or ch == '+')
                row = conn.execute('SELECT * FROM users WHERE email = ? OR phone = ?', (login, phone)).fetchone()
                if not row or not check_password(data.get('password') or '', row['password_hash']):
                    return self.error('Неверный логин или пароль', 401)
                if row['is_blocked']:
                    return self.error('Аккаунт заблокирован', 403)
                return self.send_json({'user': public_user(row)}, 200, [self.start_session(conn, row['id'])])

            # --- выход ---
            if (method, path) == ('POST', '/api/logout'):
                token = self.session_token()
                if token:
                    conn.execute('DELETE FROM sessions WHERE token_hash = ?', (token_hash(token),))
                return self.send_json({'ok': True}, 200, [('Set-Cookie', 'session=; Path=/; Max-Age=0')])

            # --- кто я ---
            if (method, path) == ('GET', '/api/me'):
                return self.send_json({'user': public_user(user) if user else None})

            # дальше — только для вошедших
            if not user:
                return self.error('Нужно войти', 401)

            # --- смена роли покупатель ↔ продавец ---
            if (method, path) == ('POST', '/api/role'):
                if user['role'] == 'admin' or data.get('role') not in ('buyer', 'seller'):
                    return self.error('Смена роли недоступна', 403)
                conn.execute('UPDATE users SET role = ? WHERE id = ?', (data['role'], user['id']))
                row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
                return self.send_json({'user': public_user(row)})

            # дальше — только для администратора (сервер проверяет роль сам)
            if user['role'] != 'admin':
                return self.error('Доступ только для администратора', 403)

            if (method, path) == ('GET', '/api/admin/queue'):
                rows = conn.execute('''SELECT l.*, u.name AS seller FROM listings l JOIN users u ON u.id = l.user_id
                                       WHERE l.status = 'moderation' ORDER BY l.created_at, l.id''').fetchall()
                return self.send_json({'queue': [dict(r) for r in rows]})

            if (method, path) == ('GET', '/api/admin/stats'):
                return self.send_json({
                    'queue': conn.execute("SELECT COUNT(*) FROM listings WHERE status = 'moderation'").fetchone()[0],
                    'today': conn.execute("SELECT COUNT(*) FROM admin_log WHERE date(created_at) = date('now', 'localtime')").fetchone()[0],
                    'users': conn.execute('SELECT COUNT(*) FROM users').fetchone()[0],
                })

            if (method, path) == ('GET', '/api/admin/log'):
                rows = conn.execute('''SELECT g.created_at, a.email AS admin, l.title, l.id AS listing_id,
                                              g.action, g.reason, g.comment
                                       FROM admin_log g
                                       JOIN users a ON a.id = g.admin_id
                                       JOIN listings l ON l.id = g.listing_id
                                       ORDER BY g.id DESC LIMIT 100''').fetchall()
                return self.send_json({'log': [dict(r) for r in rows]})

            if method == 'POST' and path.startswith('/api/admin/moderate/'):
                try:
                    listing_id = int(path.rsplit('/', 1)[1])
                except ValueError:
                    return self.error('Неверный номер объявления')
                action = data.get('action')
                reason = (data.get('reason') or '').strip()
                comment = (data.get('comment') or '').strip()
                if action not in ('publish', 'return', 'block'):
                    return self.error('Неизвестное действие')
                if action != 'publish' and not reason:
                    return self.error('Для возврата или блокировки укажите причину')
                listing = conn.execute("SELECT * FROM listings WHERE id = ? AND status = 'moderation'",
                                       (listing_id,)).fetchone()
                if not listing:
                    return self.error('Объявление не найдено в очереди', 404)
                new_status = {'publish': 'published', 'return': 'needs_fix', 'block': 'blocked'}[action]
                conn.execute('''UPDATE listings
                                SET status = ?, moderator_comment = ?, is_change = 0, change_note = NULL,
                                    published_at = CASE WHEN ? = 'published' THEN datetime('now', 'localtime') ELSE published_at END
                                WHERE id = ?''',
                             (new_status, '. '.join(filter(None, [reason, comment])) or None, new_status, listing_id))
                conn.execute('INSERT INTO admin_log (admin_id, listing_id, action, reason, comment) VALUES (?, ?, ?, ?, ?)',
                             (user['id'], listing_id, action, reason or None, comment or None))
                return self.send_json({'ok': True, 'status': new_status})

        self.error('Не найдено', 404)

    # ---------- файлы сайта ----------
    def serve_static(self, path):
        rel = unquote(path).lstrip('/') or 'index.html'
        file = (ROOT / rel).resolve()
        if (ROOT not in file.parents and file != ROOT) or rel.split('/')[0] in PRIVATE or not file.is_file():
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write('Страница не найдена'.encode())
            return
        body = file.read_bytes()
        ctype = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'text/javascript'):
            ctype += '; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        if '/api/' in (args[0] if args else ''):
            print(self.address_string(), '-', fmt % args)


if __name__ == '__main__':
    mimetypes.add_type('application/javascript', '.js')
    init_db()
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print(f'Сайт запущен: http://localhost:{PORT}   (остановить: Ctrl + C)')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nСервер остановлен')
