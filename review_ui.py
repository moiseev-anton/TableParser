"""Loopback-only editor of prospective review decisions. Does not serve predictions."""

import argparse
import copy
import hashlib
import json
import os
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from extraction_ml import FIELDS
from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import validate_review
from prospective_review import prepare


def default_pack(root, changes=False):
    """Use the pinned candidate, reuse existing decisions, never pick new weights."""
    sources = sorted((root / 'data').glob('schedule_from_google_????-??-??_??-??.csv'))
    if not sources:
        raise ValueError('В папке data нет выгрузок schedule_from_google_*.csv.')
    source = sources[-1]
    directory = root / 'data/extraction_ml/prospective_names_v3_05'
    protocol = directory / 'protocol.json'
    if not protocol.is_file():
        raise ValueError('Не найден зафиксированный протокол проверки names_v3_05.')
    pack = (root / 'data/extraction_ml/daily_changes' / source.stem.removeprefix('schedule_from_google_')
            if changes else directory / source.stem.replace('schedule_from_google_', 'review_', 1))
    if pack.exists():
        if not (pack / 'manifest.json').is_file():
            raise ValueError(f'Подготовка пакета ранее не завершилась: {pack}. Существующие файлы сохранены.')
        audit_info = read_json(pack / 'audit.json')
        if audit_info.get('source_sha256') != digest(source) or audit_info.get('protocol_sha256') != digest(protocol):
            raise ValueError('Выгрузка или протокол изменились после подготовки. Сохранённое ревью не перезаписано.')
    else:
        if changes:
            from daily_changes import prepare_changes
            prepare_changes(protocol, source, pack)
        else:
            prepare(protocol, source, pack)
    return pack


class ReviewEditor:
    def __init__(self, pack):
        self.pack = pack.resolve()
        manifest = read_json(pack / 'manifest.json')
        if manifest.get('schema_version') != 1:
            raise ValueError('Unsupported review pack')
        for name in ('audit.json', 'unlabelled.json', 'predictions.json', 'protocol_snapshot.json'):
            if digest(pack / name) != manifest['files_sha256'].get(name):
                raise ValueError(f'Frozen pack changed: {name}')
        rows = read_json(pack / 'unlabelled.json')
        self.diagnostic = read_json(pack / 'audit.json').get('evaluation') == 'familiar_changes_diagnostic'
        if [r['id'] for r in rows] != manifest['case_ids'] or len({r['id'] for r in rows}) != len(rows):
            raise ValueError('Invalid case IDs')
        self.sources = {r['id']: r for r in rows}
        self.paths = {}
        for key in self.sources:
            path = (self.pack / 'review' / (key + '.json')).resolve()
            if path.parent != (self.pack / 'review').resolve() or not path.is_file():
                raise ValueError('Invalid review path')
            self.paths[key] = path
        self.lock = threading.Lock()

    def read(self, key):
        path = self.paths[key]
        content = path.read_bytes()
        item = json.loads(content.decode('utf-8-sig'))
        if any(item.get(k) != self.sources[key][k] for k in ('id', 'raw_cell')):
            raise ValueError('Review source changed')
        # Only annotation data crosses the HTTP boundary; no model answers or source paths.
        return dict(id=key, raw_cell=item['raw_cell'], status=item['status'],
                    decision=item['decision'], revision=hashlib.sha256(content).hexdigest())

    def save(self, request):
        with self.lock:
            key = request['id']
            current = self.read(key)
            if request.get('revision') != current['revision']:
                raise FileExistsError('Файл изменился с момента открытия. Перезагрузите страницу перед сохранением.')
            decision = copy.deepcopy(request['decision'])
            status = request['status']
            if status not in ('pending', 'reviewed', 'excluded') or not isinstance(decision, dict):
                raise ValueError('Invalid decision status')
            item = dict(self.sources[key], status=status, decision=decision)
            if status != 'pending':
                decision['complete'] = True
                validate_review(item, self.sources[key])
            else:
                decision['complete'] = False
                if (not isinstance(decision.get('spans'), list) or not isinstance(decision.get('absent'), list)
                        or any(field not in FIELDS for field in decision['absent'])
                        or not isinstance(decision.get('reviewer'), str) or not isinstance(decision.get('evidence'), str)):
                    raise ValueError('Invalid draft decision')
                # Drafts may be incomplete, but their spans must still describe the source.
                raw = item['raw_cell']
                for s in decision.get('spans', []):
                    a, b = s.get('start'), s.get('end')
                    if (s.get('field') not in FIELDS or type(a) is not int or type(b) is not int
                            or not 0 <= a < b <= len(raw) or s.get('text') != raw[a:b]):
                        raise ValueError('Invalid draft span')
            path = self.paths[key]
            temporary = path.with_suffix('.json.tmp')
            save_json(temporary, item)
            os.replace(temporary, path)
            return self.read(key)


def make_server(editor, port=0):
    token = secrets.token_urlsafe(32)
    html = Path(__file__).with_name('review_ui.html').read_text(encoding='utf-8').replace('__TOKEN__', token)
    if editor.diagnostic:
        html = html.replace('Проверка извлечения', 'Диагностика изменений')
        html = html.replace('<h1>Диагностика изменений</h1>', '<h1>Диагностика изменений</h1><p>Знакомые строки с изменениями. Это отдельная диагностика, не независимая оценка модели.</p>')

    class Handler(BaseHTTPRequestHandler):
        def valid_host(self):
            return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

        def reply(self, code, data, content_type='application/json; charset=utf-8'):
            body = data.encode('utf-8') if isinstance(data, str) else json.dumps(data, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.valid_host():
                self.reply(403, dict(error='Forbidden host'))
                return
            if self.path == '/':
                self.reply(200, html, 'text/html; charset=utf-8')
            elif self.path == '/api/cases':
                try:
                    self.reply(200, [editor.read(key) for key in editor.sources])
                except (ValueError, KeyError, OSError) as exc:
                    self.reply(400, dict(error=str(exc)))
            else:
                self.reply(404, dict(error='Not found'))

        def do_POST(self):
            if not self.valid_host() or self.path != '/api/save' or self.headers.get('X-Review-Token') != token:
                self.reply(403, dict(error='Forbidden'))
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1000000:
                    raise ValueError('Invalid request size')
                request = json.loads(self.rfile.read(size))
                self.reply(200, editor.save(request))
            except FileExistsError as exc:
                self.reply(409, dict(error=str(exc)))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                self.reply(400, dict(error=str(exc)))

        def log_message(self, format, *args):
            pass

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--pack', type=Path, help='Необязательно: конкретный готовый пакет')
    cli.add_argument('--port', type=int, default=0, help='По умолчанию свободный порт')
    cli.add_argument('--no-browser', action='store_true', help='Только напечатать ссылку, не открывать браузер')
    cli.add_argument('--changes', action='store_true', help='Проверять изменения знакомых строк отдельно от независимой выборки')
    args = cli.parse_args()
    try:
        if args.pack and args.changes:
            raise ValueError('Укажите либо --pack, либо --changes')
        pack = args.pack or default_pack(Path(__file__).resolve().parent, changes=args.changes)
        editor = ReviewEditor(pack)
        server = make_server(editor, args.port)
    except (ValueError, OSError, KeyError) as exc:
        cli.exit(1, f'Не удалось открыть ревью: {exc}\n')
    url = f'http://127.0.0.1:{server.server_port}/'
    print(f'Пакет: {pack}\nСтрок для проверки: {len(editor.sources)}\n'
          f'Откройте {url} — оставьте терминал открытым. Остановка Ctrl+C.', flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
