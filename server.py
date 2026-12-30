"""
Форвард Авто — сервер сайта с базой данных SQLite.

Запуск (из папки проекта):   python server.py
Сайт откроется по адресу:     http://localhost:8000

Сервер делает две вещи:
  1) отдаёт страницы сайта (HTML, CSS, JS, картинки);
  2) принимает запросы /api/... и работает с базой database/avtomarket.db.
Нужен только Python 3 — сторонние библиотеки не используются.
"""

import os
import base64
import binascii
import hashlib
import hmac
import html
import json
import mimetypes
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import backup

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'database' / 'avtomarket.db'
SCHEMA_PATH = ROOT / 'database' / 'schema.sql'
# На своём компьютере: http://localhost:8000.
# На хостинге (Render и т.п.) порт приходит в переменной PORT — тогда сервер слушает все адреса.
PORT = int(os.environ.get('PORT', 8000))
HOST = os.environ.get('HOST') or ('0.0.0.0' if 'PORT' in os.environ else '127.0.0.1')
SESSION_DAYS = 7
PBKDF2_ITERATIONS = 600_000

# Эти файлы и папки сервер никому не отдаёт (база, код сервера, git)
PRIVATE = ('database', '.git', '.gitignore', 'server.py', 'backup.py', 'backups', '__pycache__', 'requirements.txt', 'docs', 'readme.md')


# ===================== Пароли =====================

def hash_password(password: str) -> str:
    """Хеш пароля: PBKDF2-SHA256, случайная соль, 600 000 итераций."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), PBKDF2_ITERATIONS).hex()
    return f'pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}'


def check_password(password: str, stored: str) -> bool:
    """Считает хеш введённого пароля с той же солью и сравнивает."""
    if not stored:          # аккаунт создан по телефону, пароля у него нет
        return False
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
    # встроенный lower() в SQLite не знает русских букв — берём его из Python
    conn.create_function('py_lower', 1, lambda v: v.lower() if isinstance(v, str) else v, deterministic=True)
    return conn


# Новые поля объявлений (для базы, созданной до каталога)
LISTING_COLUMNS = {
    'brand': 'TEXT', 'model': 'TEXT', 'year': 'INTEGER', 'body_type': 'TEXT', 'gearbox': 'TEXT',
    'fuel': 'TEXT', 'drive': 'TEXT', 'color': 'TEXT', 'engine': 'TEXT', 'description': 'TEXT',
    'bargain': 'INTEGER NOT NULL DEFAULT 0', 'show_phone': 'INTEGER NOT NULL DEFAULT 1',
    'views_count': 'INTEGER NOT NULL DEFAULT 0',
    'generation': 'TEXT', 'trim_level': 'TEXT', 'vin': 'TEXT', 'show_vin': 'INTEGER NOT NULL DEFAULT 0',
}

# Характеристики машин: марка, год, кузов, коробка, топливо, привод, цвет, двигатель
CARS = {
    'Camry':              ('Toyota', 2019, 'Седан', 'Автомат', 'Бензин', 'Передний', 'Белый', '2.5 л, 181 л.с.'),
    'Tucson':             ('Hyundai', 2021, 'Кроссовер', 'Автомат', 'Бензин', 'Полный', 'Белый', '2.0 л, 150 л.с.'),
    'Rio':                ('Kia', 2018, 'Седан', 'Механика', 'Бензин', 'Передний', 'Чёрный', '1.6 л, 123 л.с.'),
    'RX 350':             ('Lexus', 2016, 'Кроссовер', 'Автомат', 'Бензин', 'Полный', 'Серый', '3.5 л, 300 л.с.'),
    'Cobalt':             ('Chevrolet', 2022, 'Седан', 'Автомат', 'Бензин', 'Передний', 'Белый', '1.5 л, 106 л.с.'),
    'Polo':               ('Volkswagen', 2020, 'Седан', 'Автомат', 'Бензин', 'Передний', 'Белый', '1.6 л, 110 л.с.'),
    'Land Cruiser Prado': ('Toyota', 2015, 'Внедорожник', 'Автомат', 'Дизель', 'Полный', 'Серебристый', '2.8 л, 177 л.с.'),
    'Prado':              ('Toyota', 2015, 'Внедорожник', 'Автомат', 'Дизель', 'Полный', 'Серебристый', '2.8 л, 177 л.с.'),
    'Elantra':            ('Hyundai', 2019, 'Седан', 'Автомат', 'Бензин', 'Передний', 'Серый', '2.0 л, 150 л.с.'),
}

# Опубликованные объявления с фото: владелец, модель, цена, пробег, город, фото, просмотры
CATALOG = [
    ('Ерлан',   'Camry',              12400000,  78000, 'Алматы',    'img/camry.jpg',   214),
    ('Ерлан',   'Tucson',             13900000,  41000, 'Астана',    'img/tucson.jpg',  143),
    ('Айгерим', 'Rio',                 6300000, 112000, 'Шымкент',   'img/rio.jpg',     96),
    ('Данияр',  'RX 350',             17500000, 134000, 'Алматы',    'img/lexus.jpg',   167),
    ('Сергей',  'Cobalt',              6900000,  28000, 'Караганда', 'img/cobalt.jpg',  98),
    ('Айгерим', 'Polo',                7400000,  65000, 'Астана',    'img/polo.jpg',    121),
    ('Сергей',  'Land Cruiser Prado', 19800000, 187000, 'Актобе',    'img/prado.jpg',   305),
    ('Данияр',  'Elantra',             8700000,  93000, 'Павлодар',  'img/elantra.jpg', 88),
]
# Объявления без фото: марка, модель, год, цена, пробег, город, кузов, коробка, топливо, привод
CATALOG_EXTRA = [
    ('Toyota', 'Corolla', 2018, 8200000, 96000, 'Астана', 'Седан', 'Вариатор', 'Бензин', 'Передний'),
    ('Toyota', 'RAV4', 2020, 15600000, 52000, 'Алматы', 'Кроссовер', 'Автомат', 'Бензин', 'Полный'),
    ('Kia', 'Sportage', 2019, 11300000, 88000, 'Шымкент', 'Кроссовер', 'Автомат', 'Бензин', 'Полный'),
    ('Nissan', 'Qashqai', 2017, 8900000, 104000, 'Караганда', 'Кроссовер', 'Вариатор', 'Бензин', 'Передний'),
    ('Mercedes-Benz', 'E 200', 2016, 14900000, 121000, 'Алматы', 'Седан', 'Автомат', 'Бензин', 'Задний'),
    ('Kia', 'K5', 2021, 13200000, 39000, 'Астана', 'Седан', 'Автомат', 'Бензин', 'Передний'),
    ('Hyundai', 'Accent', 2017, 5900000, 135000, 'Актобе', 'Седан', 'Механика', 'Бензин', 'Передний'),
    ('Toyota', 'Highlander', 2018, 18700000, 98000, 'Атырау', 'Внедорожник', 'Автомат', 'Бензин', 'Полный'),
    ('Volkswagen', 'Tiguan', 2017, 11900000, 115000, 'Костанай', 'Кроссовер', 'Робот', 'Бензин', 'Полный'),
    ('Chevrolet', 'Nexia', 2021, 5400000, 47000, 'Шымкент', 'Седан', 'Механика', 'Бензин', 'Передний'),
    ('Toyota', 'Yaris', 2019, 7100000, 58000, 'Алматы', 'Хэтчбек', 'Вариатор', 'Бензин', 'Передний'),
    ('Kia', 'Picanto', 2020, 5600000, 41000, 'Астана', 'Хэтчбек', 'Автомат', 'Бензин', 'Передний'),
]
DESCRIPTION = 'Один владелец, обслуживание по регламенту, все чеки на руках. Не битая, не крашеная. Возможен осмотр на СТО.'

SQL_EXTRA = """INSERT INTO listings (user_id, title, price_kzt, mileage_km, city, status, brand, model, year,
                body_type, gearbox, fuel, drive, description, views_count, created_at, published_at)
                VALUES (?, ?, ?, ?, ?, 'published', ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        datetime('now', 'localtime', ?), datetime('now', 'localtime', ?))"""
SQL_PHOTO = """INSERT INTO listings (user_id, title, price_kzt, mileage_km, city, photo, status, brand, model,
                year, body_type, gearbox, fuel, drive, color, engine, description, bargain, views_count,
                created_at, published_at)
                VALUES (?, ?, ?, ?, ?, ?, 'published', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        datetime('now', 'localtime', ?), datetime('now', 'localtime', ?))"""
SQL_SOLD = """INSERT INTO listings (user_id, title, price_kzt, mileage_km, city, status, brand, model, year,
              body_type, gearbox, fuel, drive, description, published_at)
              VALUES (?, 'Toyota RAV4, 2016', 10500000, 152000, 'Алматы', 'sold', 'Toyota', 'RAV4', 2016,
              'Кроссовер', 'Автомат', 'Бензин', 'Полный', ?, datetime('now', 'localtime', '-20 days'))"""
SQL_BACKFILL = """UPDATE listings SET brand = ?, model = ?, year = ?, body_type = ?, gearbox = ?, fuel = ?,
                  drive = ?, color = ?, engine = ?, description = COALESCE(description, ?) WHERE id = ?"""


def migrate(conn):
    # Добавляет новые поля в старую базу и один раз заполняет каталог
    have = {row['name'] for row in conn.execute('PRAGMA table_info(listings)')}
    for name, sql_type in LISTING_COLUMNS.items():
        if name not in have:
            conn.execute(f'ALTER TABLE listings ADD COLUMN {name} {sql_type}')
    have_u = {row['name'] for row in conn.execute('PRAGMA table_info(users)')}
    if 'block_reason' not in have_u:
        conn.execute('ALTER TABLE users ADD COLUMN block_reason TEXT')
    if 'phone_verified' not in have_u:
        conn.execute('ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0')
    have_c = {row['name'] for row in conn.execute('PRAGMA table_info(complaints)')}
    if 'resolution' not in have_c:
        conn.execute('ALTER TABLE complaints ADD COLUMN resolution TEXT')
        conn.execute('ALTER TABLE complaints ADD COLUMN admin_comment TEXT')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_listings_brand ON listings (brand, model)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_listings_price ON listings (price_kzt)')
    if conn.execute('SELECT 1 FROM listings WHERE brand IS NOT NULL LIMIT 1').fetchone():
        return
    for row in conn.execute('SELECT id, title FROM listings').fetchall():
        model = next((m for m in CARS if m in row['title']), None)
        if model:
            brand, year, body, gear, fuel, drive, color, engine = CARS[model]
            conn.execute(SQL_BACKFILL, (brand, 'Land Cruiser Prado' if model == 'Prado' else model, year, body,
                                        gear, fuel, drive, color, engine, DESCRIPTION, row['id']))
    sellers = {row['name']: row['id'] for row in conn.execute("SELECT id, name FROM users WHERE role = 'seller'")}
    owners = list(sellers.values())
    for i, (brand, model, year, price, km, city, body, gear, fuel, drive) in enumerate(CATALOG_EXTRA):
        when = f'-{10 + i} days'
        conn.execute(SQL_EXTRA, (owners[i % len(owners)], f'{brand} {model}, {year}', price, km, city, brand, model,
                                 year, body, gear, fuel, drive, DESCRIPTION, 20 + i * 7, when, when))
    for i, (owner, model, price, km, city, photo, views) in enumerate(CATALOG):
        brand, year, body, gear, fuel, drive, color, engine = CARS[model]
        title = f'{brand} {model}, {year}'
        if conn.execute("SELECT 1 FROM listings WHERE title = ? AND status = 'published'", (title,)).fetchone():
            continue        # такое объявление уже опубликовано
        when = f'-{i} hours'
        conn.execute(SQL_PHOTO, (sellers.get(owner, owners[0]), title, price, km, city, photo,
                                 brand, model, year, body, gear, fuel, drive, color, engine, DESCRIPTION, i % 2,
                                 views, when, when))

    conn.execute(SQL_SOLD, (owners[0], DESCRIPTION))
    print('Каталог заполнен тестовыми объявлениями')

MODEL_PHOTOS = {
    'Corolla': 'img/corolla.jpg', 'Accent': 'img/accent.jpg', 'RAV4': 'img/rav4.jpg',
    'Highlander': 'img/highlander.jpg', 'Sportage': 'img/sportage.jpg', 'Tiguan': 'img/tiguan.jpg',
    'Qashqai': 'img/qashqai.jpg', 'E 200': 'img/e200.jpg', 'K5': 'img/k5.jpg', 'Nexia': 'img/nexia.jpg',
    'Yaris': 'img/yaris.jpg', 'Picanto': 'img/picanto.jpg',
}


def assign_photos(conn):
    # Проставляет фото тем объявлениям, у которых его ещё нет (если файл существует)
    for model, file in MODEL_PHOTOS.items():
        if (ROOT / file).exists():
            conn.execute('UPDATE listings SET photo = ? WHERE model = ? AND photo IS NULL', (file, model))


def init_db():
    """Создаёт таблицы из schema.sql и заполняет тестовые данные при первом запуске."""
    first_run = not DB_PATH.exists()
    with db() as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))
        if not first_run:
            add_withdrawn_status(conn)
            upgrade_admin_log(conn)
            upgrade_users(conn)
            migrate(conn)       # обновить старую базу до новой структуры
            assign_photos(conn)
            seed_dictionaries(conn)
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
        migrate(conn)
        assign_photos(conn)
        seed_dictionaries(conn)
    print('База данных создана:', DB_PATH)


# ---------- новое объявление: проверка полей и фото ----------
UPLOADS = ROOT / 'uploads' / 'listings'
MAX_PHOTOS = 8
CITIES = ('Алматы', 'Астана', 'Шымкент', 'Караганда', 'Актобе', 'Атырау', 'Павлодар',
          'Усть-Каменогорск', 'Костанай', 'Тараз', 'Семей', 'Кызылорда', 'Уральск', 'Актау', 'Туркестан')
CHOICES = {
    'body_type': ('Седан', 'Кроссовер', 'Внедорожник', 'Хэтчбек', 'Универсал', 'Минивэн', 'Купе', 'Пикап'),
    'gearbox': ('Автомат', 'Механика', 'Вариатор', 'Робот'),
    'fuel': ('Бензин', 'Дизель', 'Гибрид', 'Газ', 'Электро'),
    'drive': ('Передний', 'Задний', 'Полный'),
}


def check_listing(data, conn=None, keep=None):
    """Проверяет поля формы. Возвращает (поля для INSERT, None) или (None, текст ошибки).
    Значения сверяются со справочниками; keep — прежние значения объявления (их можно оставить,
    даже если администратор потом скрыл это значение в справочнике)."""
    keep = keep or {}
    lists = dictionaries(conn) if conn else {'city': CITIES, **CHOICES, 'brands': None}

    def allowed(name, value, values):
        return value in values or (value and keep.get(name) == value)
    def text(name, limit):
        return ' '.join(str(data.get(name) or '').split())[:limit]

    def number(name):
        try:
            return int(str(data.get(name) or '').replace(' ', ''))
        except ValueError:
            return None

    brand, model = text('brand', 40), text('model', 40)
    year, km, price = number('year'), number('mileage_km'), number('price_kzt')
    this_year = datetime.now().year
    if not brand or not model:
        return None, 'Укажите марку и модель'
    if year is None or not 1950 <= year <= this_year + 1:
        return None, f'Год выпуска — от 1950 до {this_year + 1}'
    if km is None or not 0 <= km <= 2_000_000:
        return None, 'Пробег — от 0 до 2 000 000 км'
    if price is None or not 100_000 <= price <= 2_000_000_000:
        return None, 'Цена — от 100 000 до 2 000 000 000 ₸'
    city = text('city', 40)
    brands = lists['brands']
    if brands is not None:
        # марки или модели нет в справочнике — продавец вписал свою; её проверит модератор
        for value, what in ((brand, 'марки'), (model, 'модели')):
            if not re.fullmatch(r"[0-9A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі .\-]{1,40}", value):
                return None, f'В названии {what} можно использовать буквы, цифры, пробел, точку и дефис'
    if not allowed('city', city, lists['city']):
        return None, 'Выберите город из списка'
    fields = {'user_id': None, 'title': f'{brand} {model}, {year}', 'brand': brand, 'model': model, 'year': year,
              'mileage_km': km, 'price_kzt': price, 'city': city}
    for name in CHOICES:
        value = text(name, 20)
        if not allowed(name, value, lists[name]):
            return None, 'Выберите тип кузова, коробку, топливо и привод'
        fields[name] = value
    volume, power = text('volume', 4).replace(',', '.'), number('power')
    try:
        volume = float(volume) if volume else None
    except ValueError:
        volume = None
    if volume is not None and not 0.6 <= volume <= 8.5:
        return None, 'Объём двигателя — от 0,6 до 8,5 л'
    if power is not None and not 40 <= power <= 1500:
        return None, 'Мощность — от 40 до 1500 л.с.'
    parts = [f'{volume:.1f} л'.replace('.', ',') if volume else '', f'{power} л.с.' if power else '']
    fields['engine'] = ', '.join(p for p in parts if p) or None
    fields['color'] = text('color', 30) or None
    fields['generation'] = text('generation', 40) or None
    fields['trim_level'] = text('trim_level', 40) or None
    vin = text('vin', 17).upper()
    if vin and not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', vin):
        return None, 'VIN — 17 символов: латинские буквы (кроме I, O, Q) и цифры'
    fields['vin'] = vin or None
    fields['show_vin'] = 1 if vin and data.get('show_vin') else 0
    fields['description'] = str(data.get('description') or '').strip()[:3000] or None
    fields['bargain'] = 1 if data.get('bargain') else 0
    fields['show_phone'] = 1 if data.get('show_phone') else 0
    return fields, None


def decode_image(item):
    """data:image/...;base64,... → (расширение, байты). Тип проверяем по содержимому файла, а не по названию."""
    if not isinstance(item, str) or ',' not in item or len(item) > 7_000_000:
        return None
    try:
        raw = base64.b64decode(item.split(',', 1)[1], validate=True)
    except (ValueError, binascii.Error):
        return None
    if len(raw) > 5 * 1024 * 1024:
        return None
    try:
        if raw[:3] == b'\xff\xd8\xff':
            return 'jpg', clean_jpeg(raw)
        if raw[:8] == b'\x89PNG\r\n\x1a\n':
            return 'png', clean_png(raw)
        if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
            return 'webp', clean_webp(raw)
    except (IndexError, ValueError):
        return None         # повреждённый файл
    return None


# ---------- фото: удаление метаданных (геолокация, модель телефона, дата) ----------
def jpeg_orientation(exif):
    """Достаёт из EXIF только поворот снимка (тег 0x0112), чтобы фото с телефона не легло боком."""
    tiff = exif[6:]
    if len(tiff) < 8 or tiff[:2] not in (b'II', b'MM'):
        return None
    order = 'little' if tiff[:2] == b'II' else 'big'
    ifd = int.from_bytes(tiff[4:8], order)
    count = int.from_bytes(tiff[ifd:ifd + 2], order)
    for i in range(min(count, 200)):
        e = ifd + 2 + i * 12
        if int.from_bytes(tiff[e:e + 2], order) == 0x0112:
            value = int.from_bytes(tiff[e + 8:e + 10], order)
            return value if 1 <= value <= 8 else None
    return None


def orientation_exif(value):
    """Новый EXIF, в котором нет ничего, кроме поворота."""
    tiff = (b'MM\x00\x2a' + (8).to_bytes(4, 'big') + (1).to_bytes(2, 'big')
            + (0x0112).to_bytes(2, 'big') + (3).to_bytes(2, 'big') + (1).to_bytes(4, 'big')
            + value.to_bytes(2, 'big') + b'\x00\x00' + (0).to_bytes(4, 'big'))
    body = b'Exif\x00\x00' + tiff
    return b'\xff\xe1' + (len(body) + 2).to_bytes(2, 'big') + body


def clean_jpeg(raw):
    """Убирает из JPEG блоки EXIF (APP1: там GPS-координаты), XMP, IPTC (APP13) и комментарии.
    Цветовой профиль (APP2) и сами пиксели не трогаем."""
    out, i, orientation = [raw[:2]], 2, None
    while i + 4 <= len(raw) and raw[i] == 0xFF:
        marker = raw[i + 1]
        if marker == 0xFF:              # байт-заполнитель
            i += 1
            continue
        if marker == 0xDA:              # начались данные изображения
            break
        size = int.from_bytes(raw[i + 2:i + 4], 'big')
        if size < 2 or i + 2 + size > len(raw):
            raise ValueError('битый JPEG')
        seg = raw[i:i + 2 + size]
        if marker == 0xE1:
            if seg[4:10] == b'Exif\x00\x00':
                orientation = orientation or jpeg_orientation(seg[4:])
        elif marker not in (0xED, 0xFE):    # 0xED — IPTC/Photoshop, 0xFE — комментарий
            out.append(seg)
        i += 2 + size
    if orientation and orientation != 1:
        out.insert(1, orientation_exif(orientation))
    return b''.join(out) + raw[i:]


def clean_png(raw):
    """Убирает из PNG текстовые блоки и EXIF (eXIf, tEXt, iTXt, zTXt, tIME)."""
    out, i = [raw[:8]], 8
    while i + 12 <= len(raw):
        size = int.from_bytes(raw[i:i + 4], 'big')
        kind = raw[i + 4:i + 8]
        chunk = raw[i:i + 12 + size]
        if len(chunk) < 12 + size:
            raise ValueError('битый PNG')
        if kind not in (b'eXIf', b'tEXt', b'iTXt', b'zTXt', b'tIME'):
            out.append(chunk)
        i += 12 + size
        if kind == b'IEND':
            break
    return b''.join(out)


def clean_webp(raw):
    """Убирает из WEBP блоки EXIF и XMP и снимает их флажки в заголовке VP8X."""
    out, i = [], 12
    while i + 8 <= len(raw):
        kind = raw[i:i + 4]
        size = int.from_bytes(raw[i + 4:i + 8], 'little')
        chunk = bytearray(raw[i:i + 8 + size + (size & 1)])
        if kind == b'VP8X' and len(chunk) > 8:
            chunk[8] &= ~(0x08 | 0x04) & 0xFF     # флажки «есть EXIF» и «есть XMP»
        if kind not in (b'EXIF', b'XMP '):
            out.append(bytes(chunk))
        i += 8 + size + (size & 1)
    body = b'WEBP' + b''.join(out)
    return b'RIFF' + len(body).to_bytes(4, 'little') + body


# ---------- миниатюры для каталога ----------
# Делаются библиотекой Pillow (py -m pip install pillow). Без неё сайт работает, просто показывает полные фото.
try:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 50_000_000       # защита от «бомб» с огромным разрешением
except ImportError:
    Image = None
THUMBS = ROOT / 'uploads' / 'thumbs'
THUMB_SIZE = (640, 480)


def thumb_path(photo):
    """uploads/listings/5_ab.jpg → uploads/thumbs/uploads_listings_5_ab.jpg"""
    return 'uploads/thumbs/' + photo.rsplit('.', 1)[0].replace('/', '_') + '.jpg'


def make_thumb(photo):
    """Путь к миниатюре фото (создаёт её при первом обращении). Если сделать нельзя — исходное фото."""
    if not photo or '..' in photo or not photo.startswith(('uploads/listings/', 'img/')):
        return photo
    rel = thumb_path(photo)
    if (ROOT / rel).is_file():
        return rel
    if not Image or not (ROOT / photo).is_file():
        return photo
    try:
        with Image.open(ROOT / photo) as im:
            im.draft('RGB', (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))    # JPEG читается сразу уменьшенным — быстро
            im = ImageOps.exif_transpose(im).convert('RGB')
            im.thumbnail(THUMB_SIZE)
            THUMBS.mkdir(parents=True, exist_ok=True)
            im.save(ROOT / rel, 'JPEG', quality=80, progressive=True)    # новый файл — без метаданных
        return rel
    except Exception as e:      # битое фото не должно ронять каталог
        print('Не удалось сделать миниатюру', photo, e)
        return photo


def with_thumbs(items):
    for item in items:
        if 'photo' in item:
            item['thumb'] = make_thumb(item['photo'])
    return items


def delete_photo(path):
    """Стереть загруженное фото и его миниатюру."""
    if path and path.startswith('uploads/listings/') and '..' not in path:
        (ROOT / path).unlink(missing_ok=True)
        (ROOT / thumb_path(path)).unlink(missing_ok=True)


def save_photos(conn, listing_id, photos, allowed_old):
    """Записывает галерею объявления в заданном порядке.
    photos — список: новые фото (data:image/...) или пути уже загруженных фото этого объявления.
    Возвращает текст ошибки или None."""
    if not isinstance(photos, list) or len(photos) > MAX_PHOTOS:
        return f'Можно добавить до {MAX_PHOTOS} фото'
    plan = []
    for item in photos:
        if isinstance(item, str) and item.startswith('data:'):
            image = decode_image(item)
            if not image:
                return 'Фото должно быть в формате JPG, PNG или WEBP и не больше 5 МБ'
            plan.append(image)
        elif item in allowed_old:          # только фото этого же объявления — чужие пути не принимаем
            plan.append(item)
        else:
            return 'Неверное фото'
    kept = {p for p in plan if isinstance(p, str)}
    conn.execute('DELETE FROM listing_photos WHERE listing_id = ?', (listing_id,))
    for old in allowed_old - kept:         # удалённые продавцом загрузки стираем с диска
        delete_photo(old)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    main = None
    for pos, item in enumerate(plan):
        if isinstance(item, tuple):
            ext, raw = item
            name = f'{listing_id}_{secrets.token_hex(6)}.{ext}'      # имя файла придумывает сервер
            (UPLOADS / name).write_bytes(raw)
            item = f'uploads/listings/{name}'
        conn.execute('INSERT INTO listing_photos (listing_id, path, position) VALUES (?, ?, ?)',
                     (listing_id, item, pos))
        main = main or item
    conn.execute('UPDATE listings SET photo = ? WHERE id = ?', (main, listing_id))
    return None


def old_photos(conn, listing_id, main_photo):
    paths = {r[0] for r in conn.execute('SELECT path FROM listing_photos WHERE listing_id = ?', (listing_id,))}
    if main_photo:
        paths.add(main_photo)
    return paths


def add_withdrawn_status(conn):
    """Старая база: добавить статус «Снято с публикации» в проверку CHECK (SQLite меняет её только пересозданием таблицы)."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'listings'").fetchone()[0]
    if "'withdrawn'" in sql:
        return
    new_sql = sql.replace("'needs_fix', 'sold', 'blocked'", "'needs_fix', 'withdrawn', 'sold', 'blocked'", 1) \
                 .replace('CREATE TABLE listings', 'CREATE TABLE listings_new', 1)
    cols = ', '.join(r['name'] for r in conn.execute('PRAGMA table_info(listings)'))
    conn.commit()
    conn.execute('PRAGMA foreign_keys = OFF')
    conn.executescript(f'''BEGIN;
        {new_sql};
        INSERT INTO listings_new ({cols}) SELECT {cols} FROM listings;
        DROP TABLE listings;
        ALTER TABLE listings_new RENAME TO listings;
        COMMIT;''')
    conn.execute('PRAGMA foreign_keys = ON')
    conn.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))     # вернуть индексы
    print('База обновлена: добавлен статус «Снято с публикации»')


# ---------- правка опубликованного объявления: отдельная версия до одобрения ----------
FIELD_LABELS = {
    'brand': 'Марка', 'model': 'Модель', 'year': 'Год', 'mileage_km': 'Пробег', 'generation': 'Поколение',
    'trim_level': 'Комплектация', 'body_type': 'Кузов', 'gearbox': 'Коробка', 'fuel': 'Топливо',
    'drive': 'Привод', 'engine': 'Двигатель', 'color': 'Цвет', 'vin': 'VIN', 'show_vin': 'Показ VIN',
    'bargain': 'Торг', 'show_phone': 'Показ телефона', 'description': 'Описание',
}


def gallery(conn, listing_id, main_photo):
    """Фото объявления по порядку (первое — главное)."""
    paths = [r[0] for r in conn.execute(
        'SELECT path FROM listing_photos WHERE listing_id = ? ORDER BY position', (listing_id,))]
    return paths or ([main_photo] if main_photo else [])


def store_photos(listing_id, photos, allowed):
    """Новые фото (data:image/...) сохраняет на диск, старые принимает только из allowed.
    Возвращает (список путей, None) или (None, текст ошибки)."""
    if not isinstance(photos, list) or not 1 <= len(photos) <= MAX_PHOTOS:
        return None, f'Добавьте от 1 до {MAX_PHOTOS} фото'
    paths = []
    for item in photos:
        if isinstance(item, str) and item.startswith('data:'):
            image = decode_image(item)
            if not image:
                return None, 'Фото должно быть в формате JPG, PNG или WEBP и не больше 5 МБ'
            ext, raw = image
            UPLOADS.mkdir(parents=True, exist_ok=True)
            name = f'{listing_id}_{secrets.token_hex(6)}.{ext}'
            (UPLOADS / name).write_bytes(raw)
            paths.append(f'uploads/listings/{name}')
        elif item in allowed:
            paths.append(item)
        else:
            return None, 'Неверное фото'
    return paths, None


def drop_change(conn, listing_id, keep):
    """Удалить неодобренную правку и её загруженные фото (кроме тех, что в keep)."""
    row = conn.execute('SELECT photos FROM listing_changes WHERE listing_id = ?', (listing_id,)).fetchone()
    if not row:
        return
    for path in json.loads(row['photos']):
        if path not in keep:
            delete_photo(path)
    conn.execute('DELETE FROM listing_changes WHERE listing_id = ?', (listing_id,))


def apply_change(conn, listing_id):
    """Перенести правку в само объявление (после одобрения модератором или при снятии с публикации)."""
    row = conn.execute('SELECT * FROM listing_changes WHERE listing_id = ?', (listing_id,)).fetchone()
    if not row:
        return
    fields = json.loads(row['data'])
    if fields:
        conn.execute(f"UPDATE listings SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
                     (*fields.values(), listing_id))
    listing = conn.execute('SELECT photo FROM listings WHERE id = ?', (listing_id,)).fetchone()
    paths = json.loads(row['photos'])
    conn.execute('DELETE FROM listing_changes WHERE listing_id = ?', (listing_id,))
    save_photos(conn, listing_id, paths, set(paths) | old_photos(conn, listing_id, listing['photo']))


def describe_change(row, fields, old_gallery, new_gallery):
    """Список изменений для модератора: «Пробег: 78 000 → 80 000»."""
    def show(key, value):
        if value in (None, ''):
            return '—'
        if key in ('show_vin', 'bargain', 'show_phone'):
            return 'да' if value else 'нет'
        if key == 'mileage_km':
            return f'{value:,} км'.replace(',', ' ')
        return str(value)
    lines = []
    for key, value in fields.items():
        if key == 'title':
            continue
        if key == 'description':
            lines.append('Описание изменено')
        else:
            lines.append(f'{FIELD_LABELS.get(key, key)}: {show(key, row[key])} → {show(key, value)}')
    if new_gallery != old_gallery:
        added = len([p for p in new_gallery if p not in old_gallery])
        removed = len([p for p in old_gallery if p not in new_gallery])
        parts = [f'+{added} новых' if added else '', f'−{removed} удалено' if removed else '']
        parts = [p for p in parts if p] or ['изменён порядок']
        lines.append('Фото: ' + ', '.join(parts))
    return lines


def upgrade_admin_log(conn):
    """Старая база: журнал хранил только действия с объявлениями.
    Добавляем действия с пользователями и жалобами (SQLite меняет CHECK только пересозданием таблицы)."""
    cols = [r['name'] for r in conn.execute('PRAGMA table_info(admin_log)')]
    if 'target_user_id' in cols:
        return
    conn.commit()
    conn.execute('PRAGMA foreign_keys = OFF')
    conn.executescript('''BEGIN;
        CREATE TABLE admin_log_new (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id        INTEGER NOT NULL REFERENCES users (id),
            listing_id      INTEGER REFERENCES listings (id) ON DELETE CASCADE,
            target_user_id  INTEGER REFERENCES users (id) ON DELETE CASCADE,
            action          TEXT    NOT NULL CHECK (action IN ('publish', 'return', 'block',
                                    'block_user', 'unblock_user', 'close_complaint')),
            reason          TEXT,
            comment         TEXT,
            created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        INSERT INTO admin_log_new (id, admin_id, listing_id, action, reason, comment, created_at)
            SELECT id, admin_id, listing_id, action, reason, comment, created_at FROM admin_log;
        DROP TABLE admin_log;
        ALTER TABLE admin_log_new RENAME TO admin_log;
        COMMIT;''')
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_admin_log_date ON admin_log (created_at)')
    print('База обновлена: журнал действий хранит действия с пользователями')


def block_account(conn, target_id, text):
    """Заблокировать аккаунт: выход со всех устройств, объявления скрываются из каталога (ТЗ, п. 5)."""
    conn.execute('UPDATE users SET is_blocked = 1, block_reason = ? WHERE id = ?', (text, target_id))
    conn.execute('DELETE FROM sessions WHERE user_id = ?', (target_id,))
    for (lid,) in conn.execute("SELECT id FROM listings WHERE user_id = ? AND status IN ('published', 'moderation')",
                               (target_id,)).fetchall():
        apply_change(conn, lid)
        conn.execute("UPDATE listings SET status = 'withdrawn' WHERE id = ?", (lid,))


# ---------- справочники: марки, модели, города, кузова, коробки, топливо, привод ----------
DICT_KINDS = {          # вид справочника → поле объявления
    'brand': 'brand', 'model': 'model', 'city': 'city', 'body_type': 'body_type',
    'gearbox': 'gearbox', 'fuel': 'fuel', 'drive': 'drive',
}


def seed_dictionaries(conn):
    """Один раз заполнить справочники: из прежних списков в коде и из уже поданных объявлений."""
    if conn.execute('SELECT 1 FROM dict_items LIMIT 1').fetchone():
        return
    add = 'INSERT OR IGNORE INTO dict_items (kind, parent_id, name) VALUES (?, ?, ?)'
    for city in CITIES:
        conn.execute(add, ('city', 0, city))
    for kind, values in CHOICES.items():
        for value in values:
            conn.execute(add, (kind, 0, value))
    pairs = {(spec[0], model) for model, spec in CARS.items()}
    pairs |= {(r[0], r[1]) for r in conn.execute('SELECT DISTINCT brand, model FROM listings WHERE brand IS NOT NULL AND model IS NOT NULL')}
    for brand, model in sorted(pairs):
        conn.execute(add, ('brand', 0, brand))
        brand_id = conn.execute("SELECT id FROM dict_items WHERE kind = 'brand' AND name = ?", (brand,)).fetchone()[0]
        conn.execute(add, ('model', brand_id, model))
    for kind in ('city', 'body_type', 'gearbox', 'fuel', 'drive'):      # значения из старых объявлений тоже сохраняем
        for (value,) in conn.execute(f'SELECT DISTINCT {kind} FROM listings WHERE {kind} IS NOT NULL').fetchall():
            conn.execute(add, (kind, 0, value))


def dictionaries(conn):
    """Активные значения справочников — для формы подачи и проверки на сервере."""
    out = {kind: [] for kind in ('city', 'body_type', 'gearbox', 'fuel', 'drive')}
    for r in conn.execute("SELECT kind, name FROM dict_items WHERE is_active = 1 AND kind IN "
                          "('city', 'body_type', 'gearbox', 'fuel', 'drive') ORDER BY kind, position, name"):
        out[r['kind']].append(r['name'])
    brands = {}
    for r in conn.execute('''SELECT b.name AS brand, m.name AS model FROM dict_items b
                             LEFT JOIN dict_items m ON m.parent_id = b.id AND m.kind = 'model' AND m.is_active = 1
                             WHERE b.kind = 'brand' AND b.is_active = 1 ORDER BY b.name, m.name'''):
        brands.setdefault(r['brand'], [])
        if r['model']:
            brands[r['brand']].append(r['model'])
    out['brands'] = brands
    return out


# ---------- уведомления ----------
def notify(conn, user_ids, text, link=None):
    """Уведомление в личный кабинет (ТЗ, п. 5: результаты модерации, причины возврата и блокировки)."""
    for uid in {u for u in user_ids if u}:
        conn.execute('INSERT INTO notifications (user_id, text, link) VALUES (?, ?, ?)', (uid, text[:300], link))


def notify_admins(conn, text, link='admin.html'):
    notify(conn, [r[0] for r in conn.execute("SELECT id FROM users WHERE role = 'admin'")], text, link)


# ---------- аналитика ----------
VISITOR_SALT = secrets.token_hex(16)     # меняется при каждом запуске сервера
CONTACTS_PER_HOUR, CONTACTS_PER_DAY = 20, 60     # открытий номеров на одного посетителя
COMPLAINTS_PER_DAY = 10


def track(conn, kind, listing_id, user_id=None, visitor=None):
    """Записать событие аналитики. Никаких телефонов, VIN и текстов — только что, с каким объявлением и когда."""
    conn.execute('INSERT INTO events (kind, listing_id, user_id, visitor) VALUES (?, ?, ?, ?)',
                 (kind, listing_id, user_id, visitor))


def notify_favorites(conn, listing_id, text, skip=None):
    """Всем, у кого объявление в избранном."""
    ids = [r[0] for r in conn.execute('SELECT user_id FROM favorites WHERE listing_id = ?', (listing_id,))]
    notify(conn, [i for i in ids if i != skip], text, f'listing.html?id={listing_id}')


def listing_title(conn, listing_id):
    row = conn.execute('SELECT title, user_id FROM listings WHERE id = ?', (listing_id,)).fetchone()
    return (f'«{row["title"]}»', row['user_id']) if row else ('', None)


# ---------- вход по номеру телефона с одноразовым кодом (ТЗ, п. 3 и 6) ----------
# Пока SMS-сервис не подключён, сайт работает в тестовом режиме: код печатается в терминале
# и показывается на странице. Для боевого режима задайте переменную SMS_API_KEY
# и допишите отправку в send_sms() (например, через Mobizon или SMSC.kz).
SMS_API_KEY = os.environ.get('SMS_API_KEY')
CODE_TTL_MIN = 5          # сколько минут живёт код
CODE_ATTEMPTS = 5         # сколько раз можно ошибиться
CODES_PER_HOUR = 5        # сколько кодов в час на один номер


def normalize_phone(raw):
    """+7 (701) 234-56-78, 87012345678, 7012345678 → +77012345678. Только казахстанские мобильные."""
    digits = ''.join(ch for ch in str(raw or '') if ch.isdigit())
    if len(digits) == 10:
        digits = '7' + digits
    if len(digits) == 11 and digits[0] in '78':
        digits = '7' + digits[1:]
    if len(digits) != 11 or digits[1] != '7':
        return None
    return '+' + digits


def send_sms(phone, text):
    """Отправка SMS. В тестовом режиме только печатает код в терминал сервера."""
    if not SMS_API_KEY:
        print(f'[ТЕСТОВЫЙ РЕЖИМ] SMS на {phone}: {text}', flush=True)
        return
    raise NotImplementedError('Подключите SMS-сервис: отправьте text на phone через его API')


def upgrade_users(conn):
    """Старая база: email и пароль были обязательными. При входе по телефону их может не быть.
    SQLite меняет NOT NULL только пересозданием таблицы."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()[0]
    if not re.search(r'email\s+TEXT\s+NOT NULL', sql):
        return
    new_sql = re.sub(r'email\s+TEXT\s+NOT NULL\s+UNIQUE', 'email TEXT UNIQUE', sql)
    new_sql = re.sub(r'password_hash\s+TEXT\s+NOT NULL', 'password_hash TEXT', new_sql)
    new_sql = new_sql.replace('CREATE TABLE users', 'CREATE TABLE users_new', 1)
    cols = ', '.join(r['name'] for r in conn.execute('PRAGMA table_info(users)'))
    conn.commit()
    conn.execute('PRAGMA foreign_keys = OFF')
    conn.executescript(f'''BEGIN;
        {new_sql};
        INSERT INTO users_new ({cols}) SELECT {cols} FROM users;
        DROP TABLE users;
        ALTER TABLE users_new RENAME TO users;
        COMMIT;''')
    conn.execute('PRAGMA foreign_keys = ON')
    print('База обновлена: вход по номеру телефона')


SORTS = {
    'date': 'l.published_at DESC, l.id DESC',
    'price_asc': 'l.price_kzt ASC',
    'price_desc': 'l.price_kzt DESC',
    'year': 'l.year DESC, l.published_at DESC',
    'km': 'l.mileage_km ASC',
}
LIST_FIELDS = ('l.id, l.title, l.brand, l.model, l.year, l.price_kzt, l.mileage_km, l.city, l.photo, '
               'l.body_type, l.gearbox, l.fuel, l.drive, l.published_at')


def search_listings(conn, q):
    # Поиск опубликованных объявлений: фильтры из ТЗ, сортировка, постраничная выдача
    def one(name):
        return (q.get(name) or [''])[0].strip()

    def number(name):
        value = ''.join(ch for ch in one(name) if ch.isdigit())
        return int(value) if value else None

    def many(name):        # несколько значений через запятую: body=Седан,Кроссовер
        return [v for v in one(name).split(',') if v]

    where, args = ["l.status = 'published'"], []
    for col, name in (('l.brand', 'brand'), ('l.model', 'model'), ('l.city', 'city')):
        if one(name):
            where.append(f'{col} = ?')
            args.append(one(name))
    for col, name, op in (('l.price_kzt', 'price_from', '>='), ('l.price_kzt', 'price_to', '<='),
                          ('l.year', 'year_from', '>='), ('l.year', 'year_to', '<='), ('l.mileage_km', 'km_to', '<=')):
        if number(name) is not None:
            where.append(f'{col} {op} ?')
            args.append(number(name))
    for col, name in (('l.body_type', 'body'), ('l.gearbox', 'gearbox'), ('l.fuel', 'fuel'), ('l.drive', 'drive')):
        values = many(name)
        if values:
            where.append(f"{col} IN ({','.join('?' * len(values))})")
            args.extend(values)
    sql_where = ' AND '.join(where)
    total = conn.execute(f'SELECT COUNT(*) FROM listings l WHERE {sql_where}', args).fetchone()[0]
    per_page = min(max(number('per_page') or 9, 1), 24)
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(max(number('page') or 1, 1), pages)
    order = SORTS.get(one('sort'), SORTS['date'])
    rows = conn.execute(f'SELECT {LIST_FIELDS} FROM listings l WHERE {sql_where} ORDER BY {order} LIMIT ? OFFSET ?',
                        args + [per_page, (page - 1) * per_page]).fetchall()
    return {'items': with_thumbs([dict(r) for r in rows]), 'total': total, 'page': page, 'pages': pages}


def public_user(row):
    return {'id': row['id'], 'name': row['name'], 'phone': row['phone'], 'email': row['email'], 'role': row['role'],
            'phone_verified': bool(row['phone_verified'])}


# ---------- для поисковиков: robots.txt и sitemap.xml ----------
SITE_URL = (os.environ.get('SITE_URL') or '').rstrip('/')       # на хостинге: https://адрес-сайта
NOINDEX_PAGES = ('login.html', 'new-ad.html', 'seller.html', 'buyer.html', 'admin.html', 'notifications.html')


def robots_txt(base):
    lines = ['User-agent: *', 'Disallow: /api/'] + [f'Disallow: /{p}' for p in NOINDEX_PAGES]
    return '\n'.join(lines + ['', f'Sitemap: {base}/sitemap.xml', ''])


def sitemap_xml(conn, base):
    """Карта сайта собирается из базы при каждом запросе: новое объявление попадает в неё сразу."""
    urls = [(f'{base}/', None, 'daily', '1.0'), (f'{base}/catalog.html', None, 'hourly', '0.9'),
            (f'{base}/rules.html', None, 'monthly', '0.3')]
    for r in conn.execute("SELECT DISTINCT brand FROM listings WHERE status = 'published' AND brand IS NOT NULL ORDER BY brand"):
        urls.append((f"{base}/catalog.html?brand={quote(r['brand'])}", None, 'daily', '0.7'))
    for r in conn.execute("SELECT id, COALESCE(published_at, created_at) AS d FROM listings WHERE status = 'published' ORDER BY id"):
        urls.append((f"{base}/listing.html?id={r['id']}", (r['d'] or '')[:10], 'weekly', '0.8'))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, freq, prio in urls:
        out.append(f'  <url><loc>{html.escape(loc)}</loc>' + (f'<lastmod>{lastmod}</lastmod>' if lastmod else '')
                   + f'<changefreq>{freq}</changefreq><priority>{prio}</priority></url>')
    return '\n'.join(out + ['</urlset>', ''])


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

    def read_json(self, limit=100_000):
        length = int(self.headers.get('Content-Length') or 0)
        if length > limit:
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
        return ('Set-Cookie', f'session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}'
                + ('; Secure' if SITE_URL.startswith('https://') else ''))

    # ---------- маршруты ----------
    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path.startswith('/api/'):
            return self.api('GET', path)
        if path == '/robots.txt':
            return self.send_text(robots_txt(self.site_url()), 'text/plain')
        if path == '/sitemap.xml':
            with db() as conn:
                return self.send_text(sitemap_xml(conn, self.site_url()), 'application/xml')
        if path in ('/', '/index.html', '/catalog.html', '/rules.html', '/listing.html'):
            return self.serve_page(path, parse_qs(url.query))
        self.serve_static(path)

    def client_ip(self):
        """Адрес посетителя. За прокси хостинга (TRUST_PROXY=1) его сообщает сам прокси последним в X-Forwarded-For."""
        if os.environ.get('TRUST_PROXY') == '1':
            forwarded = (self.headers.get('X-Forwarded-For') or '').split(',')[-1].strip()
            if forwarded:
                return forwarded[:64]
        return self.client_address[0]

    def visitor_id(self):
        """Обезличенный номер посетителя: хеш от IP и браузера на текущие сутки. Сам IP нигде не хранится."""
        raw = '|'.join([VISITOR_SALT, self.client_ip(), self.headers.get('User-Agent') or '',
                        datetime.now().strftime('%Y-%m-%d')])
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    # ---------- SEO ----------
    def site_url(self):
        """Адрес сайта для ссылок в sitemap и метатегах: SITE_URL на хостинге или адрес из запроса."""
        if SITE_URL:
            return SITE_URL
        host = re.sub(r'[^A-Za-z0-9.:\-\[\]]', '', self.headers.get('Host') or 'localhost:8000')
        return 'http://' + host

    def send_text(self, text, ctype):
        body = text.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', ctype + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_page(self, path, query):
        """Публичные страницы: сервер сам дописывает в <head> адрес страницы и превью для соцсетей,
        а на странице объявления — название, цену, описание и фото, чтобы их видели поисковики."""
        name = 'index.html' if path == '/' else path.lstrip('/')
        page = (ROOT / name).read_text(encoding='utf-8')
        base = self.site_url()
        title = re.search(r'<title>(.*?)</title>', page, re.S).group(1)
        desc_m = re.search(r'<meta name="description" content="([^"]*)"', page)
        desc = html.unescape(desc_m.group(1)) if desc_m else ''
        image = base + '/img/prado.jpg'
        url = base + '/' + ('' if name == 'index.html' else name)
        robots = None
        if name == 'catalog.html' and query.get('brand') and len(query) == 1:
            url += '?brand=' + quote(query['brand'][0])
        if name == 'listing.html':
            lid = (query.get('id') or [''])[0]
            with db() as conn:
                row = conn.execute("SELECT * FROM listings WHERE id = ? AND status IN ('published', 'sold')",
                                   (lid,)).fetchone() if lid.isdigit() else None
            if row:
                price = f"{row['price_kzt']:,}".replace(',', ' ')
                sold = ' (продано)' if row['status'] == 'sold' else ''
                title = html.escape(f"{row['title']} — {price} ₸, {row['city']}{sold} — Форвард Авто")
                facts = [f"пробег {row['mileage_km']:,} км".replace(',', ' '), row['city']]
                text = ' '.join((row['description'] or '').split())
                desc = f"Продаётся {row['title']} за {price} ₸: " + ', '.join(f for f in facts if f) + '.' + (' ' + (text if len(text) <= 160 else text[:160].rsplit(' ', 1)[0] + '…') if text else '')
                if row['photo']:
                    image = base + '/' + quote(row['photo'].lstrip('/'))
                url = f'{base}/listing.html?id={row["id"]}'
                if row['status'] == 'sold':
                    robots = 'noindex'
            else:
                robots = 'noindex'      # нет такого объявления или оно скрыто
        tags = [f'<link rel="canonical" href="{html.escape(url)}">',
                '<meta property="og:site_name" content="Форвард Авто">',
                '<meta property="og:type" content="website">',
                f'<meta property="og:title" content="{title}">',
                f'<meta property="og:description" content="{html.escape(desc)}">',
                f'<meta property="og:image" content="{html.escape(image)}">',
                f'<meta property="og:url" content="{html.escape(url)}">',
                '<meta property="og:locale" content="ru_RU">']
        if robots:
            tags.append(f'<meta name="robots" content="{robots}">')
        page = re.sub(r'<title>.*?</title>', lambda m: f'<title>{title}</title>', page, count=1, flags=re.S)
        if desc_m:
            page = page.replace(desc_m.group(0), f'<meta name="description" content="{html.escape(desc)}"', 1)
        else:
            tags.insert(0, f'<meta name="description" content="{html.escape(desc)}">')
        page = page.replace('</head>', '  ' + '\n  '.join(tags) + '\n</head>', 1)
        self.send_text(page, 'text/html')

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.api('POST', path)
        self.error('Не найдено', 404)

    def api(self, method, path):
        with db() as conn:
            user = self.current_user(conn)
            big = path == '/api/listings' or (path.startswith('/api/listings/') and path.count('/') == 3)   # запросы с фото
            data = self.read_json(60_000_000 if big else 100_000) if method == 'POST' else {}
            if data is None:
                return self.error('Неверный запрос')

            # --- регистрация ---
            # --- вход по телефону: шаг 1, отправить код ---
            if (method, path) == ('POST', '/api/auth/send-code'):
                phone = normalize_phone(data.get('phone'))
                if not phone:
                    return self.error('Введите казахстанский номер: +7 7XX XXX XX XX')
                last = conn.execute("SELECT created_at FROM auth_codes WHERE phone = ? AND created_at > datetime('now', 'localtime', '-1 minute')",
                                    (phone,)).fetchone()
                if last:
                    return self.error('Код уже отправлен. Новый можно запросить через минуту', 429)
                per_hour = conn.execute("SELECT COUNT(*) FROM auth_codes WHERE phone = ? AND created_at > datetime('now', 'localtime', '-1 hour')",
                                        (phone,)).fetchone()[0]
                ip = self.client_ip()
                per_ip = conn.execute("SELECT COUNT(*) FROM auth_codes WHERE ip = ? AND created_at > datetime('now', 'localtime', '-1 hour')",
                                      (ip,)).fetchone()[0]
                if per_hour >= CODES_PER_HOUR or per_ip >= 20:
                    return self.error('Слишком много запросов кода. Попробуйте через час', 429)
                code = f'{secrets.randbelow(1_000_000):06d}'
                conn.execute('UPDATE auth_codes SET used = 1 WHERE phone = ? AND used = 0', (phone,))   # старые коды больше не действуют
                conn.execute(f"INSERT INTO auth_codes (phone, code_hash, ip, expires_at) VALUES (?, ?, ?, datetime('now', 'localtime', '+{CODE_TTL_MIN} minutes'))",
                             (phone, hashlib.sha256(code.encode()).hexdigest(), ip))
                send_sms(phone, f'Форвард Авто: код входа {code}. Никому его не сообщайте')
                answer = {'ok': True, 'phone': phone, 'ttl_min': CODE_TTL_MIN,
                          'is_new': not conn.execute('SELECT 1 FROM users WHERE phone = ?', (phone,)).fetchone()}
                if not SMS_API_KEY:
                    answer['test_code'] = code      # только в тестовом режиме, без SMS-сервиса
                return self.send_json(answer)

            # --- вход по телефону: шаг 2, проверить код (и создать аккаунт, если номер новый) ---
            if (method, path) == ('POST', '/api/auth/verify'):
                phone = normalize_phone(data.get('phone'))
                code = ''.join(ch for ch in str(data.get('code') or '') if ch.isdigit())
                rec = conn.execute("SELECT * FROM auth_codes WHERE phone = ? AND used = 0 AND expires_at > datetime('now', 'localtime') "
                                   'ORDER BY id DESC LIMIT 1', (phone,)).fetchone() if phone else None
                if not rec:
                    return self.error('Код устарел или не запрошен. Запросите новый')
                if rec['attempts'] >= CODE_ATTEMPTS:
                    return self.error('Слишком много неверных попыток. Запросите новый код', 429)
                if not hmac.compare_digest(rec['code_hash'], hashlib.sha256(code.encode()).hexdigest()):
                    conn.execute('UPDATE auth_codes SET attempts = attempts + 1 WHERE id = ?', (rec['id'],))
                    left = CODE_ATTEMPTS - rec['attempts'] - 1
                    return self.error(f'Неверный код. Осталось попыток: {left}' if left else 'Неверный код. Запросите новый', 400)
                row = conn.execute('SELECT * FROM users WHERE phone = ?', (phone,)).fetchone()
                if not row:
                    name = ' '.join(str(data.get('name') or '').split())[:60]
                    role = data.get('role')
                    if not name or role not in ('buyer', 'seller'):     # код верный — осталось представиться
                        return self.send_json({'need_profile': True})
                    cur = conn.execute('INSERT INTO users (name, phone, role, phone_verified) VALUES (?, ?, ?, 1)',
                                       (name, phone, role))
                    row = conn.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone()
                elif row['is_blocked']:
                    why = f": {row['block_reason']}" if row['block_reason'] else ''
                    return self.error(f'Аккаунт заблокирован{why}. Если это ошибка, напишите в поддержку', 403)
                elif row['role'] == 'admin':
                    return self.error('Администратор входит по паролю и коду: вкладка «По паролю»', 403)
                conn.execute('UPDATE auth_codes SET used = 1 WHERE id = ?', (rec['id'],))
                conn.execute('UPDATE users SET phone_verified = 1 WHERE id = ?', (row['id'],))
                row = conn.execute('SELECT * FROM users WHERE id = ?', (row['id'],)).fetchone()
                return self.send_json({'user': public_user(row)}, 200, [self.start_session(conn, row['id'])])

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
                    why = f": {row['block_reason']}" if row['block_reason'] else ''
                    return self.error(f'Аккаунт заблокирован{why}. Если это ошибка, напишите в поддержку', 403)
                if row['role'] == 'admin':      # админу после пароля нужен ещё код
                    sent = conn.execute("SELECT COUNT(*) FROM admin_codes WHERE user_id = ? AND created_at > datetime('now', 'localtime', '-1 hour')",
                                        (row['id'],)).fetchone()[0]
                    if sent >= CODES_PER_HOUR:
                        return self.error('Слишком много попыток входа. Попробуйте через час', 429)
                    code = f'{secrets.randbelow(1_000_000):06d}'
                    ticket = secrets.token_urlsafe(24)
                    conn.execute('UPDATE admin_codes SET used = 1 WHERE user_id = ? AND used = 0', (row['id'],))
                    conn.execute(f"INSERT INTO admin_codes (user_id, ticket_hash, code_hash, ip, expires_at) "
                                 f"VALUES (?, ?, ?, ?, datetime('now', 'localtime', '+{CODE_TTL_MIN} minutes'))",
                                 (row['id'], token_hash(ticket), hashlib.sha256(code.encode()).hexdigest(), self.client_ip()))
                    send_sms(row['phone'], f'Форвард Авто: код входа в админ-панель {code}. Никому его не сообщайте')
                    answer = {'need_2fa': True, 'ticket': ticket, 'ttl_min': CODE_TTL_MIN,
                              'phone': row['phone'][:-7] + '***' + row['phone'][-4:]}
                    if not SMS_API_KEY:
                        if SITE_URL:            # сайт в интернете: код админа виден только в журнале сервера
                            answer['code_in_log'] = True
                        else:
                            answer['test_code'] = code
                    return self.send_json(answer)
                return self.send_json({'user': public_user(row)}, 200, [self.start_session(conn, row['id'])])

            # --- вход администратора: шаг 2, код ---
            if (method, path) == ('POST', '/api/login/2fa'):
                ticket = str(data.get('ticket') or '')
                code = ''.join(ch for ch in str(data.get('code') or '') if ch.isdigit())
                rec = conn.execute("SELECT * FROM admin_codes WHERE ticket_hash = ? AND used = 0 AND expires_at > datetime('now', 'localtime')",
                                   (token_hash(ticket),)).fetchone() if ticket else None
                if not rec:
                    return self.error('Код устарел. Введите пароль ещё раз', 400)
                if rec['attempts'] >= CODE_ATTEMPTS:
                    return self.error('Слишком много неверных попыток. Введите пароль ещё раз', 429)
                if not hmac.compare_digest(rec['code_hash'], hashlib.sha256(code.encode()).hexdigest()):
                    conn.execute('UPDATE admin_codes SET attempts = attempts + 1 WHERE id = ?', (rec['id'],))
                    left = CODE_ATTEMPTS - rec['attempts'] - 1
                    return self.error(f'Неверный код. Осталось попыток: {left}' if left else 'Неверный код. Введите пароль ещё раз', 400)
                row = conn.execute("SELECT * FROM users WHERE id = ? AND role = 'admin' AND is_blocked = 0", (rec['user_id'],)).fetchone()
                if not row:
                    return self.error('Доступ запрещён', 403)
                conn.execute('UPDATE admin_codes SET used = 1 WHERE id = ?', (rec['id'],))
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

            # --- мои объявления продавца: все статусы, только свои ---
            if (method, path) == ('GET', '/api/my/listings'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                if user['role'] != 'seller':
                    return self.error('Кабинет продавца доступен только продавцу', 403)
                rows = conn.execute(
                    """SELECT l.id, l.title, l.brand, l.model, l.year, l.price_kzt, l.city, l.status, l.moderator_comment,
                              l.views_count, l.photo, l.created_at, l.published_at,
                              (SELECT COUNT(*) FROM events e WHERE e.listing_id = l.id AND e.kind = 'contact') AS contacts_count,
                              (SELECT COUNT(*) FROM favorites f WHERE f.listing_id = l.id) AS favorites_count,
                              c.status AS change_status, c.moderator_comment AS change_comment
                       FROM listings l LEFT JOIN listing_changes c ON c.listing_id = l.id
                       WHERE l.user_id = ? ORDER BY l.created_at DESC, l.id DESC""", (user['id'],)).fetchall()
                items = with_thumbs([dict(r) for r in rows])
                counts = {'all': len(items)}
                for it in items:
                    counts[it['status']] = counts.get(it['status'], 0) + 1
                return self.send_json({'items': items, 'counts': counts,
                                       'views': sum(it['views_count'] or 0 for it in items),
                                       'contacts': sum(it['contacts_count'] for it in items),
                                       'favorites': sum(it['favorites_count'] for it in items)})

            # --- каталог: фильтры, сортировка, страницы ---
            if (method, path) == ('GET', '/api/listings'):
                return self.send_json(search_listings(conn, parse_qs(urlparse(self.path).query)))

            # --- значения для фильтров (только то, что есть в опубликованных объявлениях) ---
            if (method, path) == ('GET', '/api/dictionaries'):      # списки для формы подачи объявления
                return self.send_json(dictionaries(conn))

            if (method, path) == ('GET', '/api/filters'):
                rows = conn.execute("SELECT DISTINCT brand, model FROM listings "
                                    "WHERE status = 'published' AND brand IS NOT NULL ORDER BY brand, model").fetchall()
                brands = {}
                for r in rows:
                    brands.setdefault(r['brand'], []).append(r['model'])

                def distinct(col):
                    return [r[0] for r in conn.execute(
                        f"SELECT DISTINCT {col} FROM listings WHERE status = 'published' AND {col} IS NOT NULL ORDER BY {col}")]
                return self.send_json({'brands': brands, 'cities': distinct('city'), 'body_types': distinct('body_type'),
                                       'gearboxes': distinct('gearbox'), 'fuels': distinct('fuel'), 'drives': distinct('drive')})

            # --- одно объявление и телефон продавца ---
            if method == 'GET' and path.startswith('/api/listings/'):
                parts = path.split('/')            # ['', 'api', 'listings', '<id>', ('phone')]
                try:
                    listing_id = int(parts[3])
                except (IndexError, ValueError):
                    return self.error('Неверный номер объявления')
                row = conn.execute("SELECT l.*, u.name AS seller, u.phone AS seller_phone, u.created_at AS seller_since "
                                   "FROM listings l JOIN users u ON u.id = l.user_id WHERE l.id = ?", (listing_id,)).fetchone()
                # опубликованное и проданное видят все; остальное — только владелец и админ
                visible = row is not None and (row['status'] in ('published', 'sold') or
                                               (user is not None and (user['id'] == row['user_id'] or user['role'] == 'admin')))
                if not visible:
                    return self.error('Объявление не найдено или снято с публикации', 404)
                if len(parts) > 4 and parts[4] == 'phone':
                    # номер — только у активного объявления и если продавец разрешил его показ
                    if row['status'] != 'published' or not row['show_phone']:
                        return self.error('Номер недоступен', 403)
                    visitor = self.visitor_id()
                    seen = conn.execute("SELECT 1 FROM events WHERE kind = 'contact' AND listing_id = ? AND visitor = ? "
                                        "AND created_at > datetime('now', 'localtime', '-1 day')", (listing_id, visitor)).fetchone()
                    if not seen:            # тот же номер повторно — без счёта и без лимита
                        who = 'user_id = ?' if user else 'visitor = ?'
                        key = user['id'] if user else visitor
                        hour, day = conn.execute(
                            f"SELECT SUM(created_at > datetime('now', 'localtime', '-1 hour')), COUNT(*) FROM events "
                            f"WHERE kind = 'contact' AND {who} AND created_at > datetime('now', 'localtime', '-1 day')",
                            (key,)).fetchone()
                        if (hour or 0) >= CONTACTS_PER_HOUR or day >= CONTACTS_PER_DAY:
                            return self.error('Слишком много открытых номеров. Попробуйте позже', 429)
                        if not (user and user['id'] == row['user_id']):
                            track(conn, 'contact', listing_id, user['id'] if user else None, visitor)
                    return self.send_json({'phone': row['seller_phone']})
                is_staff = user is not None and (user['id'] == row['user_id'] or user['role'] == 'admin')
                if row['status'] == 'published' and not is_staff:
                    # просмотр считается один раз за полчаса от одного посетителя; свои и админские не считаем
                    visitor = self.visitor_id()
                    if not conn.execute("SELECT 1 FROM events WHERE kind = 'view' AND listing_id = ? AND visitor = ? "
                                        "AND created_at > datetime('now', 'localtime', '-30 minutes')",
                                        (listing_id, visitor)).fetchone():
                        track(conn, 'view', listing_id, user['id'] if user else None, visitor)
                        conn.execute('UPDATE listings SET views_count = views_count + 1 WHERE id = ?', (listing_id,))
                item = {k: row[k] for k in row.keys() if k not in ('seller_phone', 'moderator_comment', 'change_note')}
                if user and (user['id'] == row['user_id'] or user['role'] == 'admin'):
                    item['moderator_comment'] = row['moderator_comment']     # причину возврата видит владелец
                    change = conn.execute('SELECT * FROM listing_changes WHERE listing_id = ?', (listing_id,)).fetchone()
                    if change:      # неодобренную правку видит только владелец и модератор
                        item['pending_change'] = {'data': json.loads(change['data']), 'photos': json.loads(change['photos']),
                                                  'status': change['status'], 'moderator_comment': change['moderator_comment'],
                                                  'note': change['note']}
                if not row['show_vin'] and not (user and (user['id'] == row['user_id'] or user['role'] == 'admin')):
                    item['vin'] = None      # VIN по умолчанию видят только владелец и модератор
                item['photos'] = [r[0] for r in conn.execute(
                    'SELECT path FROM listing_photos WHERE listing_id = ? ORDER BY position', (listing_id,))] \
                    or ([row['photo']] if row['photo'] else [])
                item['phone_available'] = bool(row['status'] == 'published' and row['show_phone'])
                item['is_favorite'] = bool(user and conn.execute(
                    'SELECT 1 FROM favorites WHERE user_id = ? AND listing_id = ?', (user['id'], listing_id)).fetchone())
                similar = conn.execute(
                    f"SELECT {LIST_FIELDS} FROM listings l WHERE l.status = 'published' AND l.id != ? "
                    "AND (l.brand = ? OR l.body_type = ?) ORDER BY (l.brand = ?) DESC, l.published_at DESC LIMIT 4",
                    (listing_id, row['brand'], row['body_type'], row['brand'])).fetchall()
                return self.send_json({'listing': item, 'similar': with_thumbs([dict(r) for r in similar])})

            # дальше — только для вошедших
            if not user:
                return self.error('Нужно войти', 401)

            # --- новое объявление (только продавец) ---
            if (method, path) == ('POST', '/api/listings'):
                if user['role'] != 'seller':
                    return self.error('Подавать объявления может только продавец', 403)
                if not user['phone_verified']:      # ТЗ: объявление — после подтверждения телефона
                    return self.error('Подтвердите номер телефона, чтобы разместить объявление', 403)
                recent = conn.execute("SELECT COUNT(*) FROM listings WHERE user_id = ? "
                                      "AND created_at > datetime('now', 'localtime', '-1 day')", (user['id'],)).fetchone()[0]
                if recent >= 10:
                    return self.error('Не больше 10 объявлений в сутки', 429)
                fields, problem = check_listing(data, conn)
                if problem:
                    return self.error(problem)
                fields['user_id'] = user['id']
                draft = bool(data.get('draft'))
                photos = data.get('photos') or []
                if not isinstance(photos, list) or len(photos) > MAX_PHOTOS:
                    return self.error(f'Можно добавить до {MAX_PHOTOS} фото')
                if not draft and not photos:
                    return self.error('Добавьте хотя бы одно фото')
                if not draft and not fields['description']:
                    return self.error('Добавьте описание автомобиля')
                images = []
                for item in photos:
                    image = decode_image(item)
                    if not image:
                        return self.error('Фото должно быть в формате JPG, PNG или WEBP и не больше 5 МБ')
                    images.append(image)
                cur = conn.execute(
                    f"INSERT INTO listings ({', '.join(fields)}, status) VALUES ({', '.join('?' * len(fields))}, ?)",
                    (*fields.values(), 'draft' if draft else 'moderation'))
                listing_id = cur.lastrowid
                UPLOADS.mkdir(parents=True, exist_ok=True)
                for pos, (ext, raw) in enumerate(images):
                    name = f'{listing_id}_{secrets.token_hex(6)}.{ext}'      # имя файла придумывает сервер
                    (UPLOADS / name).write_bytes(raw)
                    rel = f'uploads/listings/{name}'
                    conn.execute('INSERT INTO listing_photos (listing_id, path, position) VALUES (?, ?, ?)',
                                 (listing_id, rel, pos))
                    if pos == 0:
                        conn.execute('UPDATE listings SET photo = ? WHERE id = ?', (rel, listing_id))
                if not draft:
                    notify_admins(conn, f"Новое объявление на проверке: «{fields['title']}»")
                return self.send_json({'id': listing_id, 'status': 'draft' if draft else 'moderation'}, 201)

            # --- продавец: снять, продано, вернуть, отправить на проверку ---
            if method == 'POST' and path.startswith('/api/my/listings/') and path.endswith('/action'):
                if not user or user['role'] != 'seller':
                    return self.error('Действие доступно только продавцу', 403)
                try:
                    listing_id = int(path.split('/')[4])
                except (IndexError, ValueError):
                    return self.error('Неверный номер объявления')
                row = conn.execute('SELECT * FROM listings WHERE id = ? AND user_id = ?', (listing_id, user['id'])).fetchone()
                if not row:          # чужое или несуществующее — одинаковый ответ
                    return self.error('Объявление не найдено', 404)
                action = data.get('action')
                allowed = {                         # действие: (из каких статусов, в какой)
                    'withdraw': (('published', 'moderation'), 'withdrawn'),
                    'sold': (('published', 'withdrawn'), 'sold'),
                    'republish': (('withdrawn',), 'moderation'),
                    'submit': (('draft', 'needs_fix'), 'moderation'),
                }
                if action not in allowed:
                    return self.error('Неизвестное действие')
                sources, new_status = allowed[action]
                if row['status'] not in sources:
                    return self.error('Это действие недоступно для объявления в текущем статусе', 409)
                if new_status == 'moderation' and not user['phone_verified']:
                    return self.error('Подтвердите номер телефона, чтобы разместить объявление', 403)
                if action == 'submit' and (not row['photo'] or not row['description']):
                    return self.error('Перед отправкой добавьте фото и описание — откройте «Редактировать»')
                if action == 'withdraw':
                    apply_change(conn, listing_id)      # правка не теряется: снятое объявление уже не видно покупателям
                elif action == 'sold':
                    drop_change(conn, listing_id, keep=set(gallery(conn, listing_id, row['photo'])))
                conn.execute('UPDATE listings SET status = ? WHERE id = ?', (new_status, listing_id))
                if new_status == 'moderation':
                    notify_admins(conn, f"Объявление снова на проверке: «{row['title']}»")
                if row['status'] == 'published' and action == 'sold':
                    notify_favorites(conn, listing_id, f"Автомобиль из избранного продан: «{row['title']}»")
                elif row['status'] == 'published' and action == 'withdraw':
                    notify_favorites(conn, listing_id, f"Объявление из избранного снято с публикации: «{row['title']}»")
                return self.send_json({'ok': True, 'status': new_status})

            # --- продавец: редактирование своего объявления ---
            if method == 'POST' and path.startswith('/api/listings/') and path.count('/') == 3:
                if not user or user['role'] != 'seller':
                    return self.error('Редактировать объявления может только продавец', 403)
                try:
                    listing_id = int(path.rsplit('/', 1)[1])
                except ValueError:
                    return self.error('Неверный номер объявления')
                row = conn.execute('SELECT * FROM listings WHERE id = ? AND user_id = ?', (listing_id, user['id'])).fetchone()
                if not row:          # сервер не даёт менять чужое объявление
                    return self.error('Объявление не найдено', 404)
                if row['status'] == 'published':
                    # цена и город меняются сразу; остальное — отдельной версией на проверку,
                    # а покупатели до одобрения видят прежнюю (ТЗ, п. 4.2)
                    fields, problem = check_listing(data, conn, keep=dict(row))
                    if problem:
                        return self.error(problem)
                    fields.pop('user_id')
                    if not fields['description']:
                        return self.error('Добавьте описание автомобиля')
                    current = gallery(conn, listing_id, row['photo'])
                    pending = conn.execute('SELECT photos FROM listing_changes WHERE listing_id = ?',
                                           (listing_id,)).fetchone()
                    allowed = set(current) | (set(json.loads(pending['photos'])) if pending else set())
                    paths, problem = store_photos(listing_id, data.get('photos') or [], allowed)
                    if problem:
                        return self.error(problem)
                    conn.execute('UPDATE listings SET price_kzt = ?, city = ? WHERE id = ?',
                                 (fields['price_kzt'], fields['city'], listing_id))
                    if fields['price_kzt'] < row['price_kzt']:
                        price = f"{fields['price_kzt']:,}".replace(',', ' ')
                        notify_favorites(conn, listing_id, f"Цена снизилась: «{row['title']}» теперь {price} ₸", skip=user['id'])
                    changed = {k: v for k, v in fields.items() if k not in ('price_kzt', 'city') and row[k] != v}
                    drop_change(conn, listing_id, keep=set(current) | set(paths))
                    if not changed and paths == current:
                        return self.send_json({'id': listing_id, 'status': 'published', 'change': None})
                    note = describe_change(row, changed, current, paths)
                    conn.execute('INSERT INTO listing_changes (listing_id, data, photos, note) VALUES (?, ?, ?, ?)',
                                 (listing_id, json.dumps(changed, ensure_ascii=False), json.dumps(paths), '\n'.join(note)))
                    notify_admins(conn, f"Правка опубликованного объявления на проверке: «{row['title']}»")
                    return self.send_json({'id': listing_id, 'status': 'published', 'change': 'pending'})
                if row['status'] not in ('draft', 'needs_fix', 'withdrawn'):
                    return self.error('Сейчас это объявление нельзя редактировать', 409)
                fields, problem = check_listing(data, conn, keep=dict(row))
                if problem:
                    return self.error(problem)
                fields.pop('user_id')
                draft = bool(data.get('draft'))
                photos = data.get('photos') or []
                if not draft and not photos:
                    return self.error('Добавьте хотя бы одно фото')
                if not draft and not fields['description']:
                    return self.error('Добавьте описание автомобиля')
                problem = save_photos(conn, listing_id, photos, old_photos(conn, listing_id, row['photo']))
                if problem:
                    return self.error(problem)
                status = 'draft' if draft else 'moderation'
                if status == 'moderation' and not user['phone_verified']:
                    return self.error('Подтвердите номер телефона, чтобы разместить объявление', 403)
                conn.execute(f"UPDATE listings SET {', '.join(k + ' = ?' for k in fields)}, status = ? WHERE id = ?",
                             (*fields.values(), status, listing_id))
                if status == 'moderation':
                    notify_admins(conn, f"Объявление снова на проверке: «{fields['title']}»")
                return self.send_json({'id': listing_id, 'status': status})

            # --- покупатель: моё избранное (со статусом доступности) ---
            if (method, path) == ('GET', '/api/my/favorites'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                rows = conn.execute('''SELECT l.id, l.title, l.brand, l.model, l.year, l.price_kzt, l.mileage_km, l.city,
                                              l.photo, l.status
                                       FROM favorites f JOIN listings l ON l.id = f.listing_id
                                       WHERE f.user_id = ? ORDER BY f.added_at DESC''', (user['id'],)).fetchall()
                return self.send_json({'items': with_thumbs([dict(r) for r in rows])})

            # --- покупатель: мои жалобы ---
            if (method, path) == ('GET', '/api/my/complaints'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                rows = conn.execute('''SELECT c.id, c.reason, c.status, c.created_at, l.id AS listing_id, l.title
                                       FROM complaints c JOIN listings l ON l.id = c.listing_id
                                       WHERE c.user_id = ? ORDER BY c.created_at DESC''', (user['id'],)).fetchall()
                return self.send_json({'items': [dict(r) for r in rows]})

            # --- уведомления: список и отметка «прочитано» ---
            if (method, path) == ('GET', '/api/notifications'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                rows = conn.execute('SELECT id, text, link, is_read, created_at FROM notifications WHERE user_id = ? '
                                    'ORDER BY id DESC LIMIT 100', (user['id'],)).fetchall()
                unread = conn.execute('SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0',
                                      (user['id'],)).fetchone()[0]
                return self.send_json({'items': [dict(r) for r in rows], 'unread': unread})

            if (method, path) == ('POST', '/api/notifications/read'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                if data.get('id'):
                    conn.execute('UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?', (data['id'], user['id']))
                else:
                    conn.execute('UPDATE notifications SET is_read = 1 WHERE user_id = ?', (user['id'],))
                return self.send_json({'ok': True})

            # --- избранное: добавить / убрать ---
            if method == 'POST' and path.startswith('/api/favorites/'):
                try:
                    listing_id = int(path.rsplit('/', 1)[1])
                except ValueError:
                    return self.error('Неверный номер объявления')
                if conn.execute('SELECT 1 FROM favorites WHERE user_id = ? AND listing_id = ?',
                                (user['id'], listing_id)).fetchone():   # убрать можно всегда, даже снятое
                    conn.execute('DELETE FROM favorites WHERE user_id = ? AND listing_id = ?', (user['id'], listing_id))
                    return self.send_json({'is_favorite': False})
                if not conn.execute("SELECT 1 FROM listings WHERE id = ? AND status IN ('published', 'sold')",
                                    (listing_id,)).fetchone():
                    return self.error('Объявление не найдено', 404)
                conn.execute('INSERT INTO favorites (user_id, listing_id) VALUES (?, ?)', (user['id'], listing_id))
                track(conn, 'favorite', listing_id, user['id'])
                return self.send_json({'is_favorite': True})

            # --- жалоба на объявление (не больше 5 в час) ---
            if (method, path) == ('POST', '/api/complaints'):
                reason = (data.get('reason') or '').strip()
                try:
                    listing_id = int(data.get('listing_id'))
                except (TypeError, ValueError):
                    return self.error('Неверный номер объявления')
                if not reason:
                    return self.error('Выберите причину жалобы')
                if not conn.execute('SELECT 1 FROM listings WHERE id = ?', (listing_id,)).fetchone():
                    return self.error('Объявление не найдено', 404)
                recent = conn.execute("SELECT COUNT(*) FROM complaints WHERE user_id = ? "
                                      "AND created_at > datetime('now', 'localtime', '-1 hour')", (user['id'],)).fetchone()[0]
                today = conn.execute("SELECT COUNT(*) FROM complaints WHERE user_id = ? "
                                     "AND created_at > datetime('now', 'localtime', '-1 day')", (user['id'],)).fetchone()[0]
                if recent >= 5 or today >= COMPLAINTS_PER_DAY:
                    return self.error('Слишком много жалоб, попробуйте позже', 429)
                conn.execute('INSERT INTO complaints (listing_id, user_id, reason, comment) VALUES (?, ?, ?, ?)',
                             (listing_id, user['id'], reason[:100], (data.get('comment') or '').strip()[:1000] or None))
                notify_admins(conn, f"Новая жалоба «{reason[:100]}» на {listing_title(conn, listing_id)[0]}", 'admin.html#complaints')
                return self.send_json({'ok': True}, 201)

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
                queue = with_thumbs([dict(r) for r in rows])
                # правки опубликованных объявлений: модератор видит новую версию и список изменений
                for r in conn.execute('''SELECT l.*, u.name AS seller, c.data AS c_data, c.photos AS c_photos,
                                                c.note AS c_note, c.created_at AS c_at
                                         FROM listing_changes c JOIN listings l ON l.id = c.listing_id
                                         JOIN users u ON u.id = l.user_id
                                         WHERE c.status = 'pending' AND l.status = 'published' ORDER BY c.created_at'''):
                    item = {k: r[k] for k in r.keys() if not k.startswith('c_')}
                    item.update(json.loads(r['c_data']))
                    item['photo'] = json.loads(r['c_photos'])[0]
                    item.update(is_change=1, change_note=r['c_note'], created_at=r['c_at'])
                    queue.append(item)
                return self.send_json({'queue': queue})

            if (method, path) == ('GET', '/api/admin/stats'):
                return self.send_json({
                    'complaints': conn.execute("SELECT COUNT(*) FROM complaints WHERE status = 'open'").fetchone()[0],
                    'queue': conn.execute("SELECT COUNT(*) FROM listings WHERE status = 'moderation'").fetchone()[0]
                             + conn.execute('''SELECT COUNT(*) FROM listing_changes c JOIN listings l ON l.id = c.listing_id
                                               WHERE c.status = 'pending' AND l.status = 'published' ''').fetchone()[0],
                    'today': conn.execute("SELECT COUNT(*) FROM admin_log WHERE date(created_at) = date('now', 'localtime')").fetchone()[0],
                    'users': conn.execute('SELECT COUNT(*) FROM users').fetchone()[0],
                })

            # --- аналитика за 7 / 30 / 90 дней ---
            if (method, path) == ('GET', '/api/admin/analytics'):
                query = parse_qs(urlparse(self.path).query)
                days = int(query['days'][0]) if query.get('days', [''])[0] in ('7', '30', '90') else 7
                since = f"datetime('now', 'localtime', '-{days} days')"
                totals = {k: 0 for k in ('view', 'contact', 'favorite', 'publish')}
                for r in conn.execute(f'SELECT kind, COUNT(*) FROM events WHERE created_at > {since} GROUP BY kind'):
                    totals[r[0]] = r[1]
                by_day = {}
                for r in conn.execute(f'SELECT date(created_at) AS d, kind, COUNT(*) AS n FROM events '
                                      f'WHERE created_at > {since} GROUP BY d, kind'):
                    by_day.setdefault(r['d'], {k: 0 for k in totals})[r['kind']] = r['n']
                start = datetime.now().date()
                series = []
                for i in range(days - 1, -1, -1):
                    d = (start - timedelta(days=i)).isoformat()
                    series.append({'date': d, **by_day.get(d, {k: 0 for k in totals})})
                top = conn.execute(f'''SELECT l.id, l.title, l.price_kzt, l.city, l.status, l.photo,
                                         SUM(e.kind = 'view') AS views, SUM(e.kind = 'contact') AS contacts,
                                         SUM(e.kind = 'favorite') AS favorites
                                       FROM events e JOIN listings l ON l.id = e.listing_id
                                       WHERE e.created_at > {since} AND e.kind != 'publish'
                                       GROUP BY l.id ORDER BY views DESC, contacts DESC LIMIT 10''').fetchall()
                return self.send_json({'days': days, 'totals': totals, 'series': series,
                                       'top': with_thumbs([dict(r) for r in top]),
                                       'visitors': conn.execute(f"SELECT COUNT(DISTINCT visitor) FROM events "
                                                                f"WHERE kind = 'view' AND created_at > {since}").fetchone()[0]})

            # --- справочники: всё, с числом объявлений ---
            if (method, path) == ('GET', '/api/admin/dictionaries'):
                items = []
                for r in conn.execute('SELECT * FROM dict_items ORDER BY kind, name'):
                    item = dict(r)
                    col = DICT_KINDS[r['kind']]
                    if r['kind'] == 'model':
                        brand = conn.execute('SELECT name FROM dict_items WHERE id = ?', (r['parent_id'],)).fetchone()
                        item['used'] = conn.execute('SELECT COUNT(*) FROM listings WHERE brand = ? AND model = ?',
                                                    (brand[0] if brand else '', r['name'])).fetchone()[0]
                    else:
                        item['used'] = conn.execute(f'SELECT COUNT(*) FROM listings WHERE {col} = ?', (r['name'],)).fetchone()[0]
                    items.append(item)
                return self.send_json({'items': items})

            # --- справочники: добавить значение ---
            if (method, path) == ('POST', '/api/admin/dictionaries'):
                kind = data.get('kind')
                name = ' '.join(str(data.get('name') or '').split())[:40]
                if kind not in DICT_KINDS:
                    return self.error('Неизвестный справочник')
                if not name:
                    return self.error('Введите название')
                parent = 0
                if kind == 'model':
                    try:
                        parent = int(data.get('parent_id'))
                    except (TypeError, ValueError):
                        return self.error('Выберите марку')
                    if not conn.execute("SELECT 1 FROM dict_items WHERE id = ? AND kind = 'brand'", (parent,)).fetchone():
                        return self.error('Марка не найдена', 404)
                if conn.execute('SELECT 1 FROM dict_items WHERE kind = ? AND parent_id = ? AND py_lower(name) = ?',
                                (kind, parent, name.lower())).fetchone():
                    return self.error('Такое значение уже есть', 409)
                cur = conn.execute('INSERT INTO dict_items (kind, parent_id, name) VALUES (?, ?, ?)', (kind, parent, name))
                return self.send_json({'id': cur.lastrowid}, 201)

            # --- справочники: переименовать, скрыть/показать, удалить ---
            if method == 'POST' and path.startswith('/api/admin/dictionaries/'):
                parts = path.split('/')
                try:
                    item_id = int(parts[4])
                except (IndexError, ValueError):
                    return self.error('Неверный номер')
                item = conn.execute('SELECT * FROM dict_items WHERE id = ?', (item_id,)).fetchone()
                if not item:
                    return self.error('Значение не найдено', 404)
                col = DICT_KINDS[item['kind']]
                brand = None
                if item['kind'] == 'model':
                    brand = conn.execute('SELECT name FROM dict_items WHERE id = ?', (item['parent_id'],)).fetchone()[0]
                where = 'brand = ? AND model = ?' if brand else f'{col} = ?'
                key = (brand, item['name']) if brand else (item['name'],)
                if len(parts) == 6 and parts[5] == 'delete':
                    used = conn.execute(f'SELECT COUNT(*) FROM listings WHERE {where}', key).fetchone()[0]
                    if item['kind'] == 'brand':
                        used += conn.execute("SELECT COUNT(*) FROM dict_items WHERE kind = 'model' AND parent_id = ?", (item_id,)).fetchone()[0]
                    if used:     # связи с объявлениями не рвём — такое значение можно только скрыть
                        return self.error('Значение используется — его можно только скрыть', 409)
                    conn.execute('DELETE FROM dict_items WHERE id = ?', (item_id,))
                    return self.send_json({'ok': True})
                if 'is_active' in data:
                    conn.execute('UPDATE dict_items SET is_active = ? WHERE id = ?', (1 if data['is_active'] else 0, item_id))
                name = ' '.join(str(data.get('name') or '').split())[:40]
                if name and name != item['name']:
                    if conn.execute('SELECT 1 FROM dict_items WHERE kind = ? AND parent_id = ? AND py_lower(name) = ? AND id != ?',
                                    (item['kind'], item['parent_id'], name.lower(), item_id)).fetchone():
                        return self.error('Такое значение уже есть', 409)
                    conn.execute('UPDATE dict_items SET name = ? WHERE id = ?', (name, item_id))
                    # переименование сохраняет связь: объявления получают новое название
                    conn.execute(f'UPDATE listings SET {col} = ? WHERE {where}', (name, *key))
                    if item['kind'] in ('brand', 'model'):
                        conn.execute("UPDATE listings SET title = brand || ' ' || model || ', ' || year WHERE " +
                                     ('brand = ?' if item['kind'] == 'brand' else 'brand = ? AND model = ?'),
                                     (name,) if item['kind'] == 'brand' else (brand, name))
                return self.send_json({'ok': True})

            # --- жалобы: очередь с фильтрами ---
            if (method, path) == ('GET', '/api/admin/complaints'):
                q = parse_qs(urlparse(self.path).query)
                where, args = [], []
                status = q.get('status', ['open'])[0]
                if status in ('open', 'closed'):
                    where.append('c.status = ?')
                    args.append(status)
                reason = q.get('reason', [''])[0]
                if reason:
                    where.append('c.reason = ?')
                    args.append(reason)
                for key, op in (('date_from', '>='), ('date_to', '<=')):
                    value = q.get(key, [''])[0]
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                        where.append(f'date(c.created_at) {op} ?')
                        args.append(value)
                rows = conn.execute(f'''SELECT c.id, c.reason, c.comment, c.status, c.resolution, c.admin_comment, c.created_at,
                        l.id AS listing_id, l.title, l.status AS listing_status, l.photo, l.price_kzt,
                        s.id AS seller_id, s.name AS seller, s.is_blocked AS seller_blocked,
                        a.name AS author, a.id AS author_id,
                        (SELECT COUNT(*) FROM complaints x WHERE x.listing_id = l.id) AS listing_complaints
                    FROM complaints c
                    JOIN listings l ON l.id = c.listing_id
                    JOIN users s ON s.id = l.user_id
                    JOIN users a ON a.id = c.user_id
                    {'WHERE ' + ' AND '.join(where) if where else ''}
                    ORDER BY c.created_at DESC, c.id DESC LIMIT 200''', args).fetchall()
                reasons = [r[0] for r in conn.execute('SELECT DISTINCT reason FROM complaints ORDER BY reason')]
                return self.send_json({'complaints': with_thumbs([dict(r) for r in rows]), 'reasons': reasons})

            # --- жалоба: закрыть или применить меры ---
            if method == 'POST' and path.startswith('/api/admin/complaints/'):
                try:
                    complaint_id = int(path.rsplit('/', 1)[1])
                except ValueError:
                    return self.error('Неверный номер жалобы')
                row = conn.execute('''SELECT c.*, l.user_id AS seller_id, l.status AS listing_status, l.photo, s.role AS seller_role
                                      FROM complaints c JOIN listings l ON l.id = c.listing_id JOIN users s ON s.id = l.user_id
                                      WHERE c.id = ?''', (complaint_id,)).fetchone()
                if not row:
                    return self.error('Жалоба не найдена', 404)
                if row['status'] == 'closed':
                    return self.error('Жалоба уже рассмотрена', 409)
                action = data.get('action')
                comment = (data.get('comment') or '').strip()[:500]
                text = '. '.join(filter(None, [f"Жалоба: {row['reason']}", comment]))
                if action == 'close':                  # нарушения нет
                    log = ('close_complaint', row['listing_id'], None)
                elif action == 'block_listing':        # скрыть объявление
                    if row['listing_status'] == 'blocked':
                        return self.error('Объявление уже заблокировано', 409)
                    drop_change(conn, row['listing_id'], keep=set(gallery(conn, row['listing_id'], row['photo'])))
                    conn.execute("UPDATE listings SET status = 'blocked', moderator_comment = ? WHERE id = ?",
                                 (text, row['listing_id']))
                    log = ('block', row['listing_id'], None)
                elif action == 'block_user':           # заблокировать продавца
                    if row['seller_role'] == 'admin':
                        return self.error('Администратора заблокировать нельзя', 403)
                    block_account(conn, row['seller_id'], text)
                    log = ('block_user', None, row['seller_id'])
                else:
                    return self.error('Неизвестное действие')
                # одно решение закрывает все открытые жалобы на это объявление
                title = listing_title(conn, row['listing_id'])[0]
                authors = [r[0] for r in conn.execute("SELECT user_id FROM complaints WHERE listing_id = ? AND status = 'open'",
                                                      (row['listing_id'],))]
                outcome = {'close': 'нарушений не найдено', 'block_listing': 'объявление заблокировано',
                           'block_user': 'продавец заблокирован'}[action]
                notify(conn, authors, f'Ваша жалоба на {title} рассмотрена: {outcome}. Спасибо, что помогаете площадке',
                       'buyer.html#complaints')
                if action == 'block_listing':
                    notify(conn, [row['seller_id']], f'Объявление {title} заблокировано по жалобе. Причина: {text}', 'seller.html')
                elif action == 'block_user':
                    notify(conn, [row['seller_id']], f'Аккаунт был заблокирован по жалобе на {title}. Причина: {text}', 'seller.html')
                conn.execute("UPDATE complaints SET status = 'closed', resolution = ?, admin_comment = ? "
                             "WHERE listing_id = ? AND status = 'open'", (action, comment or None, row['listing_id']))
                conn.execute('INSERT INTO admin_log (admin_id, listing_id, target_user_id, action, reason, comment) VALUES (?, ?, ?, ?, ?, ?)',
                             (user['id'], log[1], log[2], log[0], row['reason'], comment or None))
                return self.send_json({'ok': True})

            # --- пользователи: список с поиском и фильтрами ---
            if (method, path) == ('GET', '/api/admin/users'):
                q = parse_qs(urlparse(self.path).query)
                text = (q.get('q', [''])[0]).strip().lower()
                where, args = [], []
                if text:
                    digits = ''.join(ch for ch in text if ch.isdigit())
                    cond = ['py_lower(u.name) LIKE ?', 'py_lower(u.email) LIKE ?']
                    args += [f'%{text}%', f'%{text}%']
                    if digits:
                        cond += ['u.phone LIKE ?', 'u.id = ?']
                        args += [f'%{digits}%', int(digits)]
                    where.append('(' + ' OR '.join(cond) + ')')
                role = q.get('role', [''])[0]
                if role in ('buyer', 'seller', 'admin'):
                    where.append('u.role = ?')
                    args.append(role)
                state = q.get('state', [''])[0]
                if state in ('active', 'blocked'):
                    where.append('u.is_blocked = ?')
                    args.append(1 if state == 'blocked' else 0)
                rows = conn.execute(f'''SELECT u.id, u.name, u.phone, u.email, u.role, u.is_blocked, u.block_reason, u.created_at,
                        (SELECT COUNT(*) FROM listings l WHERE l.user_id = u.id) AS listings,
                        (SELECT COUNT(*) FROM listings l WHERE l.user_id = u.id AND l.status = 'published') AS published,
                        (SELECT COUNT(*) FROM complaints c JOIN listings l ON l.id = c.listing_id WHERE l.user_id = u.id) AS complaints
                    FROM users u {'WHERE ' + ' AND '.join(where) if where else ''}
                    ORDER BY u.id DESC LIMIT 200''', args).fetchall()
                return self.send_json({'users': [dict(r) for r in rows]})

            # --- пользователь: карточка с объявлениями ---
            if method == 'GET' and path.startswith('/api/admin/users/'):
                try:
                    target_id = int(path.rsplit('/', 1)[1])
                except ValueError:
                    return self.error('Неверный номер пользователя')
                row = conn.execute('SELECT id, name, phone, email, role, is_blocked, block_reason, created_at FROM users WHERE id = ?',
                                   (target_id,)).fetchone()
                if not row:
                    return self.error('Пользователь не найден', 404)
                listings = conn.execute('''SELECT id, title, status, price_kzt FROM listings WHERE user_id = ?
                                           ORDER BY created_at DESC''', (target_id,)).fetchall()
                return self.send_json({'user': dict(row), 'listings': [dict(r) for r in listings]})

            # --- блокировка и разблокировка аккаунта ---
            if method == 'POST' and path.startswith('/api/admin/users/') and path.endswith(('/block', '/unblock')):
                try:
                    target_id = int(path.split('/')[4])
                except (IndexError, ValueError):
                    return self.error('Неверный номер пользователя')
                target = conn.execute('SELECT * FROM users WHERE id = ?', (target_id,)).fetchone()
                if not target:
                    return self.error('Пользователь не найден', 404)
                if target['role'] == 'admin':
                    return self.error('Администратора заблокировать нельзя', 403)
                if path.endswith('/block'):
                    reason = (data.get('reason') or '').strip()[:200]
                    comment = (data.get('comment') or '').strip()[:500]
                    if not reason:
                        return self.error('Укажите причину блокировки')
                    text = '. '.join(filter(None, [reason, comment]))
                    block_account(conn, target_id, text)   # после разблокировки объявления можно снова отправить на проверку
                    action = 'block_user'
                else:
                    reason, comment = None, None
                    conn.execute('UPDATE users SET is_blocked = 0, block_reason = NULL WHERE id = ?', (target_id,))
                    notify(conn, [target_id], 'Аккаунт разблокирован. Снятые объявления можно снова отправить на проверку в личном кабинете',
                           'seller.html' if target['role'] == 'seller' else 'buyer.html')
                    action = 'unblock_user'
                conn.execute('INSERT INTO admin_log (admin_id, target_user_id, action, reason, comment) VALUES (?, ?, ?, ?, ?)',
                             (user['id'], target_id, action, reason or None, comment or None))
                return self.send_json({'ok': True, 'is_blocked': action == 'block_user'})

            if (method, path) == ('GET', '/api/admin/log'):
                rows = conn.execute('''SELECT g.created_at, a.email AS admin, l.title, l.id AS listing_id,
                                              t.name AS user_name, t.id AS user_id,
                                              g.action, g.reason, g.comment
                                       FROM admin_log g
                                       JOIN users a ON a.id = g.admin_id
                                       LEFT JOIN listings l ON l.id = g.listing_id
                                       LEFT JOIN users t ON t.id = g.target_user_id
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
                change = conn.execute('''SELECT l.photo FROM listing_changes c JOIN listings l ON l.id = c.listing_id
                                         WHERE c.listing_id = ? AND c.status = 'pending' AND l.status = 'published' ''',
                                      (listing_id,)).fetchone()
                if change:          # проверка правки опубликованного объявления
                    text = '. '.join(filter(None, [reason, comment])) or None
                    if action == 'publish':
                        apply_change(conn, listing_id)
                        new_status = 'published'
                    elif action == 'return':      # правка отклонена, в каталоге остаётся прежняя версия
                        conn.execute("UPDATE listing_changes SET status = 'rejected', moderator_comment = ? WHERE listing_id = ?",
                                     (text, listing_id))
                        new_status = 'published'
                    else:
                        drop_change(conn, listing_id, keep=set(gallery(conn, listing_id, change['photo'])))
                        conn.execute("UPDATE listings SET status = 'blocked', moderator_comment = ? WHERE id = ?",
                                     (text, listing_id))
                        new_status = 'blocked'
                    title, seller_id = listing_title(conn, listing_id)
                    notify(conn, [seller_id], {
                        'publish': f'Изменения в объявлении {title} одобрены и уже видны покупателям',
                        'return': f'Изменения в объявлении {title} отклонены: {text}. В каталоге остаётся прежняя версия',
                        'block': f'Объявление {title} заблокировано: {text}',
                    }[action], 'seller.html')
                    conn.execute('INSERT INTO admin_log (admin_id, listing_id, action, reason, comment) VALUES (?, ?, ?, ?, ?)',
                                 (user['id'], listing_id, action, reason or None, ' '.join(filter(None, ['Правка объявления.', comment]))))
                    return self.send_json({'ok': True, 'status': new_status})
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
                why = '. '.join(filter(None, [reason, comment]))
                if new_status == 'published':
                    track(conn, 'publish', listing_id, listing['user_id'])
                notify(conn, [listing['user_id']], {
                    'publish': f"Объявление «{listing['title']}» опубликовано и уже в каталоге",
                    'return': f"Объявление «{listing['title']}» вернули на исправление: {why}",
                    'block': f"Объявление «{listing['title']}» заблокировано: {why}",
                }[action], f'listing.html?id={listing_id}' if action == 'publish' else 'seller.html')
                conn.execute('INSERT INTO admin_log (admin_id, listing_id, action, reason, comment) VALUES (?, ?, ?, ?, ?)',
                             (user['id'], listing_id, action, reason or None, comment or None))
                return self.send_json({'ok': True, 'status': new_status})

        self.error('Не найдено', 404)

    # ---------- файлы сайта ----------
    def serve_static(self, path):
        rel = unquote(path).lstrip('/') or 'index.html'
        file = (ROOT / rel).resolve()
        # сравниваем настоящий путь без учёта регистра: Windows откроет и DATABASE, и database\\...
        inside = ROOT in file.parents
        if not inside or file.relative_to(ROOT).parts[0].lower() in PRIVATE or not file.is_file():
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
        self.send_header('Cache-Control', 'no-cache')   # браузер всегда сверяется с сервером — без старых версий файлов
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        if '/api/' in (args[0] if args else ''):
            print(self.address_string(), '-', fmt % args)


def secure_accounts():
    """Пароль администратора из ADMIN_PASSWORD. Сайт с адресом SITE_URL не запустится с демонстрационным паролем."""
    password = os.environ.get('ADMIN_PASSWORD')
    if password and len(password) < 10:
        raise SystemExit('ADMIN_PASSWORD слишком короткий: нужно не меньше 10 символов')
    with db() as conn:
        for row in conn.execute("SELECT id, role, password_hash FROM users WHERE COALESCE(password_hash, '') != ''").fetchall():
            if row['role'] == 'admin':
                if password and not check_password(password, row['password_hash']):
                    conn.execute('UPDATE users SET password_hash = ? WHERE id = ?', (hash_password(password), row['id']))
                    conn.execute('DELETE FROM sessions WHERE user_id = ?', (row['id'],))
                    print('Пароль администратора обновлён')
                elif SITE_URL and not password and check_password('admin12345', row['password_hash']):
                    raise SystemExit('Задайте переменную ADMIN_PASSWORD: демонстрационный пароль знают все')
            elif SITE_URL and check_password('demo12345', row['password_hash']):
                conn.execute("UPDATE users SET password_hash = '' WHERE id = ?", (row['id'],))   # вход только по коду


def backup_loop():
    """Раз в час проверяет, есть ли сегодняшняя резервная копия, и если нет — делает её."""
    while True:
        try:
            made = backup.daily()
            if made:
                print('Резервная копия:', made.name)
        except Exception as e:      # сбой копирования не должен останавливать сайт
            print('Не удалось сделать резервную копию:', e)
        time.sleep(3600)


if __name__ == '__main__':
    mimetypes.add_type('application/javascript', '.js')
    init_db()
    secure_accounts()
    if not Image:
        print('Миниатюры фото выключены: установите Pillow командой  py -m pip install pillow')
    # На Windows не даём запустить второй сервер на том же порту: иначе старая копия
    # продолжает отвечать вместо новой. На Linux/хостинге это не нужно (и мешает перезапуску).
    ThreadingHTTPServer.allow_reuse_address = os.name != 'nt'
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        print(f'Порт {PORT} уже занят: где-то ещё работает старый сервер.')
        print('Закройте его командой:  taskkill /F /IM python.exe   и запустите снова:  py server.py')
        raise SystemExit(1)
    print(f'Сайт запущен: http://localhost:{PORT}   (остановить: Ctrl + C)')
    if not os.environ.get('NO_BACKUP'):
        threading.Thread(target=backup_loop, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nСервер остановлен')
