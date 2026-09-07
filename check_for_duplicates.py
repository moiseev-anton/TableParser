def check_for_duplicates(lessons: list[dict]) -> None:
    """
    Проверяет наличие дубликатов по комбинации:
    group + subgroup + date + lesson_number + part

    Выводит предупреждения в консоль, но не удаляет дубликаты.
    """
    if not lessons:
        return

    seen = set()
    duplicates_found = 0

    for lesson in lessons:
        key = (
            lesson["group"],
            lesson["subgroup"],
            lesson["date"],
            lesson["lesson_number"],
            lesson.get("part", 0),
        )

        if key in seen:
            duplicates_found += 1
            print(
                f"ДУБЛИКАТ УРОКА: "
                f"{lesson['date']} | {lesson['lesson_number']} пара | "
                f"группа {lesson['group']} | подгруппа {lesson['subgroup']} | "
                f"предмет: {lesson['subject']} | "
                f"преподаватель: {lesson['teacher']} | "
                f"кабинет: {lesson['classroom']} | "
                f"лист: {lesson['sheet_name']} | "
                f"raw_cell: {lesson['raw_cell'][:80]}..."
            )
        else:
            seen.add(key)

    if duplicates_found == 0:
        print("Проверка на дубликаты завершена. Пересечений НЕ найдено.")
    else:
        print(f"\n!!! ВНИМАНИЕ: найдено {duplicates_found} пересекающихся уроков !!!")
