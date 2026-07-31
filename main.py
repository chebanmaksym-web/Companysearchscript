import os
import time
import json
import requests
from google.oauth2.service_account import Credentials
import gspread

# Налаштування доступу до Google Sheets
# Використовуємо сучасні scopes Google Sheets API.
# Застарілий "https://spreadsheets.google.com/feeds" викликає помилку
# "No access token in response" при авторизації сервісного акаунта.
SCOPES = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]

# Змінні середовища (для Railway та локальної розробки)
PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY")
SPREADSHEET_NAME = os.getenv("SPREADSHEET_NAME")
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID")  # ID таблиці: частина URL після /spreadsheets/d/
WORKSHEET_NAME = os.getenv("WORKSHEET_NAME")
GOOGLE_CREDENTIALS_JSON = os.getenv("GOOGLE_CREDENTIALS_JSON")

def connect_sheet():
    if not GOOGLE_CREDENTIALS_JSON:
        raise ValueError("Не задано GOOGLE_CREDENTIALS_JSON у змінних середовища. "
                         "Вставте вміст вашого credentials.json як JSON-рядок.")
    
    # Створюємо облікові дані прямо з JSON-рядка зі змінної середовища
    creds = Credentials.from_service_account_info(
        json.loads(GOOGLE_CREDENTIALS_JSON), scopes=SCOPES
    )
    client = gspread.authorize(creds)

    # Підключення до таблиці:
    # 1) Якщо задано GOOGLE_SHEET_ID — використовуємо його (найнадійніший спосіб)
    # 2) Інакше — шукаємо за назвою SPREADSHEET_NAME
    if GOOGLE_SHEET_ID:
        try:
            spreadsheet = client.open_by_key(GOOGLE_SHEET_ID)
            print(f"Підключено до таблиці за ID: {GOOGLE_SHEET_ID}")
        except (gspread.PermissionError, gspread.exceptions.APIError):
            raise ValueError(
                "Немає доступу до таблиці. Google повертає 403 (caller does not have permission).\n"
                "Ймовірна причина: сервісний акаунт не доданий до таблиці як співавтор.\n"
                "Рішення:\n"
                "1) Відкрийте таблицю в Google Sheets\n"
                "2) Натисніть кнопку 'Share / Поділитися' (вверху праворуч)\n"
                "3) Вставте email сервісного акаунта з вашого GOOGLE_CREDENTIALS_JSON (поле 'client_email')\n"
                "4) Виберіть роль 'Editor / Редактор' та натисніть 'Send / Надіслати'\n"
                "5) Передеплойте на Railway"
            ) from None
    else:
        if not SPREADSHEET_NAME:
            raise ValueError("Не задано SPREADSHEET_NAME або GOOGLE_SHEET_ID у змінних середовища")
        try:
            spreadsheet = client.open(SPREADSHEET_NAME)
            print(f"Підключено до таблиці за назвою: {SPREADSHEET_NAME}")
        except gspread.SpreadsheetNotFound:
            raise ValueError(
                "Таблицю не знайдено. Перевірте:\n"
                "1) Назва у змінній SPREADSHEET_NAME ТОЧНО збігається з назвою таблиці в Google Sheets\n"
                "2) Сервісний акаунт доданий до таблиці як співавтор (Share -> додати email "
                "сервісного акаунта -> Editor)\n"
                "3) Або вкажіть GOOGLE_SHEET_ID — ID таблиці з URL "
                "(https://docs.google.com/spreadsheets/d/ТУТ_ВАШ_ID/edit)"
            ) from None

    if not WORKSHEET_NAME:
        raise ValueError("Не задано WORKSHEET_NAME у змінних середовища")

    # Відкриваємо потрібний аркуш (вкладку)
    try:
        sheet = spreadsheet.worksheet(WORKSHEET_NAME)
        print(f"Підключено до аркуша: {WORKSHEET_NAME}")
        return sheet
    except gspread.WorksheetNotFound:
        raise ValueError(
            f"Аркуш '{WORKSHEET_NAME}' не знайдено в таблиці. "
            "Перевірте назву аркуша у змінній WORKSHEET_NAME "
            "(назва має збігатися з назвою вкладки внизу таблиці)."
        ) from None

def get_company_data_from_perplexity(raw_text):
    url = "https://api.perplexity.ai/chat/completions"
    
    system_prompt = (
        "Ти професійний бізнес-аналітик. Отримай рядок, що містить назву компанії та її адресу. "
        "Самостійно відкинь усю адресну частину (індекси, міста, вулиці), щоб залишити лише чисту юридичну назву компанії. "
        "Після цього використай веб-пошук, щоб знайти офіційний вебсайт компанії, головний корпоративний email та контактний телефон. "
        "Поверни результат ВИКЛЮЧНО у форматі JSON без жодних додаткових символів чи markdown: "
        "{\"website\": \"...\", \"email\": \"...\", \"phone\": \"...\"}. Якщо чогось немає, пиши \"Не знайдено\"."
    )
    
    payload = {
        "model": "sonar",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Дані з таблиці: {raw_text}"}
        ],
        "temperature": 0.1
    }

    headers = {
        "Authorization": f"Bearer {PERPLEXITY_API_KEY}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(url, json=payload, headers=headers)
        if response.status_code == 200:
            content = response.json()["choices"][0]["message"]["content"]
            # Очищуємо від можливих markdown-тегів
            content = content.replace("```json", "").replace("```", "").strip()
            return json.loads(content)
    except Exception as e:
        print(f"Помилка Perplexity API: {e}")
    
    return {"website": "Не знайдено", "email": "Не знайдено", "phone": "Не знайдено"}

def main_loop():
    print("Запуск Python-скрипта для збору даних...")
    sheet = connect_sheet()
    
    while True:
        try:
            # Отримуємо всі дані з таблиці
            data = sheet.get_all_values()
            # Пропускаємо заголовки (перший рядок)
            rows = data[1:]
            
            processed_count = 0
            
            for index, row in enumerate(rows):
                actual_row_num = index + 2  # Моделювання індексів Google Sheets (починається з 2)
                
                # Перевіряємо, чи є дані в колонці B (індекс 1 - сирий рядок)
                if len(row) > 1 and row[1].strip():
                    raw_company_data = row[1]
                    # Перевіряємо колонку G (індекс 6 - email / статус)
                    existing_email = row[6] if len(row) > 6 else ""
                    
                    # Якщо колонка G порожня — опрацьовуємо
                    if not existing_email or existing_email.strip() == "":
                        print(f"Обробка рядка {actual_row_num}: {raw_company_data}")
                        
                        result = get_company_data_from_perplexity(raw_company_data)
                        
                        # Записуємо у відповідні колонки: 
                        # Колонка F (індекс 6) -> Телефон
                        # Колонка G (індекс 7) -> Email
                        # Колонка H (index 8) -> Сайт
                        sheet.update_cell(actual_row_num, 8, result.get("website", "Не знайдено"))  # Колонка H
                        sheet.update_cell(actual_row_num, 7, result.get("email", "Не знайдено"))    # Колонка G
                        sheet.update_cell(actual_row_num, 6, result.get("phone", "Не знайдено"))    # Колонка F
                        
                        processed_count += 1
                        print(f"Рядок {actual_row_num} успішно оновлено.")
                        
                        # Невелика пауза між запитами, щоб не впиратися в rate limits Perplexity
                        time.sleep(2)
            
            if processed_count == 0:
                print("Всі рядки опрацьовані. Спимо 10 хвилин перед наступною перевіркою...")
                time.sleep(600)
            else:
                print(f"Пакет із {processed_count} рядків завершено. Продовжуємо далі...")
                
        except Exception as e:
            print(f"Сталася помилка в цикли: {e}")
            time.sleep(30)  # Пауза перед перезапуском при помилці

if __name__ == "__main__":
    main_loop()