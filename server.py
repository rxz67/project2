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
import json
import mimetypes
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'database' / 'avtomarket.db'
SCHEMA_PATH = ROOT / 'database' / 'schema.sql'
# На своём компьютере: http://localhost:8000.
# На хостинге (Render и т.п.) порт приходит в переменной PORT — тогда сервер слушает все адреса.
PORT = int(os.environ.get('PORT', 8000))
HOST = '0.0.0.0' if 'PORT' in os.environ else '127.0.0.1'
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
    conn.execute('CREATE INDEX IF NOT EXISTS idx_listings_brand ON listings (brand, model)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_listings_price ON listings (price_kzt)')
    if conn.execute('SELECT 1 FROM listings WHERE brand IS NOT NULL LIMIT 1').fetchone():
        return   # каталог уже заполнен
    # характеристики для уже существующих объявлений (по названию)
    for row in conn.execute('SELECT id, title FROM listings').fetchall():
        model = next((m for m in CARS if m in row['title']), None)
        if model:
            brand, year, body, gear, fuel, drive, color, engine = CARS[model]
            conn.execute(SQL_BACKFILL, (brand, 'Land Cruiser Prado' if model == 'Prado' else model, year, body,
                                        gear, fuel, drive, color, engine, DESCRIPTION, row['id']))
    sellers = {row['name']: row['id'] for row in conn.execute("SELECT id, name FROM users WHERE role = 'seller'")}
    owners = list(sellers.values())
    # без фото — пораньше, с фото — посвежее (они первыми на главной)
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
    # проданное объявление: по прямой ссылке видно «Продано», телефон скрыт
    conn.execute(SQL_SOLD, (owners[0], DESCRIPTION))
    print('Каталог заполнен тестовыми объявлениями')


# Фото для объявлений без фото (файлы в папке img)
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
            migrate(conn)       # обновить старую базу до новой структуры
            assign_photos(conn)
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


def check_listing(data):
    """Проверяет поля формы. Возвращает (поля для INSERT, None) или (None, текст ошибки)."""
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
    if city not in CITIES:
        return None, 'Выберите город из списка'
    fields = {'user_id': None, 'title': f'{brand} {model}, {year}', 'brand': brand, 'model': model, 'year': year,
              'mileage_km': km, 'price_kzt': price, 'city': city}
    for name, allowed in CHOICES.items():
        value = text(name, 20)
        if value not in allowed:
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
    if raw[:3] == b'\xff\xd8\xff':
        return 'jpg', raw
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png', raw
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp', raw
    return None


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
        if old.startswith('uploads/listings/'):
            (ROOT / old).unlink(missing_ok=True)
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
        if path.startswith('uploads/listings/') and path not in keep:
            (ROOT / path).unlink(missing_ok=True)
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
    return {'items': [dict(r) for r in rows], 'total': total, 'page': page, 'pages': pages}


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
            big = path == '/api/listings' or (path.startswith('/api/listings/') and path.count('/') == 3)   # запросы с фото
            data = self.read_json(60_000_000 if big else 100_000) if method == 'POST' else {}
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

            # --- мои объявления продавца: все статусы, только свои ---
            if (method, path) == ('GET', '/api/my/listings'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                if user['role'] != 'seller':
                    return self.error('Кабинет продавца доступен только продавцу', 403)
                rows = conn.execute(
                    """SELECT l.id, l.title, l.brand, l.model, l.year, l.price_kzt, l.city, l.status, l.moderator_comment,
                              l.views_count, l.photo, l.created_at, l.published_at,
                              c.status AS change_status, c.moderator_comment AS change_comment
                       FROM listings l LEFT JOIN listing_changes c ON c.listing_id = l.id
                       WHERE l.user_id = ? ORDER BY l.created_at DESC, l.id DESC""", (user['id'],)).fetchall()
                items = [dict(r) for r in rows]
                counts = {'all': len(items)}
                for it in items:
                    counts[it['status']] = counts.get(it['status'], 0) + 1
                return self.send_json({'items': items, 'counts': counts,
                                       'views': sum(it['views_count'] or 0 for it in items)})

            # --- каталог: фильтры, сортировка, страницы ---
            if (method, path) == ('GET', '/api/listings'):
                return self.send_json(search_listings(conn, parse_qs(urlparse(self.path).query)))

            # --- значения для фильтров (только то, что есть в опубликованных объявлениях) ---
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
                    return self.send_json({'phone': row['seller_phone']})
                if row['status'] == 'published':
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
                return self.send_json({'listing': item, 'similar': [dict(r) for r in similar]})

            # дальше — только для вошедших
            if not user:
                return self.error('Нужно войти', 401)

            # --- новое объявление (только продавец) ---
            if (method, path) == ('POST', '/api/listings'):
                if user['role'] != 'seller':
                    return self.error('Подавать объявления может только продавец', 403)
                recent = conn.execute("SELECT COUNT(*) FROM listings WHERE user_id = ? "
                                      "AND created_at > datetime('now', 'localtime', '-1 day')", (user['id'],)).fetchone()[0]
                if recent >= 10:
                    return self.error('Не больше 10 объявлений в сутки', 429)
                fields, problem = check_listing(data)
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
                if action == 'submit' and (not row['photo'] or not row['description']):
                    return self.error('Перед отправкой добавьте фото и описание — откройте «Редактировать»')
                if action == 'withdraw':
                    apply_change(conn, listing_id)      # правка не теряется: снятое объявление уже не видно покупателям
                elif action == 'sold':
                    drop_change(conn, listing_id, keep=set(gallery(conn, listing_id, row['photo'])))
                conn.execute('UPDATE listings SET status = ? WHERE id = ?', (new_status, listing_id))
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
                    fields, problem = check_listing(data)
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
                    changed = {k: v for k, v in fields.items() if k not in ('price_kzt', 'city') and row[k] != v}
                    drop_change(conn, listing_id, keep=set(current) | set(paths))
                    if not changed and paths == current:
                        return self.send_json({'id': listing_id, 'status': 'published', 'change': None})
                    note = describe_change(row, changed, current, paths)
                    conn.execute('INSERT INTO listing_changes (listing_id, data, photos, note) VALUES (?, ?, ?, ?)',
                                 (listing_id, json.dumps(changed, ensure_ascii=False), json.dumps(paths), '\n'.join(note)))
                    return self.send_json({'id': listing_id, 'status': 'published', 'change': 'pending'})
                if row['status'] not in ('draft', 'needs_fix', 'withdrawn'):
                    return self.error('Сейчас это объявление нельзя редактировать', 409)
                fields, problem = check_listing(data)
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
                conn.execute(f"UPDATE listings SET {', '.join(k + ' = ?' for k in fields)}, status = ? WHERE id = ?",
                             (*fields.values(), status, listing_id))
                return self.send_json({'id': listing_id, 'status': status})

            # --- покупатель: моё избранное (со статусом доступности) ---
            if (method, path) == ('GET', '/api/my/favorites'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                rows = conn.execute('''SELECT l.id, l.title, l.brand, l.model, l.year, l.price_kzt, l.mileage_km, l.city,
                                              l.photo, l.status
                                       FROM favorites f JOIN listings l ON l.id = f.listing_id
                                       WHERE f.user_id = ? ORDER BY f.added_at DESC''', (user['id'],)).fetchall()
                return self.send_json({'items': [dict(r) for r in rows]})

            # --- покупатель: мои жалобы ---
            if (method, path) == ('GET', '/api/my/complaints'):
                if not user:
                    return self.error('Войдите в аккаунт', 401)
                rows = conn.execute('''SELECT c.id, c.reason, c.status, c.created_at, l.id AS listing_id, l.title
                                       FROM complaints c JOIN listings l ON l.id = c.listing_id
                                       WHERE c.user_id = ? ORDER BY c.created_at DESC''', (user['id'],)).fetchall()
                return self.send_json({'items': [dict(r) for r in rows]})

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
                if recent >= 5:
                    return self.error('Слишком много жалоб, попробуйте позже', 429)
                conn.execute('INSERT INTO complaints (listing_id, user_id, reason, comment) VALUES (?, ?, ?, ?)',
                             (listing_id, user['id'], reason[:100], (data.get('comment') or '').strip()[:1000] or None))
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
                queue = [dict(r) for r in rows]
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
                    'queue': conn.execute("SELECT COUNT(*) FROM listings WHERE status = 'moderation'").fetchone()[0]
                             + conn.execute('''SELECT COUNT(*) FROM listing_changes c JOIN listings l ON l.id = c.listing_id
                                               WHERE c.status = 'pending' AND l.status = 'published' ''').fetchone()[0],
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
        self.send_header('Cache-Control', 'no-cache')   # браузер всегда сверяется с сервером — без старых версий файлов
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        if '/api/' in (args[0] if args else ''):
            print(self.address_string(), '-', fmt % args)


if __name__ == '__main__':
    mimetypes.add_type('application/javascript', '.js')
    init_db()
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
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nСервер остановлен')
