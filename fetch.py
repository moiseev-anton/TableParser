import requests
import json
import time
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type


BASE = "https://docs.google.com/spreadsheets/d/{id}/gviz/tq?tqx=out:json&gid={gid}"


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=1, min=2, max=20),
    retry=retry_if_exception_type(requests.RequestException),
    reraise=True
)
def fetch_sheet(spreadsheet_id: str, gid: int, sheet_name: str):
    url = BASE.format(id=spreadsheet_id, gid=gid)
    print(f"\n→ Загружаю лист: {sheet_name} (gid={gid})")



    try:
        start = time.time()
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        text = response.text

        # снимаем google.visualization.Query.setResponse(...)
        json_text = text[text.find("{"): text.rfind("}") + 1]
        data = json.loads(json_text)

        if "table" not in data or "rows" not in data["table"]:
            print(f"✖ Некорректный формат ответа для листа '{sheet_name}'")
            return []

        rows = data["table"]["rows"]
        elapsed = time.time() - start

        print(f"✔ Лист '{sheet_name}' загружен: {len(rows)} строк ({elapsed:.2f} сек)")

        return rows

    except requests.RequestException as e:
        print(f"✖ Ошибка загрузки листа '{sheet_name}': {e}")
        raise

    except json.JSONDecodeError as e:
        print(f"✖ Ошибка парсинга JSON для листа '{sheet_name}': {e}")
        return None


def fetch_all_sheets(spreadsheet_id: str, sheets: list):
    print("=== Начинаю загрузку всех листов ===")

    all_rows = []
    success = 0
    failed = 0

    for sheet in sheets:
        rows = fetch_sheet(
            spreadsheet_id=spreadsheet_id,
            gid=sheet["gid"],
            sheet_name=sheet["name"]
        )

        if rows is None:
            failed += 1
            continue

        success += 1
        all_rows.append({
            "sheet": sheet["name"],
            "rows": rows
        })

    print("\n=== Загрузка завершена ===")
    print(f"Успешно: {success}")
    print(f"Ошибок: {failed}")
    print(f"Всего листов: {len(sheets)}")

    return all_rows

if __name__ == '__main__':
    SHEETS = [
        {"name": "1 курс", "gid": 1292802479},
        {"name": "2 курс", "gid": 429948319},
        {"name": "3 курс", "gid": 637517473},
        {"name": "4-5 курс", "gid": 1161741316},
        {"name": "ДО ХАБ", "gid": 1612878444},
    ]
    print(fetch_sheet("1QxI_sdewEffwRj1H2Nju4QN-KDjTDzqxPYyyl3fkWSo", 637517473,  "3 курс"))