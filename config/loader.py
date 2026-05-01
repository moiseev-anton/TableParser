from pathlib import Path
from typing import Any, Dict

import yaml


def load_yaml(file_path: Path, default: Any = None) -> Dict:
    """
    Универсальная функция загрузки YAML-файла.

    Args:
        file_path: Путь к yaml-файлу
        default: Что вернуть, если файл не найден или пустой
    """
    if not file_path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(f"Файл конфигурации не найден: {file_path}")

    try:
        with open(file_path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
            return data if data is not None else {}
    except Exception as e:
        raise RuntimeError(f"Ошибка при чтении файла {file_path}: {e}") from e
