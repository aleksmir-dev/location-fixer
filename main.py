"""Точка входа Location Fixer.

Режимы:
  * обычный запуск — окно диагностики геолокации;
  * ``--fix --result=<file>`` — применить исправления (запускается с правами
    администратора через UAC) и записать результат в JSON-файл.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _run_fix_mode(result_file: Path | None) -> int:
    """Применяет исправления и пишет результат (вызывается из админ-процесса)."""
    from core import location

    try:
        ok, messages = location.apply_fixes()
    except Exception as exc:  # noqa: BLE001
        ok, messages = False, [f"Ошибка: {exc}"]
    payload = {"ok": ok, "messages": messages}
    if result_file:
        try:
            result_file.write_text(json.dumps(payload, ensure_ascii=False),
                                   encoding="utf-8")
        except OSError:
            pass
    return 0 if ok else 1


def main() -> int:
    args = sys.argv[1:]

    # Режим «только исправить» (повышенные права)
    if "--fix" in args:
        result_file = None
        for a in args:
            if a.startswith("--result="):
                result_file = Path(a.split("=", 1)[1])
        return _run_fix_mode(result_file)

    # Обычный режим — окно
    from PySide6.QtWidgets import QApplication
    from ui.app_view import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Location Fixer")
    app.setOrganizationName("Aleks")
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
