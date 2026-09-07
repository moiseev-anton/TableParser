"""Offline comparison of archived cell outputs with the current parser.

Archive outputs are observations, not verified training labels. No API calls.
"""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FIELDS = ("subject", "teacher", "classroom", "subgroup", "part")
CONTEXT = ("sheet_name", "date", "lesson_number", "group", "raw_cell")


def signature(rows):
    """Ignore order and CSV null representation; retain duplicates and zero."""
    return tuple(sorted(
        tuple("" if row.get(k) is None else str(row[k]).strip() for k in FIELDS)
        for row in rows
    ))


def records(value):
    return [dict(zip(FIELDS, row)) for row in value]


def semantic_signature(rows):
    """Compare legacy embedded notes with structured kinds, without using raw_cell.

    This is a migration comparison, not an independent extraction benchmark.
    Duration is compared through part; legacy outputs often omit note duration.
    """
    from lesson_annotations import extract_annotations
    result = []
    for row in rows:
        subject, embedded, _ = extract_annotations(row.get('subject') or '')
        explicit = row.get('annotations') or []
        if isinstance(explicit, str):
            explicit = json.loads(explicit)
        # Older previews used a separate pre-exam type; the owner confirmed
        # that it is synonymous with consultation for this schedule.
        kinds = tuple(sorted({'consultation' if a['kind'] == 'pre_exam_consultation'
                              else a['kind'] for a in embedded + explicit}))
        normalized = dict(row, subject=subject)
        result.append(signature([normalized])[0] + (kinds,))
    return tuple(sorted(result))


def fingerprint(paths):
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths if path.is_file()}


def audit(paths, parser):
    counts = Counter(rows=0, cells=0, matches=0, mismatches=0, parser_errors=0,
                     semantic_matches=0, semantic_mismatches=0, annotated_cells=0, diagnostic_cells=0)
    differences = Counter()
    variants = defaultdict(dict)
    cases = []
    unique_pairs = set()
    unique_matches = set()
    for path in sorted(paths):
        grouped = defaultdict(list)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            missing = set(FIELDS + CONTEXT) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
            for record_number, row in enumerate(reader, start=1):
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"{path}: malformed CSV record {record_number}")
                key = tuple(row[k] for k in CONTEXT)
                grouped[key].append((record_number, row))
                counts["rows"] += 1

        for key, indexed_rows in grouped.items():
            raw = key[-1]
            expected = signature([row for _, row in indexed_rows])
            error = None
            parsed_rows = []
            try:
                # Older parsers omit part; Sheet.lessons defaults it to zero.
                parsed_rows = [dict(row, part=row.get("part", 0)) for row in parser(raw)]
                actual = signature(parsed_rows)
            except Exception as exc:
                actual = ()
                error = f"{type(exc).__name__}: {exc}"
            matches = error is None and actual == expected
            semantic_matches = error is None and semantic_signature(parsed_rows) == semantic_signature(
                [row for _, row in indexed_rows])
            counts['semantic_matches' if semantic_matches else 'semantic_mismatches'] += 1
            counts['annotated_cells'] += any(row.get('annotations') for row in parsed_rows)
            counts['diagnostic_cells'] += any(row.get('diagnostics') for row in parsed_rows)
            counts["cells"] += 1
            counts["matches" if matches else "mismatches"] += 1
            counts["parser_errors"] += error is not None
            pair = (raw, expected)
            unique_pairs.add(pair)
            if matches:
                unique_matches.add(pair)

            source = {"file": path.name,
                      "record_numbers": [number for number, _ in indexed_rows],
                      **dict(zip(CONTEXT[:-1], key[:-1]))}
            variant = variants[raw].setdefault(expected, {
                "output": records(expected), "occurrences": 0, "sources": []})
            variant["occurrences"] += 1
            variant["sources"].append(source)
            changed = [field for i, field in enumerate(FIELDS)
                       if sorted(row[i] for row in actual) !=
                       sorted(row[i] for row in expected)]
            if not matches:
                differences.update(changed)
                differences["lesson_count"] += len(actual) != len(expected)
            cases.append({"raw_cell": raw, "source": source,
                          "archive_output": records(expected),
                          "parser_output": parsed_rows,
                          "matches": matches, "different_fields": changed,
                          "semantic_matches": semantic_matches,
                          "parser_error": error, "label_status": "unreviewed"})

    conflicts = [{"raw_cell": raw, "variants": list(outputs.values())}
                 for raw, outputs in variants.items() if len(outputs) > 1]
    summary = {
        "files": len(paths), **counts,
        "agreement_rate": counts["matches"] / counts["cells"] if counts["cells"] else None,
        "semantic_agreement_rate": counts["semantic_matches"] / counts["cells"] if counts["cells"] else None,
        "unique_raw_cells": len(variants),
        "unique_raw_output_pairs": len(unique_pairs),
        "matching_unique_raw_output_pairs": len(unique_matches),
        "unique_mismatch_raw_cells": len({case["raw_cell"] for case in cases if not case["matches"]}),
        "conflicting_raw_cells": len(conflicts),
        "field_differences": dict(differences),
        "limitations": [
            "Agreement with archive, not independently verified accuracy.",
            "Repeated snapshots are counted; also report unique raw/output pairs.",
            "Cells are reconstructed by file, sheet, date, lesson number, group, raw_cell.",
            "CSV record numbers are 1-based data records, not physical text lines.",
            "Does not test scraping, date/group extraction, or missing source cells.",
            "Current rules and swaps may already incorporate archive corrections.",
            "A conflict can reflect context or normalization, not necessarily an error.",
            "Semantic agreement normalizes embedded annotations using the same extraction rules; it is not independent validation.",
        ],
    }
    return summary, cases, conflicts


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_report(output, summary, cases, conflicts):
    # Separate runs protect previous baselines from accidental replacement.
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "summary.json", summary)
    write_json(output / "conflicts.json", conflicts)
    with (output / "cases.jsonl").open("w", encoding="utf-8") as stream:
        for case in cases:
            stream.write(json.dumps(case, ensure_ascii=False) + "\n")
    write_json(output / "mismatches.json", [case for case in cases if not case["matches"]])
    write_json(output / "semantic_mismatches.json", [case for case in cases if not case["semantic_matches"]])
    rate = summary["agreement_rate"]
    percent = f"{rate:.2%}" if rate is not None else "нет данных"
    text = f"""# Аудит архива

Совпадение с архивом: **{percent}**. Это не оценка точности на новых данных.

| Показатель | Значение |
|---|---:|
| Файлы | {summary['files']} |
| Записи CSV | {summary['rows']} |
| Восстановленные ячейки | {summary['cells']} |
| Совпадения | {summary['matches']} |
| Расхождения | {summary['mismatches']} |
| Уникальные исходные строки | {summary['unique_raw_cells']} |
| Уникальные строки с расхождениями | {summary['unique_mismatch_raw_cells']} |
| Строки с несколькими архивными ответами | {summary['conflicting_raw_cells']} |
| Исключения парсера | {summary['parser_errors']} |
| Совпадения с учётом переноса примечаний | {summary['semantic_matches']} |
| Расхождения с учётом переноса примечаний | {summary['semantic_mismatches']} |
| Ячейки с примечаниями | {summary['annotated_cells']} |
| Ячейки с диагностикой | {summary['diagnostic_cells']} |

- `mismatches.json`: расхождения, исходный текст и расположение в архиве.
- `conflicts.json`: все варианты ответа для неоднозначных строк с источниками.
- `cases.jsonl`: все наблюдения со статусом `unreviewed`.
- `summary.json`: метрики, ограничения и SHA-256 входных файлов и кода.
- `semantic_mismatches.json`: расхождения после нормализации примечаний.

При смысловом сравнении примечания извлекаются только из архивного `subject`,
а не восстанавливаются из `raw_cell`. Сравниваются названия и типы примечаний;
исходное написание и длительность внутри примечания не сравниваются, поскольку
архив мог их не сохранять. `part` сравнивается отдельно. Это проверка миграции
формата общими правилами, не независимое доказательство точности извлечения.

Номер записи в источнике считается с 1 после заголовка CSV. Порядок выходных
строк не влияет на сравнение; количество одинаковых записей учитывается.
Пустые значения и `null` эквивалентны; ноль сохраняется. Написание предметов
и имён сравнивается строго, после удаления пробелов по краям.

Повторные выгрузки увеличивают число наблюдений. Конфликт не обязательно
означает ошибку: ответ может зависеть от контекста. Пропущенные скрапером или
парсером таблицы ячейки здесь не проверяются. Текущие правила уже могли быть
настроены на этом архиве. Эти наблюдения требуют проверки перед обучением.
"""
    (output / "README.md").write_text(text, encoding="utf-8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, default=ROOT / "data" / "archive")
    cli.add_argument("--output", type=Path, help="New directory; must not already exist")
    args = cli.parse_args()
    paths = sorted(args.archive.glob("schedule_from_google_*.csv"))
    if not paths:
        cli.error(f"No schedule_from_google_*.csv files in {args.archive}")
    from parsers import parse_lesson_cell

    summary, cases, conflicts = audit(paths, parse_lesson_cell)
    summary["input_sha256"] = fingerprint(paths)
    summary["implementation_sha256"] = fingerprint([
        Path(__file__), ROOT / "parsers.py", ROOT / "sheet.py",
        ROOT / "lesson_annotations.py",
        ROOT / "config" / "swaps.yaml", ROOT / "config" / "excludes.yaml",
    ])
    output = args.output or ROOT / "data" / "audit" / datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
    write_report(output, summary, cases, conflicts)
    print(f"Archive agreement: {summary['matches']}/{summary['cells']}")
    print(f"Mismatches: {summary['mismatches']}; conflicts: {len(conflicts)}")
    print(f"Annotation-aware agreement: {summary['semantic_matches']}/{summary['cells']}")
    print(f"Report: {output.resolve()}")


if __name__ == "__main__":
    main()
