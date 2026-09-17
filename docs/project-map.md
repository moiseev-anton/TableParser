# Карта проекта

Актуально на 17 сентября 2026. Эта страница описывает назначение файлов;
исторические отчёты сохраняют сведения о конкретных экспериментах.

## Рабочий процесс

| Назначение | Основные файлы |
|---|---|
| Загрузка и разбор | save_raw_csv.py, parse_from_csv.py, raw_loader.py, sheet.py, parsers.py |
| Локальная база и справочники | knowledge.py, knowledge_store.py, repositories.py, services.py, container.py |
| Подтверждения и повторное использование | review_queue.py, repeated_confirmations.py, verified_teacher_reuse.py, verified_warning_reuse.py |
| Предложения извлечения и личности | csv_extraction_proposals.py, csv_teacher_proposals.py, teacher_advisor.py, confirmed_teacher_history.py |
| CSV и сохранение review | schedule_csv.py, csv_review.py |
| Доставка | send_results.py |

JSON-ревью остаётся дополнительным способом. review_ui.py и review_ui.html
предназначены для разметки границ текста при оценке ML, а не для обязательной
проверки каждого расписания.

## Обучение и эксперименты

- extraction_ml.py, extraction_v2.py — модели извлечения и декодирование;
  используются также рабочими предложениями, не являются ненужным старым кодом.
- extraction_v2_experiment.py — этап обучения и оценки версии v2.
- train_extraction_names.py, extraction_name_training.py — обучение на вариантах имён.
- train_extraction_markers.py, train_marker_heads.py, extraction_marker_training.py —
  подготовка маркеров и обучение версии markers_v4_02.
- extraction_dataset.py, extraction_review.py, structural_review.py — подготовка
  разметки и структурных примеров; часть функций переиспользуется рабочими модулями.
- prospective_extraction.py, prospective_review.py, daily_changes.py — подборки
  для проверки на новых данных и изменениях знакомых строк.
- extraction_registry.py — учёт экспериментальных версий; выбор здесь не равен
  включению автоматического исправления в рабочем парсере.

## Диагностика

- evaluate_csv_chain.py — предложения моделей на сохранённой очереди.
- evaluate_historical_extraction.py — старые реальные проблемы извлечения.
- evaluate_hard_cases.py, evaluate_structure.py — границы и структура.
- evaluate_identity_bridge.py, extraction_identity.py — исследовательское
  согласование структурного представления с идентификацией; рабочее соединение
  одиночных строк находится в teacher_advisor.py и csv_teacher_proposals.py.
- compare_extraction.py, compare_marker_candidate.py, evaluate_shadow.py — сравнение версий.
- tools/audits/audit_confirmations.py, tools/audits/backtest_confirmation_reuse.py,
  tools/audits/review_workload.py —
  конфликты, повторное ревью и нагрузка на проверяющего.

Эти три инструмента перенесены в пакет tools.audits. В корне оставлены
небольшие совместимые точки входа: прежние команды и импорты продолжают
работать. Новый вариант запуска, например:

```powershell
python -m tools.audits.review_workload --reviews data/review --output data/audit/workload_NEW
```

Выходная папка должна быть новой. Запускать через `-m` из корня проекта,
а не прямым путём к файлу внутри tools. Хеш исходника в новых отчётах
audit_confirmations и backtest_confirmation_reuse относится к перенесённой
реализации, а не к совместимой точке входа. Старые отчёты не переписываются.

## Что мешает немедленному переносу файлов

Рабочее извлечение загружает модель через extraction_predictor.py и использует
функции extraction_v2.py. CSV-ревью и проверка хешей модели используют file_utils.py.
Таким образом, для этих операций больше не нужны импорты команд подготовки
исследовательских пакетов. Сам декодер всё ещё использует общие функции
extraction_ml.py; отсутствие файла в ежедневных командах не означает, что он не нужен.

config/extraction_proposals.json закрепляет хеши extraction_ml.py,
extraction_v2.py и lesson_annotations.py. Исторические протоколы и отчёты
также содержат пути и хеши исходников. Даже косметическое изменение этих
файлов требует проверки политики версии модели.

Старые read_json/save_json/digest/predictor в исследовательских файлах сохранены:
удаление даже этих небольших функций изменило бы хеши исторических протоколов.
Новые рабочие модули используют отдельные реализации. Совместимость формата JSON
и хешей проверяется тестами. Это намеренное временное дублирование для сохранения
воспроизводимости. Следующий этап — перенос незакреплённых инструментов аудита
с сохранением прежних команд запуска. Замороженные файлы до миграции протоколов
не перемещать и не удалять.

## Локальные данные

data/archive, исходные выгрузки, подтверждения SQLite, снимки CSV review,
выбранные веса и протоколы оценки не считаются временным мусором.
Неудачные экспериментальные папки можно удалять только после проверки ссылок
из конфигурации и протоколов. Автоматическая очистка данных не включена.
