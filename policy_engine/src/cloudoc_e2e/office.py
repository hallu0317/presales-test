"""Office(Word·Excel·PowerPoint)를 **COM** 으로 다룬다 — 화면을 누르지 않는다(마우스·좌표 없음).

실측(2026-10-21, scripts/probe_office_com.py, VM W:\\품질보증팀): 세 앱 모두 만들기·저장 → 다시 열어 읽기 → 덧붙여 저장 →
다시 읽기가 됐다(단계마다 2~6초, 안내 창 없음). 저장된 파일은 보통 Office 파일(앞 바이트 'PK')이었다.
걱정: Office 가 안내 창(보호된 보기·라이선스)을 띄우거나 ClouDoc 이 저장을 가로채면 COM 호출이 멈춘다 → 호출마다 기한을 두고
(별도 스레드), 멈추면 OfficeTimeout 을 낸다. 앱은 매번 새 인스턴스(DispatchEx)로 띄우고 끝나면 Quit 한다.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from .core.errors import PreconditionNotMet

#: 앱 키 → (확장자, 표시 이름). 표시 이름은 팀 TC 글자 그대로
APPS: dict[str, tuple[str, str]] = {"word": ("docx", "MS Word"), "excel": ("xlsx", "MS Excel"), "ppt": ("pptx", "MS Powerpoint")}


class OfficeTimeout(RuntimeError):
    """COM 호출이 기한 안에 안 끝남(안내 창 등으로 멈춤)."""


class OfficeBlocked(OfficeTimeout, PreconditionNotMet):
    """Office 안내 창(제품 키 입력·인증 마법사 등)을 닫아도 계속 막힘 — 이 PC 의 Office 환경 문제(제품 결함 아님 → skip/N/T)."""


log = logging.getLogger("cloudoc.office")

OFFICE_EXE = ("WINWORD.EXE", "EXCEL.EXE", "POWERPNT.EXE")
#: Office 본 창(문서 창) 클래스 — 이것과 아래 꾸밈 창은 안내 창으로 보지 않는다
_MAIN_CLASSES = ("OpusApp", "XLMAIN", "PPTFrameClass")
_SKIP_CLASS_PREFIX = ("MSO_BORDEREFFECT", "Net UI Tool Window")


def _office_pids() -> dict[int, str]:
    """지금 떠 있는 Office 프로세스 {pid: exe}(test_screen_capture_control 과 같은 방식 — psutil 은 전용 환경에 없을 수 있다)."""
    import win32api
    import win32con
    import win32process
    out: dict[int, str] = {}
    for pid in win32process.EnumProcesses():
        try:
            hp = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid)
            try:
                name = win32process.GetModuleFileNameEx(hp, 0).rsplit("\\", 1)[-1].upper()
            finally:
                win32api.CloseHandle(hp)
        except Exception:
            continue
        if name in OFFICE_EXE:
            out[pid] = name
    return out


def _close_nags(before: dict[int, str], closed: dict[int, str]) -> None:
    """★ 11/25 팀원 PC: 정품 키가 없는 Office 가 '제품 키 입력' 창을 띄워 화면 없이 띄운 Word 의 저장이 60초 멈췄다
    (사용자: X 로 닫으면 원래대로 쓸 수 있음). 이 호출이 띄운 Office 프로세스(before 에 없던 것)의 **보이는 창** 중 본 창이 아닌 것을
    제목줄 닫기(WM_CLOSE = X)로 닫는다. 제목 글자로 짐작하지 않고 '누가 띄운 창인가'로 찾는다 — 사용자가 켜 둔 Office 는 안 건드림.
    닫은 창은 closed {핸들: '제목 | 클래스'} 에 남긴다."""
    import win32con
    import win32gui
    import win32process
    ours = {p for p in _office_pids() if p not in before}
    if not ours:
        return

    def each(h, _):
        try:
            if h in closed or not win32gui.IsWindowVisible(h):
                return True
            if win32process.GetWindowThreadProcessId(h)[1] not in ours:
                return True
            cls = win32gui.GetClassName(h)
            if cls in _MAIN_CLASSES or cls.startswith(_SKIP_CLASS_PREFIX):
                return True
            what = f"{win32gui.GetWindowText(h) or '(제목 없음)'} | {cls}"
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
            closed[h] = what
            log.info("Office 안내 창 닫음(X): %s", what)
        except Exception:
            pass
        return True
    win32gui.EnumWindows(each, None)


def _kill_new(before: dict[int, str]) -> list[str]:
    """이 호출이 띄웠는데 멈춘 Office 프로세스를 끝낸다 — 화면 없이 떠 있어 사람 눈에 안 보이고, 남으면 다음 Office 테스트도 막힌다."""
    import win32api
    import win32con
    done = []
    for pid, name in _office_pids().items():
        if pid in before:
            continue
        try:
            hp = win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, pid)
            win32api.TerminateProcess(hp, 1)
            win32api.CloseHandle(hp)
            done.append(f"{name}({pid})")
        except Exception as exc:
            done.append(f"{name}({pid}) 못 끝냄 {type(exc).__name__}")
    return done


def _run(fn: Callable[[], object], timeout: float, *, close_nags: bool = True) -> object:
    box: dict = {}

    def work():
        import gc

        import pythoncom
        pythoncom.CoInitialize()
        try:
            box["value"] = fn()
        except Exception as exc:   # 호출한 스레드로 넘긴다
            # ★ 11/10 140453 crash_trace: Word 를 끄는 중 COM 실패(0x800706BA 등) 뒤 이 스레드에서 access violation 으로 파이썬이 죽었다 —
            #   예외의 traceback 이 COM 개체(Word)를 붙잡은 채 CoUninitialize 뒤 다른 스레드에서 풀린 것으로 본다(가정) →
            #   traceback 을 떼고(개체 참조 끊음) 넘긴다
            try:
                box["error"] = type(exc)(*getattr(exc, "args", ()))
            except Exception:
                box["error"] = RuntimeError(f"{type(exc).__name__}: {exc}"[:300])
            del exc
        finally:
            gc.collect()   # 이 스레드에서 만든 COM 개체는 이 스레드에서(초기화 풀기 전에) 놓는다
            pythoncom.CoUninitialize()

    before = _office_pids() if close_nags else {}
    closed: dict[int, str] = {}
    th = threading.Thread(target=work, daemon=True)
    th.start()
    deadline = time.monotonic() + timeout
    # 끝나기를 기다리면서(1초마다) 그사이 뜬 Office 안내 창을 닫는다 — 기다리는 대상은 작업 스레드가 끝나는 것
    while th.is_alive() and time.monotonic() < deadline:
        th.join(min(1.0, max(0.0, deadline - time.monotonic())))
        if close_nags and th.is_alive():
            _close_nags(before, closed)
    if th.is_alive():
        killed = _kill_new(before) if close_nags else []
        nags = list(closed.values())
        msg = (f"{timeout:.0f}초 안에 안 끝남"
               + (f" — Office 안내 창을 닫아도 막힘: {nags}" if nags else " — Office 안내 창 등으로 멈춤")
               + (f" · 멈춘 Office 끝냄 {killed}" if killed else " (Office 프로세스가 남아 있을 수 있음)"))
        log.warning(msg)
        if nags:   # 안내 창이 뜨는 PC(정품 키 없음 등) — 제품 결함이 아니라 이 PC 의 Office 환경
            raise OfficeBlocked(msg + " — 이 PC 의 Office 정품 인증·안내 창 문제라 확인 못 함")
        raise OfficeTimeout(msg)
    if closed:
        log.info("Office 안내 창 %d개 닫고 계속함: %s", len(closed), list(closed.values()))
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _word():
    import win32com.client as w
    app = w.DispatchEx("Word.Application")
    app.Visible, app.DisplayAlerts = False, 0
    return app


def _excel():
    import win32com.client as w
    app = w.DispatchEx("Excel.Application")
    app.Visible, app.DisplayAlerts = False, False
    return app


def _ppt():
    import win32com.client as w
    return w.DispatchEx("PowerPoint.Application")   # Visible=False 를 못 둔다 — 문서를 창 없이(WithWindow=False) 연다


def create(app: str, path: Path, text: str, *, timeout: float = 60.0) -> None:
    """새 문서에 text 를 넣어 path 로 저장(SaveAs)."""
    p = str(path)

    def word():
        a = _word()
        try:
            d = a.Documents.Add()
            d.Content.Text = text
            d.SaveAs2(p, FileFormat=16)
            d.Close(False)
        finally:
            a.Quit()

    def excel():
        a = _excel()
        try:
            wb = a.Workbooks.Add()
            wb.Worksheets(1).Range("A1").Value = text
            wb.SaveAs(p, FileFormat=51)
            wb.Close(False)
        finally:
            a.Quit()

    def ppt():
        a = _ppt()
        try:
            pr = a.Presentations.Add(WithWindow=False)
            pr.Slides.Add(1, 12).Shapes.AddTextbox(1, 50, 50, 400, 50).TextFrame.TextRange.Text = text
            pr.SaveAs(p, 24)
            pr.Close()
        finally:
            a.Quit()

    _run({"word": word, "excel": excel, "ppt": ppt}[app], timeout)


def copy_and_read(app: str, text: str, reader: Callable[[], object], *, timeout: float = 60.0) -> dict:
    """그 앱(COM, 화면 없이)의 새 문서에 text 를 넣고 **그 앱이 복사**(Word 본문 · Excel A1 · PowerPoint 글상자) → 앱을 연 채로
    reader()(다른 프로그램 = 이 python 이 클립보드 읽기)를 부른다 → 닫는다. {copied, read, error?}.
    ★ 앱이 닫히면 클립보드 내용이 사라지거나 바뀔 수 있어(Excel 은 붙여 넣을 때 그려 줌) 열어 둔 채 읽는다."""
    out: dict = {"copied": False}

    def word():
        a = _word()
        try:
            d = a.Documents.Add()
            d.Content.Text = text
            d.Content.Copy()
            out["copied"] = True
            out["read"] = reader()
            d.Close(False)
        finally:
            a.Quit()

    def excel():
        a = _excel()
        try:
            wb = a.Workbooks.Add()
            cell = wb.Worksheets(1).Range("A1")
            cell.Value = text
            cell.Copy()
            out["copied"] = True
            out["read"] = reader()
            a.CutCopyMode = False
            wb.Close(False)
        finally:
            a.Quit()

    def ppt():
        a = _ppt()
        try:
            pr = a.Presentations.Add(WithWindow=False)
            rng = pr.Slides.Add(1, 12).Shapes.AddTextbox(1, 50, 50, 400, 50).TextFrame.TextRange
            rng.Text = text
            rng.Copy()
            out["copied"] = True
            out["read"] = reader()
            pr.Close()
        finally:
            a.Quit()

    try:
        _run({"word": word, "excel": excel, "ppt": ppt}[app], timeout)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


def copy_repeat(app: str, attempt: Callable[[str], dict], *, stop: Callable[[dict], bool],
                max_seconds: float = 40.0, prefix: str = "E2E") -> dict:
    """그 앱을 **한 번 띄워 둔 채** 되풀이해 새 글자를 넣고 그 앱이 복사 → attempt(글자)(다른 앱에 붙여 보기 등) 를 부른다.
    stop(attempt 결과)이 참이거나 max_seconds 가 지나면 멈춘다. {tries: [{t, want, …attempt 결과}], launched_s, error?}.
    ★ 10/29 사용자 손 확인: 클립보드 복사 제어는 앱을 **켜자마자** 복사하면 안 막히고 **약 5초 지나서**부터 막힌다 — 띄운 뒤 시간에
      따른 변화를 보려고 한 인스턴스로 되풀이한다(t = 띄운 뒤 초)."""
    import uuid
    out: dict = {"tries": []}

    def loop(set_text: Callable[[str], None], copy: Callable[[], None]) -> None:
        t0 = time.monotonic()
        while True:
            want = f"{prefix}-{app}-{uuid.uuid4().hex[:6]}"
            set_text(want)
            copy()
            r = {"t": round(time.monotonic() - t0, 1), "want": want, **attempt(want)}
            out["tries"].append(r)
            if stop(r) or time.monotonic() - t0 >= max_seconds:
                return   # 쉬지 않고 바로 다음 복사 — 붙여 보기 한 번이 1~2초라 그 자체가 간격(고정 대기 안 씀)

    def word():
        a = _word()
        try:
            d = a.Documents.Add()

            def set_text(x):
                d.Content.Text = x
            loop(set_text, lambda: d.Content.Copy())
            d.Close(False)
        finally:
            a.Quit()

    def excel():
        a = _excel()
        try:
            wb = a.Workbooks.Add()
            cell = wb.Worksheets(1).Range("A1")

            def set_text(x):
                cell.Value = x
            loop(set_text, lambda: cell.Copy())
            a.CutCopyMode = False
            wb.Close(False)
        finally:
            a.Quit()

    def ppt():
        a = _ppt()
        try:
            pr = a.Presentations.Add(WithWindow=False)
            rng = pr.Slides.Add(1, 12).Shapes.AddTextbox(1, 50, 50, 400, 50).TextFrame.TextRange

            def set_text(x):
                rng.Text = x
            loop(set_text, lambda: rng.Copy())
            pr.Close()
        finally:
            a.Quit()

    try:
        _run({"word": word, "excel": excel, "ppt": ppt}[app], max_seconds + 90.0)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


#: 앱의 주 창 클래스(화면에 띄웠을 때 찾는다)
WINDOW_CLASS = {"word": "OpusApp", "excel": "XLMAIN", "ppt": "PPTFrameClass"}


def hold_visible(app: str, observe: Callable[[int, float], dict], *, stop: Callable[[dict], bool], max_seconds: float = 30.0,
                 text: str = "E2E") -> dict:
    """그 앱을 **화면에 띄워**(Visible) 새 문서에 text 를 넣고, 창이 뜨면 observe(창 핸들, 띄운 뒤 초)를 되풀이한다 →
    stop(결과)이 참이거나 max_seconds 가 지나면 닫는다. {window, samples: [{t, …}], error?}.
    화면 캡처 금지처럼 **창 자체**에 걸리는 정책을 보려고(10/29). 창은 띄운 뒤 찾은 새 주 창(클래스 WINDOW_CLASS)."""
    import win32gui
    out: dict = {"samples": []}
    cls = WINDOW_CLASS[app]

    def mains() -> set[int]:
        found: list[int] = []
        win32gui.EnumWindows(lambda h, _: (found.append(h) if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == cls else None) or True, None)
        return set(found)

    def watch(t0: float, before: set[int]) -> None:
        from .core.errors import TimeoutExpiredError
        from .core.waits import wait_until
        try:
            h = wait_until(lambda: next(iter(mains() - before), None), timeout=15.0, poll=0.2, description=f"{cls} 창")
        except TimeoutExpiredError:
            h = 0
        out["window"] = h
        if not h:
            out["error"] = f"{cls} 창이 15초 안에 안 보임"
            return
        while True:
            r = {"t": round(time.monotonic() - t0, 1), **observe(h, time.monotonic() - t0)}
            out["samples"].append(r)
            if stop(r) or time.monotonic() - t0 >= max_seconds:
                return

    def word():
        before = mains()
        a = _word()
        try:
            d = a.Documents.Add()
            d.Content.Text = text
            a.Visible = True
            watch(time.monotonic(), before)
            d.Close(False)
        finally:
            a.Quit()

    def excel():
        before = mains()
        a = _excel()
        try:
            wb = a.Workbooks.Add()
            wb.Worksheets(1).Range("A1").Value = text
            a.Visible = True
            watch(time.monotonic(), before)
            wb.Close(False)
        finally:
            a.Quit()

    def ppt():
        before = mains()
        a = _ppt()
        try:
            pr = a.Presentations.Add(WithWindow=True)
            pr.Slides.Add(1, 12).Shapes.AddTextbox(1, 50, 50, 400, 50).TextFrame.TextRange.Text = text
            watch(time.monotonic(), before)
            pr.Close()
        finally:
            a.Quit()

    try:   # 화면에 띄운 앱 — 도구 창(리본 팝업 등)을 안내 창으로 잘못 닫지 않게 여기선 안 닫는다(이 함수를 쓰는 테스트가 따로 닫음)
        _run({"word": word, "excel": excel, "ppt": ppt}[app], max_seconds + 90.0, close_nags=False)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


def create_pdf(path: Path, text: str, *, timeout: float = 60.0) -> None:
    """text 한 줄짜리 PDF — Word 로 새 문서를 만들어 PDF 로 저장(SaveAs2 FileFormat=17, wdFormatPDF). 11/09 보안 문서 열기 안내 테스트."""
    p = str(path)

    def word():
        a = _word()
        try:
            d = a.Documents.Add()
            d.Content.Text = text
            d.SaveAs2(p, FileFormat=17)
            d.Close(False)
        finally:
            a.Quit()
    _run(word, timeout)


def read(app: str, path: Path, *, timeout: float = 60.0) -> str:
    """읽기 전용으로 열어 글(Word 본문 · Excel A1 · PowerPoint 첫 슬라이드 첫 도형)을 돌려준다. 공백·줄바꿈은 한 칸으로."""
    p = str(path)

    def word():
        a = _word()
        try:
            d = a.Documents.Open(p, ReadOnly=True)
            t = d.Content.Text
            d.Close(False)
            return t
        finally:
            a.Quit()

    def excel():
        a = _excel()
        try:
            wb = a.Workbooks.Open(p, ReadOnly=True)
            t = wb.Worksheets(1).Range("A1").Value
            wb.Close(False)
            return t
        finally:
            a.Quit()

    def ppt():
        a = _ppt()
        try:
            pr = a.Presentations.Open(p, ReadOnly=True, WithWindow=False)
            t = pr.Slides(1).Shapes(1).TextFrame.TextRange.Text
            pr.Close()
            return t
        finally:
            a.Quit()

    return " ".join(str(_run({"word": word, "excel": excel, "ppt": ppt}[app], timeout) or "").split())


def append(app: str, path: Path, text: str, *, timeout: float = 60.0) -> None:
    """열어서 글 끝에 text 를 덧붙이고 같은 이름으로 저장(Save)."""
    p = str(path)

    def word():
        a = _word()
        try:
            d = a.Documents.Open(p)
            d.Content.InsertAfter(text)
            d.Save()
            d.Close(False)
        finally:
            a.Quit()

    def excel():
        a = _excel()
        try:
            wb = a.Workbooks.Open(p)
            c = wb.Worksheets(1).Range("A1")
            c.Value = str(c.Value) + text
            wb.Save()
            wb.Close(False)
        finally:
            a.Quit()

    def ppt():
        a = _ppt()
        try:
            pr = a.Presentations.Open(p, WithWindow=False)
            tr = pr.Slides(1).Shapes(1).TextFrame.TextRange
            tr.Text = tr.Text + text
            pr.Save()
            pr.Close()
        finally:
            a.Quit()

    _run({"word": word, "excel": excel, "ppt": ppt}[app], timeout)


def installed(app: str) -> bool:
    """그 Office 앱이 COM 으로 등록돼 있는가(레지스트리 ProgID — 띄우지 않는다)."""
    import winreg
    progid = {"word": "Word.Application", "excel": "Excel.Application", "ppt": "PowerPoint.Application"}[app]
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\CLSID"))
        return True
    except OSError:
        return False


def timed(fn: Callable[[], object]) -> tuple[object, float]:
    start = time.monotonic()
    v = fn()
    return v, round(time.monotonic() - start, 1)
