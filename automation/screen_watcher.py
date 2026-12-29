"""화면 감시: 테스트가 진행되는 동안 화면 전환을 찾아 그때마다 증적을 남긴다.

감지하는 변화: 창·대화상자·메뉴가 열리고 닫힘, 제목 변경(브라우저 탭 포함),
브라우저 URL 변경, 같은 창 안에서 페이지나 글자가 바뀜.
읽기만 하며 클릭이나 입력은 하지 않는다.
"""
import threading
import time
from pathlib import Path

from automation import guide_shot, uia
from automation.ui_inspect import MENU_CLASS, choose_targets, visible_windows

INTERVAL = 0.25         # 확인 간격(초)
SETTLE_LIMIT = 1.5      # 계속 바뀌는 화면도 이 시간이 지나면 기록한다.
MAX_EVENTS = 300        # 광고처럼 끝없이 바뀌는 화면 때문에 디스크가 차지 않게 제한
DIALOG_CLASS = "#32770"
BROWSERS = ("msedge.exe", "chrome.exe")


def address_of(items: list[dict]) -> str:
    """브라우저 주소창의 값. 주소창이 없으면 빈 문자열."""
    return next((i["value"] for i in items if i["class"] == "OmniboxViewViews"), "")


def tree_lines(items: list[dict]) -> list[str]:
    lines = []
    for i in items:
        line = (f'{"  " * i["depth"]}{i["type"]} | 이름="{i["name"]}" | AutomationId="{i["id"]}"'
                f' | 클래스="{i["class"]}"')
        line += f' | 값="{i["value"]}"' if i["value"] else ""
        line += "" if i["enabled"] else " | 비활성"
        line += " | 화면 밖" if i["offscreen"] else ""
        lines.append(line.replace("\r", " ").replace("\n", " "))
    return lines


class ScreenWatcher(threading.Thread):
    def __init__(self, recorder, save_tree: bool = False):
        super().__init__(daemon=True)
        self.recorder, self.save_tree = recorder, save_tree
        self.finished = threading.Event()
        self.count = 0                          # 기록한 화면 전환 수
        self.last_change = time.monotonic()     # 마지막 전환 시각

    def stop(self) -> None:
        self.finished.set()
        self.join(timeout=5)

    def run(self) -> None:
        import comtypes
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            self._watch()
        except Exception as error:  # 감시가 멈춰도 테스트는 계속한다.
            self.recorder.log(f"화면 감시 중단: {type(error).__name__}: {error}")
        finally:
            comtypes.CoUninitialize()

    # --- 화면 상태 읽기 ---
    @staticmethod
    def read() -> dict:
        """{창 번호: 창 정보}. 맨 앞 창, 메뉴, ClouDoc 창은 내부 요소까지 읽는다."""
        import win32gui
        windows = [w for w in visible_windows() if w["title"] or w["class"] in (MENU_CLASS, DIALOG_CLASS)]
        detailed = {w["handle"] for w in choose_targets(windows, win32gui.GetForegroundWindow())}
        state = {}
        for w in windows:
            w.update(items=[], url="", related=w["handle"] in detailed)
            if w["handle"] in detailed:
                try:
                    w["items"] = uia.snapshot(w["handle"])
                    w["url"] = address_of(w["items"])
                except Exception:  # 읽는 사이에 닫힌 창
                    pass
            # 글자와 활성 여부만 비교한다. 입력 중인 값은 비교하지 않는다.
            w["content"] = tuple((i["type"], i["name"], i["id"], i["enabled"]) for i in w["items"]
                                 if not i["offscreen"])
            state[w["handle"]] = w
        return state

    @staticmethod
    def compare(old: dict, new: dict) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """(즉시 기록할 변화, 안정된 뒤 기록할 변화). 각 변화는 (액션, 대상)."""
        urgent, content = [], []
        for handle, w in new.items():
            label = f'{w["title"] or "(제목 없음)"} [{Path(w["exe"]).name or w["class"]}]'
            before = old.get(handle)
            if before is None:
                kind = {MENU_CLASS: "메뉴 열림", DIALOG_CLASS: "대화상자 열림"}.get(w["class"], "창 열림")
                urgent.append((kind, "우클릭 메뉴" if w["class"] == MENU_CLASS else label))
                continue
            # 뒤에 떠 있는 다른 프로그램(개인 브라우저 등)의 제목 변경은 기록하지 않는다.
            if w["related"] and before["title"] != w["title"]:
                urgent.append(("탭·제목 변경", f'{before["title"]} → {w["title"]}'))
            if w["url"] and before["url"] and before["url"] != w["url"]:
                urgent.append(("URL 변경", w["url"]))
            # 처음 자세히 읽은 창(뒤에 있다가 앞으로 온 창)은 변화로 보지 않는다.
            if before["content"] and w["content"] and before["content"] != w["content"]:
                known = {i[1] for i in before["content"]}
                added = list(dict.fromkeys(i[1] for i in w["content"] if i[1] and i[1] not in known))
                content.append(("화면 내용 변경", f'{label} 새 글자: {", ".join(added[:6]) or "없음"}'))
        for handle, w in old.items():
            if handle not in new:
                name = "메뉴 닫힘" if w["class"] == MENU_CLASS else "창 닫힘"
                urgent.append((name, w["title"] or w["class"]))
        return urgent, content

    # --- 감시 ---
    def _watch(self) -> None:
        last = self.read()
        self._save("시작 화면", f"열린 창 {len(last)}개", last)
        previous, pending_since = last, None
        while not self.finished.wait(INTERVAL):
            current = self.read()
            # 이번에 자세히 읽지 않은 창은 이전 내용을 유지한다.
            for handle, w in current.items():
                if not w["items"] and handle in last:
                    w.update({k: last[handle][k] for k in ("items", "url", "content")})
            urgent, content = self.compare(last, current)
            if not urgent and not content:
                previous, pending_since = current, None
                continue
            pending_since = pending_since or time.monotonic()
            # 창이 열리면 바로, 내용만 바뀌면 다 그려진 뒤(두 번 연속 같을 때) 기록한다.
            stable = all(current[h]["content"] == previous[h]["content"]
                         for h in current if h in previous)
            if urgent or stable or time.monotonic() - pending_since > SETTLE_LIMIT:
                changes = urgent + content
                self._save(" + ".join(dict.fromkeys(c[0] for c in changes)),
                           " / ".join(c[1] for c in changes)[:500], current)
                last, pending_since = current, None
            previous = current
            if self.count >= MAX_EVENTS:
                self.recorder.log(f"화면 전환이 {MAX_EVENTS}번을 넘어 감시를 끝냄")
                return

    def _save(self, action: str, target: str, state: dict) -> None:
        event = self.recorder.record("화면 전환", action, target)
        if self.save_tree:  # 기능 모니터링: 보고 있는 창과 메뉴만 캡처한다.
            view = guide_shot.current_view()
            if view:
                self.recorder.guide(f"{action}: {target[:80]}", lambda: view,
                                    file_name=f"{event.number:03d}_{action}")  # UI 구조 파일과 같은 번호
        if action != "시작 화면":
            self.count += 1
        self.last_change = time.monotonic()
        if self.save_tree:
            self._write_tree(event.number, state)

    def save_failure_tree(self, number: int) -> None:
        """실패한 순간의 UI 구조를 남긴다. 화면 이름이 예상과 다를 때 원인을 찾는 자료다."""
        try:
            self._write_tree(number, self.read())
        except Exception as error:
            self.recorder.log(f"UI 구조 저장 실패: {error}")

    def _write_tree(self, number: int, state: dict) -> None:
        output = []
        for w in state.values():
            if not w["related"]:
                continue
            output.append(f'[창] "{w["title"]}" | 클래스={w["class"]} | {w["exe"]}')
            output += tree_lines(w["items"]) + ([""] if w["items"] else [])
        path = self.recorder.folder / f"{number:03d}_ui_tree.txt"
        path.write_text("\n".join(output), encoding="utf-8")
