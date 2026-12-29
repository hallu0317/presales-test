"""자동 테스트가 이 PC 를 만지는 일(cloudoc-test-automation 의 조작 코드를 옮겨 고침). 검사에서는 같은 이름의 가짜로 바꾼다.

- 파일은 실행마다 새로 만든 시험 폴더 안에서만 만들고 지운다.
- Word 는 사람이 더블클릭한 것처럼 켠다. COM 으로 바로 켠 Word 는 에이전트가 알아보지 못해 문서함에 저장하지 못한다.
- 탐색기 복사는 탐색기 프로그램이 직접 하게 한다. 이 도구가 복사하면 탐색기 정책에 걸리지 않는다.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from ..core.errors import TimeoutExpiredError
from ..core.waits import wait_until
from . import risk_probe
from .risk_probe import BLACK, black_ratio

BLOCK_WORDS = ("차단", "권한이 없", "금지", "허용되지 않", "제한", "할 수 없습니다", "보안 정책", "제어 정책", "정책에 의하여", "denied", "blocked")
PDF_PRINTER = "Microsoft Print to PDF"


@dataclass
class Try:
    """막힐 수도 있는 일의 결과. notice = 에이전트가 띄운 안내."""
    ok: bool
    notice: str = ""
    image: Any = None
    error: str = ""
    data: bytes = b""

    @property
    def why(self) -> str:
        return (self.notice or self.error)[:120]


def until(fn: Callable[[], Any], seconds: float, what: str, poll: float = 0.3) -> Any:
    """될 때까지 기다린다. 시간이 넘으면 None."""
    try:
        return wait_until(fn, timeout=seconds, poll=poll, description=what)
    except TimeoutExpiredError:
        return None


def listed(path: Path) -> bool:
    """에이전트가 '없음'을 기억해 두는 일이 있어 폴더 목록으로 본다."""
    try:
        return path.name in os.listdir(path.parent)
    except OSError:
        return False


def retry(fn: Callable[[], Any], seconds: float = 8) -> Any:
    """문서함은 동기화 중에 잠깐 실패할 수 있다. 끝내 안 되면 마지막 오류를 낸다."""
    box: dict[str, Any] = {}

    def go() -> bool:
        try:
            box["value"] = fn()
            return True
        except OSError as exc:
            box["error"] = exc
            return False
    if not until(go, seconds, "문서함 파일 작업", 0.6):
        raise box["error"]
    return box["value"]


def make_docx(path: Path, text: str) -> Path:
    """Word 없이 만든다. 그래야 Word 저장 정책에 걸리지 않고 시험 문서를 준비할 수 있다."""
    import zipfile
    from xml.sax.saxutils import escape

    ns = "http://schemas.openxmlformats.org/"
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>' for t in text.split("\n"))
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'{head}<Types xmlns="{ns}package/2006/content-types"><Default Extension="rels" ContentType='
                   f'"application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="{main}"/></Types>')
        z.writestr("_rels/.rels", f'{head}<Relationships xmlns="{ns}package/2006/relationships"><Relationship Id="rId1" '
                   f'Type="{ns}officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'{head}<w:document xmlns:w="{ns}wordprocessingml/2006/main"><w:body>{body}<w:sectPr/></w:body></w:document>')
    return path


# --------------------------------------------------------------------------
# 창
# --------------------------------------------------------------------------
def tops() -> list[int]:
    import win32gui

    out: list[int] = []
    win32gui.EnumWindows(lambda h, _: (out.append(h) if win32gui.IsWindowVisible(h) else None) or True, None)
    return out


def texts(h: int) -> str:
    import win32gui

    got = [win32gui.GetWindowText(h)]
    try:
        win32gui.EnumChildWindows(h, lambda c, _: got.append(win32gui.GetWindowText(c)) or True, None)
    except Exception:   # noqa: BLE001 - 자식이 없거나 그 사이 닫힌 창
        pass
    return " ".join(" ".join(t for t in got if t).split())[:400]


def grab(h: int) -> Any:
    import win32gui
    from PIL import ImageGrab

    left, top, right, bottom = win32gui.GetWindowRect(h)
    return ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True) if right - left >= 20 and bottom - top >= 20 else None


def front(h: int) -> bool:
    """키를 보내지 않고 창을 앞으로 가져온다."""
    import ctypes

    import win32gui

    u, k = ctypes.windll.user32, ctypes.windll.kernel32

    def go() -> bool:
        if win32gui.GetForegroundWindow() == h:
            return True
        if win32gui.IsIconic(h):
            win32gui.ShowWindow(h, 9)
        me, other = k.GetCurrentThreadId(), u.GetWindowThreadProcessId(win32gui.GetForegroundWindow(), None)
        u.AttachThreadInput(me, other, True)
        try:
            u.BringWindowToTop(h)
            u.SetForegroundWindow(h)
        finally:
            u.AttachThreadInput(me, other, False)
        return win32gui.GetForegroundWindow() == h
    return bool(until(go, 4, "창이 앞으로 옴"))


def still(h: int, seconds: float = 6) -> Any:
    """앞으로 가져와 화면이 멈추면 찍는다. 앞으로 못 오면 다른 창이 찍히므로 None."""
    if not front(h):
        return None
    last: list[Any] = [None, None]

    def go() -> bool:
        img = grab(h)
        last[1], same = img, img is not None and last[0] == img.tobytes()
        last[0] = img.tobytes() if img is not None else None
        return same
    until(go, seconds, "화면이 멈춤", 0.4)
    return last[1]


def about(h: int) -> tuple[str, str, str]:
    """(프로그램, 창 종류, 글자)."""
    import win32gui

    from ..windows import agent_popups as ap

    return ap._exe(h).lower(), win32gui.GetClassName(h), texts(h)


def dismiss(h: int) -> None:
    """안내 창의 [확인]을 누른다. 단추가 하나가 아니면 닫기."""
    import win32con
    import win32gui

    from ..windows import agent_popups as ap

    ok = next((p["ok"] for p in ap.info_popups() if p["hwnd"] == h), 0)
    if not ok:   # 에이전트가 다른 프로그램 안에서 띄운 안내(클립보드 차단은 붙여 넣은 앱의 창으로 뜰 수 있다)
        buttons: list[int] = []
        win32gui.EnumChildWindows(h, lambda c, _: buttons.append(c) or True if win32gui.GetClassName(c) == "Button" and win32gui.IsWindowVisible(c) else True, None)
        ok = buttons[0] if len(buttons) == 1 else 0
    win32gui.PostMessage(ok or h, ap._BM_CLICK if ok else win32con.WM_CLOSE, 0, 0)


def hidden_from_capture(h: int) -> bool:
    """캡처 금지가 걸린 창. 이런 창은 그림에서 검게 나오거나 아예 빠지고 뒤의 창이 찍힌다."""
    import ctypes

    value = ctypes.c_uint(0)
    return bool(ctypes.windll.user32.GetWindowDisplayAffinity(h, ctypes.byref(value)) and value.value)


def visible_grab(h: int) -> Any:
    """캡처에서 빠지는 창이면 뒤의 창이 찍히므로 None."""
    return None if hidden_from_capture(h) else grab(h)


def app_path(exe: str) -> str:
    import winreg

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                return winreg.QueryValue(k, None).strip('"')
        except OSError:
            continue
    raise RuntimeError(f"이 PC에 {exe}가 없어요")


def whole_pdf(path: Path) -> bytes:
    """다 써진 PDF 의 내용. 아직 쓰는 중이면 빈 값."""
    try:
        data = path.read_bytes()
    except OSError:
        return b""
    return data if data.startswith(b"%PDF") and b"%%EOF" in data[-64:] else b""


def is_save_dialog(cls: str, title: str) -> bool:
    return cls == "#32770" and ("저장" in title or "Save" in title)


def fill_save_dialog(h: int, path: Path) -> bool:
    """저장 창의 이름 칸에 경로를 넣고 [저장]. 인쇄 저장 창은 UIA 로 읽다 멈춘 적이 있어(11/16) 창 메시지로만 한다."""
    import win32con
    import win32gui

    boxes: list[int] = []

    def look(c: int, _: Any) -> bool:
        if win32gui.GetClassName(c) == "Edit" and win32gui.IsWindowVisible(c):
            up, names = win32gui.GetParent(c), []
            while up and up != h:
                names.append(win32gui.GetClassName(up))
                up = win32gui.GetParent(up)
            if "ComboBox" in names and "Address Band Root" not in names:
                boxes.append(c)
        return True
    win32gui.EnumChildWindows(h, look, None)
    ok = win32gui.GetDlgItem(h, win32con.IDOK)
    if not boxes or not ok:
        return False
    win32gui.SendMessageTimeout(boxes[0], win32con.WM_SETTEXT, 0, str(path), win32con.SMTO_ABORTIFHUNG, 3000)
    win32gui.PostMessage(ok, win32con.BM_CLICK, 0, 0)
    return True


class EdgeBox:
    """붙여 넣어 볼 Edge 창. 175 에서 메모장은 업무용 앱이라 '등록하지 않은 앱'이 되지 못한다(12/28).

    붙은 글자를 페이지가 창 제목으로 옮겨 적어, 창 제목만 읽어 확인한다.
    """
    PAGE = ("<title>{0}</title><body style='font:20px sans-serif;margin:30px'><p>등록하지 않은 앱(Microsoft Edge)에 붙여 넣기</p>"
            "<textarea autofocus style='font:20px sans-serif;width:90%;height:200px' onblur='this.focus()' "
            "oninput=\"document.title='{0} '+this.value\"></textarea>")

    def __init__(self) -> None:
        import uuid
        from urllib.parse import quote

        import win32gui

        self.mark = "CLIPBOX-" + uuid.uuid4().hex[:8]
        subprocess.Popen([app_path("msedge.exe"), "--app=data:text/html;charset=utf-8," + quote(self.PAGE.format(self.mark)), "--window-size=900,500", "--no-first-run"])
        self.h = until(lambda: next((h for h in tops() if self.mark in win32gui.GetWindowText(h)), 0), 20, "붙여 넣어 볼 Edge 창") or 0

    def paste(self, want: str) -> dict:
        """{pasted: True/False/None(다루지 못함)}"""
        import win32gui
        from pywinauto import keyboard

        if not self.h or not front(self.h):
            return {"pasted": None}
        keyboard.send_keys("^a^v")
        return {"pasted": bool(until(lambda: want in win32gui.GetWindowText(self.h), 3, "Edge에 붙은 글자", 0.2))}

    def shot(self) -> Any:
        return still(self.h) if self.h and not hidden_from_capture(self.h) else None

    def close(self) -> None:
        import win32con
        import win32gui

        if self.h and win32gui.IsWindow(self.h):
            win32gui.PostMessage(self.h, win32con.WM_CLOSE, 0, 0)
            until(lambda: not win32gui.IsWindow(self.h), 6, "Edge 창 닫힘")


class Notices:
    """에이전트가 새로 띄운 안내를 찍어 두고 닫는다. 다른 프로그램의 창은 차단 문구가 있는 대화상자만 다룬다.

    Word 가 띄운 대화상자는 문구를 몰라도 3초 넘게 남으면 적어 두고 닫는다. 닫지 않으면 Word 가 답을 기다리며 멈춘다.
    """
    WAIT = 3.0
    WORD = ("winword.exe", "splwow64.exe")
    BUSY = ("인쇄 중", "인쇄하는 중", "Printing")

    def __init__(self, save_to: Path | None = None) -> None:
        self.save_to = save_to   # 인쇄 결과를 저장할 곳을 묻는 창이 뜨면 채울 경로
        self.found: list[tuple[str, Any]] = []
        self.other: list[tuple[str, Any]] = []   # 차단인지 알 수 없는 Word 창
        self._stop, self._seen, self.every = threading.Event(), set(tops()), 0.25
        self._first: dict[int, float] = {}
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> "Notices":
        self._thread.start()
        return self

    def __exit__(self, *_a: Any) -> None:
        self._stop.set()
        self._thread.join(3)

    @property
    def blocked(self) -> tuple[str, Any] | None:
        return next((f for f in list(self.found) if any(w in f[0] for w in BLOCK_WORDS)), None)

    def _run(self) -> None:
        while not self._stop.is_set():
            for h in tops():
                if h not in self._seen:
                    try:
                        self._look(h, time.monotonic())
                    except Exception:   # noqa: BLE001 - 보는 사이 닫힌 창
                        self._seen.add(h)
            self._stop.wait(self.every)

    def _look(self, h: int, at: float) -> None:
        from ..windows import agent_popups as ap

        exe, cls, text = about(h)
        agent, dialog = exe.startswith(ap.AGENT_EXE_PREFIX), cls == "#32770"
        old = at - self._first.setdefault(h, at) >= self.WAIT
        if (agent and text) or (dialog and any(w in text for w in BLOCK_WORDS)):
            self.found.append((text, visible_grab(h)))
        elif self.save_to and exe in self.WORD and is_save_dialog(cls, text[:40]):
            if fill_save_dialog(h, self.save_to):
                self.save_to = None
                self._seen.add(h)
            elif old:
                self.other.append(("저장 창의 이름 칸을 찾지 못함", None))
                self._seen.add(h)
                dismiss(h)
            return
        elif old and dialog and exe in self.WORD and not any(w in text for w in self.BUSY):
            self.other.append((text or "글자를 읽을 수 없는 창", visible_grab(h)))
        else:
            if old and not (dialog and exe in self.WORD):
                self._seen.add(h)   # 막 뜬 창은 글자가 비어 있을 수 있어 잠시 더 본다
            return
        self._seen.add(h)
        if dialog:
            dismiss(h)


def outcome(done: bool, n: Notices, error: str = "") -> Try:
    hit = n.blocked
    if n.other and not hit:
        error = f"Word가 띄운 창: {n.other[0][0]}" + (f" / {error}" if error else "")
        return Try(done, "", n.other[0][1], error)
    return Try(done and not hit and not error, hit[0] if hit else "", hit[1] if hit else None, error)


# --------------------------------------------------------------------------
# Word
# --------------------------------------------------------------------------
class Word:
    def __init__(self) -> None:
        from .. import office

        self.before = office._office_pids()
        self.docs: list[Any] = []

    def __enter__(self) -> "Word":
        return self

    def __exit__(self, *_a: Any) -> None:
        from .. import office

        app = None
        for d in self.docs:
            try:
                app = d.Application
                d.Close(0)
            except Exception:   # noqa: BLE001 - 이미 닫힘
                pass
        self.docs = []
        if "WINWORD.EXE" in self.before.values():   # 사람이 쓰던 Word 는 끄지 않는다
            return
        try:
            if app is not None and app.Documents.Count == 0:
                app.Quit(0)
        except Exception:   # noqa: BLE001
            pass
        until(lambda: not self._mine(), 8, "Word 끝남")
        if self._mine():
            office._kill_new(self.before)

    def _mine(self) -> list[int]:
        from .. import office

        return [p for p, name in office._office_pids().items() if p not in self.before and name == "WINWORD.EXE"]

    @staticmethod
    def _exe() -> str:
        return app_path("Winword.exe")

    @staticmethod
    def _running(path: Path) -> Any:
        """열려 있는 그 문서. 없으면 None(새로 열지 않는다)."""
        import pythoncom
        import win32com.client

        table, ctx = pythoncom.GetRunningObjectTable(), pythoncom.CreateBindCtx(0)
        for m in table:
            try:
                if os.path.normcase(m.GetDisplayName(ctx, None)) == os.path.normcase(str(path)):
                    return win32com.client.Dispatch(table.GetObject(m).QueryInterface(pythoncom.IID_IDispatch))
            except Exception:   # noqa: BLE001
                continue
        return None

    def open(self, path: Path) -> Any:
        subprocess.Popen([self._exe(), "/q", str(path)])
        doc = until(lambda: self._running(path), 60, "Word에서 문서 열림", 0.6)
        if doc is None:
            raise RuntimeError(f"Word에서 60초 안에 문서가 열리지 않음: {path.name}")
        doc.Application.DisplayAlerts = 0
        self.docs.append(doc)
        return doc

    @staticmethod
    def add(doc: Any, text: str) -> None:
        doc.Content.InsertAfter("\n" + text)

    @staticmethod
    def text(doc: Any) -> str:
        return str(doc.Content.Text)

    @staticmethod
    def copy(doc: Any) -> None:
        doc.Content.Copy()

    @staticmethod
    def paste(doc: Any) -> None:
        def go() -> bool:
            try:
                end = doc.Content.End - 1
                doc.Range(end, end).Paste()
                return True
            except Exception:   # noqa: BLE001 - 복사한 직후의 Word 는 잠깐 답하지 않는다
                return False
        if not until(go, 8, "Word에 붙여 넣기", 0.5):
            raise RuntimeError("Word에 붙여 넣지 못함")

    @staticmethod
    def _com(fn: Callable[[], Any]) -> str:
        try:
            fn()
            return ""
        except Exception as exc:   # noqa: BLE001 - 왜 안 됐는지가 결과
            info = getattr(exc, "excepinfo", None)
            return str((info and info[2]) or exc)[:200]

    def save(self, doc: Any) -> Try:
        with Notices() as n:
            err = self._com(doc.Save)
            until(lambda: doc.Saved or n.blocked, 5, "저장 끝남")
        return outcome(bool(doc.Saved), n, err)

    def save_as(self, doc: Any, path: Path) -> Try:
        with Notices() as n:
            err = self._com(lambda: doc.SaveAs2(str(path)))
            until(lambda: listed(path) or n.blocked, 3 if err else 10, "저장한 파일")
        return outcome(listed(path), n, err)

    def print_pdf(self, doc: Any, *paths: Path) -> Try:
        """Windows 기본 PDF 프린터로 인쇄한다. 결과 파일은 data 에 담는다. Word 가 바꾸는 기본 프린터는 되돌린다.

        저장할 곳은 차례로 써 본다 - 인쇄 서비스가 문서함에 못 쓸 수도, PC 저장이 막혀 있을 수도 있다.
        """
        app, first = doc.Application, None
        old = app.ActivePrinter
        try:
            err = self._com(lambda: setattr(app, "ActivePrinter", PDF_PRINTER))
            if err:
                raise RuntimeError(f"'{PDF_PRINTER}'를 고르지 못함: {err}")
            for path in paths:
                with Notices(save_to=path) as n:
                    err = self._com(lambda: doc.PrintOut(Background=False, OutputFileName=str(path), PrintToFile=True))
                    until(lambda: (listed(path) and path.stat().st_size) or n.blocked, 5 if err else 25, "인쇄 결과")
                    done = bool(listed(path) and path.stat().st_size)
                    data = until(lambda: whole_pdf(path), 10, "PDF 다 쓰기") or b"" if done else b""
                got = outcome(done, n, err)
                got.data = data
                if got.ok:
                    return got
                first = first or got
                if n.blocked and not any(w in n.blocked[0] for w in ("저장", "디스크")):
                    break   # 인쇄 자체가 막혔다
            return first
        finally:
            self._com(lambda: setattr(app, "ActivePrinter", old))

    @staticmethod
    def shot(doc: Any) -> Any:
        """문서 창. 캡처 금지 정책으로 검게 나오거나 빠지면 증거가 되지 않아 None."""
        doc.Activate()
        h = doc.ActiveWindow.Hwnd
        img = still(h)
        return None if hidden_from_capture(h) or img is None or black_ratio(img) >= BLACK else img


# --------------------------------------------------------------------------
def saved_login() -> dict:
    """에이전트 로그인 창에 저장된 서버와 계정. 웹에서 켠 에이전트는 다를 수 있어 참고로만 쓴다. 비밀번호 값은 읽지 않는다."""
    import winreg

    from ..windows.pages.tray import saved_site

    site, login = saved_site(), ""
    for path in ([rf"Software\NetID\PlusDrive\Connections\{site['site']}"] if site["site"] else []) + [r"Software\NetID\PlusDrive"]:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                login = login or str(winreg.QueryValueEx(k, "szLoginID")[0] or "")
        except OSError:
            continue
    return {"server": site["server"], "login": login}


class Pc(risk_probe.Pc):
    """측정용 Pc 의 서버 확인, 문서함, 정책 새로고침, 캡처 금지 확인(view)을 그대로 쓴다."""

    def facts(self) -> dict:
        from ..drives import mounted_drives
        from ..product_version import detect_version
        from ..windows.pages.tray import plusdrive_running

        want = {"개인문서함": "personal", "공유문서함": "shared"}
        drives = {d.label: d.root for d in mounted_drives() if d.label}
        saved = saved_login()
        return {"version": detect_version(), "running": bool(plusdrive_running()), "servers": self.agent_servers(), "saved_server": saved["server"], "saved_login": saved["login"], "drives": drives,
                **{key: drives.get(label, "") for label, key in want.items()}}

    def shortcuts(self) -> list[str]:
        """시작 메뉴와 바탕화면에서 이 제품을 가리키는 바로가기."""
        import win32com.client

        sh, out = win32com.client.Dispatch("WScript.Shell"), []
        for label, names in (("바탕화면", ("Desktop", "AllUsersDesktop")), ("시작메뉴", ("Programs", "AllUsersPrograms"))):
            for name in names:
                for p in Path(sh.SpecialFolders(name)).rglob("*.lnk"):
                    if "\\netid\\plusdrive\\" in str(sh.CreateShortcut(str(p)).TargetPath).lower():
                        out.append(f"{label}: {p.stem}")
        return sorted(set(out))

    @contextmanager
    def explorer(self, where: Path | str) -> Iterator[Any]:
        """새 탐색기 창을 열고 끝나면 그 창만 닫는다."""
        import win32com.client

        sh = win32com.client.Dispatch("Shell.Application")
        before = {w.HWND for w in sh.Windows()}
        subprocess.Popen(["explorer.exe", str(where)])
        win = until(lambda: next((w for w in sh.Windows() if w.HWND not in before and not w.Busy and w.Document), None), 20, "탐색기 창")
        if win is None:
            raise RuntimeError("탐색기 창이 열리지 않음")
        try:
            yield win
        finally:
            win.Quit()

    def folder_shot(self, where: Path | str) -> Any:
        with self.explorer(where) as w:
            if isinstance(where, Path):
                until(lambda: w.Document.Folder.Items().Count >= len(os.listdir(where)), 8, "파일 목록")
            return still(w.HWND)

    def copy(self, src: Path, folder: Path, seconds: float = 20) -> Try:
        """탐색기 프로그램이 복사하게 한다."""
        dst = folder / src.name

        def there() -> bool:
            return listed(dst) and (dst.is_dir() or dst.stat().st_size == src.stat().st_size)
        with self.explorer(folder) as w, Notices() as n:
            w.Document.Folder.CopyHere(str(src), 4 | 16 | 1024)   # 진행 창 없음, 모두 예, 오류 창 없음
            until(lambda: there() or n.blocked, seconds, "복사한 파일")
        return outcome(there(), n)

    def word(self) -> Word:
        return Word()

    @staticmethod
    def pdf_image(data: bytes) -> Any:
        from .pdf_view import page_image

        return page_image(data)

    @staticmethod
    def notices() -> Notices:
        return Notices()

    def plain_app(self) -> EdgeBox:
        return EdgeBox()

    def clipboard(self, text: str | None = None) -> str:
        """글자를 넣거나(이 도구도 등록하지 않은 앱이다) 지금 글자를 읽는다."""
        import win32clipboard

        from ..windows import clipboard

        if text is None:
            return str(clipboard.read().get("text") or "")

        def put() -> bool:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, 13)
            finally:
                win32clipboard.CloseClipboard()
            return True
        until(put, 5, "클립보드에 넣기")
        return text

    def close_office(self, before: dict) -> None:
        from .. import office

        office._kill_new(before)

    def stuck(self) -> tuple[str, Any]:
        """시간이 넘었을 때 무엇이 떠 있었나 → (창 이름들, 앞 창 그림). 다른 프로그램 창의 이름은 적지 않는다."""
        import win32gui

        from ..windows import agent_popups as ap

        names, last = [], None
        for h in tops():
            exe, cls, text = about(h)
            if exe in Notices.WORD or (exe.startswith(ap.AGENT_EXE_PREFIX) and text):
                names.append(f"{exe} {win32gui.GetWindowText(h) or text[:60] or cls}")
                last = last or (h if cls == "#32770" else None)
        return ", ".join(names)[:300], visible_grab(last) if last else None

    def office_now(self) -> dict:
        from .. import office

        return office._office_pids()
