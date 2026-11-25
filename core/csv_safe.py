"""CSV export hardening against spreadsheet formula injection.

Excel / LibreOffice / Sheets treat a cell starting with ``= + - @`` (or a tab / carriage return that hides
one) as a formula. Values such as a guest's name or address are attacker-controlled, so every string cell in
every export is prefixed with a single quote, which makes the spreadsheet show it as plain text.
"""

from __future__ import annotations

from typing import Any, Iterable

_TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n")


def safe_cell(value: Any) -> Any:
    """Neutralise a formula-looking STRING; numbers, dates and None pass through untouched."""
    if isinstance(value, str) and value.lstrip(" ").startswith(_TRIGGERS):
        return "'" + value
    return value


def safe_row(row: Iterable[Any]) -> list[Any]:
    return [safe_cell(c) if isinstance(c, str) else (safe_cell(str(c)) if isinstance(c, (dict, list, tuple)) else c) for c in row]


class SafeWriter:
    """``csv.writer`` wrapper that sanitises every row; use instead of ``csv.writer`` in every export."""

    def __init__(self, fileobj, **kwargs):
        import csv

        self._writer = csv.writer(fileobj, **kwargs)

    def writerow(self, row: Iterable[Any]) -> None:
        self._writer.writerow(safe_row(row))

    def writerows(self, rows: Iterable[Iterable[Any]]) -> None:
        for row in rows:
            self.writerow(row)
