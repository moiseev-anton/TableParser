"""Manage the local knowledge database without parsing or publishing schedules."""

import argparse
import hashlib
import json
from pathlib import Path

from config.settings import settings
from knowledge_store import KnowledgeStore


def sync_catalogs(store, source):
    from api_client import patch_jsonapi_client
    from jsonapi_client import Session
    from repositories import TeacherRepository, ClassroomRepository

    if not source:
        raise ValueError("API_BASE_URL is not configured")
    patch_jsonapi_client(verbose=False)
    client = Session(server_url=source)
    failed = False
    try:
        for repo_type in (TeacherRepository, ClassroomRepository):
            repo = repo_type(client, store=store, source=source)
            try:
                repo.refresh()
            except Exception as error:
                print(f"{repo.resource_name}: {type(error).__name__}; saved snapshot retained")
                failed = True
    finally:
        client.close()
    return not failed


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db", type=Path, default=settings.KNOWLEDGE_DB)
    sub = cli.add_subparsers(dest="command", required=True)
    importer = sub.add_parser("import-archive")
    importer.add_argument("--archive", type=Path, default=settings.DATA_DIR / "archive")
    sub.add_parser("sync")
    sub.add_parser("status")
    confirm = sub.add_parser("confirm", help="Explicitly record a reviewed correction from JSON")
    confirm.add_argument("file", type=Path)
    review = sub.add_parser('review-confirm', help='Confirm an edited review queue item')
    review.add_argument('file', type=Path)
    review.add_argument('--scope', choices=('occurrence', 'group'), default='occurrence')
    show = sub.add_parser('correction', help='Inspect an existing confirmation')
    show.add_argument('id', type=int)
    revoke = sub.add_parser('revoke', help='Revoke a confirmation without deleting its history')
    revoke.add_argument('id', type=int)
    revoke.add_argument('--reviewer', required=True)
    revoke.add_argument('--reason', required=True)
    for name in ('catalog-exclude', 'catalog-restore', 'catalog-exclusions', 'catalog-show'):
        command = sub.add_parser(name, help='Explicit local catalog exclusion, restoration or history')
        command.add_argument('--source', default=settings.API_BASE_URL)
        command.add_argument('--resource', choices=('teachers', 'classrooms'), required=True)
        if name != 'catalog-exclusions':
            command.add_argument('--id', type=int, required=True)
        if name in ('catalog-exclude', 'catalog-restore'):
            command.add_argument('--reviewer', required=True)
            command.add_argument('--reason', required=True)
    args = cli.parse_args()
    store = KnowledgeStore(args.db)
    if args.command == "import-archive":
        paths = sorted(args.archive.glob("schedule_from_google_*.csv"))
        if not paths:
            cli.error("No archive CSV files found")
        imported = sum(store.import_archive_file(path) for path in paths)
        if settings.SWAPS_FILE.exists():
            from config.loader import load_yaml
            digest = hashlib.sha256(settings.SWAPS_FILE.read_bytes()).hexdigest()
            store.import_aliases(load_yaml(settings.SWAPS_FILE), f"swaps.yaml:{digest}")
        print(f"Imported {imported} observations (unreviewed); reruns skip unchanged files")
    elif args.command == "sync":
        if not sync_catalogs(store, settings.API_BASE_URL):
            raise SystemExit(1)
    elif args.command == "confirm":
        correction = json.loads(args.file.read_text(encoding="utf-8-sig"))
        store.confirm(**correction)
        print("Saved explicit confirmation; matching cells can use it on the next parse unless confirmations conflict")
    elif args.command == 'review-confirm':
        from review_queue import confirm_review
        print('Decision status: ' + confirm_review(store, args.file, args.scope))
    elif args.command == 'correction':
        print(json.dumps(store.correction(args.id), ensure_ascii=False, indent=2))
    elif args.command == 'revoke':
        store.revoke(args.id, args.reviewer, args.reason)
        print('Confirmation revoked; history retained')
    elif args.command in ('catalog-exclude', 'catalog-restore', 'catalog-exclusions', 'catalog-show'):
        if not args.source:
            cli.error('API source is not configured; specify --source')
        if args.command == 'catalog-show':
            snapshot = store.load_accumulated_catalog(args.source.rstrip('/'), args.resource)
            entries = [r for r in snapshot['items'] if r['id'] == args.id] if snapshot else []
            print(json.dumps(dict(entries=entries,
                provenance=snapshot['provenance'].get(args.id) if snapshot else None,
                exclusion=store.catalog_exclusions(args.source, args.resource).get(args.id)), ensure_ascii=False, indent=2))
            return
        if args.command in ('catalog-exclude', 'catalog-restore'):
            store.set_catalog_excluded(args.source, args.resource, args.id,
                args.command == 'catalog-exclude', args.reviewer, args.reason)
        print(json.dumps(dict(active=store.catalog_exclusions(args.source, args.resource),
            history=store.catalog_exclusion_history(args.source, args.resource)), ensure_ascii=False, indent=2))
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
