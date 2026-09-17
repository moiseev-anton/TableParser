"""Deliver one matching schedule/groups pair locally and via OpenSSH SFTP."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCAL = Path('C:/Users/lenovo/Desktop/EazyClassProject/data')
HOST = 'eazy@159.194.196.99'
REMOTE = '/home/eazy/worker_data'
CONFIG = ROOT / 'config/delivery.local.json'


def pair(data):
    candidates = sorted(p for p in data.glob('schedule_from_google_*.csv')
                        if re.fullmatch(r'schedule_from_google_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}\.csv', p.name))
    if not candidates:
        raise ValueError('Не найден CSV расписания.')
    schedule = candidates[-1]
    groups = schedule.with_name(schedule.name.replace('schedule_', 'groups_', 1)).with_suffix('.txt')
    if not groups.is_file():
        raise ValueError(f'Для последнего CSV нет файла групп того же запуска: {groups.name}')
    if any(p.stat().st_size == 0 for p in (schedule, groups)):
        raise ValueError('Один из файлов пуст. Отправка отменена.')
    return [schedule, groups]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_destination(target, expected):
    if os.path.normcase(str(target.resolve())) != os.path.normcase(os.path.abspath(expected)):
        raise ValueError('Папка назначения перенаправлена или отличается от разрешённой.')
    if not target.is_dir():
        raise ValueError(f'Папка назначения не существует: {target}')
    for base, dirs, files in os.walk(target, followlinks=False):
        for name in dirs + files:
            entry = Path(base) / name
            if entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction()):
                raise ValueError(f'В папке назначения обнаружена ссылка: {entry}. Очистка отменена.')


def local_delivery(files, target=LOCAL, expected=LOCAL):
    inspect_destination(target, expected)
    # Stage and backup inside the authorized destination; restore on ordinary failure.
    stage = Path(tempfile.mkdtemp(prefix='.delivery-', dir=target))
    old = stage / 'previous'
    old.mkdir()
    moved, installed = [], []
    try:
        for file in files:
            shutil.copyfile(file, stage / file.name)
            if sha(file) != sha(stage / file.name):
                raise ValueError('Ошибка проверки локальной копии')
        inspect_destination(target, expected)
        for entry in list(target.iterdir()):
            if entry != stage:
                entry.rename(old / entry.name)
                moved.append(entry.name)
        for file in files:
            (stage / file.name).rename(target / file.name)
            installed.append(file.name)
    except Exception:
        for name in installed:
            (target / name).unlink()
        for name in moved:
            (old / name).rename(target / name)
        raise
    finally:
        # A failed restoration raises before reaching here; preserve remaining backup.
        if not any(old.iterdir()):
            shutil.rmtree(stage)
    if stage.exists():
        shutil.rmtree(stage)


REMOTE_SCRIPT = r'''
import hashlib,json,os,pathlib,shutil,sys
r=json.load(sys.stdin)
root=pathlib.Path('/home/eazy/worker_data')
if not root.is_dir() or str(root.resolve()) != '/home/eazy/worker_data':
    raise ValueError('Remote destination missing or redirected')
token=r['stage']
if not token.startswith('.delivery-') or len(token)!=42 or any(c not in '0123456789abcdef' for c in token[10:]):
    raise ValueError('Invalid staging name')
stage=root/token
if r['action']=='prepare':
    stage.mkdir(mode=0o700)
elif r['action']=='commit':
    if stage.is_symlink() or stage.resolve().parent!=root: raise ValueError('Unsafe staging path')
    expected=r['files']
    if len(expected)!=2: raise ValueError('Expected exactly two files')
    for name,sha in expected.items():
        if pathlib.Path(name).name!=name or not (name.startswith('schedule_from_google_') or name.startswith('groups_from_google_')):
            raise ValueError('Invalid file name')
        p=stage/name
        if p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest()!=sha: raise ValueError('Upload checksum mismatch')
    old=stage/'previous'
    old.mkdir()
    moved=[]; installed=[]
    try:
        for p in list(root.iterdir()):
            if p!=stage:
                p.rename(old/p.name); moved.append(p.name)
        for name in expected:
            (stage/name).rename(root/name); installed.append(name)
    except Exception:
        for name in installed: (root/name).unlink()
        for name in moved: (old/name).rename(root/name)
        raise
    shutil.rmtree(stage)
else: raise ValueError('Invalid action')
print('OK')
'''


def run_remote(key, payload):
    subprocess.run(['ssh', '-p', '22', '-i', str(key), '-o', 'IdentitiesOnly=yes',
        '-o', 'StrictHostKeyChecking=ask', HOST, 'python3 -c ' + shlex.quote(REMOTE_SCRIPT)],
        input=json.dumps(payload), text=True, check=True)


def remote_delivery(files, key):
    stage = '.delivery-' + secrets.token_hex(16)
    run_remote(key, dict(action='prepare', stage=stage))
    # Paths contain generated filenames; reject line breaks before forming SFTP commands.
    def quote(value):
        text = str(value).replace('\\', '/')
        if '\n' in text or '\r' in text:
            raise ValueError('Invalid SFTP path')
        return '"' + text.replace('"', '\\"') + '"'
    commands = '\n'.join('put ' + quote(p.resolve()) + ' ' + quote(REMOTE + '/' + stage + '/' + p.name) for p in files)
    # Interactive mode permits encrypted keys; the commit independently verifies every upload.
    subprocess.run(['sftp', '-P', '22', '-i', str(key), '-o', 'IdentitiesOnly=yes',
                    '-o', 'StrictHostKeyChecking=ask', HOST], input=commands+'\nbye\n', text=True, check=True)
    run_remote(key, dict(action='commit', stage=stage, files={p.name: sha(p) for p in files}))


def choose_key(explicit):
    key = explicit
    if key is None and CONFIG.exists():
        key = Path(json.loads(CONFIG.read_text(encoding='utf-8'))['key_path'])
    if key is None:
        import tkinter as tk
        from tkinter import filedialog
        window = tk.Tk()
        window.withdraw()
        try:
            selected = filedialog.askopenfilename(title='Выберите приватный SSH-ключ для eazy@159.194.196.99')
        finally:
            window.destroy()
        if not selected:
            raise ValueError('Ключ не выбран. Папки не изменены.')
        key = Path(selected)
    if not key.is_file():
        raise ValueError(f'Файл ключа не найден: {key}')
    # Check only the format locally; never print or persist private key content.
    with key.open('rb') as stream:
        header = stream.readline().strip()
    if not header.startswith(b'-----BEGIN ') or b'PRIVATE KEY-----' not in header:
        raise ValueError('Нужен приватный ключ OpenSSH/PEM, не .pub и не PuTTY .ppk.')
    CONFIG.parent.mkdir(exist_ok=True)
    CONFIG.write_text(json.dumps(dict(key_path=str(key.resolve())), ensure_ascii=False, indent=2), encoding='utf-8')
    return key


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--check', action='store_true', help='Только показать файлы и назначения')
    cli.add_argument('--key', type=Path, help='Приватный ключ; путь запоминается локально')
    cli.add_argument('--local-only', action='store_true')
    args = cli.parse_args()
    files = pair(ROOT / 'data')
    print('Будут отправлены: ' + ', '.join(p.name for p in files))
    print(f'Локально: {LOCAL}\nСервер: {HOST}:{REMOTE}\nСтарое содержимое назначений будет заменено.')
    inspect_destination(LOCAL, LOCAL)
    if args.check:
        return
    key = None if args.local_only else choose_key(args.key)
    if key and any(shutil.which(name) is None for name in ('ssh', 'sftp')):
        raise ValueError('Не найдены ssh/sftp из Windows OpenSSH')
    with tempfile.TemporaryDirectory(prefix='delivery_') as tmp:
        snapshot = []
        for file in files:
            before = sha(file)
            saved = Path(tmp) / file.name
            shutil.copyfile(file, saved)
            if sha(saved) != before or sha(file) != before:
                raise ValueError('Исходный файл изменился во время подготовки')
            snapshot.append(saved)
        local_delivery(snapshot)
        print('Локальная папка: готово.', flush=True)
        if key:
            try:
                remote_delivery(snapshot, key)
            except Exception:
                print('Локальная копия готова, доставка на сервер не подтверждена. Проверьте ошибку выше.', flush=True)
                raise
            print('Сервер: готово.', flush=True)
    print('Файлы доставлены.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'Отправка не завершена: {exc}')
