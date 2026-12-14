-- =====================================================================
--  Форвард Авто — база данных SQLite
--  Файл базы: database/avtomarket.db (создаётся сервером при первом
--  запуске из этого скрипта). Сервер: server.py
-- =====================================================================

PRAGMA foreign_keys = ON;   -- проверять связи между таблицами

-- ---------------------------------------------------------------------
-- 1. ПОЛЬЗОВАТЕЛИ
--    Логин — телефон или email. Пароль хранится только в виде хеша
--    PBKDF2-SHA256 с солью (строка «алгоритм$итерации$соль$хеш»).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL,
    phone          TEXT    NOT NULL UNIQUE,
    email          TEXT    NOT NULL UNIQUE,
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL DEFAULT 'buyer'
                   CHECK (role IN ('buyer', 'seller', 'admin')),
    is_blocked     INTEGER NOT NULL DEFAULT 0 CHECK (is_blocked IN (0, 1)),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------------------------------------------------------------------
-- 2. СЕССИИ (кто сейчас вошёл)
--    После входа браузер получает случайный токен в cookie.
--    В базе лежит не сам токен, а его хеш SHA-256.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT    PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    expires_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id);

-- ---------------------------------------------------------------------
-- 3. ОБЪЯВЛЕНИЯ
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS listings (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title              TEXT    NOT NULL,                  -- «Toyota Camry, 2019»
    price_kzt          INTEGER NOT NULL CHECK (price_kzt > 0),
    mileage_km         INTEGER NOT NULL CHECK (mileage_km >= 0),
    city               TEXT    NOT NULL,
    photo              TEXT,                              -- путь к главному фото
    brand              TEXT,                              -- марка: Toyota
    model              TEXT,                              -- модель: Camry
    year               INTEGER CHECK (year BETWEEN 1950 AND 2030),
    body_type          TEXT,                              -- Седан, Кроссовер, Внедорожник, Хэтчбек
    gearbox            TEXT,                              -- Автомат, Механика, Вариатор, Робот
    fuel               TEXT,                              -- Бензин, Дизель, Гибрид
    drive              TEXT,                              -- Передний, Задний, Полный
    color              TEXT,
    engine             TEXT,                              -- «2.5 л, 181 л.с.»
    description        TEXT,
    bargain            INTEGER NOT NULL DEFAULT 0 CHECK (bargain IN (0, 1)),     -- возможен торг
    show_phone         INTEGER NOT NULL DEFAULT 1 CHECK (show_phone IN (0, 1)),  -- показывать номер
    views_count        INTEGER NOT NULL DEFAULT 0,
    generation         TEXT,                              -- поколение: XV70 (2017–2021)
    trim_level         TEXT,                              -- комплектация: Prestige
    vin                TEXT,                              -- 17 символов
    show_vin           INTEGER NOT NULL DEFAULT 0 CHECK (show_vin IN (0, 1)),   -- показывать VIN всем
    status             TEXT    NOT NULL DEFAULT 'moderation'
                       CHECK (status IN ('draft', 'moderation', 'published',
                                         'needs_fix', 'withdrawn', 'sold', 'blocked')),
    is_change          INTEGER NOT NULL DEFAULT 0 CHECK (is_change IN (0, 1)),  -- повторная проверка?
    change_note        TEXT,                              -- что изменил продавец
    moderator_comment  TEXT,                              -- причина возврата / блокировки
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    published_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings (status, created_at);

-- ---------------------------------------------------------------------
-- 4. ЖУРНАЛ ДЕЙСТВИЙ АДМИНИСТРАТОРА
--    По ТЗ: дата, администратор, объект и причина.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id    INTEGER NOT NULL REFERENCES users (id),
    listing_id  INTEGER NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    action      TEXT    NOT NULL CHECK (action IN ('publish', 'return', 'block')),
    reason      TEXT,
    comment     TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_admin_log_date ON admin_log (created_at);

-- ---------------------------------------------------------------------
-- 5. ИЗБРАННОЕ (связь «многие ко многим» между users и listings)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS favorites (
    user_id     INTEGER NOT NULL REFERENCES users (id)    ON DELETE CASCADE,
    listing_id  INTEGER NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    added_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (user_id, listing_id)          -- одно объявление — один раз
);

-- ---------------------------------------------------------------------
-- 6. ЖАЛОБЫ НА ОБЪЯВЛЕНИЯ
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS complaints (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users (id)    ON DELETE CASCADE,
    reason      TEXT    NOT NULL,
    comment     TEXT,
    status      TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Фотографии объявления (первое по порядку — главное, его путь дублируется в listings.photo)
CREATE TABLE IF NOT EXISTS listing_photos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    path        TEXT    NOT NULL,                  -- uploads/listings/<id>_<случайное>.jpg
    position    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_listing_photos ON listing_photos (listing_id, position);

-- Правка опубликованного объявления, ожидающая проверки.
-- Пока модератор не одобрил, в каталоге показывается прежняя версия (ТЗ, п. 4.2)
CREATE TABLE IF NOT EXISTS listing_changes (
    listing_id         INTEGER PRIMARY KEY REFERENCES listings (id) ON DELETE CASCADE,
    data               TEXT NOT NULL,                     -- JSON: изменённые поля
    photos             TEXT NOT NULL,                     -- JSON: новый порядок фото
    note               TEXT NOT NULL,                     -- список изменений для модератора
    status             TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'rejected')),
    moderator_comment  TEXT,                              -- почему правка отклонена
    created_at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
