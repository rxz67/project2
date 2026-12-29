import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'database' / 'avtomarket.db'
PHOTOS = ROOT / 'uploads' / 'listings'
BACKUPS = Path(os.environ.get('BACKUP_DIR') or ROOT / 'backups')
KEEP = 14
NAME = re.compile(r'avtomarket_\d{4}-\d{2}-\d{2}_\d{6}\.zip')
TABLES = ('users', 'listings', 'listing_photos', 'favorites', 'complaints')


def copies():
    """Готовые копии, от старых к новым."""
    return sorted(p for p in BACKUPS.glob('*.zip') if NAME.fullmatch(p.name)) if BACKUPS.is_dir() else []


def count_rows(db_file):
    with closing(sqlite3.connect(db_file)) as conn:
        return {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in TABLES}


def create():
    """Сделать копию. Базу копирует сам SQLite, поэтому сайт можно не останавливать."""
    if not DB_PATH.is_file():
        raise RuntimeError('База не найдена: сначала запустите сервер')
    BACKUPS.mkdir(parents=True, exist_ok=True)
    target = BACKUPS / f'avtomarket_{datetime.now():%Y-%m-%d_%H%M%S}.zip'
    part = target.with_suffix('.part')
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / 'avtomarket.db'
        with closing(sqlite3.connect(DB_PATH)) as src, closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst)
        files = {'database/avtomarket.db': snapshot}
        if PHOTOS.is_dir():
            files.update({f'uploads/listings/{p.name}': p for p in sorted(PHOTOS.iterdir()) if p.is_file()})
        manifest = {'created': f'{datetime.now():%Y-%m-%d %H:%M:%S}', 'rows': count_rows(snapshot), 'files': {}}
        try:
            with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as z:
                for name, path in files.items():
                    try:
                        body = path.read_bytes()
                    except FileNotFoundError:
                        continue
                    z.writestr(name, body)
                    manifest['files'][name] = hashlib.sha256(body).hexdigest()
                z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    for old in copies()[:-KEEP]:
        old.unlink()
    return target


def daily():
    """Копия раз в сутки: если сегодняшняя уже есть, ничего не делает."""
    if not any(p.name.startswith(f'avtomarket_{datetime.now():%Y-%m-%d}_') for p in copies()):
        return create()
    return None


def unpack(archive, folder):
    """Распаковать копию в папку, сверив контрольную сумму каждого файла и целостность базы."""
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read('manifest.json'))
        for name, digest in manifest['files'].items():
            if name != 'database/avtomarket.db' and not re.fullmatch(r'uploads/listings/[\w.\-]+', name):
                raise RuntimeError(f'Лишний файл в копии: {name}')
            body = z.read(name)
            if hashlib.sha256(body).hexdigest() != digest:
                raise RuntimeError(f'Копия повреждена: {name}')
            path = Path(folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
    db_file = Path(folder) / 'database' / 'avtomarket.db'
    with closing(sqlite3.connect(db_file)) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('База в копии повреждена')
    if count_rows(db_file) != manifest['rows']:
        raise RuntimeError('Число записей в базе не совпадает с описанием копии')
    return manifest


def port_busy(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(('127.0.0.1', port)) == 0


def pick(name=None):
    if name:
        found = [p for p in copies() if p.name == Path(name).name]
        if not found:
            raise RuntimeError('Такой копии нет. Список: py backup.py list')
        return found[0]
    if not copies():
        raise RuntimeError('Копий пока нет. Сделайте первую: py backup.py')
    return copies()[-1]


def test(name=None, wait=True, port=8001):
    """Поднять из копии отдельный тестовый сайт и проверить, что он работает."""
    archive = pick(name)
    if port_busy(port):
        raise RuntimeError(f'Порт {port} занят, закройте программу, которая его использует')
    print('Копия:', archive.name)
    folder = Path(tempfile.mkdtemp(prefix='avtomarket_test_'))
    server = None
    try:
        skip = shutil.ignore_patterns('.git', '__pycache__', 'uploads', 'backups', '*.db', '*.db-*')
        shutil.copytree(ROOT, folder / 'site', ignore=skip)
        manifest = unpack(archive, folder / 'site')
        photos = len(manifest['files']) - 1
        print(f"[ok] файлы целы: база и {photos} фото")
        print('[ok] записей в базе:', ', '.join(f'{k} {v}' for k, v in manifest['rows'].items()))
        env = {**os.environ, 'PORT': str(port), 'HOST': '127.0.0.1', 'NO_BACKUP': '1', 'PYTHONIOENCODING': 'utf-8'}
        server = subprocess.Popen([sys.executable, 'server.py'], cwd=folder / 'site', env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        base = f'http://127.0.0.1:{port}'
        for _ in range(40):
            if port_busy(port) or server.poll() is not None:
                break
            time.sleep(0.25)
        catalog = json.loads(urllib.request.urlopen(base + '/api/listings', timeout=10).read())
        print(f"[ok] тестовый сайт запущен, объявлений в каталоге: {catalog['total']}")
        for name_ in list(manifest['files'])[1:]:
            urllib.request.urlopen(f'{base}/{name_}', timeout=10).close()
        print('[ok] все фото открываются')
        print('Восстановление работает.')
        if wait:
            print(f'\nМожно посмотреть самому: http://localhost:{port}')
            input('Нажмите Enter, чтобы закрыть тестовый сайт... ')
    finally:
        if server:
            server.terminate()
            server.wait()
        shutil.rmtree(folder, ignore_errors=True)


def restore(name):
    archive = pick(name)
    if port_busy(int(os.environ.get('PORT', 8000))):
        raise RuntimeError('Сначала остановите сервер (Ctrl + C в его окне)')
    with tempfile.TemporaryDirectory() as tmp:
        manifest = unpack(archive, tmp)
        print(f"Копия от {manifest['created']}. Текущие база и фото будут заменены.")
        if input('Напишите ДА, чтобы продолжить: ').strip().upper() != 'ДА':
            print('Отменено')
            return
        if DB_PATH.is_file():
            print('Текущее состояние сохранено:', create().name)
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(Path(tmp) / 'database' / 'avtomarket.db')) as src, closing(sqlite3.connect(DB_PATH)) as dst:
            src.backup(dst)
        PHOTOS.mkdir(parents=True, exist_ok=True)
        for p in (Path(tmp) / 'uploads' / 'listings').glob('*'):
            shutil.copy2(p, PHOTOS / p.name)
    print('Готово. Запустите сервер: py server.py')


def main(args):
    command = args[0] if args else 'create'
    if command == 'create':
        path = create()
        print(f'Копия готова: {path}  ({path.stat().st_size / 1024 / 1024:.1f} МБ)')
    elif command == 'list':
        for p in copies():
            print(f'{p.name}   {p.stat().st_size / 1024 / 1024:.1f} МБ')
        print('Всего копий:', len(copies()))
    elif command == 'test':
        test(args[1] if len(args) > 1 else None)
    elif command == 'restore' and len(args) > 1:
        restore(args[1])
    else:
        print(__doc__)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (RuntimeError, OSError, zipfile.BadZipFile) as e:
        print('Ошибка:', e)
        raise SystemExit(1)
