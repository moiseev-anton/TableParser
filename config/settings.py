import os
from pathlib import Path

from dotenv import load_dotenv

# Загружаем .env файл один раз
load_dotenv()


class Settings:
    def __init__(self):
        # Основные настройки
        self.SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")

        self.API_BASE_URL = os.getenv("API_BASE_URL")

        # Пути к данным
        self.BASE_DIR = Path(__file__).parent.parent.resolve()
        self.DATA_DIR = self.BASE_DIR / "data"
        self.KNOWLEDGE_DB = self.DATA_DIR / "knowledge.sqlite3"
        self.TEACHER_MODEL_POINTER = self.DATA_DIR / 'ml' / 'active.json'
        self.CATALOG_MAX_AGE_HOURS = 24
        self.RAW_SHEETS_DIR = self.DATA_DIR / "raw_sheets"
        self.HASH_STATE_FILE = self.DATA_DIR / "google_raw_sheets_hash.json"

        # Пути к конфигурационным файлам
        self.CONFIG_DIR = Path(__file__).parent.resolve()
        self.SWAPS_FILE = self.CONFIG_DIR / "swaps.yaml"
        self.EXCLUDES_FILE = self.CONFIG_DIR / "excludes.yaml"

        # Список листов
        self.SHEETS = [
            {"name": "1 курс", "gid": 0},
            {"name": "2 курс", "gid": 497873481},
            {"name": "3 курс", "gid": 1410450966},
            {"name": "4-5 курс", "gid": 355201705},
        ]

        # Создаём директории при инициализации
        self.RAW_SHEETS_DIR.mkdir(parents=True, exist_ok=True)
        self.DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Дополнительно: поддержка обращения как settings.api_base_url (нижний регистр)
    def __getattr__(self, name: str):
        # Поддержка snake_case → UPPER_CASE
        upper_name = name.upper()
        if upper_name in self.__dict__:
            return self.__dict__[upper_name]
        raise AttributeError(f"'Settings' object has no attribute '{name}'")


# Создаём единственный экземпляр
settings = Settings()
