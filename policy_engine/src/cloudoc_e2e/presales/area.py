"""자동 테스트를 하는 곳: 사람이 만든 부서문서함 안의 시험 폴더. 신청자가 그 폴더의 폴더관리자다.

폴더관리자 지정, 권한 설정, 폴더 공유는 에이전트에서만 한다(12/29 사용자). 일반 사용자는 부서문서함 맨 위에서 목록만 볼 수 있으므로
서비스관리자로 로그인한 PC 에서 폴더를 만들고 신청자를 지정한다. 부서문서함은 만들지 않고 그 전체 권한도 바꾸지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

FILE = "area.json"
FOLDER = "ClouDoc_자동테스트"
BOX, DEPT = "부서문서함", "테스트 부서"      # 화면의 처음 값
ADMIN = "svcadmin"


class AreaError(ValueError):
    """화면에 그대로 보여 줄 수 있는 문구."""


def check_name(name: object) -> str:
    name = str(name or "").strip()
    if not name or len(name) > 40 or re.search(r"[\\/:*?\"<>|\x00-\x1f]", name) or name in (".", ".."):
        raise AreaError("부서문서함 이름을 40자 안에서 넣어 주세요. \\ / : * ? \" < > | 는 쓸 수 없어요")
    return name


def load(folder: Path) -> dict:
    """{box, folder}. 정한 것이 없으면 처음 값."""
    try:
        box = check_name(json.loads((folder / FILE).read_text(encoding="utf-8"))["box"])
    except (OSError, ValueError, KeyError, TypeError):
        box = BOX
    return {"box": box, "folder": FOLDER}


def place(drives: dict[str, str], area: dict) -> Path:
    """PC 에서 시험 폴더가 있을 곳. 부서문서함은 자기 드라이브로 보이거나 '부서문서함' 드라이브 안의 폴더로 보인다."""
    own, shared = drives.get(area["box"]), drives.get(BOX)
    if own:
        return Path(own) / area["folder"]
    if shared and (Path(shared) / area["box"]).is_dir():
        return Path(shared) / area["box"] / area["folder"]
    raise AreaError(f"이 PC에 부서문서함 '{area['box']}'이 보이지 않아요. 로그인한 계정과 부서문서함 이름을 확인해 주세요(보이는 드라이브: {', '.join(drives) or '없음'})")


def listed(rows: list[list[str]], folder: str, login: str) -> bool:
    """login 이 이 폴더에 직접 지정돼 있나. 줄 = [이름 (아이디), 종류, 지정된 폴더]. 위에서 물려받은 줄은 세지 않는다."""
    return any(len(r) >= 3 and r[0].lower().endswith(f"({login.lower()})") and r[2].rstrip("/").endswith("/" + folder) for r in rows)


def prepare(root: Path, login: str, name: str, window: Any, say: Callable[[str], None]) -> str:
    """시험 폴더를 만들고 login 을 폴더관리자로 → '이미 지정됨' | '지정했음'. window = 폴더관리자 창을 다루는 것(AgentWindow, 검사에서는 가짜)."""
    if not login:
        raise AreaError("신청자 계정이 정해지지 않았어요")
    if not root.is_dir():
        try:
            root.mkdir()
        except OSError as exc:
            raise AreaError(f"부서문서함에 폴더를 만들지 못했어요({exc.strerror or exc}). ClouDoc에 {ADMIN}으로 로그인했는지 확인해 주세요") from None
        say(f"폴더를 만들었어요: {root}")
    if listed(window.rows(root), root.name, login):
        return "이미 지정됨"
    say(f"{login}을 폴더관리자로 지정하고 있어요")
    window.add(root, name, login)
    if not listed(window.rows(root), root.name, login):
        raise AreaError(f"저장했지만 다시 열어 보니 {login}이 목록에 없어요")
    return "지정했음"


class AgentWindow:
    """탐색기에서 폴더 우클릭 › 폴더 관리 › 폴더관리자 설정. QA 도구에서 확인한 조작(tests/e2e/test_folder_manager_setting)을 그대로 쓴다."""

    def __init__(self, settings: Any, locators: Any):
        self.settings, self.loc = settings, locators

    def _open(self, root: Path) -> Any:
        from pywinauto import Desktop

        from tests.e2e.test_agent_folder_status_pages import _invoke_sub

        from ..windows.app import CloudocApp
        from ..windows.uia_driver import UiaDriver
        from ..windows.pages.folder_manager_request import open_setting_window

        app = CloudocApp.attach(UiaDriver(self.settings, self.loc), self.settings.override({"windows.app.explorer_path": str(root.parent)}))
        app.explorer.refresh(want=root.name)
        win, sub = open_setting_window(app, Desktop(backend="uia"), root.name, self.loc, _invoke_sub)
        if win is None:
            menu = ", ".join(str(x) for x in sub.get("items") or []) or "없음"
            raise AreaError(f"폴더관리자 설정 창을 열지 못했어요. ClouDoc에 {ADMIN}으로 로그인했는지 확인해 주세요({sub.get('note') or sub.get('error') or ''}, 보인 메뉴: {menu[:200]})")
        return win

    def rows(self, root: Path) -> list[list[str]]:
        win = self._open(root)
        try:
            return win.rows()
        finally:
            win.close()

    def add(self, root: Path, name: str, login: str) -> None:
        from ..windows.pages.file_chooser import confirm_popups, handles
        from ..windows.pages.folder_share_dialog import SharePicker
        from ..windows.settle import wait_window_gone

        win, saved = self._open(root), False
        try:
            got = SharePicker(win.win, self.loc).search_add(name, match=login)   # 검색은 이름으로만 된다
            if not got["added"] or not listed(win.rows(), root.name, login):   # 비슷한 아이디를 골랐으면 저장하지 않는다
                raise AreaError(f"검색에서 '{name}'({login})을 추가하지 못해 저장하지 않았어요(검색 결과: {got['results'] or '없음'})")
            before = handles(win.win)
            win._by("ok", "Button").invoke()
            said = confirm_popups(win.win, before, timeout=5.0, quiet=1.0, title_hint="")
            saved = wait_window_gone(win.win, 10.0, description="폴더관리자 지정 창 닫힘")
            if not saved:
                raise AreaError(f"[확인]을 눌렀지만 창이 닫히지 않았어요({said or '안내 없음'})")
        finally:
            if not saved:
                win.close()
