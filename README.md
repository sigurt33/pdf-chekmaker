# PDF-Чекмейкер

**Автоматическая генерация PDF-документов (счетов и накладных) из CSV/JSON данных и HTML-шаблонов.**

Удобный инструмент для малого бизнеса, бухгалтеров и самозанятых: один запуск скрипта — выбор файла, шаблона и нужных счетов — готовые PDF в папке `output/`.

---

## Возможности

- Поиск всех `.csv` и `.json` в `data/` (включая подпапки) и всех `.html` в `templates/`
- Интерактивное меню на русском языке: файл данных → шаблон → предпросмотр строк → один счёт по `invoice_id` или все
- CSV через **pandas**, JSON через **json**
- Подстановка полей через **Jinja2**, сборка PDF через **WeasyPrint** (поддержка кириллицы, подключённые шрифты DejaVu/Roboto в шаблоне)
- Отдельный PDF для каждого счёта, имя вида: `Счёт №{invoice_id} от {invoice_date}.pdf`
- По желанию — автоматическое открытие последнего сгенерированного файла в системном просмотрщике (Windows / macOS / Linux)

---

## Структура проекта

```text
textproject/
├── data/           # CSV и JSON со счетами
├── templates/      # HTML-шаблоны (Jinja2)
├── output/         # Сюда сохраняются PDF
├── fonts/          # Опционально: DejaVuSans.ttf для локального @font-face
├── main.py
├── requirements.txt
├── README.md
└── LICENSE
```

---

## Быстрый старт

### 1. Окружение и зависимости

```bash
cd textproject
python -m venv venv
```

Активация:

- Windows: `venv\Scripts\activate`
- macOS / Linux: `source venv/bin/activate`

```bash
pip install -r requirements.txt
```

Для **WeasyPrint** на Windows могут понадобиться системные зависимости GTK/Pango (см. [документацию WeasyPrint](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation)).

### 2. Данные и шаблон

Положите ваши таблицы в `data/` (например, `data/invoices.csv` или `data/invoices.json`) и шаблоны HTML в `templates/` (например, `templates/invoice.html`).

### 3. Запуск

```bash
python main.py
```

Следуйте подсказкам меню: выберите файл данных и шаблон, при необходимости укажите `invoice_id` или нажмите Enter для генерации всех счетов из файла.

---

## Формат данных

Обязательные поля каждого счёта:

| Поле | Описание |
|------|----------|
| `invoice_id`, `invoice_date` | Номер и дата счёта |
| `client_*` | Наименование, ИНН, адрес, телефон покупателя |
| `seller_*` | Реквизиты продавца |
| `items` | Список позиций: в JSON — массив объектов; в CSV часто одна строка с JSON массивом в ячейке |

Каждая позиция в `items`: `product`, `qty`, `unit`, `price`; `total_price` можно опустить — тогда сумма считается как `qty × price`.

Примеры лежат в `data/invoices.csv` и `data/invoices.json`.

---

## Свой HTML-шаблон

Используйте синтаксис Jinja2 (`{{ имя }}`, `{% for item in items %}` и т.). В образце `templates/invoice.html` заданы блоки продавец/покупатель и таблица товаров, итог `total_amount`.

---

## Лицензия

См. файл [LICENSE](LICENSE) (MIT).
