"""Cloudoc 탐색기 화면."""

from __future__ import annotations

from pathlib import Path

from ...config import Settings
from ...core.errors import ElementNotFoundError, ElementStateError
from ..element import UiaElement
from ..screen_lock import ScreenLocked
from ..uia_driver import UiaDriver
from .base import UiaPage
from .context_menu import ContextMenu
from ...core.logging_setup import get_logger

#: 키보드 컨텍스트 메뉴 키(Application Key). 좌표를 쓰지 않는 우클릭 대체 수단.
CONTEXT_MENU_KEY = "{VK_APPS}"

#: pywinauto send_keys 가 특수문자로 해석하는 것들. 파일명을 리터럴로 타이핑하려면 감싼다.
_SPECIAL_KEYS = set("+^%~(){}[]")


_log = get_logger("page.explorer")


def _escape_keys(text: str) -> str:
    """파일명을 type-ahead 로 타이핑할 때 pywinauto 특수문자를 이스케이프한다.

    예) "새 텍스트 문서 (3).txt" 의 '(' ')' 를 '{(}' '{)}' 로. '{' '}' 는 별도 처리.
    """
    out: list[str] = []
    for c in text:
        if c == "{":
            out.append("{{}")
        elif c == "}":
            out.append("{}}")
        elif c in _SPECIAL_KEYS:
            out.append("{" + c + "}")
        else:
            out.append(c)
    return "".join(out)

#: 컨텍스트 메뉴 열기 전략
#   message     WM_CONTEXTMENU 전송. 전면 창이 아니어도 동작한다(기본).
#   keyboard    {VK_APPS} 키 전송. 전면 창일 때만 동작한다.
#   right_click 좌표 기반 우클릭. 설정에서 명시적으로 켜야 쓴다.
STRATEGY_MESSAGE = "message"
STRATEGY_KEYBOARD = "keyboard"
STRATEGY_RIGHT_CLICK = "right_click"


def parse_explorer_time(text: str):
    """탐색기 '수정한 날짜' 글자 → datetime(분). '2026-11-10 오후 4:30'·'2026-11-10 PM 4:30'·'2026-11-10 16:30'. 못 읽으면 None."""
    import re
    from datetime import datetime
    t = (text or "").replace("\u200e", "").replace("\u200f", "")
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})\s*(오전|오후|AM|PM)?\s*(\d{1,2}):(\d{2})", t)
    if not m:
        return None
    y, mo, d, ap, h, mi = m.groups()
    h = int(h)
    if ap in ("오후", "PM") and h != 12:
        h += 12
    if ap in ("오전", "AM") and h == 12:
        h = 0
    try:
        return datetime(int(y), int(mo), int(d), h, int(mi))
    except ValueError:
        return None


def parse_explorer_kb(text: str) -> int | None:
    """탐색기 '크기' 글자 '13KB'·'2,048KB' → 13·2048. 비었거나 다른 단위면 None."""
    import re
    m = re.fullmatch(r"\s*([\d,]+)\s*KB\s*", text or "")
    return int(m.group(1).replace(",", "")) if m else None


class ExplorerPage(UiaPage):
    locator_prefix = "explorer"

    def __init__(self, driver: UiaDriver, settings: Settings, root: UiaElement):
        super().__init__(driver, settings, root)
        self._file_list: UiaElement | None = None
        self._last_selected: UiaElement | None = None
        #: 지금 고르는 파일의 실제 경로(같은 이름 파일을 수정 시각·크기로 가릴 때) · 못 가린 이름(그러면 더 찾지 않는다) - 11/20
        self._want_path: Path | None = None
        self._ambiguous: str = ""
        self._warned_ambiguous: set[str] = set()
        #: 우클릭 메뉴를 연 뒤 한 번 거치는 검사(CloudocApp 이 단다) - cloudoc 항목이 통째로 빠졌으면 되살린 메뉴를 돌려준다(11/20)
        self.menu_guard = None

    # --- 파일 목록 ---------------------------------------------------------
    @property
    def file_list(self) -> UiaElement:
        """파일 목록 컨테이너. 못 찾으면 창 전체를 기준으로 계속 진행한다."""
        if self._file_list is not None and self._file_list.exists():
            return self._file_list
        found = self.find_optional("file_list", timeout=self.driver.timeouts.default)
        self._file_list = found or self.root
        return self._file_list

    def list_files(self) -> list[str]:
        """현재 보이는 파일/폴더 이름 목록."""
        items = self.find_all(
            "file_item_any",
            root=self.file_list,
            visible_only=False,
        )
        return [item.name for item in items if item.name]

    # --- 선택 --------------------------------------------------------------
    def _default_path(self, name: str) -> Path | None:
        """설정 문서함(windows.app.explorer_path)에 그 이름의 파일이 있으면 그 경로(같은 이름 파일을 가릴 때만 쓰인다), 없으면 None."""
        try:
            from ...drives import resolve_path
            folder = resolve_path(str(self.settings.get("windows.app.explorer_path") or ""))
            cand = Path(folder) / name if folder else None
            return cand if cand is not None and cand.is_file() else None
        except Exception:   # noqa: BLE001 - 경로를 모르면 예전대로(이름만)
            return None

    def select_file(self, name: str, *, path: str | Path | None = None) -> UiaElement:
        """이름으로 파일을 선택한다(SelectionItemPattern 기반).

        파일이 많은 문서함(팀문서함 등)에서는 탐색기 목록이 **가상화**돼 화면에 렌더된
        행만 UIA 에 노출된다. 스크롤 밖 파일은 트리에 아예 없어 못 찾는다(실측 2026-09-17).
        그래서 못 찾으면 **타이핑 점프(type-ahead) + 스크롤**로 화면에 띄운 뒤 다시 찾는다.

        Returns:
            선택된 항목 요소. 이후 컨텍스트 메뉴 호출의 기준이 된다.
        """
        # ★ 10/21 실측: 방금 만든 파일이 열린 창 목록에 아직 없는데 25초 스크롤 훑기부터 해서 시간만 버렸다
        #   (16:34:27→16:34:52 훑기 실패 → F5 뒤 1초 만에 찾음). 순서: 타이핑 점프(빠름) → 없으면 F5 → 다시 타이핑 점프
        #   → 그래도 없을 때만 스크롤 훑기(가상화된 큰 목록용).
        # ★ 11/04: 첫 확인이 10초를 다 기다렸다(11/03~04 실행 64번 '파일 항목 … 10초(시간 초과)' — 10분 넘게). 목록에 없는 건
        #   기다려도 안 생긴다(가상 목록 밖이거나 새로 고침 전) → 첫 확인은 바로, 그다음 타이핑 점프·F5 가 각자 짧게 기다린다
        # ★ 11/20 VM 승인 권한 점검(영상 2:35~3:20): 확장자만 다른 'testset' 둘(Word·텍스트)을 못 가려 '없음'으로 받고
        #   새로 고침·목록 끝까지 훑기를 되풀이해 45초를 헤맸다 → path 를 주면 실제 파일의 수정 시각·크기로 가리고,
        #   그래도 못 가리면 '있는데 못 가림'으로 바로 끝낸다(더 찾지 않음)
        # ★ 11/24: 문서 훑기는 경로를 넘겨 'testset.txt' 를 골랐는데 반출 흐름은 이름만 넘겨 'testset'(docx·txt) 둘을 못 가려 실패했다
        #   (090144·103902 test_export_grade[general], 11/20 팀원 실행도 같은 경고) → 경로를 안 주면 설정 문서함의 같은 이름 파일을 쓴다
        if path is None:
            path = self._default_path(name)
        self._want_path = Path(path) if path else None
        self._ambiguous = ""
        try:
            item = self._find_item(name, timeout=0.0)
            if item is None and not self._ambiguous:
                item = self._reveal_item(name, scroll=False)
            if item is None and not self._ambiguous:
                self.refresh(want=name)   # 그 파일이 목록에 나타나는 순간까지(10/21)
                item = self._find_item(name, timeout=0.0) or (None if self._ambiguous else self._reveal_item(name))
        finally:
            self._want_path = None
        if item is None and self._ambiguous:
            raise ElementNotFoundError(
                f"파일 '{name}' - 같은 이름('{self._ambiguous}', 확장자 숨김)이 여러 개라 어느 것인지 가리지 못해 고르지 않았습니다",
                timeout=0.0,
            )
        if item is None:
            visible = self.list_files()
            raise ElementNotFoundError(
                f"파일 '{name}' 을(를) 목록에서 찾지 못했습니다(스크롤 후에도). 현재 보이는 목록: {visible}",
                timeout=self.driver.timeouts.default,
            )

        item.scroll_into_view()
        method = item.select()
        self._last_selected = item
        self._verify_selected(item, name, method)
        self.log.info("파일 선택: %r (%s)", name, method)
        return item

    def refresh(self, want: str | None = None) -> None:
        """탐색기 목록을 새로 고친다(F5).

        왜 필요한가(실측 2026-09-16): 정책 매트릭스처럼 한 세션에서 반출 신청을
        **연속으로** 할 때, 첫 신청 뒤 파이썬으로 새로 만든 문서를 UIA 로는
        선택했는데도 셸의 실제 선택은 앞서 지워진 문서를 가리켜, 반출 신청이
        "요청하신 파일 또는 폴더가 존재하지 않습니다" 로 거절됐다. F5 로 목록을
        다시 그려 셸 선택 상태를 파일 실체와 맞춘다. 그 뒤 select_file 로 재선택한다.
        """
        # 목록 캐시를 버려 다음 조회가 새 트리를 읽게 한다.
        self._file_list = None
        self._last_selected = None
        from .. import access_denied
        access_denied.check("탐색기 새로고침 전")   # 권한 없음 창이 떠 있으면 F5 가 그 창으로 가 헛돈다(11/03)
        try:
            self.root.send_keys("{F5}")
            self.log.info("탐색기 새로고침(F5)")
        except Exception as exc:  # 새로고침 실패는 치명적이지 않다 - 기록만
            self.log.warning("탐색기 새로고침 실패: %s", exc)
            return
        # want(찾는 파일)가 있으면 **그 이름이 목록에 나타나는 순간** 끝낸다(10/21 — 목록이 멈출 때까지 기다려
        #   파일마다 ~12초 걸렸다. 일괄승인 3건 = 36초). 없으면 예전처럼 목록이 두 번 연속 같을 때까지.
        if want:
            from ...core.errors import TimeoutExpiredError
            from ...core.waits import wait_until
            # ★ 11/10 110153: 찾는 파일이 목록 **화면 밖**이면 끝내 안 보여 8초를 다 기다린 뒤 타이핑 점프로 갔다(한 실행에 7번 ≈ 55초).
            #   목록이 다시 그려져 **세 번 연속 그대로**인데 그 파일이 안 보이면 화면 밖이다 — 그 순간 넘긴다(찾기는 select_file 의 타이핑 점프)
            seen: dict = {"prev": None, "same": 0}

            def ready():
                if self._find_item(want, timeout=0.0) is not None:
                    return "found"
                try:
                    cur = tuple(self.list_files())
                except Exception:
                    cur = ()
                seen["same"] = seen["same"] + 1 if (cur and cur == seen["prev"]) else 0
                seen["prev"] = cur
                return "offscreen" if seen["same"] >= 2 else None
            try:
                got = wait_until(ready, timeout=8.0, poll=0.3, description=f"새로고침 뒤 '{want}' 나타남")
            except TimeoutExpiredError:
                got = "timeout"
            if got != "found":
                self.log.info("새로고침 뒤 %r 이 화면 목록에 안 보임(%s) — 타이핑 점프로 찾습니다.", want,
                              "목록이 멈춤 — 화면 밖" if got == "offscreen" else "8초")
            return
        from ..settle import wait_stable
        wait_stable(lambda: tuple(self.list_files()), 5.0, description="탐색기 새로고침 뒤 목록")

    #: 가상 목록을 훑는 데 쓸 수 있는 시간(초). 넘으면 포기한다 — 큰 문서함(수천 개)에서 한 번 훑는 데
    #: 몇 분씩 걸려, 못 찾는 파일 하나로 테스트가 사실상 안 끝났다(10/19 실측: 10분 넘게 F5·재탐색 반복).
    REVEAL_BUDGET = 25.0
    #: 타이핑 점프·한 쪽 넘김 뒤 항목이 그려지기를 기다리는 시간(초) — 10/21 실측 type-ahead 뒤 1초 안에 잡힘
    REVEAL_SETTLE = 2.0

    def _reveal_item(self, name: str, *, scroll: bool = True) -> UiaElement | None:
        """가상화된 목록에서 항목을 화면에 띄운다 — 타이핑 점프 후 스크롤 폴백.

        1) type-ahead: 목록에 포커스를 주고 파일명을 타이핑하면 탐색기가 그 항목으로
           점프·스크롤한다. 렌더되면 UIA 트리에 나타나 찾을 수 있다.
        2) 폴백: HOME 후 PGDN 을 반복하며 매번 재탐색(목록이 더 안 변하면 바닥으로 판단).
        """
        import time as _t

        lst = self.file_list
        stem = Path(name).stem or name
        deadline = _t.monotonic() + self.REVEAL_BUDGET

        # 1) 타이핑 점프(type-ahead)
        for typed in (name, stem):
            if _t.monotonic() >= deadline:
                break
            try:
                lst.focus()
                lst.send_keys("{HOME}", focus=False)
                lst.send_keys(_escape_keys(typed), focus=False)
            except ScreenLocked:
                raise   # ★ 11/19: 잠긴 화면 — 다음 방법(PGDN 훑기)도 같은 꼴, 바로 끝낸다
            except Exception:
                continue
            item = self._find_item(name, timeout=self.REVEAL_SETTLE)
            if item is None and self._ambiguous:
                return None   # 있는데 못 가림 - 더 훑어도 같다(11/20)
            if item is not None:
                self.log.info("type-ahead 로 %r 을 화면에 띄움", name)
                return item

        if not scroll:
            return None
        # 2) 스크롤 폴백(PGDN)
        try:
            lst.focus()
            lst.send_keys("{HOME}", focus=False)
        except Exception as exc:
            _log.debug("목록 맨 위로(HOME) 실패: %s", exc)
        prev: tuple[str, ...] | None = None
        for _ in range(40):   # 안전 상한(횟수)
            if _t.monotonic() >= deadline:   # 안전 상한(시간)
                self.log.warning("목록 훑기 %.0f초 넘음 — %r 찾기 포기(문서함이 크면 경로를 좁히세요)",
                                 self.REVEAL_BUDGET, name)
                return None
            item = self._find_item(name, timeout=self.REVEAL_SETTLE)
            if item is None and self._ambiguous:
                return None   # 있는데 못 가림 - 더 훑어도 같다(11/20)
            if item is not None:
                self.log.info("스크롤로 %r 을 찾음", name)
                return item
            before = tuple(self.list_files())
            try:
                lst.send_keys("{PGDN}", focus=False)
            except Exception:
                break
            after = tuple(self.list_files())
            if after == before and before == prev:
                break   # 두 번 연속 변화 없음 = 바닥
            prev = before
        return self._find_item(name, timeout=0.0)

    def _find_item(self, name: str, timeout: float | None = None) -> UiaElement | None:
        """이름으로 목록 항목을 찾는다.

        탐색기가 '알려진 파일 형식의 확장명 숨기기' 상태면 항목 Name 에 확장자가
        없다("새 텍스트 문서.txt" -> "새 텍스트 문서"). 그래서 확장자를 뗀 이름으로
        한 번 더 시도한다. timeout=None 이면 기본 대기(10초) — 이미 있어야 하는 항목(끌어 놓기 등)용,
        0 이면 지금 보이는지만.
        """
        names = [name]
        stem = Path(name).stem
        if stem and stem != name:
            names.append(stem)

        hit: dict[str, object] = {}
        from .. import access_denied
        access_denied.check(f"'{name}' 찾기 전")   # ★ 11/03: 권한 없음 창이 목록을 가린 채 10초씩 헛돌던 것 — 떠 있으면 바로 멈춤

        def attempt() -> bool:
            # 후보 이름을 매 회차마다 모두 즉시 조회한다.
            # 이름별로 전체 타임아웃을 따로 쓰면 없는 이름 하나당 10초씩 날린다.
            if access_denied.find() is not None:   # 기다리는 동안 떴다 — 그 순간 끝내고 아래에서 닫고 멈춘다
                hit["denied"] = True
                return True
            for candidate in names:
                element = self.find_optional(
                    "file_item", root=self.file_list, timeout=0.0, name=candidate
                )
                if element is not None:
                    hit["element"], hit["name"] = element, candidate
                    return True
            return False

        try:
            if timeout == 0:
                if not attempt():
                    return None
            else:
                self.driver.wait_for(
                    attempt,
                    timeout=self.driver.timeouts.default if timeout is None else timeout,
                    description=f"파일 항목 {names}",
                )
        except Exception:
            return None
        if hit.get("denied"):
            access_denied.check(f"'{name}' 찾는 중")

        if hit["name"] != name:
            self.log.info("확장자 숨김으로 판단하고 %r 로 매칭했습니다.", hit["name"])
            return self._prefer_file(hit["name"], hit["element"], name)  # type: ignore[arg-type]
        return hit["element"]  # type: ignore[return-value]


    def _prefer_file(self, stem: str, first: UiaElement, name: str) -> UiaElement | None:
        """확장자를 뗀 이름이 **폴더 이름과 같을 때** 파일 쪽을 고른다(10/19 실측).

        'test.exe' 를 찾다가 확장자 숨김으로 'test' 로 매칭했는데, 같은 이름의 **test 폴더**가 먼저 잡혀
        폴더 메뉴('폴더 관리'·'새 탭에서 열기')가 떴다 → '링크 공유'가 없어 6건 전부 실패.
        같은 이름이 여럿이면 유형이 폴더인 것을 뺀다. 못 가리면 **아무거나 고르지 않고** None(못 찾음)."""
        try:
            matches = self.find_all("file_item", root=self.file_list, name=stem, visible_only=False, timeout=0.0)
        except Exception:
            matches = [first]
        if len(matches) <= 1:
            if matches and self._is_folder(matches[0]):
                self.log.warning("%r 로 찾은 항목이 폴더입니다 — 파일 %r 이 아닙니다.", stem, name)
                return None
            return first
        files = [m for m in matches if not self._is_folder(m)]
        if len(files) == 1:
            self.log.info("같은 이름 %r 이 %d개 - 폴더를 빼고 파일을 골랐습니다.", stem, len(matches))
            return files[0]
        same = self._match_real_file(files)
        if same is not None:
            self.log.info("같은 이름 %r 이 %d개 - 실제 파일 %s 의 수정 시각·크기로 골랐습니다.", stem, len(matches), self._want_path)
            return same
        self._ambiguous = stem
        if stem not in self._warned_ambiguous:   # 같은 경고를 되풀이하지 않는다(11/20 - 7번 찍혔다)
            self._warned_ambiguous.add(stem)
            # 진단: 항목마다 '머리글=값' - 다음 수정의 근거
            self.log.warning("같은 이름 %r 이 %d개인데 파일을 가리지 못했습니다(파일 후보 %d) - 고르지 않고 건너뜁니다. 항목 글자: %s",
                             stem, len(matches), len(files), [self._item_texts(m) for m in matches])
        return None

    def _match_real_file(self, files: list[UiaElement]) -> UiaElement | None:
        """찾는 파일(self._want_path)의 수정 시각(분)·크기(KB, 올림)와 맞는 줄이 **하나뿐**이면 그 줄. 모르면 None."""
        p = self._want_path
        try:
            if p is None or not p.is_file():
                return None
            st = p.stat()
        except OSError:
            return None
        import math
        from datetime import datetime
        want_min = datetime.fromtimestamp(st.st_mtime).replace(second=0, microsecond=0)
        want_kb = math.ceil(st.st_size / 1024)
        hits = []
        for m in files:
            cells = self._cells(m)
            when = parse_explorer_time(next((v for k, v in cells.items() if k in ("수정한 날짜", "Date modified")), ""))
            kb = parse_explorer_kb(next((v for k, v in cells.items() if k in ("크기", "Size")), ""))
            if when is None or abs((when - want_min).total_seconds()) > 60:
                continue
            if kb is not None and kb != want_kb:
                continue
            hits.append(m)
        return hits[0] if len(hits) == 1 else None

    @staticmethod
    def _cells(item: UiaElement) -> dict[str, str]:
        """자세히 보기 항목의 칸 {머리글: 값} — 칸 요소의 이름은 머리글('유형')이고 값은 Value(없으면 Legacy Value)에 있다.
        ★ 11/20 실측(호스트 탐색기): Edit '유형' = '파일 폴더'·'ALZip ZIP File', '크기' = '' (폴더) / '6KB'.
        ★ 11/20 VM 승인 권한 점검: 'testset' 둘이 머리글만 읽혀(값을 안 남겨) 폴더를 못 가렸다 — 값을 같이 남긴다."""
        out: dict[str, str] = {}
        try:
            for el in item.raw.descendants():
                head = (el.window_text() or "").strip()
                val = ""
                try:
                    val = str(el.iface_value.CurrentValue or "")
                except Exception:
                    try:
                        val = str((el.legacy_properties() or {}).get("Value") or "")
                    except Exception:
                        val = ""
                if head:
                    out[head] = val.replace("\u200e", "").replace("\u200f", "").strip()   # 날짜 칸의 방향 표시 글자
        except Exception as exc:
            out["<오류>"] = f"{type(exc).__name__}: {exc}"[:80]
        return out

    @classmethod
    def _item_texts(cls, item: UiaElement) -> list[str]:
        return [f"{k}={v}" for k, v in cls._cells(item).items()][:10]

    #: 폴더로 보는 '유형' 글자(버전·언어마다 '파일 폴더'·'폴더'·'File folder')
    _FOLDER_WORDS = ("폴더", "folder")

    def _is_folder(self, item: UiaElement) -> bool:
        """'유형' 칸으로 폴더인지 — 화면 밖 항목은 값이 비어 있을 수 있어 먼저 보이게 한다(스크롤, 마우스 아님).
        유형 값을 못 읽으면 '크기' 칸이 비어 있는지로 본다(파일은 0KB 라도 크기가 있다)."""
        try:
            item.scroll_into_view()
        except Exception:
            pass
        cells = self._cells(item)
        kind = next((v for k, v in cells.items() if k in ("유형", "Type", "항목 유형")), "")
        if kind:
            return any(w in kind.lower() for w in self._FOLDER_WORDS)
        size = next((v for k, v in cells.items() if k in ("크기", "Size")), None)
        return size == "" and any(k in cells for k in ("크기", "Size"))

    def is_file_selected(self, name: str) -> bool:
        item = self.find_optional("file_item", root=self.file_list, name=name)
        return bool(item and item.is_selected())

    def selected_item(self) -> UiaElement | None:
        return self._last_selected

    def _verify_selected(self, item: UiaElement, name: str, method: str) -> None:
        """선택 상태를 UIA 로 확인한다.

        SelectionItemPattern 을 지원하지 않는 목록도 있어, 그럴 때는
        키보드 포커스가 해당 항목에 있는지로 대체 확인한다.
        """
        try:
            self.driver.wait_for(
                lambda: item.is_selected() or self._has_focus(item),
                timeout=self.driver.timeouts.action,
                description=f"'{name}' 선택 상태",
            )
        except Exception as exc:
            raise ElementStateError(
                f"'{name}' 을(를) 선택했지만({method}) UIA 상 선택/포커스 상태를 확인하지 못했습니다: {exc}"
            ) from None

    @staticmethod
    def _has_focus(item: UiaElement) -> bool:
        try:
            return bool(item.raw.has_keyboard_focus())
        except Exception:
            return False

    # --- 컨텍스트 메뉴 -----------------------------------------------------
    def open_context_menu(self, item: UiaElement | None = None) -> ContextMenu:
        """선택된 항목의 컨텍스트 메뉴를 연다.

        기본 전략은 WM_CONTEXTMENU 메시지 전송이다. 좌표를 쓰지 않으면서
        전면 창이 아니어도 동작한다. 키보드({VK_APPS}) 방식은 전면 창일 때만
        동작해서 간헐적으로 실패했기 때문에 폴백으로만 남긴다.

        지정한 전략이 실패하면 나머지 전략을 순서대로 시도한다.
        """
        target = item or self._last_selected
        if target is None:
            raise ElementStateError("먼저 select_file() 로 대상을 선택해야 컨텍스트 메뉴를 열 수 있습니다.")
        menu = self.open_context_menu_raw(target)
        guard = self.menu_guard
        return guard(menu, target) if guard is not None else menu

    def open_context_menu_raw(self, target: UiaElement) -> ContextMenu:
        """검사(menu_guard) 없이 메뉴만 연다 - 검사가 메뉴를 다시 열 때 쓴다(되풀이 방지)."""
        attempts = self._strategy_order()

        last_error: Exception | None = None
        for attempt in attempts:
            try:
                if attempt != STRATEGY_MESSAGE:
                    # 키/마우스 입력은 활성 창으로만 들어간다. 메시지 방식은 불필요.
                    self._activate_window()
                self._trigger_context_menu(target, attempt)
                menu = ContextMenu.wait_open(self.driver, self.settings)
                self.log.info("컨텍스트 메뉴 열림 (%s): %s", attempt, menu.item_names())
                return menu
            except Exception as exc:
                last_error = exc
                self.log.warning("컨텍스트 메뉴 열기 실패(%s): %s", attempt, exc)

        raise ElementNotFoundError(
            f"컨텍스트 메뉴를 열지 못했습니다(시도: {attempts}). 마지막 오류: {last_error}",
            timeout=self.driver.timeouts.menu,
        )

    def _strategy_order(self) -> list[str]:
        """시도할 전략 순서.

        기본은 message 우선이다. 키 입력 방식은 전면 창일 때만 동작해서
        연속 실행 시 간헐적으로 실패했다(실측). 그래도 폴백으로는 남긴다.
        """
        configured = str(self.settings.get("windows.context_menu.open_strategy", STRATEGY_MESSAGE))
        allow_right_click = bool(
            self.settings.get("windows.context_menu.allow_right_click_fallback", False)
        )

        order = [STRATEGY_MESSAGE, STRATEGY_KEYBOARD]
        if configured == STRATEGY_KEYBOARD:
            order = [STRATEGY_KEYBOARD, STRATEGY_MESSAGE]
        elif configured == STRATEGY_RIGHT_CLICK:
            order = [STRATEGY_RIGHT_CLICK, STRATEGY_MESSAGE, STRATEGY_KEYBOARD]

        if allow_right_click and STRATEGY_RIGHT_CLICK not in order:
            order.append(STRATEGY_RIGHT_CLICK)
        return order

    def _activate_window(self) -> None:
        """탐색기 창을 전면으로 올린다.

        키 입력은 활성 창으로만 들어간다. 창이 뒤에 있으면 {VK_APPS} 가
        엉뚱한 창(터미널 등)으로 새어 나간다(실측).
        """
        if self.root.activate():
            return
        # 전면 전환이 거부돼도 진행한다. 이미 활성 상태면 그대로 동작한다.
        self.root.focus()
        self.log.debug("탐색기 창을 전면으로 올리지 못했습니다(이미 활성일 수 있음).")

    def _trigger_context_menu(self, target: UiaElement, how: str) -> None:
        if how == STRATEGY_MESSAGE:
            # 파일 목록 컨테이너에 보낸다. 개별 항목은 DirectUI 라 창 핸들이 없다.
            # (실측: file_list 의 핸들로 보내면 선택 항목 대상 메뉴가 열린다)
            for host in (self.file_list, self.root):
                if host.post_context_menu():
                    return
            raise ElementStateError(
                "WM_CONTEXTMENU 를 보낼 창 핸들을 찾지 못했습니다(목록/창 모두 핸들 없음)."
            )
        if how == STRATEGY_KEYBOARD:
            target.send_keys(CONTEXT_MENU_KEY)
            return
        if how == STRATEGY_RIGHT_CLICK:
            # 폴백 전용 경로. 설정에서 명시적으로 켜야만 실행된다.
            self.log.warning("좌표 기반 우클릭 폴백을 사용합니다(권장하지 않음).")
            target.raw.right_click_input()
            return
        raise ValueError(f"알 수 없는 컨텍스트 메뉴 전략: {how!r}")
