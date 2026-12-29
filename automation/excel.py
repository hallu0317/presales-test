"""Excel로 테스트 파일을 수정하고 읽는다. 이 프로그램이 새로 띄운 Excel만 다룬다.

사용자가 파일을 열어 고치고 저장하는 것과 같게 하려고, 파일을 직접 쓰지 않고 Excel에 시킨다.
"""
import gc
import threading
import time
from pathlib import Path

from tests.base import StepFailed, StopRequested

TIMEOUT = 90                                    # Excel 작업 하나를 기다리는 최대 시간(초)
BUSY = (-2147418111, -2147417846)               # Excel이 바빠서 요청을 거절했을 때의 오류 번호
XL_UP = -4162                                   # 위쪽으로 마지막 값이 있는 칸 찾기


def call(action):
    """Excel이 바쁘다고 거절하면 잠시 뒤 다시 요청한다."""
    import pywintypes
    for _ in range(40):
        try:
            return action()
        except pywintypes.com_error as error:
            if error.hresult not in BUSY:
                raise
            time.sleep(0.25)
    return action()


def excel_pids() -> set:
    import psutil
    return {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").upper() == "EXCEL.EXE"}


def run(work, stop_event, visible: bool):
    """새 Excel을 띄워 work(excel)를 실행하고 닫는다. 응답이 없으면 그 Excel만 끝낸다."""
    import psutil
    before, box = excel_pids(), {}

    def body():
        import pythoncom
        import win32com.client
        import win32process
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        app = None
        try:
            app = win32com.client.DispatchEx("Excel.Application")
            box["pid"] = win32process.GetWindowThreadProcessId(call(lambda: app.Hwnd))[1]
            call(lambda: setattr(app, "DisplayAlerts", False))
            call(lambda: setattr(app, "Visible", visible))
            box["value"] = work(app)
        except StepFailed as error:
            box["error"] = error
        except Exception as error:
            box["error"] = StepFailed("Excel 작업 실패", f"{type(error).__name__}: {error}")
        finally:
            try:
                if app is not None:
                    call(app.Quit)
            except Exception:
                pass
            app = None
            gc.collect()        # Excel을 붙잡고 있는 참조를 놓아야 프로그램이 완전히 닫힌다.
            pythoncom.CoUninitialize()

    thread = threading.Thread(target=body, daemon=True)
    thread.start()
    deadline = time.monotonic() + TIMEOUT
    while thread.is_alive() and time.monotonic() < deadline and not stop_event.is_set():
        thread.join(0.3)
    if thread.is_alive():
        pid = box.get("pid")
        if pid and pid not in before:   # 사용자가 열어 둔 Excel은 건드리지 않는다.
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass
        if stop_event.is_set():
            raise StopRequested
        raise StepFailed("Excel 응답 없음", f"{TIMEOUT}초 안에 끝나지 않음. Excel에 안내 창(정품 인증, 복구 등)이 떠 있는지 확인하세요")
    if "error" in box:
        raise box["error"]
    return box["value"]


def add_line(path: Path, text: str, stop_event, on_edited) -> str:
    """첫 시트의 A열 마지막 줄 아래에 text를 넣고 저장한다. 수정하기 전의 마지막 줄을 돌려준다.

    on_edited(창 번호): 저장하기 직전에 부른다. (캡처용)
    """
    def work(app):
        book = call(lambda: app.Workbooks.Open(str(path)))
        if call(lambda: book.ReadOnly):
            raise StepFailed("파일 사용 중", f"읽기 전용으로 열려 수정할 수 없음. 열려 있는 파일을 닫으세요: {path.name}")
        sheet = call(lambda: book.Worksheets(1))
        row = call(lambda: sheet.Cells(sheet.Rows.Count, 1).End(XL_UP).Row)
        previous = str(call(lambda: sheet.Cells(row, 1).Value) or "")
        call(lambda: setattr(sheet.Cells(row + 1, 1), "Value", text))
        call(lambda: sheet.Columns(1).AutoFit())
        call(lambda: app.Goto(sheet.Cells(row + 1, 1)))
        on_edited(call(lambda: app.Hwnd))
        call(book.Save)
        call(lambda: book.Close(False))
        return previous

    return run(work, stop_event, visible=True)


def last_line(path: Path, stop_event) -> str:
    """첫 시트의 A열 마지막 줄. 파일을 바꾸지 않도록 읽기 전용으로 연다."""
    def work(app):
        book = call(lambda: app.Workbooks.Open(str(path), 0, True))
        sheet = call(lambda: book.Worksheets(1))
        value = call(lambda: sheet.Cells(sheet.Rows.Count, 1).End(XL_UP).Value)
        call(lambda: book.Close(False))
        return str(value or "")

    return run(work, stop_event, visible=False)
