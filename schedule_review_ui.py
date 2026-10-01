"""Local editor for the latest schedule CSV, using the existing confirmation workflow."""
import argparse
import copy
import csv
import io
import json
import os
import secrets
import shutil
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config.settings import settings
from csv_review import baseline, group, inspect, apply
from file_utils import digest
from knowledge_store import KnowledgeStore
from review_queue import CONTEXT_FIELDS, item_id
from review_explanations import explain

EDITABLE = ('date', 'lesson_number', 'part', 'subject', 'annotation', 'group', 'subgroup', 'teacher', 'classroom')


def latest_csv(root):
    paths = sorted(Path(root).glob('schedule_from_google_????-??-??_??-??.csv'))
    if not paths:
        raise ValueError('В data нет CSV расписания.')
    return paths[-1]


class ScheduleEditor:
    def __init__(self, path, db_path=None, catalogs=None):
        self.path = Path(path).resolve()
        self.db_path = Path(db_path or settings.KNOWLEDGE_DB)
        self.lock = threading.RLock()
        self.original = baseline(self.path)
        self.original_groups = group(self.original)
        self.baseline_digest = self._baseline_digest()
        self.catalogs = catalogs or {}
        self.reasons = {}
        stamp = self.path.stem.removeprefix('schedule_from_google_')
        for source in sorted((self.path.parent/'review').glob(stamp+'-*/*.json')):
            if source.name != 'run.json':
                item = json.loads(source.read_text(encoding='utf-8-sig'))
                if 'id' in item:
                    self.reasons[item['id']] = explain(item)

    def _baseline_digest(self):
        path = Path(str(self.path)+'.review.json')
        return digest(path) if path.exists() else None

    def _read(self):
        with self.path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            columns, rows = reader.fieldnames, list(reader)
        if not columns or not {'review_action', 'review_comment'} <= set(columns):
            raise ValueError('Нужна выгрузка со столбцами review_action и review_comment.')
        grouped = group(rows, self.original_groups)
        if set(grouped) != set(self.original_groups):
            raise ValueError('Состав исходных ячеек или их контекст изменён. Проверьте CSV через csv_review.py.')
        return columns, rows, grouped

    def _check(self, revision):
        if digest(self.path) != revision or self._baseline_digest() != self.baseline_digest:
            raise FileExistsError('CSV или исходный снимок изменён другим процессом. Перезагрузите страницу; ваши правки ещё не сохранены.')

    def state(self):
        with self.lock:
            revision = digest(self.path)
            _, rows, grouped = self._read()
            self._check(revision)
            cases = []
            excluded = 0
            for (raw, encoded), cell in grouped.items():
                context = json.loads(encoded)
                key = item_id(raw, context)
                old = self.original_groups[(raw, encoded)]
                status = 'needs_review' if any(r.get('review_status') == 'needs_review' for r in cell) else (
                    'confirmed' if any(r.get('review_status') == 'confirmed' for r in cell) else 'parsed')
                if status == 'parsed':
                    excluded += len(cell)
                    continue
                comments = list(dict.fromkeys(r.get('review_comment', '') for r in cell if r.get('review_comment')))
                reasons = list(dict.fromkeys(r.get('review_reason', '') for r in old if r.get('review_reason')))
                reason = '; '.join(reasons) or self.reasons.get(key, '')
                if not reason and status == 'needs_review':
                    codes = []
                    for r in old:
                        codes += json.loads(r.get('diagnostics') or '[]')
                        for field in ('teacher', 'classroom'):
                            if r.get(field+'_known', '').lower() == 'false':
                                codes.append('unknown_'+field)
                    reason = explain(dict(reasons=list(dict.fromkeys(codes))))
                cases.append(dict(id=key, raw_cell=raw, context=context, status=status, reason=reason,
                    marked=all(r.get('review_action') in ('confirm', 'confirm_structure') for r in cell),
                    comment='; '.join(comments), scope=cell[0].get('review_scope') or 'occurrence',
                    lessons=[dict({f:r.get(f, '') for f in EDITABLE},
                        suggested_subject=r.get('suggested_subject', ''), suggested_teacher=r.get('suggested_teacher', ''),
                        teacher_original=r.get('teacher_original', ''),
                        teacher_proposal_reason=r.get('teacher_proposal_reason', '')) for r in cell]))
            return dict(filename=self.path.name, revision=revision, cases=cases, excluded=excluded,
                        total_rows=len(rows), catalogs=self.catalogs)

    def save(self, request):
        with self.lock:
            self._check(request.get('revision'))
            columns, rows, grouped = self._read()
            selected = [(key, cell) for key, cell in grouped.items()
                        if item_id(key[0], json.loads(key[1])) == request.get('id')]
            if len(selected) != 1:
                raise ValueError('Исходная ячейка не найдена.')
            key, old = selected[0]
            if not any(r.get('review_status') in ('needs_review', 'confirmed') for r in old):
                raise ValueError('Ячейка не входит в доступные вкладки.')
            edits = request.get('lessons')
            if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
                raise ValueError('Оставьте хотя бы одно занятие. Полное удаление ячейки выполняется через csv_review.py --delete-cell.')
            if type(request.get('marked')) is not bool or not isinstance(request.get('comment'), str):
                raise ValueError('Неверная отметка или комментарий.')
            if request.get('scope') not in ('occurrence', 'group'):
                raise ValueError('Недопустимая область подтверждения.')
            replacement = []
            for edit in edits:
                if not isinstance(edit, dict) or set(edit) != set(EDITABLE) or any(not isinstance(v, str) for v in edit.values()):
                    raise ValueError('Недопустимые поля занятия.')
                from datetime import date
                try:
                    if date.fromisoformat(edit['date']).isoformat() != edit['date']:
                        raise ValueError()
                except ValueError:
                    raise ValueError('Дата должна быть в формате YYYY-MM-DD.')
                if not edit['group'].strip():
                    raise ValueError('Группа не может быть пустой.')
                for field in ('part', 'subgroup', 'lesson_number'):
                    if not edit[field].isascii() or not edit[field].isdecimal() or int(edit[field]) > 99:
                        raise ValueError('Пара, часть и подгруппа: целое число от 0 до 99.')
                if int(edit['lesson_number']) == 0:
                    raise ValueError('Номер пары должен быть больше нуля.')
                matches = [r for r in old if all(int(r.get(f) or 0) == int(edit[f]) for f in ('part', 'subgroup'))]
                base = copy.deepcopy(matches[0] if len(matches) == 1 else old[0])
                base.update({f:v.strip() for f,v in edit.items()})
                for field in ('part', 'subgroup'):
                    base[field] = str(int(base[field]))
                base.update(review_comment=request['comment'].strip(), review_scope=request['scope'])
                base['review_cell_id'] = request['id']
                # Old-format CSVs may have structured metadata; scalar annotation remains authoritative.
                if len(matches) != 1:
                    for f in ('annotations', 'diagnostics'):
                        if f in base:
                            base[f] = '[]'
                for field, catalog in (('teacher', 'teachers'), ('classroom', 'classrooms')):
                    if field+'_known' in columns:
                        base[field+'_known'] = ('' if not base[field] else
                            str(base[field] in self.catalogs[catalog]) if catalog in self.catalogs else
                            base.get(field+'_known', '') if base[field] == old[0].get(field) else '')
                replacement.append(base)
            original = self.original_groups[key]
            # Validate slot uniqueness per actual destination context, including context-only edits.
            slots_with_context = [tuple(r[f] for f in ('date','lesson_number','group','part','subgroup')) for r in replacement]
            if len(slots_with_context) != len(set(slots_with_context)):
                raise ValueError('Дублируются part/subgroup в одном контексте.')
            slots = lambda cell: sorted((int(r.get('part') or 0), int(r.get('subgroup') or 0)) for r in cell)
            structural = slots(original) != slots(replacement)
            if structural and not request['marked']:
                raise ValueError('Изменён состав частей/подгрупп. Поставьте «Проверено», чтобы сохранить разделение.')
            action = ('confirm_structure' if structural else 'confirm') if request['marked'] else ''
            for r in replacement:
                r['review_action'] = action
            positions = {id(r) for r in old}
            updated, inserted = [], False
            for r in rows:
                if id(r) in positions:
                    if not inserted:
                        updated.extend(replacement)
                        inserted = True
                else:
                    updated.append(r)
            for field in ('review_cell_id', 'review_scope'):
                if field not in columns:
                    columns.append(field)
            stream = io.StringIO(newline='')
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(updated)
            content = stream.getvalue().encode('utf-8-sig')
            # Validate exactly as the CLI does, without touching the real CSV or database.
            with tempfile.TemporaryDirectory() as folder:
                candidate = Path(folder)/self.path.name
                candidate.write_bytes(content)
                Path(str(candidate)+'.review.json').write_text(json.dumps(dict(schema_version=2, rows=self.original)), encoding='utf-8')
                inspect(candidate)
            self._check(request['revision'])
            fd, name = tempfile.mkstemp(prefix=self.path.name+'.', suffix='.tmp', dir=self.path.parent)
            try:
                with os.fdopen(fd, 'wb') as temporary:
                    temporary.write(content)
                self._check(request['revision'])
                os.replace(name, self.path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return self.state()

    def confirm(self, request):
        with self.lock:
            self._check(request.get('revision'))
            reviewer = request.get('reviewer', '')
            if not isinstance(reviewer, str) or not reviewer.strip():
                raise ValueError('Укажите автора подтверждений.')
            plans, warnings = inspect(self.path)
            self._check(request['revision'])
            if not plans and warnings:
                return dict(confirmed=0, warnings=warnings)
            if not plans:
                raise ValueError('Нет сохранённых отметок «Проверено».')
            apply(KnowledgeStore(self.db_path), plans, reviewer.strip(), request['revision'])
            return dict(confirmed=len(plans), warnings=warnings)


class ScheduleWorkspace:
    """Bind every mutation to a file; a second browser tab cannot switch its target."""
    def __init__(self, editor, sender=None):
        from send_results import deliver
        self.root = editor.path.parent
        self.initial = editor.path.name
        self.editors = {self.initial: editor}
        self.template = editor
        self.sender = sender or deliver
        self.lock = threading.RLock()
        self.job = dict(status='idle', steps={})

    def files(self):
        return [p.name for p in sorted(self.root.glob('schedule_from_google_????-??-??_??-??.csv'), reverse=True)
                if p.is_file() and p.resolve().parent == self.root]

    def editor(self, filename):
        if filename not in self.files():
            raise ValueError('Выберите файл из списка CSV в папке data.')
        if filename not in self.editors:
            self.editors[filename] = ScheduleEditor(self.root/filename, self.template.db_path, self.template.catalogs)
        return self.editors[filename]

    def state(self, filename=None):
        with self.lock:
            return dict(self.editor(filename or self.initial).state(), files=self.files(), delivery=copy.deepcopy(self.job))

    def mutate(self, action, request):
        with self.lock:
            if self.job['status'] == 'running':
                raise ValueError('Дождитесь завершения отправки перед изменением CSV.')
            editor = self.editor(request.get('filename', self.initial))
            if action == 'save':
                result = editor.save(request)
                return dict(result, files=self.files(), delivery=copy.deepcopy(self.job))
            return editor.confirm(request)

    def delivery(self):
        with self.lock: return copy.deepcopy(self.job)

    def send(self, request):
        from send_results import pair, LOCAL, HOST, REMOTE
        with self.lock:
            if self.job['status'] == 'running':
                raise ValueError('Отправка уже выполняется.')
            editor = self.editor(request.get('filename', self.initial))
            with editor.lock:
                editor._check(request.get('revision'))
                files = pair(self.root, editor.path)
                snapshot = tempfile.TemporaryDirectory(prefix='schedule_ui_send_')
                try:
                    frozen=[]
                    for source in files:
                        before=digest(source)
                        saved=Path(snapshot.name)/source.name
                        shutil.copyfile(source,saved)
                        if digest(saved)!=before or digest(source)!=before:
                            raise ValueError('Файлы изменились при подготовке отправки.')
                        frozen.append(saved)
                    editor._check(request['revision'])
                except Exception:
                    snapshot.cleanup()
                    raise
            self.job=dict(status='running', filename=editor.path.name, files=[p.name for p in files],
                revision=request['revision'], steps=dict(prepare='waiting',local='waiting',remote='waiting'),
                destinations=dict(local=str(LOCAL),remote=f'{HOST}:{REMOTE}'), error='')
            def progress(phase, status):
                with self.lock: self.job['steps'][phase]=status
            def worker():
                try:
                    self.sender(frozen, interactive=False, progress=progress)
                    with self.lock: self.job['status']='done'
                except Exception as exc:
                    with self.lock:
                        self.job.update(status='failed',error=str(exc))
                        for phase,status in self.job['steps'].items():
                            if status=='running': self.job['steps'][phase]='failed'
                finally:
                    snapshot.cleanup()
            threading.Thread(target=worker,daemon=True).start()
            return copy.deepcopy(self.job)


def make_server(editor, port=0, *, workspace=None):
    workspace = workspace or ScheduleWorkspace(editor)
    token = secrets.token_urlsafe(32)
    html = Path(__file__).with_suffix('.html').read_text(encoding='utf-8').replace('__TOKEN__', token)
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, data, kind='application/json; charset=utf-8'):
            body = (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode('utf-8')
            self.send_response(code)
            for key,value in [('Content-Type',kind),('Content-Length',str(len(body))),('Cache-Control','no-store'),
                              ('X-Content-Type-Options','nosniff'),('X-Frame-Options','DENY')]:
                self.send_header(key,value)
            self.end_headers()
            self.wfile.write(body)
        def valid_host(self):
            return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
        def do_GET(self):
            if not self.valid_host():
                self.reply(403,dict(error='Forbidden host')); return
            try:
                if self.path == '/': self.reply(200,html,'text/html; charset=utf-8')
                elif self.path.startswith('/api/state'):
                    from urllib.parse import urlsplit, parse_qs
                    parsed=urlsplit(self.path)
                    if parsed.path != '/api/state': self.reply(404,dict(error='Not found')); return
                    filename=parse_qs(parsed.query).get('file',[None])[0]
                    self.reply(200,workspace.state(filename))
                elif self.path == '/api/delivery': self.reply(200,workspace.delivery())
                else: self.reply(404,dict(error='Not found'))
            except (ValueError, KeyError, OSError) as exc:
                self.reply(409 if isinstance(exc, FileExistsError) else 400,dict(error=str(exc)))
        def do_POST(self):
            if not self.valid_host() or self.headers.get('X-Review-Token') != token:
                self.reply(403,dict(error='Forbidden')); return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0 < size <= 2000000: raise ValueError('Неверный размер запроса.')
                request=json.loads(self.rfile.read(size))
                if not isinstance(request,dict): raise ValueError('Неверный запрос.')
                if self.path == '/api/save': result=workspace.mutate('save',request)
                elif self.path == '/api/apply': result=workspace.mutate('apply',request)
                elif self.path == '/api/send': result=workspace.send(request)
                else: self.reply(404,dict(error='Not found')); return
                self.reply(200,result)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                self.reply(409 if isinstance(exc,FileExistsError) else 400,dict(error=str(exc)))
        def log_message(self, *args): pass
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('file',nargs='?',type=Path,help='По умолчанию последний CSV в data')
    cli.add_argument('--port',type=int,default=0)
    cli.add_argument('--no-browser',action='store_true')
    args=cli.parse_args()
    try:
        from container import build
        ctx=build(settings.API_BASE_URL)
        catalogs={}
        if ctx.teacher_service: catalogs['teachers']=[r.short_name for r in ctx.teacher_service.repo.items]
        if ctx.classroom_service: catalogs['classrooms']=[r.title for r in ctx.classroom_service.repo.items]
        catalogs['subjects']=list(ctx.parser_context['known_subjects'])
        editor=ScheduleEditor(args.file or latest_csv(settings.DATA_DIR),catalogs=catalogs)
        editor.state()
        server=make_server(editor,args.port)
    except (ValueError,OSError,KeyError) as exc:
        cli.exit(1,f'Не удалось открыть расписание: {exc}\n')
    url=f'http://127.0.0.1:{server.server_port}/'
    print(f'CSV: {editor.path}\nОткройте {url}\nОстановка: Ctrl+C.',flush=True)
    if not args.no_browser: webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()


if __name__ == '__main__':
    main()
