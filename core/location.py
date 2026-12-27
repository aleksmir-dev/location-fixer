"""Проверка и исправление геолокации в Windows 10.

Геолокация в Windows 10 складывается из нескольких независимых слоёв.
Если выключен ЛЮБОЙ — приложения не получают координаты. Утилита
проверяет каждый слой, находит точную причину и умеет исправить.

Слои (сверху вниз):
  1. Групповая политика  HKLM\\SOFTWARE\\Policies\\Microsoft\\Windows\\LocationAndSensors
     «Отключить геолокацию» = DisableLocation=1 (и DisableLocationScripting,
     DisableWindowsLocationProvider).
  2. Служба lfsvc (Служба геолокации Windows) — должна быть запущена
     (Start=3 Manual; если отключена/запрещена — включить).
  3. Системная настройка «Геолокация» — HKLM/HKCU ConsentStore\\location
     Value: Allow / Deny.
  4. Доступ для классических (непакетных) приложений —
     ...\\ConsentStore\\location\\NonPackaged  Value: Allow / Deny.
  5. Политика «Разрешить приложениям доступ к расположению» (HKCU policies).

Утилита работает в обычных правах (может читать всё), а «Исправить»
запускает повышение прав через UAC (ShellExecute runas) и применяет
изменения в HKLM/службе. Если UAC недоступен (не админ, нет запроса) —
пишет точные рекомендации, что сделать вручную.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import winreg
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------- #
#  Константы путей реестра
# --------------------------------------------------------------------------- #
KEY_POLICY_HKLM = r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors"
KEY_POLICY_HKCU = r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors"
KEY_CONSENT_HKLM = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
    r"\ConsentStore\location"
)
KEY_CONSENT_HKCU = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
    r"\ConsentStore\location"
)
KEY_NONPKG_HKLM = KEY_CONSENT_HKLM + r"\NonPackaged"
KEY_NONPKG_HKCU = KEY_CONSENT_HKCU + r"\NonPackaged"
KEY_POLICY_USER_HKCU = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
    r"\ConsentStore\location"
)

SERVICE_NAME = "lfsvc"

VALUE_ALLOW = "Allow"
VALUE_DENY = "Deny"


# --------------------------------------------------------------------------- #
#  Безопасное чтение реестра
# --------------------------------------------------------------------------- #
def _reg_get(hive: int, subkey: str, value: str):
    """Читает значение реестра (None, если ключа/значения нет)."""
    try:
        with winreg.OpenKey(hive, subkey) as k:
            try:
                val, _t = winreg.QueryValueEx(k, value)
                return val
            except FileNotFoundError:
                return None
    except FileNotFoundError:
        return None
    except OSError:
        return None


def _reg_set(hive: int, subkey: str, value: str, data, kind: int = winreg.REG_SZ) -> None:
    with winreg.CreateKeyEx(hive, subkey, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, value, 0, kind, data)


def _reg_delete(hive: int, subkey: str, value: str) -> None:
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, value)
    except (FileNotFoundError, OSError):
        pass


# --------------------------------------------------------------------------- #
#  Права / служба / WinRT
# --------------------------------------------------------------------------- #
def is_admin() -> bool:
    """Запущена ли утилита с повышенными правами."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def service_state() -> tuple[str, int | None]:
    """Возвращает (состояние, Start). state: running|stopped|disabled|not_found|unknown."""
    start = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}") as k:
            try:
                start, _t = winreg.QueryValueEx(k, "Start")
                start = int(start)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        return "not_found", None
    except OSError:
        return "unknown", start

    status = "unknown"
    try:
        res = subprocess.run(
            ["sc", "query", SERVICE_NAME],
            capture_output=True, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (res.stdout or "").upper()
        if "RUNNING" in out:
            status = "running"
        elif "STOPPED" in out:
            status = "stopped"
    except Exception:  # noqa: BLE001
        pass

    if start == 4:
        # SERVICE_DISABLED
        return "disabled", start
    return status, start


def system_build() -> tuple[int, str]:
    """Сборка Windows: (build, version)."""
    build, ver = 0, ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            try:
                build = int(winreg.QueryValueEx(k, "CurrentBuildNumber")[0])
            except Exception:  # noqa: BLE001
                pass
            try:
                ver = str(winreg.QueryValueEx(k, "CurrentVersion")[0])
            except Exception:  # noqa: BLE001
                ver = ""
    except OSError:
        pass
    return build, ver


# --------------------------------------------------------------------------- #
#  Результат проверки
# --------------------------------------------------------------------------- #
@dataclass
class Check:
    """Результат одного слоя."""
    key: str            # машинный ключ слоя
    title: str          # человеческое название
    ok: bool            # слой в порядке
    value: str = ""     # текущее значение (для отображения)
    detail: str = ""    # подробность
    can_fix: bool = False   # можно ли исправить автоматически
    needs_admin: bool = False   # для исправления нужны права администратора


@dataclass
class Diagnosis:
    ok: bool                      # геолокация полностью работает
    checks: list[Check] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)   # точные причины
    recommendations: list[str] = field(default_factory=list)
    can_fix_automatic: bool = False
    admin: bool = False
    build: int = 0
    service: str = ""
    service_start: int | None = None


# --------------------------------------------------------------------------- #
#  Основная диагностика
# --------------------------------------------------------------------------- #
def diagnose() -> Diagnosis:
    """Проверяет все слои и возвращает Diagnosis с причинами и рекомендациями."""
    admin = is_admin()
    build, _ver = system_build()
    svc_state, svc_start = service_state()

    checks: list[Check] = []
    reasons: list[str] = []
    recommendations: list[str] = []

    # --- 1. Политика «Отключить геолокацию» ---
    pol = _reg_get(winreg.HKEY_LOCAL_MACHINE, KEY_POLICY_HKLM, "DisableLocation")
    if pol == 1:
        checks.append(Check(
            "policy_disable", "Политика «Отключить геолокацию»", False,
            "Запрещено политикой (DisableLocation=1)",
            "Группа/домен запрещает геолокацию: политика DisableLocation=1",
            can_fix=True, needs_admin=True))
        reasons.append(
            "Геолокация запрещена групповой политикой системы "
            "(HKLM\\...\\LocationAndSensors → DisableLocation = 1)."
        )
        recommendations.append(
            "Снимите запрет: Computer Configuration → Administrative Templates → "
            "Windows Components → Location and Sensors → Turn off location → "
            "Not Configured (или удалите значение DisableLocation в "
            "HKLM\\SOFTWARE\\Policies\\Microsoft\\Windows\\LocationAndSensors)."
        )
    else:
        checks.append(Check(
            "policy_disable", "Политика «Отключить геолокацию»", True,
            "Не запрещено политикой",
            "Ключ политики не задан или DisableLocation ≠ 1"))

    # Политика DisableLocationScripting / DisableWindowsLocationProvider
    for name, label in (
        ("DisableLocationProvider", "Провайдер Windows Location Provider"),
        ("DisableLocationScripting", "Определение через скрипты"),
    ):
        v = _reg_get(winreg.HKEY_LOCAL_MACHINE, KEY_POLICY_HKLM, name)
        if v == 1:
            checks.append(Check(
                f"policy_{name}", f"Политика «{label}»", False,
                "Запрещено политикой", f"{name}=1",
                can_fix=True, needs_admin=True))
            reasons.append(f"Политика запрещает: {name}=1.")
            recommendations.append(f"Удалите значение {name} в "
                                   f"HKLM\\{KEY_POLICY_HKLM} или задайте 0.")
        else:
            checks.append(Check(
                f"policy_{name}", f"Политика «{label}»", True, "Не запрещено"))

    # Политика пользователя «Разрешить приложениям доступ»
    user_deny = _reg_get(winreg.HKEY_CURRENT_USER, KEY_POLICY_USER_HKCU, "Value")
    if isinstance(user_deny, str) and user_deny.lower() == "deny":
        checks.append(Check(
            "user_consent", "Пользовательская настройка доступа", False,
            "Запрещено пользователю (HKCU Value=Deny)",
            "Запрещено в настройках пользователя",
            can_fix=True, needs_admin=False))
        reasons.append("Доступ к геолокации отключён в настройках пользователя "
                       "(HKCU\\...\\ConsentStore\\location → Value=Deny).")
        recommendations.append(
            "Параметры → Конфиденциальность → Геолокация → включите "
            "«Разрешить приложениям доступ к расположению»."
        )
    else:
        checks.append(Check(
            "user_consent", "Пользовательская настройка доступа", True,
            f"Значение: {user_deny or 'не задано'}"))

    # --- 2. Системная настройка ConsentStore ---
    hklm_consent = _reg_get(winreg.HKEY_LOCAL_MACHINE, KEY_CONSENT_HKLM, "Value")
    hkcu_consent = _reg_get(winreg.HKEY_CURRENT_USER, KEY_CONSENT_HKLM, "Value")
    if _is_deny(hklm_consent) or _is_deny(hkcu_consent):
        where = []
        if _is_deny(hklm_consent):
            where.append("HKLM")
        if _is_deny(hkcu_consent):
            where.append("HKCU")
        checks.append(Check(
            "consent_machine", "Системный доступ к геолокации", False,
            f"Deny ({', '.join(where)})",
            "Геолокация выключена в параметрах Windows",
            can_fix=True, needs_admin=True))
        reasons.append(
            "Геолокация выключена в параметрах Windows: Параметры → "
            "Конфиденциальность → Геолокация → «Разрешить доступ к расположению» "
            "выключено (ConsentStore\\location = Deny)."
        )
        recommendations.append(
            "Параметры → Конфиденциальность и безопасность → Геолокация → "
            "включите «Доступ к расположению» и «Разрешить приложениям доступ "
            "к вашему расположению»."
        )
    else:
        checks.append(Check(
            "consent_machine", "Системный доступ к геолокации", True,
            f"HKLM={hklm_consent or '—'}, HKCU={hkcu_consent or '—'}"))

    # --- 3. Доступ для классических приложений (NonPackaged) ---
    np_hklm = _reg_get(winreg.HKEY_LOCAL_MACHINE, KEY_NONPKG_HKLM, "Value")
    np_hkcu = _reg_get(winreg.HKEY_CURRENT_USER, KEY_NONPKG_HKLM, "Value")
    if _is_deny(np_hklm) or _is_deny(np_hkcu):
        checks.append(Check(
            "nonpackaged", "Доступ классических приложений", False,
            "Запрещено (NonPackaged = Deny)",
            "Win32-приложения (как это) не получают координаты",
            can_fix=True, needs_admin=True))
        reasons.append(
            "Классические приложения (не из Store) не получают геолокацию: "
            "Параметры → Конфиденциальность → Геолокация → «Разрешить классическим "
            "приложениям доступ» = Выкл."
        )
        recommendations.append(
            "Включите «Разрешить классическим приложениям доступ» в настройках "
            "геолокации (или в реестре: ConsentStore\\location\\NonPackaged → "
            "Value=Allow)."
        )
    else:
        checks.append(Check(
            "nonpackaged", "Доступ классических приложений", True,
            f"HKLM={np_hklm or '—'}, HKCU={np_hkcu or '—'} (не запрещено)"))

    # --- 4. Служба lfsvc ---
    if svc_state == "not_found":
        checks.append(Check(
            "service", "Служба геолокации (lfsvc)", False,
            "Не найдена", "Служба lfsvc отсутствует в системе"))
        reasons.append("Служба геолокации Windows (lfsvc) не найдена — "
                       "возможно, повреждённая/OEM-сборка Windows.")
        recommendations.append("Проверьте целостность системы: online sfc /scannow.")
    elif svc_state == "running":
        checks.append(Check(
            "service", "Служба геолокации (lfsvc)", True,
            f"Работает (Start={svc_start})"))
    elif svc_state == "disabled" or svc_start == 4:
        checks.append(Check(
            "service", "Служба геолокации (lfsvc)", False,
            f"Отключена (Start={svc_start})",
            "Служба lfsvc отключена",
            can_fix=True, needs_admin=True))
        reasons.append("Служба геолокации Windows (lfsvc) отключена — "
                       "без неё координаты недоступны.")
        recommendations.append(
            "services.msc → «Служба геолокации Windows» → Тип запуска: Вручную → "
            "Запустить (или sc config lfsvc start= demand && sc start lfsvc).")
    else:
        checks.append(Check(
            "service", "Служба геолокации (lfsvc)", False,
            f"Не запущена (state={svc_state}, Start={svc_start})",
            "Служба lfsvc не запущена",
            can_fix=True, needs_admin=True))
        reasons.append("Служба геолокации Windows (lfsvc) не запущена.")
        recommendations.append("services.msc → «Служба геолокации Windows» → "
                               "Запустить (или sc start lfsvc).")

    # --- Итог ---
    all_ok = all(c.ok for c in checks)
    can_auto = any(c.can_fix for c in checks)
    if not all_ok and not reasons:
        reasons.append("Геолокация недоступна — см. пункты выше.")

    diag = Diagnosis(
        ok=all_ok,
        checks=checks,
        reasons=reasons,
        recommendations=recommendations,
        can_fix_automatic=can_auto,
        admin=admin,
        build=build,
        service=svc_state,
        service_start=svc_start,
    )
    if not admin:
        diag.recommendations.append(
            "Для автоматического исправления требуется запуск от имени "
            "администратора (1. Закройте утилиту 2. Запустите её правой кнопкой "
            "→ «Запуск от имени администратора»)."
        )
    return diag


def _is_deny(val) -> bool:
    return isinstance(val, str) and val.strip().lower() == "deny"


# --------------------------------------------------------------------------- #
#  Применение исправлений (требует прав администратора)
# --------------------------------------------------------------------------- #
def apply_fixes() -> tuple[bool, list[str]]:
    """Исправляет все найденные проблемы. Возвращает (ok, сообщения)."""
    messages: list[str] = []
    diag = diagnose()
    ok = True

    if not diag.admin:
        return False, ["Нужны права администратора. Запустите утилиту от имени "
                       "администратора."]

    for c in diag.checks:
        if c.ok or not c.can_fix:
            continue
        try:
            if c.key == "policy_disable":
                _reg_delete(winreg.HKEY_LOCAL_MACHINE, KEY_POLICY_HKLM,
                            "DisableLocation")
                messages.append("Снята политика DisableLocation.")
            elif c.key in ("policy_DisableLocationProvider",
                           "policy_DisableLocationScripting"):
                name = c.key.split("_", 1)[1]
                _reg_set(winreg.HKEY_LOCAL_MACHINE, KEY_POLICY_HKLM, name, 0,
                         winreg.REG_DWORD)
                messages.append(f"Политика {name} снята.")
            elif c.key == "user_consent":
                _reg_set(winreg.HKEY_CURRENT_USER, KEY_POLICY_USER_HKCU,
                         "Value", VALUE_ALLOW, winreg.REG_SZ)
                messages.append("Включён доступ к геолокации для пользователя.")
            elif c.key == "consent_machine":
                _reg_set(winreg.HKEY_LOCAL_MACHINE, KEY_CONSENT_HKLM,
                         "Value", VALUE_ALLOW, winreg.REG_SZ)
                _reg_set(winreg.HKEY_CURRENT_USER, KEY_CONSENT_HKLM,
                         "Value", VALUE_ALLOW, winreg.REG_SZ)
                messages.append("Включена системная геолокация.")
            elif c.key == "nonpackaged":
                _reg_set(winreg.HKEY_LOCAL_MACHINE, KEY_NONPKG_HKLM,
                         "Value", VALUE_ALLOW, winreg.REG_SZ)
                _reg_set(winreg.HKEY_CURRENT_USER, KEY_NONPKG_HKLM,
                         "Value", VALUE_ALLOW, winreg.REG_SZ)
                messages.append("Разрешён доступ классическим приложениям.")
            elif c.key == "service":
                if diag.service_start == 4:
                    subprocess.run(
                        ["sc", "config", SERVICE_NAME, "start=", "demand"],
                        capture_output=True, text=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    messages.append("Служба lfsvc переведена в ручной запуск.")
                subprocess.run(
                    ["sc", "start", SERVICE_NAME],
                    capture_output=True, text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                messages.append("Служба lfsvc запущена.")
        except Exception as exc:  # noqa: BLE001
            ok = False
            messages.append(f"Не удалось исправить «{c.title}»: {exc}")

    # Перепроверка
    after = diagnose()
    if after.ok:
        messages.append("Геолокация проверена: всё в порядке.")
    elif ok:
        messages.append("Часть проблем всё ещё осталась — возможно, нужен "
                        "перезапуск или вмешательство политики домена.")
    return ok, messages


# --------------------------------------------------------------------------- #
#  Запуск дочернего процесса с повышением прав (UAC)
# --------------------------------------------------------------------------- #
def run_elevated_fix(result_file: Path) -> bool:
    """Запускает этот же exe/скрипт с флагом --fix --result=<file> через UAC.

    Возвращает True, если процесс UAC успешно запущен (пользователь нажал «Да»).
    """
    argv = _relaunch_argv(["--fix", f"--result={result_file}"])
    try:
        # ShellExecuteW with "runas" показывает запрос UAC
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", argv[0],
            " ".join(f'"{a}"' for a in argv[1:]) if len(argv) > 1 else None,
            None, 1,
        )
        # >32 — успех
        return int(rc) > 32
    except Exception:  # noqa: BLE001
        return False


def _relaunch_argv(extra: list[str]) -> list[str]:
    """Как перезапустить текущую программу (frozen exe или python main.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    return [sys.executable, "-m", "main", *extra]
