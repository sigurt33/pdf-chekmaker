#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF-Чекмейкер: интерактивная генерация PDF-счетов из CSV/JSON и HTML-шаблонов (Jinja2 + WeasyPrint).
Работает из любой директории: корень проекта вычисляется от расположения этого файла.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape
from weasyprint import HTML

# ---------------------------------------------------------------------------
# Пути проекта (pathlib — корректно на Windows и Unix)
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "data"
TEMPLATES_DIR = PROJECT_ROOT / "templates"
OUTPUT_DIR = PROJECT_ROOT / "output"
FONTS_DIR = PROJECT_ROOT / "fonts"

# Обязательные поля записи счёта (кроме items)
REQUIRED_ROOT_KEYS = (
    "invoice_id",
    "invoice_date",
    "client_name",
    "client_inn",
    "client_address",
    "client_phone",
    "seller_name",
    "seller_inn",
    "seller_address",
    "seller_phone",
)
REQUIRED_ITEM_KEYS = ("product", "qty", "unit", "price")


# ---------------------------------------------------------------------------
# Утилиты: поиск файлов
# ---------------------------------------------------------------------------
def find_data_files() -> list[Path]:
    """Все .csv и .json в data/ рекурсивно, отсортированы по пути."""
    if not DATA_DIR.is_dir():
        return []
    out: list[Path] = []
    for p in DATA_DIR.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".csv", ".json"):
            out.append(p)
    return sorted(out, key=lambda x: str(x).lower())


def find_templates() -> list[Path]:
    """Все .html в templates/ рекурсивно."""
    if not TEMPLATES_DIR.is_dir():
        return []
    out = [p for p in TEMPLATES_DIR.rglob("*.html") if p.is_file()]
    return sorted(out, key=lambda x: str(x).lower())


def print_numbered_list(title: str, paths: list[Path], base: Path) -> None:
    """Красивый пронумерованный список путей относительно base."""
    print(f"\n{title}")
    print("─" * min(72, max(40, len(title) + 4)))
    if not paths:
        print("  (пусто — добавьте файлы в соответствующую папку)")
        return
    w = len(str(len(paths)))
    for i, p in enumerate(paths, start=1):
        rel = p.relative_to(base) if p.is_relative_to(base) else p
        print(f"  {i:>{w}}. {rel}")


# ---------------------------------------------------------------------------
# Форматирование денег для шаблона
# ---------------------------------------------------------------------------
def money_ru(value: Any) -> str:
    """Формат 1 234.56 для PDF (разделитель тысяч — пробел)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    s = f"{v:,.2f}"
    return s.replace(",", " ")


# ---------------------------------------------------------------------------
# Парсинг и нормализация данных
# ---------------------------------------------------------------------------
def _parse_items_field(raw: Any) -> list[dict[str, Any]]:
    """Преобразует поле items (list или JSON-строка) в список словарей."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            data = json.loads(s)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Не удалось разобрать JSON в поле «items»: {e}. "
                "Проверьте кавычки и экранирование в CSV."
            ) from e
        if not isinstance(data, list):
            raise ValueError("Поле «items» после разбора JSON должно быть списком.")
        return data
    raise ValueError(f"Поле «items» имеет неподдерживаемый тип: {type(raw)!r}.")


def _coerce_number(x: Any, field: str) -> float:
    try:
        if x is None or (isinstance(x, float) and pd.isna(x)):
            return 0.0
        return float(x)
    except (TypeError, ValueError) as e:
        raise ValueError(f"Поле «{field}» должно быть числом, получено: {x!r}.") from e


def _normalize_item(row: dict[str, Any], idx: int) -> dict[str, Any]:
    for k in REQUIRED_ITEM_KEYS:
        if k not in row:
            raise ValueError(f"В товаре #{idx + 1} отсутствует поле «{k}».")
    qty = _coerce_number(row["qty"], "qty")
    price = _coerce_number(row["price"], "price")
    total_raw = row.get("total_price", None)
    if total_raw is None or (isinstance(total_raw, float) and pd.isna(total_raw)):
        total_price = qty * price
    else:
        total_price = _coerce_number(total_raw, "total_price")
    return {
        "product": str(row["product"]).strip(),
        "qty": qty,
        "unit": str(row["unit"]).strip(),
        "price": price,
        "total_price": total_price,
    }


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):  # type: ignore[arg-type]
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip() == ""


def normalize_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Проверяет обязательные поля и нормализует числа в позициях."""
    if not isinstance(rec, dict):
        raise ValueError("Запись должна быть словарём (объектом).")
    missing = [k for k in REQUIRED_ROOT_KEYS if k not in rec or _is_blank(rec.get(k))]
    if missing:
        raise ValueError(f"Не хватает обязательных полей: {', '.join(missing)}.")
    if "items" not in rec or _is_blank(rec.get("items")):
        raise ValueError(
            'Отсутствует или пустое поле «items» со списком товарных позиций.'
        )
    items_raw = rec.get("items")
    parsed = _parse_items_field(items_raw)
    if not parsed:
        raise ValueError(
            "Список «items» пуст. Добавьте хотя бы одну позицию с полями "
            "product, qty, unit, price."
        )
    items: list[dict[str, Any]] = []
    for i, it in enumerate(parsed):
        if not isinstance(it, dict):
            raise ValueError(f"Позиция #{i + 1} в «items» должна быть объектом (JSON-объектом).")
        items.append(_normalize_item(it, i))

    total_amount = sum(float(i["total_price"]) for i in items)

    out = {k: ("" if rec.get(k) is None else str(rec[k]).strip()) for k in REQUIRED_ROOT_KEYS}
    out["items"] = items
    out["total_amount"] = total_amount
    return out


def load_invoices_csv(path: Path) -> list[dict[str, Any]]:
    """Загрузка счетов из CSV через pandas."""
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    except UnicodeDecodeError:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except Exception as e:
        raise RuntimeError(f"Не удалось прочитать CSV «{path.name}»: {e}") from e

    cols = list(df.columns)
    if not cols:
        raise ValueError("Файл CSV не содержит заголовков.")
    missing_cols = [c for c in list(REQUIRED_ROOT_KEYS) + ["items"] if c not in df.columns]
    if missing_cols:
        raise ValueError(
            "В CSV не хватает колонок: "
            + ", ".join(missing_cols)
            + ". Ожидаются: invoice_id, invoice_date, …, items."
        )

    rows: list[dict[str, Any]] = df.to_dict(orient="records")
    return rows


def load_invoices_json(path: Path) -> list[dict[str, Any]]:
    """Чтение JSON: список счетов или объект с ключом «invoices»."""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Ошибка JSON в файле «{path.name}»: {e}") from e
    except OSError as e:
        raise RuntimeError(f"Не удалось открыть «{path.name}»: {e}") from e

    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "invoices" in data:
        inner = data["invoices"]
        if isinstance(inner, list):
            return inner
    raise ValueError(
        'Ожидается массив счетов [...] или объект {"invoices": [...]} в JSON-файле.'
    )


def load_invoice_records(path: Path) -> list[dict[str, Any]]:
    """Загружает CSV или JSON со списком «сырых» записей (без нормализации items)."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        raw = load_invoices_csv(path)
    elif suffix == ".json":
        raw = load_invoices_json(path)
    else:
        raise ValueError(f"Неподдерживаемый тип файла: {suffix}")

    if not raw:
        raise ValueError("В файле нет ни одной записи.")
    return raw


def preview_table(raw_records: list[dict[str, Any]], max_rows: int = 5) -> None:
    """Текстовый предпросмотр первых строк (без полного разбора items)."""
    print(f"\n── Предпросмотр (первые {max_rows} строк) ──")
    n = min(max_rows, len(raw_records))
    for i in range(n):
        r = raw_records[i]
        inv = r.get("invoice_id", "—")
        d = r.get("invoice_date", "—")
        client = str(r.get("client_name", ""))[:52]
        print(f"  {i + 1}. id={inv!r} | дата={d!r} | клиент={client!r}")
    if len(raw_records) > max_rows:
        print(f"  … всего записей в файле: {len(raw_records)}")


# ---------------------------------------------------------------------------
# PDF: имя файла, рендер, открытие
# ---------------------------------------------------------------------------
_WIN_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_pdf_stem(invoice_id: str, invoice_date: str) -> str:
    """«Счёт №… от ….pdf» с заменой запрещённых символов Windows."""
    iid = _WIN_INVALID.sub("_", str(invoice_id).strip())
    idate = _WIN_INVALID.sub("_", str(invoice_date).strip())
    return f"Счёт №{iid} от {idate}"


def build_jinja_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["money_ru"] = money_ru
    return env


def render_pdf(
    template_rel: str,
    context: dict[str, Any],
    out_path: Path,
    *,
    base_url: str | Path,
) -> None:
    """Рендер HTML через Jinja2 и запись PDF через WeasyPrint."""
    env = build_jinja_env()
    tpl = env.get_template(template_rel.replace("\\", "/"))
    html_str = tpl.render(**context)
    try:
        HTML(string=html_str, base_url=str(base_url)).write_pdf(out_path)
    except Exception as e:
        raise RuntimeError(
            "Ошибка WeasyPrint при создании PDF. Убедитесь, что установлены системные "
            "зависимости GTK/Pango для WeasyPrint (см. README). Подробности: "
            f"{e}"
        ) from e


def open_path_cross_platform(path: Path) -> None:
    """Открыть файл в приложении по умолчанию (Windows / macOS / Linux)."""
    path = path.resolve()
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        # Fallback: браузер по file://
        webbrowser.open(path.as_uri())


def open_many(paths: Iterable[Path]) -> None:
    for p in paths:
        open_path_cross_platform(p)


# ---------------------------------------------------------------------------
# Интерактивное меню
# ---------------------------------------------------------------------------
def prompt_int(prompt: str, min_v: int, max_v: int) -> int:
    """Ввод номера пункта с повторным запросом при ошибке."""
    while True:
        raw = input(prompt).strip()
        if raw == "":
            print("  Пожалуйста, введите число.")
            continue
        try:
            v = int(raw)
        except ValueError:
            print(f"  Введите целое число от {min_v} до {max_v}.")
            continue
        if v < min_v or v > max_v:
            print(f"  Число должно быть от {min_v} до {max_v}.")
            continue
        return v


def prompt_choice(prompt: str, *, allow_empty_for_all: bool = False) -> str:
    raw = input(prompt).strip()
    if allow_empty_for_all and raw == "":
        return ""
    return raw


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def ensure_dirs() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    FONTS_DIR.mkdir(parents=True, exist_ok=True)


def main() -> int:
    print(
        "\n╔══════════════════════════════════════════════════════════════╗"
        "\n║                 PDF-Чекмейкер — генерация счетов            ║"
        "\n╚══════════════════════════════════════════════════════════════╝"
    )

    ensure_dirs()

    data_files = find_data_files()
    templates = find_templates()

    print_numbered_list(
        "Доступные файлы данных (data/ — рекурсивно):",
        data_files,
        PROJECT_ROOT,
    )
    print_numbered_list(
        "Доступные HTML-шаблоны (templates/ — рекурсивно):",
        templates,
        PROJECT_ROOT,
    )

    if not data_files:
        print("\n⚠ Добавьте CSV или JSON в папку «data», затем перезапустите программу.")
        return 1
    if not templates:
        print("\n⚠ Добавьте HTML в папку «templates», затем перезапустите программу.")
        return 1

    # 1. Файл данных
    print("\n[Шаг 1] Выберите файл с данными.")
    di = prompt_int(f"Номер файла данных (1–{len(data_files)}): ", 1, len(data_files))
    data_path = data_files[di - 1]

    try:
        raw_records = load_invoice_records(data_path)
    except (ValueError, RuntimeError) as e:
        print(f"\n❌ Ошибка загрузки данных:\n   {e}")
        return 1

    preview_table(raw_records, max_rows=5)

    # 2. Шаблон
    print("\n[Шаг 2] Выберите HTML-шаблон.")
    ti = prompt_int(f"Номер шаблона (1–{len(templates)}): ", 1, len(templates))
    template_path = templates[ti - 1]
    template_rel = template_path.relative_to(TEMPLATES_DIR).as_posix()

    # 3. Один счёт или все
    print(
        "\n[Шаг 3] Укажите invoice_id нужного счёта или оставьте пустым для генерации всех."
    )
    print("    Допустимо ввести номер счёта в точности как в файле.")
    invoice_filter = prompt_choice(
        "invoice_id (Enter = все счета из файла): ",
        allow_empty_for_all=True,
    )

    indices: list[int]
    if invoice_filter == "":
        indices = list(range(len(raw_records)))
        print(f"\nБудут сгенерированы все записи: {len(indices)} шт.")
    else:
        found = []
        for i, r in enumerate(raw_records):
            rid = r.get("invoice_id", None)
            if rid is not None and str(rid).strip() == invoice_filter.strip():
                found.append(i)
        if not found:
            print(f"\n❌ Счёт с invoice_id={invoice_filter!r} не найден в файле.")
            print("    Проверьте предпросмотр выше и повторите ввод.")
            return 1
        indices = found
        print(f"\nБудут сгенерированы найденные совпадения: {len(indices)} шт.")

    # Генерация
    generated: list[Path] = []
    errors: list[str] = []

    # base_url: корень проекта — чтобы @font-face url('../fonts/...') работал из templates/
    base_url = PROJECT_ROOT

    total = len(indices)
    print(f"\n── Генерация PDF ({total} документ(ов)) — выходная папка: output/ ──\n")

    for step, idx in enumerate(indices, start=1):
        raw = raw_records[idx]
        label = raw.get("invoice_id", idx)
        try:
            invoice = normalize_record(raw)
        except ValueError as e:
            msg = f"Запись {label!r} (строка {idx + 1}): {e}"
            errors.append(msg)
            print(f"  [{step}/{total}] ⚠ Пропуск: {e}")
            continue

        stem = safe_pdf_stem(invoice["invoice_id"], invoice["invoice_date"])
        out_path = OUTPUT_DIR / f"{stem}.pdf"

        try:
            render_pdf(template_rel, invoice, out_path, base_url=base_url)
            generated.append(out_path)
            print(f"  [{step}/{total}] ✓ Готово: {out_path.name}")
        except RuntimeError as e:
            errors.append(str(e))
            print(f"  [{step}/{total}] ❌ {e}")
        except Exception as e:
            msg = f"Запись {label!r}: неожиданная ошибка: {e}"
            errors.append(msg)
            print(f"  [{step}/{total}] ❌ {msg}")

    if errors:
        print("\n── Сводка ошибок ──")
        for e in errors:
            print(f"  • {e}")

    if not generated:
        print("\n⚠ PDF не созданы из-за ошибок. Исправьте данные и попробуйте снова.")
        return 1

    print(f"\n✓ Успешно создано файлов: {len(generated)}")
    print("  Открываю последний сгенерированный файл (остальные — в папке output/). …")
    try:
        open_path_cross_platform(generated[-1])
    except Exception as e:
        print(f"  Не удалось открыть PDF автоматически: {e}")
        print(f"  Откройте вручную: {generated[-1]}")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n\nПрервано пользователем (Ctrl+C). До свидания.")
        raise SystemExit(130)
