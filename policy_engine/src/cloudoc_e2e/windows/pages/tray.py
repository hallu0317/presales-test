"""ClouDoc 트레이 아이콘 조작.

트레이 아이콘 우클릭 → 컨텍스트 메뉴로 알림 관리·정책 보기·정책 새로고침 등을 연다.
승인권자가 웹에서 승인한 뒤, 신청자 에이전트에서 "알림 관리" 를 열어 확인하는
흐름의 진입점이다.

실측 구조(2026-09-15, VM / Windows 11)
------------------------------------
- ClouDoc 트레이 아이콘은 **숨김 영역(오버플로우)** 에 있다.
- 아이콘 이름은 **도메인 이름**(예: NETIDQA)이라 환경마다 다르다.
- 오버플로우 토글: Button '숨겨진 아이콘 표시 숨기기'
- 우클릭 메뉴(#32768) 항목(실측 AutomationId):
    알림 관리...(32789) · 정책 보기...(32788) · 정책 새로고침(32775) ·
    문서 반출 현황(32777) · 환경 설정...(32770) · 종료(57665)

주의
----
- 트레이 아이콘은 창 핸들이 없어 WM_CONTEXTMENU 가 안 통한다. UIA 요소에 대한
  우클릭(right_click_input)이 필요하다. 이 프로젝트에서 예외적으로 좌표성 입력을
  쓰는 유일한 지점이다(트레이 특성상 불가피).
- 아이콘 이름(도메인)은 settings.windows.tray.icon_name 으로 지정한다.
  비우면 오버플로우에서 알려진 시스템 아이콘을 제외한 것을 후보로 본다.
"""

from __future__ import annotations

import time
from pathlib import Path

from ...config import Settings
from ...core.errors import ElementNotFoundError, ElementStateError, PreconditionNotMet
from ..element import UiaElement
from ..uia_driver import UiaDriver
from .base import UiaPage
from .context_menu import ContextMenu
from ...core.logging_setup import get_logger

_log = get_logger("page.tray")


def _agent_tray_title() -> str:
    """에이전트 트레이 창(PlusDriveSystemTrayClass)의 제목 = 아이콘 이름(도메인). 못 찾으면 ''."""
    try:
        import win32gui
        hwnd = win32gui.FindWindow("PlusDriveSystemTrayClass", None)
        return (win32gui.GetWindowText(hwnd) or "").strip() if hwnd else ""
    except Exception:
        return ""


def plusdrive_running() -> bool | None:
    """에이전트 프로그램(PlusDrive.exe)이 돌고 있나 — tasklist 로(읽기만). 확인 못 하면 None."""
    import subprocess
    try:
        listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PlusDrive.exe", "/NH"], capture_output=True,
                                 text=True, errors="replace", timeout=15).stdout
    except Exception:
        return None
    return "plusdrive.exe" in (listing or "").lower()


def plusdrive_state() -> dict | None:
    """에이전트 프로그램(PlusDrive.exe)의 상태 — tasklist /V 로(읽기만). {'running', 'pid', 'status', 'title'}.
    status 는 '실행 중'/'응답 없음' 같은 화면 글자 그대로(멈춘 프로그램인지 가른다). 확인 못 하면 None."""
    import csv
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PlusDrive.exe", "/V", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, errors="replace", timeout=15).stdout
    except Exception:
        return None
    rows = [r for r in csv.reader((out or "").splitlines()) if r and "plusdrive.exe" in r[0].lower()]
    if not rows:
        return {"running": False}
    r = rows[0]   # 열 순서: 이미지 이름 · PID · 세션 이름 · 세션# · 메모리 · 상태 · 사용자 · CPU 시간 · 창 제목
    return {"running": True, "pid": r[1] if len(r) > 1 else "", "status": r[5] if len(r) > 5 else "",
            "title": r[8] if len(r) > 8 else "", "count": len(rows)}


#: ★ 11/30 Win10: 알림 영역 창(작업 표시줄 · 숨김 영역 '^' 창) — 이 안의 단추는 'NotifyItem' 표시 없이 이름(툴팁)만 있다
WIN10_TRAY_ROOTS = frozenset({"Shell_TrayWnd", "NotifyIconOverflowWindow"})
#: 숨김 영역('^') 펼침 단추 이름 — Win11 '숨겨진 아이콘 표시 숨기기' · Win10 '알림 펼침'(12/01 run.log 실측)
OVERFLOW_TOGGLE_NAMES = ("숨겨진 아이콘", "알림 펼침")
#: 작업 표시줄(Shell_TrayWnd) 안의 알림 영역 — 이 아래 단추만 트레이 아이콘(실행 중 프로그램 단추는 MSTaskSwWClass 아래라 빠짐)
WIN10_NOTIFY_AREAS = frozenset({"TrayNotifyWnd", "SysPager", "NotifyIconOverflowWindow"})
#: Win10 알림 영역 단추를 가리키는 내부 표시(실제 창 클래스 아님 — _walk_for_button 이 붙인다)
WIN10_TRAY_BUTTON = "<win10-tray-button>"


def _pywinauto_tray():
    """트레이 재귀 탐색용 pywinauto 지연 임포트."""
    from pywinauto import findwindows
    from pywinauto.controls.uiawrapper import UIAWrapper

    return findwindows, UIAWrapper


#: 오버플로우에 늘 있는 시스템 아이콘들(도메인 이름 미지정 시 후보에서 제외)
_SYSTEM_ICONS = (
    "숨겨진 아이콘", "Microsoft", "VMware", "Windows 보안", "하드웨어",
    "OneDrive", "트레이 입력", "네트워크", "볼륨", "시계", "바탕 화면", "업데이트",
)


def _window_texts(win: Any) -> list[str]:
    """창의 글자(Text 이름·버튼 이름·체크박스 이름) — Edit 값은 읽지 않는다(비밀번호 칸이 있다)."""
    out: list[str] = []
    for kind in ("Text", "Button", "CheckBox", "ComboBox", "ListItem"):
        try:
            for d in win.descendants(control_type=kind):
                t = (d.window_text() or "").strip()
                if t and t not in out:
                    out.append(t[:60])
        except Exception:
            continue
    return out[:40]


#: 에이전트 설정을 찾을 레지스트리 키 이름 조각(대소문자 무시) — 회사·제품 이름
_REG_HINTS = ("netid", "cloudoc", "plusdrive", "npagent")


def saved_server_values(limit: int = 80) -> list[str]:
    r"""레지스트리(HKCU·HKLM Software)의 에이전트 관련 키에서 서버·접속 정보를 모은다(읽기만, 10/21). '키\값이름 = 값' 목록.

    실측(10/21 호스트): PlusDrive 는 **도메인별로** 접속 서버를 저장한다 — Connections\NETIDQA\szServer=200.7,
    Connections\TEAMSERVER=200.5, Connections\NETID=192.168.1.100. 트레이 '서버 접속…'이 어느 도메인을 고르는지는
    아직 모른다 → IP·주소가 든 값 + **PlusDrive·Connections 바로 밑의 값 전부**(마지막 접속 같은 값 후보)를 남긴다.
    이름에 pass·pw 가 든 값은 읽지 않는다."""
    import re
    import winreg

    sep = "\\"
    pat = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|https?://)")
    found: list[str] = []

    def walk(root, path: str, depth: int) -> None:
        if len(found) >= limit or depth > 4:
            return
        try:
            key = winreg.OpenKey(root, path)
        except OSError:
            return
        keep_all = path.lower().endswith((sep + "plusdrive", sep + "connections"))
        with key:
            i = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                if "pass" in name.lower() or "pw" in name.lower():
                    continue
                if keep_all or (isinstance(val, str) and pat.search(val)):
                    found.append(f"{path}{sep}{name} = {str(val)[:120]}")
            j = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, j)
                except OSError:
                    break
                j += 1
                walk(root, f"{path}{sep}{sub}", depth + 1)

    for root, base in ((winreg.HKEY_CURRENT_USER, "Software"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE" + sep + "WOW6432Node")):
        try:
            top = winreg.OpenKey(root, base)
        except OSError:
            continue
        with top:
            k = 0
            while True:
                try:
                    name = winreg.EnumKey(top, k)
                except OSError:
                    break
                k += 1
                if any(h in name.lower() for h in _REG_HINTS):
                    walk(root, f"{base}{sep}{name}", 0)
    return found


def saved_site() -> dict:
    r"""에이전트가 '서버 접속…' 때 쓸 도메인 — HKCU\Software\NetID\PlusDrive\szSiteID 와 그 도메인의 서버(읽기만, 10/21).

    실측(10/21): PlusDrive 는 도메인별 서버를 Connections\<도메인>\szServer 에 두고, 지금 쓸 도메인을 szSiteID 에 둔다.
    200.7 에서 '종료' → '서버 접속…' 했더니 200.5 쪽으로 붙었다 — 웹 '윈도우 에이전트 실행'으로 붙어도 이 값은 그대로였던 것으로
    보인다(추정, 사용자: 로그인 창으로 200.7 에 다시 로그인한 뒤엔 같은 서버로 붙음)."""
    import winreg

    out: dict = {"site": "", "server": ""}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\NetID\PlusDrive") as k:
            out["site"] = str(winreg.QueryValueEx(k, "szSiteID")[0] or "")
        if out["site"]:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\NetID\PlusDrive\Connections\{out['site']}") as k:
                out["server"] = str(winreg.QueryValueEx(k, "szServer")[0] or "")
    except OSError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def known_domains() -> list[str]:
    r"""에이전트가 아는 도메인 — HKCU\Software\NetID\PlusDrive\Connections 밑 키 이름(읽기만, 10/21)."""
    import winreg

    out: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\NetID\PlusDrive\Connections") as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


#: 마지막으로 확인한 테스트 문서함의 도메인(드라이브 볼륨 이름) — 로그아웃 직전에 기억해 재로그인 때 비교(10/21).
#: pytest 실행 중엔 문서함 경로가 'W:\품질보증팀' 처럼 드라이브 문자로 바뀌어 있어 경로에서 도메인을 못 읽는다.
_LAST_DOMAIN: dict = {"domain": ""}


def expected_domain(settings) -> str:
    r"""설정의 문서함 도메인. 'NETIDQA\폴더' 면 앞부분, 'W:\폴더'(드라이브 문자)면 그 드라이브 볼륨 이름(붙어 있을 때)
    또는 로그아웃 직전에 기억한 값. 모르면 ''(그때는 도메인 비교를 건너뛴다)."""
    import re

    spec = str(settings.get("windows.app.explorer_path") or "").strip()
    head = re.split(r"[\\/]", spec)[0] if spec else ""
    if head and not re.fullmatch(r"[A-Za-z]:", head):
        return head
    if head:
        try:
            from ...drives import mounted_drives
            for d in mounted_drives():
                desc = d.describe()
                if desc.upper().startswith(head.upper()) and _volume(desc):
                    _LAST_DOMAIN["domain"] = _volume(desc)
                    return _volume(desc)
        except Exception:
            pass
    return _LAST_DOMAIN["domain"]


def server_host(text: str) -> str:
    """'https://192.168.200.5:8443/x' · '192.168.200.5' · '192.168.200.5:8000' → '192.168.200.5'(소문자). 없으면 ''."""
    from urllib.parse import urlsplit

    t = (text or "").strip()
    if not t:
        return ""
    try:
        return (urlsplit(t if "://" in t else "//" + t).hostname or "").lower()
    except ValueError:
        return ""


def same_server(a: str, b: str) -> bool | None:
    """두 서버 주소가 같은 곳인가. 하나라도 모르면 None. 이름·IP 가 섞이면 IP 로 풀어 비교(못 풀면 글자 비교)."""
    ha, hb = server_host(a), server_host(b)
    if not (ha and hb):
        return None
    if ha == hb:
        return True
    import socket

    try:
        return socket.gethostbyname(ha) == socket.gethostbyname(hb)
    except OSError:
        return False


def _volume(drive_desc: str) -> str:
    """'W:(NETIDQA)' → 'NETIDQA' (Drive.describe() 모양)."""
    return drive_desc.partition("(")[2].rstrip(")").strip()


def _foreground_info() -> dict:
    """지금 맨 앞 창 {title, class} — 커서가 막힐 때 누가 앞에 있었는지(진단)."""
    import win32gui
    h = win32gui.GetForegroundWindow()
    try:
        return {"title": win32gui.GetWindowText(h)[:60], "class": win32gui.GetClassName(h)}
    except Exception:
        return {"hwnd": h}


def _front_normal_window() -> str:
    """보이는 탐색기 창(일반 권한) 하나를 맨 앞으로 — 지금 맨 앞 창의 입력 스레드에 잠깐 붙어 올린다(키·마우스 안 씀). 결과 글자."""
    import ctypes

    import win32gui
    import win32process
    found: list[int] = []
    win32gui.EnumWindows(lambda h, _: (found.append(h) if win32gui.IsWindowVisible(h)
                                       and win32gui.GetClassName(h) == "CabinetWClass" else None) or True, None)
    if not found:
        return "탐색기 창 없음"
    h = found[0]
    fg = win32gui.GetForegroundWindow()
    fg_thread = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    me = ctypes.windll.kernel32.GetCurrentThreadId()
    try:
        if fg_thread and fg_thread != me:
            ctypes.windll.user32.AttachThreadInput(fg_thread, me, True)
        win32gui.BringWindowToTop(h)
        win32gui.SetForegroundWindow(h)
    except Exception as exc:
        return f"실패 {type(exc).__name__}"
    finally:
        if fg_thread and fg_thread != me:
            ctypes.windll.user32.AttachThreadInput(fg_thread, me, False)
    return "됨" if win32gui.GetForegroundWindow() == h else "안 됨"


class TrayPage(UiaPage):
    """트레이 아이콘 하나(=ClouDoc)에 대한 조작.

    root 는 데스크톱 스코프라 별도 창을 두지 않는다. 드라이버로 직접 찾는다.
    """

    locator_prefix = "tray"

    def __init__(self, driver: UiaDriver, settings: Settings):
        # 트레이는 특정 창에 매이지 않는다. root 는 쓰지 않으므로 driver window 를 넘긴다.
        super().__init__(driver, settings, driver.window_root or _DesktopRoot())

    # --- 오버플로우 --------------------------------------------------------
    def open_overflow(self) -> None:
        """숨김 아이콘 패널을 연다. 이미 열려 있으면 아무 일도 안 한다.
        ★ 11/10: '이름이 맞는 요소가 있나'로 열림을 봤더니 화면에 안 보이는 아이콘(UIA 에만 남은 것)도 걸렸다 → 그 자리에 **실제로 보이는**
        아이콘이 하나라도 있어야 열린 것으로 본다(_point_target)."""
        if any(self._point_target(i).get("ok") for i in self._find_icons()):
            return
        # ★ 12/01 Win10: 펼침 단추 이름이 '알림 펼침'(Win11 '숨겨진 아이콘 표시') — ClouDoc 아이콘이 숨김 영역에 있어 못 찾았다(run.log 기록)
        toggle = self._find_tray_button(lambda n, a, c: any(k in n for k in OVERFLOW_TOGGLE_NAMES))
        if toggle is None:
            self.log.debug("오버플로우 토글을 찾지 못했습니다(아이콘이 이미 보일 수 있음).")
            return
        toggle.invoke()
        from ...core.errors import TimeoutExpiredError
        try:
            self.driver.wait_for(
                lambda: self._find_icon() is not None,
                timeout=self.driver.timeouts.default,
                description="트레이 오버플로우 아이콘",
            )
        except TimeoutExpiredError:
            # ★ 12/03 200.5 173011: 로그아웃 뒤 130초 동안 매번 여기서 시간 초과 — 메뉴를 한 번도 못 읽어 '서버 접속…' 확인 실패.
            #   왜 못 찾는지(아이콘 이름이 바뀌었나·숨김 영역에 없나) 추측 말고, 찾던 이름과 실제로 보인 트레이 단추 이름을 남긴다(바뀔 때만)
            seen: list = []
            self._find_tray_button(lambda n, a, c: bool(n), collect=seen)
            names = sorted({(getattr(e, "name", "") or "")[:40] for e in seen})[:25]
            key = (self._icon_name(), tuple(names))
            if key != getattr(self, "_last_overflow_miss", None):
                self._last_overflow_miss = key
                self.log.warning("트레이 숨김 영역에서 아이콘 '%s' 를 못 찾음 — 보인 트레이 단추: %s", key[0], names)
            raise

    # --- 아이콘 ------------------------------------------------------------
    def _icon_name(self) -> str:
        """설정값이 있으면 그것, 없으면 실행 중인 에이전트에서 읽는다(10/12 — 서버마다 도메인 이름이 달라 200.7 'NETIDQA' 고정 금지).
        실측(10/12 probe_notification_window): 에이전트(PlusDrive.exe)의 숨은 창 'PlusDriveSystemTrayClass' 제목 = 트레이 아이콘 이름."""
        configured = str(self.settings.get("windows.tray.icon_name") or "").strip()
        if configured:
            return configured
        # ★ 12/07 200.5 131613: 에이전트가 꺼지면 그 창이 없어 이름이 '' 가 됐다 → Win10 은 이름 없이는 아이콘을 못 고른다
        #   ('NotifyItem' 표시가 Win11 에만) → 120초 넘게 헛되이 찾았다. 마지막으로 읽은 이름을 기억해 쓴다(다시 읽히면 그 값으로)
        live = _agent_tray_title()
        if live:
            TrayPage._last_icon_name = live
        return live or TrayPage._last_icon_name

    #: 마지막으로 읽은 아이콘 이름 — 에이전트가 꺼진 동안에도 찾을 수 있게(12/07)
    _last_icon_name: str = ""

    #: ClouDoc 트레이 메뉴에만 있는 항목(results/tray_menu.txt 9월 실측) — 이름이 같은 다른 아이콘(백업 등)과 가르는 기준.
    #: 로그아웃(서버 접속 끊김) 상태면 메뉴가 '서버 접속…·정책 보기…·프로그램 정보…' 셋뿐이다(10/14 실측) → 그것도 ClouDoc 이다
    MENU_MARKERS = ("알림 관리", "정책 보기", "정책 새로고침", "사용현황 대시보드", "서버 접속")

    #: 로그인(서버 접속) 상태에만 있는 메뉴 항목 — 로그아웃 판정에 쓴다
    LOGGED_IN_MARKERS = ("알림 관리", "정책 새로고침")
    #: 로그아웃 상태에만 있는 항목
    CONNECT_ITEM = "서버 접속"
    #: connect_server — 메뉴가 이만큼(초) 그대로면 사람을 부른다 · 바뀌고 있어도 이만큼(초)이면 부른다(11/02: 고정 45초 → 로그아웃 중에 부름)
    MENU_STALL = 45.0
    #: 열린 트레이 메뉴가 모두 다른 프로그램 것일 때 ClouDoc 아이콘이 다시 보이길 기다리는 상한·간격(초, 12/09)
    ICON_BACK_WAIT = 30.0
    ICON_BACK_POLL = 3.0
    MENU_CAP = 180.0

    def store_mounted(self) -> dict:
        """접속 판정 — **문서함 드라이브가 붙었나**(화면을 안 건드린다, 10/14).

        전엔 트레이 메뉴를 열어 항목으로 판정했는데, 로그인 직후엔 'NETID 서비스가 실행되었습니다' 알림이 트레이에
        떠 있어 메뉴 열기와 서로 방해했다(사용자 목격: 서버 접속만 계속 눌림). 테스트에 정작 필요한 건 문서함이
        붙는 것이므로 그걸로 본다. 설정의 windows.app.explorer_path 가 가리키는 볼륨을 찾는다."""
        from ...drives import mounted_drives, resolve_path

        spec = str(self.settings.get("windows.app.explorer_path") or "").strip()
        out: dict = {"spec": spec, "drives": [d.describe() for d in mounted_drives()]}
        if not spec:
            out["connected"] = None
            out["reason"] = "windows.app.explorer_path 가 비어 있어 문서함을 못 가린다"
            return out
        try:
            path = resolve_path(spec)
            out["path"] = path
            out["connected"] = bool(path) and Path(path).exists()
        except Exception as exc:   # DocumentStoreUnavailable 등 = 아직 안 붙음
            out["connected"] = False
            out["reason"] = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        return out

    def login_state(self) -> dict:
        """에이전트가 서버에 접속돼 있나(읽기만 — 메뉴를 열고 항목만 보고 닫는다).
        {'connected': bool, 'items': [...]}. 메뉴를 못 열면 connected=None.
        ★ 메뉴를 여는 확인이다 — 반복 확인에는 store_mounted() 를 쓴다(알림창과 안 부딪히게)."""
        try:
            menu = self.open_context_menu()
        except PreconditionNotMet:   # 에이전트가 두 개 — 상태를 모른다고 넘기지 않는다(12/09)
            raise
        except Exception as exc:
            self.log.warning("트레이 메뉴를 못 열어 접속 상태를 모름: %s", exc)
            return {"connected": None, "error": f"{type(exc).__name__}: {exc}"}
        try:
            items = menu.item_names()
        finally:
            try:
                menu.close()
            except Exception as exc:
                self.log.warning("트레이 메뉴 닫기 실패: %s", exc)
        joined = " ".join(items)
        return {"connected": any(m in joined for m in self.LOGGED_IN_MARKERS), "items": items}

    def _find_icons(self) -> list[UiaElement]:
        """이름(도메인)이 들어간 알림 아이콘 전부 — 200.5 VM 은 'NETID' 라 같은 회사 백업 아이콘도 걸린다(10/14)."""
        name = self._icon_name()
        if name:
            pred = lambda n, a, c: name.lower() in n.lower() and ("NotifyItem" in a or c == WIN10_TRAY_BUTTON)   # noqa: E731 · 11/30 Win10
        else:
            pred = lambda n, a, c: "NotifyItem" in a and n and not any(s in n for s in _SYSTEM_ICONS)   # noqa: E731
        found: list[UiaElement] = []
        self._find_tray_button(pred, collect=found)
        return found

    def _find_icon(self) -> UiaElement | None:
        """ClouDoc 트레이 아이콘을 찾는다.

        ★ 드라이버 로케이터(scope:desktop)는 최상위만 훑어 트레이 버튼(창 안쪽 깊이)을
          못 잡는다(실측: 0개). 그래서 트레이·오버플로우 창을 루트로 재귀 탐색한다.

        이름(도메인)이 지정돼 있으면 그 이름으로, 아니면 시스템 아이콘을 제외한
        알림 아이콘 중 하나를 고른다.
        """
        name = self._icon_name()
        if name:
            # ★ 11/30 Win10: 트레이 단추에 'NotifyItem' 표시가 없다(Win11 XAML 트레이에만) — Win10 트레이 창 안 단추는 이름으로만 고른다
            return self._find_tray_button(
                lambda n, a, c: name.lower() in n.lower() and ("NotifyItem" in a or c == WIN10_TRAY_BUTTON)
            )
        return self._find_tray_button(
            lambda n, a, c: "NotifyItem" in a and n and not any(s in n for s in _SYSTEM_ICONS)
        )

    def _find_tray_button(self, predicate, collect: list | None = None) -> UiaElement | None:
        """트레이·오버플로우 창을 재귀로 훑어 조건에 맞는 버튼을 찾는다.

        predicate(name, automation_id, class_name) -> bool.
        probe_tray_menu.py 에서 검증된 방식과 같다.
        """
        findwindows, UIAWrapper = _pywinauto_tray()
        try:
            roots = findwindows.find_elements(backend="uia", top_level_only=True)
        except Exception:
            return None

        for info in roots:
            cls = getattr(info, "class_name", "") or ""
            nm = getattr(info, "name", "") or ""
            if not any(k in (cls + nm) for k in ("Tray", "Overflow", "XamlIsland", "트레이", "표시줄")):
                continue
            try:
                hit = self._walk_for_button(UIAWrapper(info), predicate, collect)
            except Exception:
                hit = None
            if hit is not None and collect is None:
                return hit
        return collect[0] if collect else None

    def _walk_for_button(self, wrapper, predicate, collect: list | None = None, win10_root: bool | None = None) -> UiaElement | None:
        try:
            info = wrapper.element_info
            n = getattr(info, "name", "") or ""
            a = getattr(info, "automation_id", "") or ""
            c = getattr(info, "class_name", "") or ""
            t = getattr(info, "control_type", "") or ""
            if win10_root is None:   # 맨 위 창 — Win10 숨김 영역 창이면 그 안 전부가 알림 영역(11/30)
                win10_root = c == "NotifyIconOverflowWindow"
            if c in WIN10_NOTIFY_AREAS:   # 작업 표시줄 안에선 알림 영역(TrayNotifyWnd) 아래만 — 실행 중인 프로그램 단추는 빼려고
                win10_root = True
            if t == "Button" and win10_root and not ("SystemTray" in c or "NotifyItem" in a or "SystemTrayIcon" in a):
                c = WIN10_TRAY_BUTTON   # Win10 알림 영역 단추(표시 없음) — 이름으로 고른다(_find_icon)
            if t == "Button" and ("SystemTray" in c or "NotifyItem" in a or "SystemTrayIcon" in a or c == WIN10_TRAY_BUTTON):
                if predicate(n, a, c):
                    if collect is None:
                        return UiaElement(wrapper)
                    collect.append(UiaElement(wrapper))
        except Exception as exc:
            _log.debug("트레이 요소 정보 읽기 실패: %s", exc)
        try:
            for child in wrapper.children():
                hit = self._walk_for_button(child, predicate, collect, win10_root)
                if hit is not None and collect is None:
                    return hit
        except Exception as exc:
            _log.debug("트레이 하위 요소 읽기 실패: %s", exc)
        return None

    def _require_icon(self) -> UiaElement:
        icon = self._find_icon()
        if icon is None:
            # ★ 11/30 Win10 VM: 못 찾을 때 트레이·숨김 영역에 보이는 단추를 남긴다 — 다음엔 이걸 보고 고친다(측정)
            try:
                seen: list = []
                self._find_tray_button(lambda n, a, c: True, collect=seen)
                _log.warning("트레이 아이콘 못 찾음 — 찾는 이름 %r · 보이는 트레이 단추 %s", self._icon_name(),
                             [(e.name, getattr(e.element_info, "automation_id", ""), getattr(e.element_info, "class_name", ""))
                              for e in seen][:30])
            except Exception as exc:   # noqa: BLE001
                _log.warning("트레이 단추 목록 못 읽음: %s", exc)
            raise ElementNotFoundError(
                "ClouDoc 트레이 아이콘을 찾지 못했습니다. "
                "숨김 영역(^)에 있는지, windows.tray.icon_name 이 맞는지 확인하세요.",
                self.driver.timeouts.default,
            )
        return icon

    # --- 컨텍스트 메뉴 -----------------------------------------------------
    #: Windows 알림(토스트) 창 — 10/22 실측: 재접속 직후 '서비스가 실행되었습니다' 알림이 떠 있는 동안 트레이 우클릭을 하면
    #: **알림의 메뉴**('…모든 알림 끄기'·'알림 설정으로 이동')가 열렸다(probe_agent_settings_effect). 닫고(없으면 기다림) 연다.
    TOAST_CLASS, TOAST_TITLE = "Windows.UI.Core.CoreWindow", "새 알림"

    def _toasts(self) -> list:
        from pywinauto import Desktop
        out = []
        try:
            for w in Desktop(backend="uia").windows(class_name=self.TOAST_CLASS):
                if w.is_visible() and (w.window_text() or "").startswith(self.TOAST_TITLE):
                    out.append(w)
        except Exception:
            pass
        return out

    #: 누를 버튼 — 이름이 이것으로 **시작**하는 것만(사용자 제안 10/22: 기다리지 말고 닫기). ★ '모든 알림 끄기' 같은 건
    #: Windows 알림 설정을 바꾸므로 절대 누르지 않는다 — '끄기'·'설정'이 든 이름은 걸러 낸다.
    #: 10/22 실측: 알림 버튼은 '이 알림의 설정'·'이 알림 해제' — '이 알림 해제'가 닫기다
    TOAST_CLOSE = ("이 알림 해제", "닫기", "Dismiss", "Close")

    def _close_toast(self, w) -> str:
        names = []
        try:
            for b in w.descendants(control_type="Button"):
                name = (b.window_text() or "").strip()
                names.append(name)
                if name.startswith(self.TOAST_CLOSE) and "끄기" not in name and "설정" not in name:   # '이 알림의 설정' 제외
                    b.invoke()
                    return f"눌렀음 '{name}'"
        except Exception as exc:
            return f"닫기 실패 {type(exc).__name__}: {exc}"
        return f"닫기 버튼 없음 — 버튼 {names}"

    def wait_toasts_gone(self, timeout: float = 15.0) -> bool:
        """떠 있는 Windows 알림을 [닫기] 버튼으로 닫고(없으면 사라질 때까지 기다림) 없어졌는지. 안 없어지면 경고만(부수 확인)."""
        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until
        toasts = self._toasts()
        if not toasts:
            return True
        for w in toasts:
            self.log.info("Windows 알림 '%s' — %s", (w.window_text() or "")[:40], self._close_toast(w))
        self.log.info("Windows 알림이 없어질 때까지 봅니다(최대 %.0f초).", timeout)
        try:
            wait_until(lambda: not self._toasts() or None, timeout=timeout, poll=0.3, description="Windows 알림 사라짐")
            return True
        except TimeoutExpiredError:
            self.log.warning("Windows 알림이 %.0f초 동안 안 사라짐 — 트레이 메뉴 대신 알림 메뉴가 열릴 수 있음.", timeout)
            return False

    #: ClouDoc 자체 알림 창(오른쪽 아래 '보안 정책이 변경되었습니다…') — 10/27 실측(test_revoke_modify_e2e 13:52·14:51):
    #: 이름 없는 최상위 창, 클래스 'Afx:…'(MFC), UIA·win32 로 글자가 안 읽힘(화면엔 보임). 이 창이 떠 있는 동안 트레이 우클릭
    #: 메뉴가 **안 열렸다**(두 번 다 뜬 직후부터 '컨텍스트 메뉴 대기 시간 초과'). 몇 분씩 안 사라진다(13:52 → 13:57 에도 떠 있음).
    AGENT_BALLOON_CLASS = "Afx:"

    @staticmethod
    def agent_balloons() -> list[int]:
        """떠 있는 ClouDoc 알림 창 핸들 — 보이는 최상위 창 중 클래스 'Afx:'·제목 없음·화면 오른쪽 아래 절반에 있는 것."""
        import win32api
        import win32gui
        sw, sh = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
        out: list[int] = []

        def cb(h, _):
            try:
                if (win32gui.IsWindowVisible(h) and win32gui.GetClassName(h).startswith(TrayPage.AGENT_BALLOON_CLASS)
                        and not win32gui.GetWindowText(h)):
                    left, top, right, bottom = win32gui.GetWindowRect(h)
                    if right - left > 50 and bottom - top > 30 and left > sw / 2 and top > sh / 2:
                        out.append(h)
            except Exception:
                pass
            return True
        win32gui.EnumWindows(cb, None)
        return out

    def wait_agent_balloon_gone(self, timeout: float = 8.0) -> dict:
        """ClouDoc 알림 창이 떠 있으면 사라지길 잠깐(timeout) 보고, 그래도 있으면 **숨긴다**(ShowWindow SW_HIDE — 창을 없애지 않음,
        누르면 정책 보기가 열리므로 누르지 않는다). {seen, hidden, gone}."""
        import win32con
        import win32gui

        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until
        seen = self.agent_balloons()
        if not seen:
            return {"seen": 0}
        try:
            wait_until(lambda: not self.agent_balloons() or None, timeout=timeout, poll=0.3, description="ClouDoc 알림 창 사라짐")
            return {"seen": len(seen), "gone": True}
        except TimeoutExpiredError:
            pass
        for h in self.agent_balloons():
            win32gui.ShowWindow(h, win32con.SW_HIDE)
        left = self.agent_balloons()
        self.log.info("ClouDoc 알림 창 %d개가 %.0f초 동안 안 사라져 숨겼습니다(남음 %d) — 떠 있으면 트레이 메뉴가 안 열린다.",
                      len(seen), timeout, len(left))
        return {"seen": len(seen), "hidden": True, "gone": not left}

    #: 마지막으로 ClouDoc 메뉴가 열린 아이콘(이름·아이디) — 다음엔 이것부터 본다
    _last_good: tuple = ()

    @staticmethod
    def _icon_key(icon: UiaElement) -> tuple:
        try:
            info = icon.raw.element_info
            return (info.name or "", info.automation_id or "")
        except Exception:
            return ()

    def _point_target(self, icon: UiaElement) -> dict:
        """누르기 전 확인 — 아이콘 사각형이 멈췄고(숨김 영역 열리는 중이 아님), 그 가운데 점에 실제로 있는 요소가 **이 아이콘**인가.
        {'ok': bool, 'why': str, 'rect', 'at': {name, aid}}. 읽기만(누르지 않음)."""
        from ..settle import wait_stable

        def rect():
            r = icon.raw.rectangle()
            return (r.left, r.top, r.right, r.bottom)
        try:
            wait_stable(rect, 1.5, poll=0.1, description="트레이 아이콘 자리")
            left, top, right, bottom = rect()
        except Exception as exc:
            return {"ok": False, "why": f"사각형 못 읽음 {type(exc).__name__}"}
        if right - left <= 0 or bottom - top <= 0:
            return {"ok": False, "why": "화면에 안 보이는 아이콘(크기 0)", "rect": (left, top, right, bottom)}
        x, y = (left + right) // 2, (top + bottom) // 2
        want = self._icon_key(icon)
        try:
            from pywinauto.uia_defines import IUIA
            ia = IUIA()
            el = ia.iuia.ElementFromPoint(ia.UIA_dll.tagPOINT(x, y))
            at = (el.CurrentName or "", el.CurrentAutomationId or "")
            ok = at == want
            walker = ia.iuia.RawViewWalker
            cur = el
            for _ in range(3):   # 점에 잡힌 게 아이콘 안쪽 그림이면 위로 올라가며 본다
                if ok:
                    break
                cur = walker.GetParentElement(cur)
                if cur is None:
                    break
                ok = (cur.CurrentName or "", cur.CurrentAutomationId or "") == want
        except Exception as exc:
            return {"ok": False, "why": f"그 자리 요소 못 읽음 {type(exc).__name__}", "rect": (left, top, right, bottom)}
        return {"ok": ok, "rect": (left, top, right, bottom), "at": {"name": at[0][:60], "aid": at[1][:60]},
                **({} if ok else {"why": f"그 자리에 다른 요소 '{at[0][:40]}'({at[1][:30]})가 있음"})}

    def open_context_menu(self, _again: bool = True) -> ContextMenu:
        """아이콘을 우클릭해 컨텍스트 메뉴를 연다.

        트레이 아이콘은 창 핸들이 없어 UIA 요소 우클릭을 쓴다(불가피).
        후보가 **모두** '그 자리에 다른 요소'로 빠지면(숨김 영역 모양이 그새 바뀜) 숨김 영역을 다시 열고 한 번만 더 본다.
        """
        try:
            return self._open_context_menu()
        except ElementNotFoundError as exc:
            if _again and "skipped" in str(exc) and "'menu'" not in str(exc) and "'error'" not in str(exc):
                self.log.warning("트레이 아이콘 후보가 모두 자리 확인에서 빠짐 — 숨김 영역을 다시 열고 한 번 더")
                return self.open_context_menu(_again=False)
            if _again and "'menu'" in str(exc):
                # ★ 12/09 142642: 다시 접속한 직후 ClouDoc 아이콘이 잠깐 안 보여 **같은 이름의 백업 프로그램 아이콘 하나만** 잡혔고,
                #   하나뿐이라 메뉴를 확인 없이 받아 '환경 설정'을 못 찾음(설정 되돌리기 실패). → 열린 메뉴가 모두 다른 프로그램 것이면
                #   ClouDoc 아이콘이 다시 나타날 때까지 몇 초 간격으로 다시 본다(상한 ICON_BACK_WAIT).
                from ...core.errors import TimeoutExpiredError
                from ...core.waits import wait_until
                self.log.warning("트레이 메뉴가 ClouDoc 것이 아님 — ClouDoc 아이콘이 다시 보이길 최대 %.0f초 기다립니다: %s",
                                 self.ICON_BACK_WAIT, str(exc)[:200])
                try:
                    return wait_until(self._open_context_menu, timeout=self.ICON_BACK_WAIT, poll=self.ICON_BACK_POLL,
                                      description="ClouDoc 트레이 아이콘(메뉴)")
                except TimeoutExpiredError:
                    raise exc from None
            raise

    def _menu_state(self, names: list[str]) -> str:
        """트레이 메뉴 항목으로 본 접속 상태 — 'in'(로그인 메뉴) · 'out'(서버 접속…만) · ''(모름)."""
        if any(m in n for n in names for m in self.LOGGED_IN_MARKERS):
            return "in"
        if any(self.CONNECT_ITEM in n for n in names):
            return "out"
        return ""

    def _right_click_icon(self, icon: UiaElement, label: str, seen: list[dict]) -> ContextMenu | None:
        """아이콘 하나를 확인하고 우클릭해 메뉴를 연다. 못 열면 seen 에 이유를 남기고 None."""
        # ★ 11/10 사용자 캡처: 트레이 우클릭이 **코파일럿** 아이콘을 눌렀다. 이름이 'NETIDQA'인 아이콘이 매번 2개 잡혀(하나는 같은 회사
        #   백업 프로그램) 첫 번째를 누른 뒤 두 번째로 넘어갔는데, 첫 번째의 화면 사각형이 코파일럿 자리를 가리켰다(숨김 영역에 안 보이는
        #   아이콘으로 보임). → ① 사각형이 멈출 때까지 기다리고 ② 그 가운데 점에 **실제로 있는 요소**의 이름·아이디가 이 아이콘과 같을
        #   때만 누른다. 다르면 누르지 않고 다음 후보(무엇이 있었는지 남김).
        target = self._point_target(icon)
        if not target.get("ok"):
            seen.append({"icon": label, "skipped": target})
            self.log.info("트레이 아이콘 '%s' 은 누르지 않음 — %s", label, target.get("why"))
            return None
        try:
            icon.raw.right_click_input()
        except Exception as exc:
            if "SetCursorPos" not in str(exc):
                seen.append({"icon": label, "error": str(exc)[:80]})
                return None
            # ★ 11/03: 관리자 권한 창(리뉴얼 콘솔 등)이 맨 앞이면 Windows 가 일반 권한의 커서 이동을 막는다(09:06~09:13 만 실패,
            #   그 뒤 14번 성공). 그때 맨 앞 창을 남기고, 우리 탐색기 창을 맨 앞으로 가져온 뒤 한 번 더(키·마우스 안 씀)
            fg = _foreground_info()
            moved = _front_normal_window()
            self.log.warning("트레이 우클릭 커서 막힘 — 맨 앞 창 %s · 탐색기를 앞으로 %s 뒤 다시", fg, moved)
            try:
                icon.raw.right_click_input()
            except Exception as exc2:
                seen.append({"icon": label, "error": str(exc2)[:80], "foreground": fg, "fronted": moved})
                return None
        return ContextMenu.wait_open(self.driver, self.settings)   # 스스로 기다린다(고정 0.3초 뺌, 10/14)

    def _close_other_menu(self, menu: ContextMenu) -> None:
        try:
            menu.close()   # 닫힐 때까지 기다린다(ContextMenu._wait_closed) — 고정 0.3초 뺌(10/14)
        except Exception as exc:
            self.log.warning("다른 트레이 아이콘 메뉴 닫기 실패: %s", exc)
        # ★ 12/02 200.5 Win10 164858: 다른 아이콘(같은 이름의 백업 프로그램) 메뉴를 닫으면 **숨김 영역(^)도 같이 닫혀** 다음 아이콘
        #   자리에 '다른 요소 ''가 있음'으로 빠졌다 → 숨김 영역을 다시 연다(다음 후보 사각형이 그 영역 안이라)
        try:
            self.open_overflow()
        except Exception as exc:   # noqa: BLE001 - 숨김 영역이 없는 PC(아이콘이 작업 표시줄에 바로 있음)면 그대로
            self.log.info("다른 아이콘 메뉴를 닫은 뒤 숨김 영역 다시 열기 실패(그대로 다음 후보): %s", exc)

    def _open_context_menu(self) -> ContextMenu:
        self.wait_toasts_gone()
        self.wait_agent_balloon_gone()
        self.open_overflow()
        icons = self._find_icons()
        if not icons:
            self._require_icon()   # 못 찾음 — 기존 안내로 실패
        # 지난번에 ClouDoc 메뉴가 열린 아이콘부터(이름이 같은 백업 아이콘을 매번 먼저 누르지 않게)
        icons.sort(key=lambda i: 0 if self._icon_key(i) == TrayPage._last_good else 1)
        seen: list[dict] = []
        # ★ 12/08~09 200.5 밤 실행 세 번: 'NETID' 아이콘 3개 중 **로그아웃 메뉴**('서버 접속…·정책 보기…·프로그램 정보…')가 열리는
        #   아이콘을 매번 골랐다(문서함 W: 는 붙어 있었음 — 로그인된 에이전트가 따로 있었다). '서버 접속'도 ClouDoc 표시라 거기서
        #   멈췄기 때문 → 로그아웃 메뉴면 남은 아이콘도 열어 본다. 로그인 메뉴 아이콘이 또 있으면 **에이전트가 두 개** — 멈춘다.
        logged_out: tuple | None = None   # (icon, label, names)
        for idx, icon in enumerate(icons):
            try:
                label = icon.raw.window_text()
            except Exception:
                label = "?"
            menu = self._right_click_icon(icon, label, seen)
            if menu is None:
                continue
            names = menu.item_names()
            # 하나뿐이어도 ClouDoc 메뉴인지 본다(12/09 — 백업 프로그램 아이콘 하나만 잡힌 때가 있었다)
            if any(m in n for n in names for m in self.MENU_MARKERS):
                state = self._menu_state(names)
                if state == "in" and logged_out is not None:
                    self._close_other_menu(menu)
                    msg = (f"에이전트가 두 개 떠 있음 — 트레이 아이콘 '{label}' 은 로그인 메뉴({names[:4]}), "
                           f"'{logged_out[1]}' 은 로그아웃 메뉴({logged_out[2][:4]}). "
                           "작업 관리자에서 PlusDrive.exe 가 하나만 남게 정리한 뒤 다시 실행하세요")
                    self.log.error(msg)
                    raise PreconditionNotMet(msg)
                if state == "out" and len(icons) > 1 and idx < len(icons) - 1 and logged_out is None:
                    self.log.info("트레이 아이콘 '%s' 은 로그아웃 메뉴 — 남은 아이콘 %d개도 열어 봅니다(에이전트가 둘인지).",
                                  label, len(icons) - idx - 1)
                    logged_out = (icon, label, names)
                    self._close_other_menu(menu)
                    continue
                if len(icons) > 1:
                    self.log.info("트레이 아이콘 %d개 중 ClouDoc 메뉴인 '%s' 를 골랐습니다.", len(icons), label)
                TrayPage._last_good = self._icon_key(icon)
                return menu
            seen.append({"icon": label, "menu": names[:6]})
            self._close_other_menu(menu)
        if logged_out is not None:
            # 다른 아이콘은 ClouDoc 이 아니었다 — 정말 로그아웃 상태. 그 아이콘 메뉴를 다시 연다
            icon, label, _names = logged_out
            menu = self._right_click_icon(icon, label, seen)
            if menu is not None:
                self.log.info("트레이 아이콘 %d개 중 ClouDoc 메뉴(로그아웃)인 '%s' 를 골랐습니다.", len(icons), label)
                TrayPage._last_good = self._icon_key(icon)
                return menu
        raise ElementNotFoundError(
            f"이름이 맞는 트레이 아이콘 {len(icons)}개 중 ClouDoc 메뉴('알림 관리'·'정책 보기')가 있는 것이 없습니다: {seen}",
            self.driver.timeouts.default,
        )

    @staticmethod
    def relogin_failure(back: dict) -> str:
        """connect_server 가 못 붙였을 때 테스트 실패 메시지 — **이유부터**(10/28 사용자: 결과 화면에서 앞부분만 보여
        기록 전체를 붙이면 이유가 맨 끝에 묻혔다). 기록 전체는 결과 파일(relogin)에 따로 남긴다."""
        why = (back or {}).get("reason") or "이유를 못 남김(결과 파일 relogin 기록을 보세요)"
        return f"에이전트 다시 로그인 안 됨 — {why} · 사람이 로그인해 주세요(다음 테스트가 깨져요)"

    def stuck_snapshot(self, why: str) -> dict:
        """에이전트가 '서버 접속…' 메뉴로 안 돌아올 때 **상태를 한 번 남긴다**(진단 12/17 — 12/16 팀원 PC: 랜섬웨어 차단을 풀고
        '종료'한 뒤 아이콘이 남은 채 메뉴가 '헬프센터·프로그램 정보·종료'뿐이라 다시 로그인을 못 했다. 프로그램이 안 끝난 건지
        멈춘 건지 갈릴 근거가 없었다). 읽기만 한다 — 아무것도 누르지 않는다."""
        from ...drives import describe_mounted
        snap: dict = {"why": why, "process": plusdrive_state(), "mounted": describe_mounted()}
        try:
            snap["login_window"] = self.driver.find_optional("agent_login.window", timeout=0.5) is not None
        except Exception as exc:   # noqa: BLE001 - 진단이 본 흐름을 깨지 않게
            snap["login_window"] = f"{type(exc).__name__}"
        try:
            snap["windows"] = self.driver.dump_desktop_windows().splitlines()[:15]
        except Exception as exc:   # noqa: BLE001
            snap["windows"] = [f"{type(exc).__name__}"]
        self.log.warning("[에이전트 멈춤 진단] %s · 프로그램 %s · 로그인 창 %s · 드라이브 %s", why, snap["process"],
                         snap["login_window"], snap["mounted"])
        return snap

    def connect_server(self, *, timeout: float = 90.0, also=None) -> dict:
        """끊긴 에이전트를 다시 접속(_connect_server) → 접속했으면 **로그인 뒤 뜨는 '백업 대상 보안디스크가 존재하지 않습니다'**
        안내를 기다렸다가 닫는다(11/19 사용자: 껐다 켜는 테스트마다 떠 있는 채 남음 — 닫기가 테스트 뒷정리에만 있었다).
        다른 안내(서비스 실행 안내 등)는 테스트가 보는 대상이라 안 닫는다(agent_popups.close_after_login_noise)."""
        # also: 다시 접속하는 동안 같이 볼 것(부를 때마다 한 번 봄 — 12/09 서비스 실행 안내). 접속 대기·백업 안내 대기 안에서 부른다
        self._also_watch = also
        try:
            back = self._connect_server(timeout=timeout)
        finally:
            self._also_watch = None
        if back.get("connected") and not str(back.get("reason") or "").startswith("이미 접속"):
            try:
                from ..agent_popups import close_after_login_noise
                closed = close_after_login_noise("다시 로그인 뒤", also=also)
                if closed:
                    back = {**back, "closed_notices": closed}
            except Exception as exc:   # noqa: BLE001 - 닫기 실패가 로그인 결과를 바꾸지 않게
                back = {**back, "closed_notices_error": f"{type(exc).__name__}: {exc}"[:120]}
        return back

    def _connect_server(self, *, timeout: float = 90.0) -> dict:
        """끊긴 에이전트를 **직전 계정 그대로** 다시 접속시킨다(10/14). 트레이 '서버 접속…' → 로그인 창 → [로그인].

        ★ 비밀번호를 다루지 않는다(CLAUDE.md) — 아무것도 입력하지 않고 이미 채워진 채로 버튼만 누른다.
        비밀번호 칸은 WPF PasswordBox 라 UIA 로 값이 안 보인다(길이 0) → '채워졌나'로 판정할 수 없다.
        그래서 **아이디가 있고 '암호 저장'이 켜져 있을 때만** 누르고, 접속 여부는 트레이 메뉴로 판정한다.
        게스트 로그인이 켜져 있으면 다른 계정이 되므로 누르지 않는다.

        Returns: {'connected': bool|None, 'reason': …} — 사람 손이 필요하면 reason 에 적는다."""
        already = self.store_mounted()   # 화면을 안 건드리는 확인부터
        if already.get("connected"):
            return {"connected": True, "reason": "이미 접속돼 있음(문서함 붙어 있음)", **already}
        from .. import agent_popups
        tf = agent_popups.two_factor_windows()
        if tf:   # 12/04: 2단계 인증 창이 떠 있으면 아무것도 누르지 않고 사람에게(앞 단계가 이미 본 경우 다시 기다리지 않게)
            reason = agent_popups.two_factor_reason(tf)
            self.log.error("%s", reason)
            return {"connected": None, "two_factor": tf, "reason": reason}
        if self._find_icon() is None:   # ★ 11/04: 프로그램이 꺼져 있으면(종료 뒤 아이콘 없음) 먼저 다시 띄운다
            # ★ 11/05 174215 전체 실행: '종료' 뒤 다시 뜬 에이전트는 트레이 아이콘 없이 **로그인 창**(MainLoginUI)만 띄워 두었다 —
            #   아이콘만 찾다가 사람을 불렀고(저녁이라 아무도 없음) 문서함이 안 붙어 뒤 196개가 다 실패했다.
            #   로그인 창이 떠 있으면 그 창에서 바로 [로그인](채워진 값 그대로 — '서버 접속…'으로 연 창과 같은 규칙)
            win = self.driver.find_optional("agent_login.window", timeout=3.0)
            if win is not None:
                return self._login_in_window(win, timeout, {"via": "아이콘 없이 떠 있던 로그인 창"})
            relaunched = self.relaunch_agent()
            if relaunched.get("two_factor"):   # 12/04: 사람에게 — 로그인 창을 더 찾지 않는다
                return {"connected": None, "relaunch": relaunched, "two_factor": relaunched["two_factor"],
                        "reason": relaunched.get("reason")}
            if not relaunched.get("icon"):
                win = self.driver.find_optional("agent_login.window", timeout=10.0)
                if win is not None:
                    return self._login_in_window(win, timeout, {"via": "다시 띄운 에이전트의 로그인 창", "relaunch": relaunched})
                return {"connected": False, "relaunch": relaunched,
                        "reason": f"에이전트가 꺼져 있어 다시 띄웠지만 트레이 아이콘·로그인 창이 안 보임 — 사람이 실행해 주세요: {relaunched}"}
            if self.store_mounted().get("connected"):
                return {"connected": True, "reason": "에이전트를 다시 띄우니 자동으로 접속됨", "relaunch": relaunched}
        # 메뉴를 읽어 접속 여부를 판단하고, 거기서 바로 '서버 접속…' 을 실행한다(상태 확인용으로 따로 열지 않는다 — 10/14).
        # ★ 10/21 실측: '종료' 직후엔 문서함은 떨어졌는데 메뉴가 **잠깐 로그인 상태 메뉴 그대로**였다('서버 접속…' 없음) →
        #   그걸 보고 '이미 접속'으로 끝내 로그인을 안 눌렀다. 사용자 확인: 조금 뒤 메뉴에 '서버 접속…'이 생기고, 누르면
        #   직전 계정이 채워진 로그인 창이 뜬다. 그래서 문서함이 안 붙어 있는데 메뉴가 로그인 상태면 메뉴를 몇 초 간격으로
        #   다시 열어 '서버 접속…'이 나올 때까지 본다(그사이 문서함이 다시 붙으면 그걸로 끝).
        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until

        tries: list[list[str]] = []
        state: dict = {}
        # ★ 11/02 134006 전체 실행: '종료' 뒤 로그아웃이 아직 끝나지 않았는데 45초 고정 한도로 사람을 불렀다(사용자 목격).
        #   → 고정 한도 대신 **메뉴가 바뀌는 동안은 기다린다**: 메뉴 항목(또는 '못 엶')이 MENU_STALL 초 동안 그대로일 때만,
        #   또는 MENU_CAP 초가 다 됐을 때만 사람을 부른다. 메뉴가 바뀔 때마다 무엇으로 바뀌었는지 남긴다(다음 판단 근거).
        t0 = time.monotonic()
        seen: dict = {"sig": None, "at": t0}
        changes: list[dict] = []

        def menu_ready():
            """메뉴를 열어 '서버 접속…'이 있으면 열린 채로 True. 없으면 닫고, 그사이 문서함이 붙었으면 'mounted'.
            메뉴가 MENU_STALL 초 동안 그대로면 'stall'."""
            try:
                m = self.open_context_menu()
                names = m.item_names()
            except PreconditionNotMet:   # 에이전트가 두 개(12/09) — 상태로 세지 않고 멈춘다
                raise
            except Exception as exc:   # 로그아웃 중엔 트레이 메뉴가 잠깐 안 열릴 수 있다 — 그것도 한 상태로 센다
                m, names = None, [f"(메뉴 못 엶: {type(exc).__name__})"]
            tries.append(names)
            now = time.monotonic()
            if tuple(names) != seen["sig"]:
                seen.update(sig=tuple(names), at=now)
                changes.append({"s": round(now - t0, 1), "items": names[:8]})
                self.log.info("트레이 메뉴(%.0f초): %s", now - t0, names[:8])
            if m is not None and any(self.CONNECT_ITEM in n for n in names):
                state.update(menu=m, items=names)
                return True
            if m is not None:
                m.close()
            if self.store_mounted().get("connected"):
                state.update(items=names)
                return "mounted"
            # ★ 11/09 211028 전체 실행: '종료' 뒤 메뉴가 3분 가까이 **아예 안 열렸다**가 '서버 접속…'으로 바뀌었다 —
            #   '못 엶'이 45초 이어진 걸 멈춤으로 보고 포기해 뒤 183개가 문서함 없음으로 깨졌다.
            #   메뉴가 안 열리는 동안은 로그아웃 정리 중으로 보고 MENU_CAP 까지 기다린다(멈춤은 열린 메뉴가 그대로일 때만).
            if m is not None and now - seen["at"] >= self.MENU_STALL:
                return "stall"
            return False

        # 메뉴를 여는 확인이라 간격을 둔다(poll 3초 — 너무 자주 열면 메뉴가 깜빡인다). 바뀌는 순간 끝난다.
        try:
            got = wait_until(menu_ready, timeout=max(timeout, self.MENU_CAP), poll=3.0, description="트레이 메뉴 '서버 접속…'")
        except TimeoutExpiredError:
            got = "cap"
        if got in ("stall", "cap"):
            waited = round(time.monotonic() - t0)
            last = (tries[-1] if tries else [""])[:1]
            why = (f"메뉴가 {self.MENU_STALL:.0f}초 동안 바뀌지 않음" if got == "stall"
                   else f"{waited}초 동안 트레이 메뉴가 안 열림" if last and str(last[0]).startswith("(메뉴 못 엶")
                   else f"{waited}초 동안 바뀌기만 하고 '서버 접속…'이 안 나옴")
            return {"connected": False, "items": tries[-1] if tries else [], "menu_tries": len(tries), "menu_changes": changes,
                    "snapshot": self.stuck_snapshot(why),
                    "reason": f"문서함은 떨어졌는데 메뉴에 '서버 접속…'이 안 나옴({why}, {waited}초 기다림) — 사람이 확인해 주세요."}
        if got == "mounted":
            return {"connected": True, "reason": "메뉴는 로그인 상태 · 문서함이 다시 붙음(누른 것 없음)",
                    "items": state.get("items"), "menu_tries": len(tries), "menu_changes": changes}
        menu, items = state["menu"], state["items"]
        item = next((n for n in items if self.CONNECT_ITEM in n), None)
        if item is None:
            menu.close()
            return {"connected": None, "reason": f"'서버 접속' 항목이 없음: {items}"}
        menu.click_menu(item)
        # ★ 12/09 131500: '서버 접속…'을 누르자 **로그인 창 없이 바로 접속**됐는데(자동 로그인) 로그인 창만 30초 기다려
        #   사람을 부르는 알림을 띄웠다(그 순간 W: 는 이미 붙어 있었음) → 로그인 창과 문서함 붙음을 같이 본다.
        def window_or_mounted():
            also = getattr(self, "_also_watch", None)
            if also is not None:
                try:
                    also()
                except Exception:   # noqa: BLE001 - 보는 쪽 오류가 접속 대기를 깨지 않게
                    pass
            w = self.driver.find_optional("agent_login.window", timeout=0.0)
            if w is not None:
                return ("window", w)
            return ("mounted", None) if self.store_mounted().get("connected") else None
        t1 = time.monotonic()
        try:
            kind, win = wait_until(window_or_mounted, timeout=min(timeout, 30.0), poll=1.0,   # 창이 뜨는 데 시간이 걸린다
                                   description="에이전트 로그인 창 또는 문서함 붙음")
        except TimeoutExpiredError:
            return {"connected": None, "reason": "로그인 창이 안 떴고 문서함도 안 붙었습니다 — 사람이 확인해 주세요.",
                    "menu_changes": changes}
        if kind == "mounted":
            self.log.info("'서버 접속…' 뒤 로그인 창 없이 접속됨(%.0f초) — 누른 것 없음", time.monotonic() - t1)
            return {"connected": True, "reason": "'서버 접속…' 뒤 로그인 창 없이 접속됨(자동 로그인)", "no_login_window": True,
                    "items": items, "menu_tries": len(tries), "menu_changes": changes}
        return self._login_in_window(win, timeout, {"menu_changes": changes})

    def _login_in_window(self, win: Any, timeout: float, extra: dict) -> dict:
        """떠 있는 에이전트 로그인 창에서 — 채워진 값 그대로 [로그인]만(비밀번호는 다루지 않음) → 문서함이 붙을 때까지.
        connect_server('서버 접속…'으로 연 창)와 다시 띄운 에이전트가 스스로 띄운 창이 같이 쓴다(11/05)."""
        login_id = self.driver.find_optional("agent_login.id_box", root=win, timeout=2.0)
        save_pw = self.driver.find_optional("agent_login.save_password", root=win, timeout=2.0)
        guest = self.driver.find_optional("agent_login.guest_login", root=win, timeout=2.0)
        who = (login_id.value() if login_id else "") or ""   # value()는 메서드다(10/14: 괄호를 빠뜨려 매번 예외)
        out: dict = {"login_id": who, **extra, "save_password": save_pw.toggle_state() if save_pw else None,
                     "guest": guest.toggle_state() if guest else None}
        # 체크 상태를 못 읽을 수 있다(WPF 커스텀 컨트롤이면 TogglePattern 이 없어 None) → **못 읽음은 막지 않는다.**
        # 10/14: 'None != 1' 로 막아 버려서 로그인 버튼을 아예 안 눌렀다(사용자 목격). 막는 건 '분명히 꺼짐/켜짐'일 때만.
        if not who.strip():
            out.update(connected=None, reason="아이디가 비어 있습니다 — 비밀번호를 다루지 않으므로 사람이 로그인해 주세요.")
            return out
        if out["save_password"] == 0:
            out.update(connected=None,
                       reason="'암호 저장'이 꺼져 있어 비밀번호가 안 채워집니다 — 사람이 로그인해 주세요.")
            return out
        if out["guest"] == 1:
            out.update(connected=None, reason="'게스트 로그인'이 켜져 있습니다(다른 계정) — 사람이 확인해 주세요.")
            return out
        if out["save_password"] is None:
            self.log.warning("'암호 저장' 체크 상태를 못 읽었습니다 — 그대로 로그인 버튼을 누릅니다(입력하는 값 없음).")
        btn = self.driver.find_optional("agent_login.login_button", root=win, timeout=2.0)
        if btn is None:
            out.update(connected=None, reason="로그인 버튼을 못 찾았습니다.")
            return out
        out["login_button_enabled"] = btn.is_enabled()
        # 누르기 전 기록(읽기만) — 10/21: '서버 접속…'이 200.7 대신 200.5 로 붙었다. 저장된 '마지막 서버'를 따라가는 것으로
        #   보여(추정), 누르기 전에 로그인 창 글자와 에이전트 설정의 서버 주소를 남긴다. 비밀번호 칸 값은 읽지 않는다.
        out["login_window_texts"] = _window_texts(win.raw)
        out["saved_servers"] = saved_server_values()
        # ★ 엉뚱한 서버로 로그인하지 않게 — 지금 쓸 도메인(szSiteID)이 설정의 문서함 도메인과 다르면 **누르지 않는다**.
        site = saved_site()
        out["saved_site"] = site
        want = expected_domain(self.settings)
        out["expected_domain"] = want
        # ★ 11/26 200.5: 도메인 이름(TEAMSERVER)과 문서함 드라이브 이름(NETID)이 달라, 맞는 서버(192.168.200.5)인데도
        #   '다른 서버'로 보고 누르지 않았다(200.7 은 둘이 같아 몰랐다 — 11/26 관찰). → **서버 주소**가 둘 다 있으면 주소로 비교하고,
        #   주소를 모를 때만 이름으로 비교한다.
        web_url = str(self.settings.get("web.base_url") or "")
        same = same_server(site.get("server", ""), web_url)
        out["expected_server"] = server_host(web_url)
        out["server_match"] = same
        if same is None:
            wrong = bool(want and site.get("site") and site["site"].lower() != want.lower())
            why = f"설정의 문서함은 '{want}'"
        else:
            wrong = not same
            why = f"테스트 서버는 {server_host(web_url)}"
        if wrong:
            try:
                win.raw.iface_window.Close()   # 로그인 창을 닫고(누르지 않음) 사람에게 넘긴다
            except Exception:
                pass
            out.update(connected=None,
                       reason=(f"에이전트가 접속할 도메인이 '{site.get('site')}'({site.get('server')})인데 {why} — "
                               "다른 서버로 로그인하게 돼 [로그인]을 누르지 않았어요. 그 서버 사용자 웹 › 설치 › "
                               "윈도우 에이전트 설치 › [윈도우 에이전트 실행]으로 붙여 주세요."))
            return out
        before_drives = tuple(self.store_mounted().get("drives") or [])
        started = time.monotonic()
        btn.invoke()
        self.log.info("에이전트 서버 접속: 로그인 버튼 누름(계정 %s — 입력한 값 없음)", who)
        # 1단계: 로그인 창이 닫힐 때까지. ★ 여기서 트레이 메뉴를 열어 보면 안 된다 — 메뉴를 여닫는 것이 로그인 창을
        #   방해하고 화면에서는 '서버 접속만 계속 누르는' 것처럼 보인다(10/14 사용자 목격).
        from ..settle import wait_window_gone

        self.log.info("로그인 창이 닫힐 때까지 최대 %.0f초 기다립니다.", timeout)
        from .. import agent_popups

        if not wait_window_gone(win.raw, timeout, description="로그인 창 닫힘"):
            tf = agent_popups.two_factor_windows()
            if tf:   # 12/04: 2단계 인증 창이 로그인 창 위에 떠 있어 안 닫힌 것 — 사람에게
                out.update(connected=None, two_factor=tf, reason=agent_popups.two_factor_reason(tf))
                self.log.error("%s", out["reason"])
                return out
            fail = self.driver.find_optional("agent_login.failed_reason", root=win, timeout=0.0)
            text = (fail.name if fail else "") or ""
            out.update(connected=False,
                       reason=f"로그인 실패 문구: {text.strip()}" if text.strip()
                       else f"로그인 창이 {timeout:.0f}초 안에 안 닫혔습니다(처리 중이거나 실패).")
            return out
        out["login_window_closed_s"] = round(time.monotonic() - started, 1)
        # 2단계: 창이 닫혔다고 접속된 건 아니다 — **문서함이 붙을 때까지** 기다린다.
        #   ★ 여기서도 트레이 메뉴를 열지 않는다(로그인 알림창과 부딪힌다). 드라이브만 본다.
        # ★ 10/21: 문서함 이름만 보고 90초를 다 기다렸다 — 드라이브는 바로 붙었는데 이름이 'NETID'(설정은 'NETIDQA')라
        #   못 알아봤다. 이제 **드라이브 목록이 바뀌고 멈추면** 바로 판정한다(이름이 다르면 기다리지 않고 그 이유로 끝).
        #   ★ 10/21 두 번째: 드라이브는 **하나씩** 붙는다(Z: 개인문서함이 먼저) — '목록이 멈추면 끝'으로 0.6초 만에 끝내
        #   W:(NETIDQA)가 붙기 전에 실패로 봤다. 그래서 기다리는 조건은 **설정의 문서함이 붙는 순간**이고,
        #   새 드라이브가 STALL 초 동안 하나도 안 늘면(다른 서버로 붙어 영영 안 옴) 그때 끝낸다.
        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until

        #   ★ 사용자 제안(10/21): 도메인 최상위 드라이브는 이름이 도메인 이름이다(200.7=NETIDQA) → **다른 도메인 이름의 드라이브**
        #   (레지스트리 Connections 에 있는 다른 도메인 — NETID·TEAMSERVER 등)가 붙는 순간 '다른 서버'로 끝낸다.
        #   개인문서함·하위 폴더 드라이브는 순서가 매번 달라 판정에 안 쓴다.
        stall = 15.0
        seen = {"drives": before_drives, "changed": time.monotonic()}
        want_domain = (expected_domain(self.settings) or "").lower()
        #   지금 접속하는 도메인(위에서 서버 주소로 맞다고 본 것)도 '다른 도메인'에서 뺀다 — 200.5 는 도메인 TEAMSERVER · 드라이브 NETID
        others = {d.lower() for d in known_domains()} - {want_domain, str(site.get("site") or "").lower()}
        out["known_domains"] = sorted(known_domains())

        def mounted_or_stalled():
            now_ = self.store_mounted()
            if now_.get("connected"):
                return "mounted"
            # ★ 12/04 200.5: 로그인 창이 닫힌 뒤 '2단계 인증 — Server Connecting Error' 창이 떴는데 드라이브만 보며 90초를 다 썼다
            tf = agent_popups.two_factor_windows()
            if tf:
                out["two_factor"] = tf
                return "2fa"
            cur = tuple(now_.get("drives") or [])
            wrong = [d for d in cur if d not in before_drives and _volume(d).lower() in others]
            if wrong:
                out["wrong_domain_drive"] = wrong
                return "wrong"
            if cur != seen["drives"]:
                seen.update(drives=cur, changed=time.monotonic())
            elif cur != before_drives and time.monotonic() - seen["changed"] >= stall:
                return "stalled"
            return False

        self.log.info("로그인 창 닫힘(%.1f초) — 문서함(%s)이 붙는 순간 넘어갑니다(최대 %.0f초, 새 드라이브가 %.0f초 안 늘면 멈춤).",
                      out["login_window_closed_s"], self.settings.get("windows.app.explorer_path"), timeout, stall)
        try:
            wait_until(mounted_or_stalled, timeout=timeout, description="문서함 드라이브 붙음")
        except TimeoutExpiredError:
            pass
        now = self.store_mounted()
        out["drives"] = now.get("drives")
        if now.get("connected"):
            out.update(connected=True, path=now.get("path"), connected_s=round(time.monotonic() - started, 1))
            return out
        new = [d for d in now.get("drives") or [] if d not in before_drives]
        if out.get("two_factor"):
            out.update(connected=None, new_drives=new, reason=agent_popups.two_factor_reason(out["two_factor"]))
            self.log.error("%s", out["reason"])
            return out
        if out.get("wrong_domain_drive"):
            reason = (f"다른 서버로 접속됨 — 다른 도메인 드라이브 {out['wrong_domain_drive']} 가 붙음(설정 문서함 {now.get('spec')}). "
                      "그 서버 사용자 웹 › 윈도우 에이전트 실행으로 다시 붙여 주세요.")
        elif new:
            reason = f"드라이브는 붙었는데 설정의 문서함({now.get('spec')})이 {stall:.0f}초 동안 안 붙음 — 새로 붙은 것: {new}."
        else:
            reason = f"로그인 창은 닫혔는데 {timeout:.0f}초 안에 드라이브가 안 붙었습니다."
        out.update(connected=False, new_drives=new, reason=reason)
        return out

    #: 트레이 '종료'(aid 57665) — 사용자 확인(10/21): 이걸로 로그아웃한다. 다시 로그인은 connect_server
    EXIT_ITEM = "종료"

    def relaunch_agent(self, *, timeout: float = 60.0) -> dict:
        """에이전트 프로그램이 꺼졌을 때(트레이 아이콘 없음) 설치 폴더(레지스트리 NetID/PlusDrive 의 InstallPath)의 PlusDrive.exe 를
        다시 띄우고 트레이 아이콘이 보일 때까지. 로그인은 하지 않는다(그건 connect_server — 비밀번호는 다루지 않음). {icon, s, exe, …}."""
        import subprocess

        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until
        from ...product_version import detect_product_info
        if self._find_icon() is not None:
            return {"icon": True, "already": True}
        # ★ 11/04: 아이콘을 못 찾았다고 바로 띄우지 않는다 — 단위 검사가 호스트(사용자 업무 PC)의 진짜 에이전트를 하나 더 띄워
        #   '다른 계정' 팝업이 떴다. **PlusDrive.exe 가 이미 돌고 있으면 절대 띄우지 않는다**(아이콘을 못 찾은 것뿐)
        running = plusdrive_running
        state = running()
        if state is None:
            return {"icon": False, "error": "실행 중인지 확인 못 해 띄우지 않음(tasklist 실패)"}
        if state:
            # ★ 11/04 140503: [종료] 뒤 아이콘은 사라졌는데 PlusDrive.exe 가 아직 돌고 있어(끝나는 중) '이미 돌고 있음'으로 안 띄웠다 →
            #   아이콘이 다시 보이거나 프로세스가 끝날 때까지(최대 30초) 보고 정한다. 계속 돌면 끝까지 안 띄운다(두 개 뜨면 안 됨)
            try:
                wait_until(lambda: self._find_icon() is not None or running() is False or None, timeout=30.0, poll=1.0,
                           description="에이전트 아이콘 다시 보임 또는 프로세스 끝남")
            except TimeoutExpiredError:
                pass
            if self._find_icon() is not None:
                return {"icon": True, "already": True, "waited": "아이콘이 다시 보임"}
            if running() is not False:
                return {"icon": False, "error": "PlusDrive.exe 가 계속 돌고 있음(30초) — 아이콘만 못 찾은 것이라 다시 띄우지 않음"}
        install = detect_product_info().get("install_path") or r"C:\Program Files\NetID\PlusDrive"
        exe = Path(install) / "PlusDrive.exe"   # 11/04 호스트 실측: 트레이 프로세스 = PlusDrive.exe
        out: dict = {"exe": str(exe)}
        if not exe.exists():
            out.update(icon=False, error="PlusDrive.exe 없음")
            return out
        t0 = time.monotonic()
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True)
        except Exception as exc:
            out.update(icon=False, error=f"{type(exc).__name__}: {exc}"[:160])
            return out
        self.log.info("에이전트를 다시 띄움: %s — 트레이 아이콘이나 로그인 창을 기다립니다(최대 %.0f초)", exe, timeout)
        # ★ 11/09 083842: 다시 뜬 에이전트는 아이콘 없이 로그인 창만 띄웠다 — 아이콘만 보면 60초를 다 쓰고서야 로그인 창으로 갔다.
        #   로그인 창이 뜨는 순간 끝낸다(로그인은 connect_server 가 그 창에서)
        from .. import agent_popups

        def up():
            if self._find_icon() is not None:
                return "icon"
            if self.driver.find_optional("agent_login.window", timeout=0.0) is not None:
                return "login"
            # ★ 12/04 200.5: 다시 띄운 에이전트가 아이콘·로그인 창 없이 '2단계 인증' 창으로 가 60초를 다 썼다 — 보이면 그 순간 끝
            tf = agent_popups.two_factor_windows()
            if tf:
                out["two_factor"] = tf
                return "2fa"
            return None
        try:
            got = wait_until(up, timeout=timeout, poll=1.0, description="다시 띄운 에이전트 트레이 아이콘·로그인 창·2단계 인증 창")
        except TimeoutExpiredError:
            got = None
        out["icon"] = got == "icon"
        out["login_window"] = got == "login"
        if got == "2fa":
            out["reason"] = agent_popups.two_factor_reason(out["two_factor"])
            self.log.error("%s", out["reason"])
        out["s"] = round(time.monotonic() - t0, 1)
        return out

    def restart_agent(self) -> dict:
        """에이전트를 껐다 켠다 — 트레이 '종료' → 다시 로그인(채워진 값 그대로 [로그인]만 — 비밀번호 안 다룸). {exit, connected, reason}.
        ★ 11/09 202806(파일 우클릭)·11/10 102437(새 테스트 폴더 우클릭): ClouDoc 우클릭 항목이 통째로 빠진 채 새로고침으로 안 돌아왔다 —
        사용자: 껐다 켜면 이어 갈 수 있다. 우클릭 항목이 빠졌을 때 부르는 곳이 같이 쓴다(FolderPolicyWindow.open_for · _folder_manager._prepare)."""
        rs: dict = {}
        try:
            rs["exit"] = {k: v for k, v in self.logout_via_exit().items() if k in ("before", "after", "logged_out", "error")}
            back = self.connect_server()
            rs["connected"] = back.get("connected")
            rs["reason"] = str(back.get("reason") or "")[:300]
            if back.get("two_factor"):
                rs["two_factor"] = back["two_factor"]
        except Exception as exc:
            rs["error"] = f"{type(exc).__name__}: {exc}"[:160]
        return rs

    def logout_via_exit(self, *, timeout: float = 30.0, wait_menu: bool = False, menu_timeout: float = 120.0) -> dict:
        """트레이 '종료' 로 에이전트를 로그아웃한다(10/21). 다시 로그인은 connect_server().

        ★ 실측 전: 누른 뒤 확인 팝업이 뜨는지, 트레이 아이콘이 남는지(로그아웃만인지 프로그램이 꺼지는지) 모른다 →
          전부 기록한다. 확인 팝업이 뜨면 [예]/[확인] 만 누른다(종료하겠다는 뜻 — 사용자 요청). 그 외 버튼뿐이면 누르지 않고
          멈춘다. 끊김 판정은 **문서함 드라이브가 떨어졌나**(store_mounted) — 메뉴를 다시 열지 않는다(알림창과 부딪힘)."""
        out: dict = {"before": self.store_mounted().get("connected"),
                     "domain": expected_domain(self.settings)}   # 붙어 있을 때 도메인을 기억(재로그인 비교용)
        menu = self.open_context_menu()
        items = menu.item_names()
        out["menu"] = items
        item = next((n for n in items if n.strip() == self.EXIT_ITEM or n.startswith(self.EXIT_ITEM)), None)
        if item is None:
            menu.close()
            out.update(logged_out=None, reason=f"'종료' 항목이 없음: {items}")
            return out
        before = self.visible_windows()
        started = time.monotonic()
        menu.click_menu(item, wait_closed=False)
        self.log.info("트레이 '종료' 누름 — 확인 팝업·끊김을 지켜봅니다.")
        return self.wait_logged_out(out, before, started, timeout=timeout, wait_menu=wait_menu, menu_timeout=menu_timeout)

    #: 종료를 거절하는 안내 창 제목(11/02 사용자 화면 — '현재 진행 중인 작업들이 있습니다 … - 반출 신청' [확인])
    BUSY_TITLE = "작업 종료 확인"

    @classmethod
    def _busy_notice(cls) -> int:
        """보이는 '작업 종료 확인' 창 핸들(없으면 0)."""
        import win32gui
        found: list[int] = []
        win32gui.EnumWindows(lambda h, _: (found.append(h) if win32gui.IsWindowVisible(h)
                                           and win32gui.GetWindowText(h).strip() == cls.BUSY_TITLE else None) or True, None)
        return found[0] if found else 0

    @staticmethod
    def visible_windows() -> set[int]:
        """지금 보이는 최상위 창 핸들 — 종료 버튼을 누르기 직전에 찍어 두면 뒤에 뜬 확인 팝업을 가려낸다."""
        from pywinauto import Desktop
        out: set[int] = set()
        for w in Desktop(backend="uia").windows():
            try:
                if w.is_visible():
                    out.add(int(w.handle))
            except Exception:
                continue
        return out

    def wait_logged_out(self, out: dict, before: set, started: float, *, timeout: float = 30.0, wait_menu: bool = False,
                        menu_timeout: float = 120.0) -> dict:
        """종료를 누른 **뒤** — ① 확인 팝업(있으면 [예]/[확인]) ② 문서함이 떨어짐 ③ 트레이 아이콘이 남았나 ④ (wait_menu) 메뉴가 '서버 접속…'.
        트레이 '종료'(logout_via_exit)와 드라이브 창 [서비스 종료](10/27 test_tray_service_shutdown)가 같이 쓴다."""
        from pywinauto import Desktop

        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until
        from ..settle import wait_window_gone
        from .secure_doclink_wizard import dialog_texts, press_ok
        desk = Desktop(backend="uia")

        def busy_refused() -> bool:
            """'작업 종료 확인'(진행 중인 작업이 있어 종료 거절)이 떴으면 글자를 남기고 [확인] → True.
            ★ 11/02 18:42: 앞에서 남은 '반출 신청' 작업 때문에 이 창이 떴는데 못 보고 36초를 기다린 뒤 창을 남겨,
              뒤 트레이 테스트 3개가 우클릭 메뉴를 못 열었다. UIA 최상위 목록엔 안 잡혀 win32 제목으로 찾는다."""
            h = self._busy_notice()
            if not h:
                return False
            texts = dialog_texts(h)
            out["busy"] = {"text": " ".join(texts)[:300], "closed": press_ok(h)}
            out.update(logged_out=False, reason=f"진행 중인 작업이 있어 종료가 거절됨 — {' '.join(texts[1:])[:160]}")
            self.log.warning("종료 거절(진행 중인 작업): %s", out["busy"])
            return True
        # 1) 확인 팝업(있으면) — 최대 6초 지켜본다

        def popup_or_gone():
            """새 창(버튼 있는) → 그 창, 팝업 없이 문서함이 떨어짐 → 'gone'. 둘 다 아니면 False."""
            if self._busy_notice():
                return "busy"
            for w in desk.windows():
                try:
                    if int(w.handle) not in before and w.is_visible() and list(w.descendants(control_type="Button")):
                        return w
                except Exception:
                    continue
            return "gone" if not self.store_mounted().get("connected") else False

        try:
            hit = wait_until(popup_or_gone, timeout=6.0, description="종료 확인 팝업 또는 끊김")
        except TimeoutExpiredError:
            hit = None
        if hit == "busy" and busy_refused():
            return out
        popup = hit if hit not in (None, "gone", "busy") else None
        if popup is not None:
            texts = [(t.window_text() or "").strip() for t in popup.descendants(control_type="Text")]
            buttons = [(b.window_text() or "").strip() for b in popup.descendants(control_type="Button")]
            out["popup"] = {"title": popup.window_text() or "", "text": " ".join(t for t in texts if t)[:300],
                            "buttons": buttons}
            yes = next((b for b in popup.descendants(control_type="Button")
                        if (b.window_text() or "").strip().startswith(("예", "확인", "Yes", "OK"))), None)
            if yes is None:
                out.update(logged_out=None, reason=f"확인 팝업의 버튼을 몰라 누르지 않음: {buttons} — 사람이 확인해 주세요")
                return out
            out["pressed"] = (yes.window_text() or "").strip()
            yes.invoke()
            wait_window_gone(popup, 5.0, description="종료 확인 팝업 닫힘")
        # 2) 문서함이 떨어질 때까지 — 그사이 '작업 종료 확인'이 늦게 뜨면 그 순간 끝낸다
        try:
            wait_until(lambda: bool(self._busy_notice()) or not self.store_mounted().get("connected"), timeout=timeout,
                       description="문서함 떨어짐(또는 '작업 종료 확인')")
        except TimeoutExpiredError:
            pass
        if busy_refused():
            return out
        out["logged_out"] = not self.store_mounted().get("connected")
        out["logged_out_s"] = round(time.monotonic() - started, 1)
        out["store_dropped"] = out["logged_out"]   # 뒤에서 다시 띄우며 logged_out 이 바뀌어도 '문서함이 떨어졌나'는 남긴다(12/07)
        # 3) 트레이 아이콘이 남았나 — 남아야 connect_server 로 다시 들어갈 수 있다
        # ★ 11/03: 로그아웃하는 동안 아이콘이 잠깐 안 보인다 — 한 번만 보고 '프로그램이 꺼짐'으로 끝냈는데 실제론 3초 뒤 메뉴가 열렸고
        #   11초 뒤 '서버 접속…'이었다(test_doclink_logout 085104). 다시 보일 때까지 지켜본다(최대 15초)
        from ...core.waits import watch

        def relaunched() -> bool:
            """프로그램이 꺼졌을 때 다시 띄우고 결과를 out 에 — 여기서 끝내야 하면 True."""
            out["relaunch"] = self.relaunch_agent()
            if out["relaunch"].get("two_factor"):
                out.update(logged_out=True, two_factor=out["relaunch"]["two_factor"], reason=out["relaunch"].get("reason"))
                return True
            if out["relaunch"].get("login_window"):   # 11/09: 아이콘 없이 로그인 창만 뜸 = 로그아웃 상태 그대로(connect_server 가 그 창에서)
                out.update(logged_out=True, reason="프로그램이 꺼져 다시 띄움 — 로그인 창이 떠 있는 로그아웃 상태")
                return True
            if not out["relaunch"].get("icon"):
                out["reason"] = f"트레이 아이콘이 사라짐(프로그램 꺼짐) — 다시 띄웠지만 아이콘이 안 보임: {out['relaunch']}"
                return True
            if self.store_mounted().get("connected"):
                out.update(logged_out=False, reason="프로그램이 꺼져 다시 띄웠더니 자동으로 다시 로그인됨 — 로그아웃 상태를 만들 수 없음")
                return True
            return False
        # ★ 12/07 200.5(3.240): '종료'·'서비스 종료'가 프로그램을 끈다. 숨김 영역엔 꺼진 아이콘('NETID')이 잠깐 남아 아이콘만으로는
        #   못 가른다 → **프로세스가 끝났나**를 같이 본다. 끝났으면 기다리지 않고 바로 다시 띄운다
        if plusdrive_running() is False:
            out["icon_after"] = False
        else:
            watch(lambda: self._find_icon() is not None or plusdrive_running() is False,
                  duration=15.0, poll=1.0, description="트레이 아이콘 다시 보임(또는 프로그램 끝남)")
            out["icon_after"] = plusdrive_running() is not False and self._find_icon() is not None
        if plusdrive_running() is False:
            out["program_exited"] = True
        if not out["icon_after"]:
            # ★ 11/03 164736: '종료'가 로그아웃이 아니라 **프로그램을 껐다**(아이콘 사라짐) — 그때마다 보안 문서링크가 멈췄다.
            #   설치 폴더의 에이전트를 다시 띄운다. 다시 뜬 뒤 문서함이 안 붙어 있으면 그게 '로그인X' 상태(메뉴 '서버 접속…'은 아래에서 본다)
            if relaunched():
                return out
        # 4) (wait_menu) **로그아웃이 끝났다** = 트레이 메뉴가 '서버 접속…'으로 바뀜.
        #   ★ 10/21 실측·사용자 확인: 드라이브는 1초 안에 빠지지만 그 뒤 폴더 정리가 이어지고(약 40초~1분), 그동안은
        #   에이전트가 아직 로그인된 것처럼 문서링크 인증을 해 줘 **로그아웃 상태 확인이 틀렸다**(3번 다 받아짐).
        #   메뉴가 '서버 접속…'으로 바뀐 뒤 사람이 열었을 땐 '로그아웃되어 다운로드할 수 없습니다' 가 정상으로 떴다.
        if wait_menu and out.get("logged_out"):
            def menu_switched():
                # ★ 12/07 131613: 그사이 프로그램이 꺼지면 메뉴는 영영 안 열린다(120초씩 두 번 헛대기) — 그 순간 끝낸다
                if plusdrive_running() is False:
                    return "exited"
                m = self.open_context_menu()
                try:
                    return any(self.CONNECT_ITEM in n for n in m.item_names())
                finally:
                    m.close()
            # 메뉴를 여는 확인이라 간격을 둔다(poll 3초) — 바뀌는 순간 끝난다
            try:
                got = wait_until(menu_switched, timeout=menu_timeout, poll=3.0,
                                 description="트레이 메뉴 '서버 접속…'(또는 프로그램 끝남)")
            except TimeoutExpiredError:
                got = None
            if got == "exited":
                out["program_exited"] = True
                self.log.info("로그아웃 중 에이전트 프로그램이 끝남 — 기다리지 않고 다시 띄웁니다.")
                if relaunched():
                    return out
                out["menu_switched"] = True   # 다시 띄웠고 문서함이 안 붙음 = 로그아웃 상태
                out["menu_read"] = False      # 12/10 점검: 메뉴 글자는 읽지 않았다(프로그램 끝남으로 판단) — 표시에서 가른다
            elif got:
                out["menu_switched"] = True
            else:
                out["menu_switched"] = False
                out["reason"] = f"드라이브는 빠졌는데 {menu_timeout:.0f}초 안에 메뉴가 '서버 접속…'으로 안 바뀜"
                out["snapshot"] = self.stuck_snapshot(out["reason"])
            out["menu_switched_s"] = round(time.monotonic() - started, 1)
        return out

    def open_notification_center(self) -> None:
        """알림 관리 창을 연다(우클릭 → '알림 관리...').

        창이 뜨는 것은 호출자가 NotificationCenterPage.require_open 으로 확인한다.
        메뉴 항목은 표시 이름으로 지정한다(니모닉/말줄임은 매칭 계층이 흡수한다).
        """
        menu = self.open_context_menu()
        menu.click_menu("알림 관리")
        self.log.info("알림 관리 메뉴를 실행했습니다.")

    def refresh_policy(self) -> None:
        """정책 새로고침(우클릭 → '정책 새로고침'). 정책 반영을 앞당긴다."""
        menu = self.open_context_menu()
        menu.click_menu("정책 새로고침")

    def open_policy_view(self) -> None:
        """정책 보기 창을 연다(우클릭 → '정책 보기...')."""
        menu = self.open_context_menu()
        menu.click_menu("정책 보기")


class _DesktopRoot:
    """트레이는 특정 창에 매이지 않아 root 가 필요 없다. UiaPage 최소 요건만 채운다."""

    description = "<desktop>"
    name = ""

    def exists(self) -> bool:  # pragma: no cover
        return True

    def is_visible(self) -> bool:  # pragma: no cover
        return True
