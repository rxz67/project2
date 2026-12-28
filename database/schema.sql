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
    email          TEXT    UNIQUE,                        -- необязателен: вход по номеру телефона
    password_hash  TEXT,                                  -- есть только у тех, кто входит по паролю
    role           TEXT    NOT NULL DEFAULT 'buyer'
                   CHECK (role IN ('buyer', 'seller', 'admin')),
    is_blocked     INTEGER NOT NULL DEFAULT 0 CHECK (is_blocked IN (0, 1)),
    block_reason   TEXT,                                  -- почему администратор заблокировал аккаунт
    phone_verified INTEGER NOT NULL DEFAULT 0 CHECK (phone_verified IN (0, 1)),  -- номер подтверждён кодом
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
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id        INTEGER NOT NULL REFERENCES users (id),
    listing_id      INTEGER REFERENCES listings (id) ON DELETE CASCADE,     -- над каким объявлением
    target_user_id  INTEGER REFERENCES users (id) ON DELETE CASCADE,        -- или над каким пользователем
    action          TEXT    NOT NULL CHECK (action IN ('publish', 'return', 'block',
                            'block_user', 'unblock_user', 'close_complaint')),
    reason          TEXT,
    comment         TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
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
    resolution     TEXT,              -- close (нарушения нет) / block_listing / block_user
    admin_comment  TEXT,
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

-- Справочники: марки, модели, города, кузова, коробки, топливо, привод.
-- Объявления хранят само название, поэтому переименование обновляет и объявления,
-- а значение, которое уже используется, не удаляется, а скрывается (ТЗ, п. 5)
CREATE TABLE IF NOT EXISTS dict_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL CHECK (kind IN ('brand', 'model', 'city', 'body_type', 'gearbox', 'fuel', 'drive')),
    parent_id   INTEGER NOT NULL DEFAULT 0,               -- для модели — id марки, для остальных 0
    name        TEXT    NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),   -- 0 — скрыто из формы подачи
    position    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (kind, parent_id, name)
);

-- Уведомления в личном кабинете: результат модерации, причины возврата и блокировки,
-- решения по жалобам, новости по избранному; администраторам — новые объявления и жалобы
CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    text        TEXT    NOT NULL,
    link        TEXT,                                     -- куда ведёт уведомление
    is_read     INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications (user_id, is_read);

-- Одноразовые коды входа по телефону. Хранится только хеш кода; код живёт 5 минут,
-- после 5 неверных попыток сгорает; не больше 5 кодов в час на номер
CREATE TABLE IF NOT EXISTS auth_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    phone       TEXT    NOT NULL,
    code_hash   TEXT    NOT NULL,                         -- SHA-256 кода
    ip          TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    used        INTEGER NOT NULL DEFAULT 0 CHECK (used IN (0, 1)),
    expires_at  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_auth_codes_phone ON auth_codes (phone, created_at);

-- Второй шаг входа администратора: после пароля нужен одноразовый код
CREATE TABLE IF NOT EXISTS admin_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ticket_hash TEXT    NOT NULL UNIQUE,                  -- SHA-256 временного билета между шагами
    code_hash   TEXT    NOT NULL,                         -- SHA-256 кода
    ip          TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    used        INTEGER NOT NULL DEFAULT 0 CHECK (used IN (0, 1)),
    expires_at  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_admin_codes_user ON admin_codes (user_id, created_at);

-- Аналитика (ТЗ, раздел 6): просмотры, открытия контактов, добавления в избранное и публикации.
-- Номера телефонов, VIN, тексты жалоб и IP-адреса сюда не записываются.
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL CHECK (kind IN ('view', 'contact', 'favorite', 'publish')),
    listing_id  INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,   -- кто сделал (если вошёл)
    visitor     TEXT,                                               -- обезличенный посетитель: хеш, сменяется каждые сутки
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_events_listing ON events (listing_id, kind);
CREATE INDEX IF NOT EXISTS idx_events_kind    ON events (kind, created_at);
CREATE INDEX IF NOT EXISTS idx_events_visitor ON events (visitor, kind, created_at);
