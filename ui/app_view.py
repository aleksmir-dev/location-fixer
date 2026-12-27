"""Главное окно Location Fixer (PySide6/Qt).

Утилита проверки геолокации Windows 10:
  * показывает статус всех слоёв (политики, служба, ConsentStore, NonPackaged);
  * если геолокация выключена — определяет точную причину;
  * кнопка «Исправить» — запускает повышение прав (UAC) и применяет правки;
  * если прав не хватает / политика домена — выводит точные рекомендации.

Структура окна:
  ┌ Шапка: иконка · Location Fixer · v1.0.0                         ┐
  ├ Большой статус: «Геолокация включена» / «Геолокация ВЫКЛЮЧЕНА»  ┤
  ├ ПРОВЕРКА: список слоёв с ✔ / ✖ и подробностями                   ┤
  ├ ПРИЧИНА: точные причины (если что-то не так)                      ┤
  ├ РЕКОМЕНДАЦИИ: что сделать (если не можем исправить сами)        ┤
  └ Кнопки: [⟳ Проверить] [✓ Исправить] [Копировать отчёт]           ┘
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QIcon, QClipboard
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTextEdit, QFrame, QScrollArea, QMessageBox,
    QApplication as QA,
)

from core import location

APP_TITLE = "Location Fixer"
APP_VERSION = "1.0.0"


# --------------------------------------------------------------------------- #
#  Мост из рабочих потоков
# --------------------------------------------------------------------------- #
class Bridge(QObject):
    done = Signal(object)      # Diagnosis
    fix_done = Signal(bool, list)


# --------------------------------------------------------------------------- #
#  Приложение
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    CTRL_H = 34

    def __init__(self) -> None:
        super().__init__()
        self.bridge = Bridge()
        self.bridge.done.connect(self._on_diag)
        self.bridge.fix_done.connect(self._on_fix_done)
        self._diag: location.Diagnosis | None = None
        self._build_ui()
        self.check_now()

    # ------------------------------------------------------------------ #
    #  UI
    # ------------------------------------------------------------------ #
    def _btn(self, text: str, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setFixedHeight(self.CTRL_H)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if primary:
            b.setStyleSheet(
                "QPushButton { background: #2e7d32; color: white; border: none;"
                " border-radius: 6px; padding: 0 14px; font-size: 13px; font-weight: 600; }"
                "QPushButton:hover { background: #256628; }"
                "QPushButton:disabled { background: #b0bec5; }"
            )
        else:
            b.setStyleSheet(
                "QPushButton { background: transparent;"
                " border: 1px solid rgba(0,0,0,0.2); border-radius: 6px;"
                " padding: 0 14px; font-size: 13px; }"
                "QPushButton:hover { background: rgba(0,0,0,0.05); }"
                "QPushButton:disabled { color: #aaa; }"
            )
        return b

    def _card(self, widget: QWidget) -> QFrame:
        fr = QFrame()
        fr.setStyleSheet(
            "QFrame { background: rgba(0,0,0,0.035);"
            " border: 1px solid rgba(0,0,0,0.08); border-radius: 10px; }"
        )
        v = QVBoxLayout(fr)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(8)
        v.addWidget(widget)
        return fr

    def _build_ui(self) -> None:
        self.setWindowTitle(f"{APP_TITLE} {APP_VERSION}")
        self.resize(860, 720)
        self.setMinimumSize(720, 560)
        ico = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
        if not ico.is_file():
            ico = Path(__file__).resolve().parent.parent / "assets" / "icon.png"
        if ico.is_file():
            self.setWindowIcon(QIcon(str(ico)))

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- шапка ---
        header = QWidget()
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 10, 16, 10)
        hlay.setSpacing(10)
        ic = QLabel("📍")
        ic.setStyleSheet("font-size: 20px;")
        title = QLabel(APP_TITLE)
        title.setStyleSheet("font-size: 17px; font-weight: 600;")
        ver = QLabel(f"v{APP_VERSION}")
        ver.setStyleSheet("font-size: 12px; color: #999;")
        hlay.addWidget(ic)
        hlay.addWidget(title)
        hlay.addWidget(ver)
        hlay.addStretch(1)
        root.addWidget(header)

        body = QVBoxLayout()
        body.setContentsMargins(16, 8, 16, 12)
        body.setSpacing(10)
        root.addLayout(body, 1)

        # --- большой статус ---
        self.status_label = QLabel("Проверяю геолокацию…")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet(
            "font-size: 20px; font-weight: 700; padding: 14px;"
            " background: rgba(0,0,0,0.03); border-radius: 10px;"
        )
        body.addWidget(self.status_label)

        self.status_sub = QLabel("")
        self.status_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_sub.setStyleSheet("font-size: 13px; color: #777;")
        body.addWidget(self.status_sub)

        # --- список проверок ---
        self.checks_area = QVBoxLayout()
        self.checks_area.setSpacing(4)
        checks_w = QWidget()
        checks_w.setLayout(self.checks_area)

        self.checks_scroll = QScrollArea()
        self.checks_scroll.setWidgetResizable(True)
        self.checks_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.checks_scroll.setWidget(checks_w)
        self.checks_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        checks_box = QVBoxLayout()
        checks_box.setContentsMargins(0, 0, 0, 0)
        checks_box.addWidget(QLabel("ПРОВЕРКА"))
        checks_box.addWidget(self.checks_scroll)
        checks_wrap = QWidget()
        checks_wrap.setLayout(checks_box)
        checks_card = self._card(checks_wrap)
        checks_card.setMinimumHeight(220)
        body.addWidget(checks_card, 2)

        # --- причины + рекомендации ---
        self.reason_view = QTextEdit()
        self.reason_view.setReadOnly(True)
        self.reason_view.setStyleSheet("font-size: 13px; background: transparent;")
        self.reason_view.setFixedHeight(150)
        self.reason_view.setPlaceholderText("Причин не найдено.")
        body.addWidget(self._card(self.reason_view), 1)

        # --- кнопки ---
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.check_btn = self._btn("⟳ Проверить")
        self.check_btn.clicked.connect(self.check_now)
        self.fix_btn = self._btn("✓ Исправить", primary=True)
        self.fix_btn.clicked.connect(self.on_fix)
        self.copy_btn = self._btn("Копировать отчёт")
        self.copy_btn.clicked.connect(self.on_copy_report)
        btns.addWidget(self.check_btn)
        btns.addWidget(self.fix_btn)
        btns.addStretch(1)
        btns.addWidget(self.copy_btn)
        body.addLayout(btns)

    # ------------------------------------------------------------------ #
    #  Проверка
    # ------------------------------------------------------------------ #
    def check_now(self) -> None:
        self.check_btn.setEnabled(False)
        self.fix_btn.setEnabled(False)
        self.status_label.setText("Проверяю геолокацию…")
        self.status_sub.setText("")

        def work():
            try:
                d = location.diagnose()
            except Exception as exc:  # noqa: BLE001
                d = location.Diagnosis(
                    ok=False, checks=[],
                    reasons=[f"Ошибка проверки: {exc}"],
                    recommendations=[], can_fix_automatic=False,
                    admin=location.is_admin(), build=0,
                )
            self.bridge.done.emit(d)

        threading.Thread(target=work, daemon=True).start()

    def _on_diag(self, d: location.Diagnosis) -> None:
        self._diag = d
        self.check_btn.setEnabled(True)

        if d.ok:
            self.status_label.setText("🟢 Геолокация включена и работает")
            self.status_label.setStyleSheet(
                "font-size: 20px; font-weight: 700; padding: 14px;"
                " color: #1b5e20; background: rgba(76,175,80,0.12);"
                " border-radius: 10px;"
            )
            self.status_sub.setText(
                "Windows " + (f"сборка {d.build}" if d.build else "")
                + " · все слои в порядке"
            )
        else:
            self.status_label.setText("🔴 Геолокация ВЫКЛЮЧЕНА")
            self.status_label.setStyleSheet(
                "font-size: 20px; font-weight: 700; padding: 14px;"
                " color: #b71c1c; background: rgba(244,67,54,0.12);"
                " border-radius: 10px;"
            )
            self.status_sub.setText(
                "Причин: " + str(len(d.reasons)) +
                ("  ·  можно исправить автоматически" if d.can_fix_automatic
                 else "  ·  нужны права администратора / ручные действия")
            )

        # список проверок
        self._fill_checks(d)

        # причины и рекомендации
        text = ""
        if d.reasons:
            text += "ПРИЧИНЫ:\n"
            for i, r in enumerate(d.reasons, 1):
                text += f"  {i}. {r}\n"
            text += "\n"
        if d.recommendations:
            text += "РЕКОМЕНДАЦИИ:\n"
            for i, r in enumerate(d.recommendations, 1):
                text += f"  {i}. {r}\n"
        if not text:
            text = "Проблем не найдено — геолокация включена."
        self.reason_view.setPlainText(text)

        # кнопка исправить
        self.fix_btn.setEnabled(bool(d.reasons) and d.can_fix_automatic)
        if d.reasons and not d.admin:
            self.fix_btn.setToolTip(
                "Нажмите — Windows запросит права администратора (UAC)."
            )
        else:
            self.fix_btn.setToolTip("Исправить найденные проблемы")

    def _fill_checks(self, d: location.Diagnosis) -> None:
        while self.checks_area.count():
            item = self.checks_area.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        for c in d.checks:
            mark = "✅" if c.ok else "❌"
            color = "#2e7d32" if c.ok else "#c62828"
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 2, 0, 2)
            hl.setSpacing(8)
            mk = QLabel(mark)
            mk.setFixedWidth(22)
            mk.setStyleSheet("font-size: 14px;")
            tl = QLabel(c.title)
            tl.setStyleSheet(f"font-size: 13px; font-weight: 500; color: {color};")
            vl = QLabel(c.value or "")
            vl.setStyleSheet("font-size: 12px; color: #777;")
            vl.setWordWrap(True)
            hl.addWidget(mk)
            hl.addWidget(tl)
            hl.addStretch(1)
            hl.addWidget(vl, 1)
            self.checks_area.addWidget(row)
        self.checks_area.addStretch(1)

    # ------------------------------------------------------------------ #
    #  Исправление (UAC)
    # ------------------------------------------------------------------ #
    def on_fix(self) -> None:
        d = self._diag
        if not d or d.ok:
            return

        # Нужен ли UAC: если есть фиксы, требующие админа, а мы не админ
        needs_elevation = any(c.can_fix and c.needs_admin and not c.ok
                              for c in d.checks) and not d.admin

        if needs_elevation:
            # запускаем себя же с повышением, результат кладём в файл
            result_file = Path.home() / "location_fixer_result.json"
            try:
                result_file.unlink(missing_ok=True)
            except OSError:
                pass
            launched = location.run_elevated_fix(result_file)
            if not launched:
                QMessageBox.warning(
                    self, "Нужны права администратора",
                    "Windows не выдал права администратора (отказ UAC).\n\n"
                    "Запустите утилиту правой кнопкой → «Запуск от имени "
                    "администратора» и нажмите «Исправить».",
                )
                return
            # ждём, пока дочерний процесс (админ) закончит и напишет результат
            self._wait_result(result_file)
        else:
            # фиксы без админа — выполняем прямо здесь
            self.fix_btn.setEnabled(False)
            self.status_label.setText("Исправляю…")

            def work():
                ok, msgs = location.apply_fixes()
                self.bridge.fix_done.emit(ok, msgs)

            threading.Thread(target=work, daemon=True).start()

    def _wait_result(self, result_file: Path, timeout: float = 30.0) -> None:
        self.fix_btn.setEnabled(False)
        self.status_label.setText("Ожидаю подтверждение прав…")

        def work():
            deadline = time.time() + timeout
            result = None
            while time.time() < deadline:
                if result_file.is_file():
                    try:
                        import json
                        result = json.loads(result_file.read_text(encoding="utf-8"))
                        break
                    except Exception:  # noqa: BLE001
                        pass
                time.sleep(0.3)
            ok = bool(result and result.get("ok"))
            msgs = (result or {}).get("messages") or (
                ["Дочерний процесс не ответил — проверьте вручную."] if result is None
                else []
            )
            try:
                result_file.unlink(missing_ok=True)
            except OSError:
                pass
            self.bridge.fix_done.emit(ok, msgs)

        threading.Thread(target=work, daemon=True).start()

    def _on_fix_done(self, ok: bool, msgs: list) -> None:
        self.fix_btn.setEnabled(True)
        text = "Исправление завершено:" if ok else "Исправление не полностью удалось:"
        QMessageBox.information(
            self, "Location Fixer",
            text + "\n\n" + "\n".join(f"• {m}" for m in msgs),
        )
        self.check_now()

    # ------------------------------------------------------------------ #
    #  Прочее
    # ------------------------------------------------------------------ #
    def on_copy_report(self) -> None:
        lines = [f"{APP_TITLE} {APP_VERSION}", ""]
        if self._diag:
            d = self._diag
            lines.append(f"Геолокация: {'ВКЛЮЧЕНА' if d.ok else 'ВЫКЛЮЧЕНА'}")
            lines.append(f"Admin: {d.admin}, build: {d.build}, "
                         f"service: {d.service} (start={d.service_start})")
            lines.append("")
            lines.append("Проверки:")
            for c in d.checks:
                lines.append(f"  [{'OK' if c.ok else 'FAIL'}] {c.title}: {c.value}")
            lines.append("")
            lines.append("Причины:")
            for r in d.reasons:
                lines.append(f"  - {r}")
            lines.append("")
            lines.append("Рекомендации:")
            for r in d.recommendations:
                lines.append(f"  - {r}")
        clip = QA.clipboard()
        clip.setText("\n".join(lines))
        QMessageBox.information(self, "Location Fixer", "Отчёт скопирован в буфер.")


def main() -> int:
    import sys
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setOrganizationName("Aleks")
    w = MainWindow()
    w.show()
    return app.exec()
