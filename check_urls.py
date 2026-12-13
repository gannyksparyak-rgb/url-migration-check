#!/usr/bin/env python3
"""Локальная сверка результатов обхода после переноса сайта.

На входе готовая CSV-выгрузка. Все проверки выполняются локально.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit, urlunsplit


REQUIRED_COLUMNS = (
    "source_url",
    "expected_final_url",
    "http_status",
    "final_url",
    "redirect_count",
)
MAX_FIELD_SIZE = 1_000_000


@dataclass
class Finding:
    line: int
    kind: str
    message: str


def canonical_url(value: str) -> str:
    """Нормализует адрес для сравнения без фрагмента страницы."""
    value = value.strip()
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ValueError("недопустимый пробел или управляющий символ в URL")
    parts = urlsplit(value)
    scheme = parts.scheme.lower()
    hostname = (parts.hostname or "").lower()
    if not scheme or not hostname or scheme not in {"http", "https"}:
        raise ValueError("нужен абсолютный URL с http:// или https://")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("некорректный порт в URL") from exc

    netloc = hostname
    if ":" in hostname and not hostname.startswith("["):
        netloc = f"[{hostname}]"
    if parts.username is not None or parts.password is not None:
        raise ValueError("URL с логином или паролем не поддерживаются")
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"

    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def parse_int(value: str, label: str, minimum: int, maximum: int) -> int:
    try:
        number = int(value.strip())
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label}: нужно целое число") from exc
    if not minimum <= number <= maximum:
        raise ValueError(f"{label}: допустимо от {minimum} до {maximum}")
    return number


def safe_display(value: str, limit: int = 500) -> str:
    """Не даёт CSV вывести управляющие последовательности в терминал."""
    sanitized = "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)
    return sanitized if len(sanitized) <= limit else sanitized[:limit] + "… [обрезано]"


def check_row(line: int, row: dict[str, str | list[str] | None]) -> list[Finding]:
    findings: list[Finding] = []
    if row.get(None):
        findings.append(Finding(line, "ДАННЫЕ", "лишние значения после последнего столбца"))

    values: dict[str, str] = {}
    for column in REQUIRED_COLUMNS:
        raw = row.get(column)
        if raw is None or not isinstance(raw, str) or not raw.strip():
            findings.append(Finding(line, "ДАННЫЕ", f"пустое поле {column}"))
        else:
            values[column] = raw
    if findings:
        return findings

    urls: dict[str, str] = {}
    for column in ("source_url", "expected_final_url", "final_url"):
        try:
            urls[column] = canonical_url(values[column])
        except ValueError as exc:
            findings.append(Finding(line, "ДАННЫЕ", f"{column}: {exc}"))
    try:
        status = parse_int(values["http_status"], "http_status", 100, 599)
    except ValueError as exc:
        findings.append(Finding(line, "ДАННЫЕ", str(exc)))
        status = None
    try:
        redirects = parse_int(values["redirect_count"], "redirect_count", 0, 100)
    except ValueError as exc:
        findings.append(Finding(line, "ДАННЫЕ", str(exc)))
        redirects = None
    if findings:
        return findings

    assert status is not None and redirects is not None
    if status == 404:
        findings.append(Finding(line, "404", f"страница не найдена: {safe_display(values['source_url'])}"))
    elif not 200 <= status < 300:
        findings.append(Finding(line, "HTTP", f"конечный статус {status}: {safe_display(values['source_url'])}"))

    if urls["final_url"] != urls["expected_final_url"]:
        findings.append(
            Finding(
                line,
                "ЦЕЛЬ",
                f"ожидалось {safe_display(values['expected_final_url'])}, "
                f"получено {safe_display(values['final_url'])}",
            )
        )
    if redirects > 1:
        findings.append(Finding(line, "ЦЕПОЧКА", f"редиректов: {redirects} (желательно не более одного)"))
    return findings


def read_rows(csv_path: Path) -> tuple[list[Finding], int, int]:
    """Возвращает находки, число строк данных и корректных строк."""
    csv.field_size_limit(MAX_FIELD_SIZE)
    findings: list[Finding] = []
    rows_total = 0
    rows_valid = 0

    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            headers = reader.fieldnames
            if not headers:
                return [Finding(1, "ФОРМАТ", "не найдена строка заголовков")], 0, 0
            normalized_headers = [header.strip() if header else "" for header in headers]
            missing = [column for column in REQUIRED_COLUMNS if column not in normalized_headers]
            seen = set()
            duplicates = set()
            for name in normalized_headers:
                if name in seen:
                    duplicates.add(name)
                seen.add(name)
            if missing or duplicates:
                details = []
                if missing:
                    details.append("нет столбцов: " + ", ".join(missing))
                if duplicates:
                    details.append("повторяются столбцы: " + ", ".join(sorted(duplicates)))
                return [Finding(1, "ФОРМАТ", "; ".join(details))], 0, 0
            reader.fieldnames = normalized_headers

            for line, row in enumerate(reader, start=2):
                rows_total += 1
                row_findings = check_row(line, row)
                findings.extend(row_findings)
                if not any(finding.kind == "ДАННЫЕ" for finding in row_findings):
                    rows_valid += 1
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [Finding(0, "ФАЙЛ", str(exc))], 0, 0
    if not rows_total:
        findings.append(Finding(1, "ФОРМАТ", "нет строк с адресами"))
    return findings, rows_total, rows_valid


def print_report(findings: Iterable[Finding], rows_total: int, rows_valid: int) -> int:
    findings = list(findings)
    print(f"Строк данных: {rows_total}. Корректно прочитано: {rows_valid}.")
    if not findings:
        print("Проблем не найдено.")
        return 0
    print(f"Найдено проблем: {len(findings)}.")
    for finding in findings:
        location = f"строка {finding.line}" if finding.line else "файл"
        print(f"[{finding.kind}] {location}: {safe_display(finding.message, 1200)}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Проверяет CSV-выгрузку обхода после переноса сайта без сетевых запросов."
    )
    parser.add_argument("csv_file", type=Path, help="CSV в UTF-8 с заголовками из README")
    args = parser.parse_args()
    findings, rows_total, rows_valid = read_rows(args.csv_file)
    return print_report(findings, rows_total, rows_valid)


if __name__ == "__main__":
    sys.exit(main())
