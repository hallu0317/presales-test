"""기능 모니터링: 사용자가 화면을 넘기는 동안 전환마다 캡처와 UI 구조를 저장한다.

읽기만 하며 클릭이나 입력은 하지 않는다.
"""
import os
import threading
import time

import psutil

from tests.base import PASS, WARNING, Step

TEST_NAME = "기능 모니터링"
IDLE_SECONDS = 60       # 이 시간 동안 화면 변화가 없으면 기록을 끝낸다.
MAX_SECONDS = 600       # 최대 기록 시간
MAX_NODES = 3000        # 요소가 너무 많은 창에서 끝없이 읽지 않도록 제한
MENU_CLASS = "#32768"   # Windows 표준 우클릭 메뉴의 창 클래스

# UI Automation 속성 번호 (Microsoft 문서의 UIA_...PropertyId 값)
IS_PASSWORD, HAS_TOGGLE = 30019, 30041
VALUE, IS_SELECTED, TOGGLE_STATE = 30045, 30079, 30086


def visible_windows() -> list[dict]:
    """이 프로그램을 제외한, 화면에 보이는 최상위 창 목록."""
    import win32gui
    import win32process
    windows = []

    def collect(handle, _):
        if win32gui.IsWindowVisible(handle):
            pid = win32process.GetWindowThreadProcessId(handle)[1]
            if pid != os.getpid():
                try:
                    exe = psutil.Process(pid).exe()
                except psutil.Error:  # 관리자 권한 프로세스 등은 경로를 읽지 못할 수 있다.
                    exe = ""
                try:
                    windows.append({"handle": handle, "title": win32gui.GetWindowText(handle),
                                    "class": win32gui.GetClassName(handle), "pid": pid, "exe": exe})
                except win32gui.error:      # 읽는 사이에 닫힌 창
                    pass
        return True

    win32gui.EnumWindows(collect, None)
    return windows


def choose_targets(windows: list[dict], foreground: int) -> list[dict]:
    """맨 앞 창, 열려 있는 우클릭 메뉴, ClouDoc(NetID) 창만 자세히 읽는다."""
    return [w for w in windows if w["handle"] == foreground or w["class"] == MENU_CLASS
            or ("\\netid\\" in w["exe"].lower() and w["title"])]


def describe(info) -> str:
    """UI 요소 하나를 한 줄로 설명한다."""
    parts = [info.control_type or "?", f'이름="{info.name}"', f'AutomationId="{info.automation_id}"',
             f'클래스="{info.class_name}"', f"위치={info.rectangle}"]
    if not info.enabled:
        parts.append("비활성")
    get = info.element.GetCurrentPropertyValue
    if get(IS_PASSWORD):
        parts.append("값=(비밀번호 입력창 - 기록 안 함)")
    elif get(VALUE):
        parts.append(f'값="{get(VALUE)}"')
    if get(IS_SELECTED):
        parts.append("선택됨")
    if get(HAS_TOGGLE):
        parts.append({0: "체크 해제", 1: "체크됨"}.get(get(TOGGLE_STATE), "체크 상태 불명"))
    return " | ".join(parts).replace("\r", " ").replace("\n", " ")


def read_tree(handle: int, deadline: float) -> tuple[list[str], bool]:
    """창의 UI 트리를 읽는다. (줄 목록, 끝까지 읽었는지)를 돌려준다."""
    from pywinauto.uia_element_info import UIAElementInfo
    lines: list[str] = []
    complete = True
    stack = [(UIAElementInfo(handle), 0)]
    while stack:
        if len(lines) >= MAX_NODES or time.monotonic() > deadline:
            return lines, False
        info, depth = stack.pop()
        try:
            lines.append("  " * depth + describe(info))
            stack.extend((child, depth + 1) for child in reversed(info.children()))
        except Exception as error:  # 읽는 도중 사라진 요소는 표시만 남기고 계속한다.
            complete = False
            lines.append("  " * depth + f"(읽기 실패: {type(error).__name__}: {error})")
    return lines, complete


def build_steps(finish_event: threading.Event, get_run) -> list[Step]:
    """사용자가 화면을 넘기는 동안 화면 감시(ScreenWatcher)가 전환마다 증적을 남긴다."""
    def watch():
        watcher = get_run().watcher
        started = time.monotonic()
        reason = f"{MAX_SECONDS // 60}분이 지나 종료"
        while time.monotonic() - started < MAX_SECONDS:
            if finish_event.wait(0.3):
                reason = "[기록 종료]를 누름"
                break
            if not watcher.is_alive():
                return WARNING, f"화면 전환 {watcher.count}번 기록 후 감시가 멈춤. run.log 확인", "화면 감시 중단"
            if time.monotonic() - watcher.last_change > IDLE_SECONDS:
                reason = f"{IDLE_SECONDS}초 동안 변화가 없어 종료"
                break
        if not watcher.count:
            return WARNING, f"화면 전환이 없었음. {reason}", "화면 전환 없음"
        return PASS, f"화면 전환 {watcher.count}번 기록. {reason}"

    return [Step("화면 전환 기록", "화면이 바뀔 때마다 캡처와 UI 구조가 저장됨", watch)]
