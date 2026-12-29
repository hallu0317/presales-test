"""반출 신청 창 Page Object.

실측 구조(표준 Win32 다이얼로그 #32770). 탐색기와 다른 프로세스가 띄운다.
  - 승인권자는 ComboBox 이고, 항목은 접었다 펴야 나오는 ListItem 이다.
    표시 형식: "홍길동(gdhong) - 설계팀1"
  - 반출 목록은 SysListView32 + HeaderItem(이름/크기/경로/보안등급/개인정보).
  - ControlType 은 버전마다 다르다. 반출 사유 Document/Edit, 반출 목록 DataGrid/List,
    목록 행 DataItem/ListItem 이 관측됐다. AutomationId 는 동일해서 로케이터는
    ControlType 대신 AutomationId + Name 으로 지정한다.

AutomationId 는 이 파일에 없다. 전부 config/locators/cloudoc_windows.yaml 에 있다.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from ...config import Settings
from ...core.errors import ElementNotFoundError, ElementStateError, PreconditionNotMet
from ...core.text import normalize_ui_text, text_matches
from ...person import same_person
from ..element import UiaElement
from ..uia_driver import UiaDriver
from .base import UiaPage
from ...core.logging_setup import get_logger

#: "홍길동(gdhong) - 설계팀1" -> 이름 / 로그인ID / 부서
_APPROVER_PATTERN = re.compile(
    r"^\s*(?P<name>[^(]+?)\s*(?:\((?P<login>[^)]*)\))?\s*(?:-\s*(?P<department>.+?))?\s*$"
)

#: 니모닉 "(O)" / 말줄임 / 공백 차이를 무시한 비교용 정규화
_normalize = normalize_ui_text


_log = get_logger("page.export")


@dataclass(frozen=True)
class Approver:
    """승인권자 목록의 한 행.

    실측 표시 형식이 "이름(로그인ID) - 부서" 라서 원문(display)과
    파싱 결과를 함께 들고 다닌다. 매칭은 셋 중 어느 것으로도 가능하다.
    """

    display: str
    name: str
    login: str = ""
    department: str = ""
    automation_id: str = ""
    index: int = -1
    enabled: bool = True
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, display: str, *, index: int = -1, automation_id: str = "", enabled: bool = True) -> "Approver":
        match = _APPROVER_PATTERN.match(display or "")
        groups = match.groupdict() if match else {}
        return cls(
            display=display,
            name=(groups.get("name") or display or "").strip(),
            login=(groups.get("login") or "").strip(),
            department=(groups.get("department") or "").strip(),
            automation_id=automation_id,
            index=index,
            enabled=enabled,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "display": self.display,
            "name": self.name,
            "login": self.login,
            "department": self.department,
            "automation_id": self.automation_id,
            "index": self.index,
            "enabled": self.enabled,
        }
        if self.extras:
            payload["extras"] = self.extras
        return payload


#: 팝업에서 눌러도 되는 버튼. 취소/아니오 는 절대 누르지 않는다.
AFFIRMATIVE_BUTTONS = ("확인", "예")

#: 제품 안내 팝업의 '문장' 판별. 본 창의 입력 라벨과 팝업 메시지를 가른다.
#  예) "…비밀번호 입력 시에만 반출이 가능합니다", "…폴더가 존재하지 않습니다"
#  ★ 11/17: '습니다'만 봐서 위 첫 예('…가능합니다')·'…큰 수여야 합니다' 같은 '-ㅂ니다'를 못 읽었다(링크 창 같은 실수) → '니다'로
MESSAGE_SENTENCE_RE = re.compile(r"(니다|하십시오|하세요)(\.|\s|$)")


class SubmitStatus:
    """'신청' 을 누른 뒤 실제로 무슨 일이 일어났는지.

    버튼을 눌렀다는 사실과 신청이 접수됐다는 사실은 다르다.
    정책 위반이면 경고 팝업이 뜨고 신청은 되지 않는다(실측).
    """

    SUBMITTED = "submitted"   # 창이 닫힘 = 접수됨
    BLOCKED = "blocked"       # 경고 팝업 = 정책 등으로 거절됨
    OPEN = "open"             # 팝업도 없고 창도 그대로 = 판단 불가


#: 반출 목록 컬럼 헤더 이름(실측). 제품이 문구를 바꾸면 여기만 고친다.
COLUMN_NAME = "이름"
COLUMN_SIZE = "크기"
COLUMN_PATH = "경로"
COLUMN_SECURITY_LEVEL = "보안등급"
COLUMN_PERSONAL_INFO = "개인정보"


@dataclass(frozen=True)
class ExportListItem:
    """반출 목록 한 행.

    문서 종류(보안등급 보유 / 개인정보 포함 등)를 구분하는 근거가 된다.
    컬럼은 헤더 이름으로 매핑하므로 컬럼 순서가 바뀌어도 따라간다.
    """

    name: str
    cells: dict[str, str] = field(default_factory=dict)

    def column(self, header: str, default: str = "") -> str:
        return self.cells.get(header, default)

    @property
    def size(self) -> str:
        return self.column(COLUMN_SIZE)

    @property
    def path(self) -> str:
        return self.column(COLUMN_PATH)

    @property
    def security_level(self) -> str:
        """보안등급. 등급이 없으면 제품이 '-' 로 표시한다."""
        return self.column(COLUMN_SECURITY_LEVEL)

    @property
    def personal_info(self) -> str:
        """개인정보 검출 건수 표시. 예: '0 건', '3 건'."""
        return self.column(COLUMN_PERSONAL_INFO)

    @property
    def has_security_level(self) -> bool:
        value = self.security_level.strip()
        return bool(value) and value not in {"-", "없음"}

    @property
    def personal_info_count(self) -> int:
        """개인정보 건수를 숫자로. 못 읽으면 0."""
        digits = re.search(r"\d+", self.personal_info or "")
        return int(digits.group()) if digits else 0

    @property
    def has_personal_info(self) -> bool:
        return self.personal_info_count > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "cells": self.cells,
            "security_level": self.security_level,
            "has_security_level": self.has_security_level,
            "personal_info": self.personal_info,
            "personal_info_count": self.personal_info_count,
        }


class ExportRequestDialog(UiaPage):
    locator_prefix = "export_dialog"

    # --- 생성 --------------------------------------------------------------
    @classmethod
    def wait_for(
        cls,
        driver: UiaDriver,
        settings: Settings,
        timeout: float | None = None,
    ) -> "ExportRequestDialog":
        """반출 신청 창이 뜰 때까지 기다린다."""
        timeout = driver.timeouts.dialog if timeout is None else timeout
        dialog = cls(driver, settings, driver.find("export_dialog.window", timeout=timeout))
        dialog._wait_ready(timeout)
        dialog.log.info("반출 신청 창 확인: %r", dialog.root.name)
        return dialog

    def _wait_ready(self, timeout: float) -> None:
        """창 껍데기가 먼저 뜨고 컨트롤이 나중에 채워지는 경우를 흡수한다.

        반출 신청 창은 탐색기와 다른 프로세스가 띄운다. 생성 도중에 잡은 핸들은
        곧 무효화되어 하위 요소가 하나도 보이지 않는다(실측: 자식이 빈 Pane 하나).
        필수 컨트롤이 보일 때까지 기다리고, 그 사이 루트가 죽으면 다시 찾는다.
        """

        busy = {"msg": ""}

        def ready() -> bool:
            if self.find_optional("submit_button", timeout=0.0) is not None:
                return True
            # ★ 11/24: 앞 신청 창이 남아 있으면 에이전트가 '현재 진행 중인 작업이 있습니다' 안내를 띄우는데 제목이 똑같이 '반출 신청'
            #   (#32770)이라 이 창으로 잡고 20초를 기다렸다(11/23 174012 — 93번, 실패 22·건너뜀 24). 안내면 바로 끝낸다
            msg, win = self._busy_text()
            if msg:
                busy["msg"], busy["win"] = msg, win
                return True
            fresh = self.driver.find_optional("export_dialog.window", timeout=0.0)
            if fresh is not None:
                self.root = fresh
            return False

        try:
            self.driver.wait_for(ready, timeout=timeout, description="반출 신청 창 컨트롤 생성")
        except Exception:
            # 11/24 측정: 안 열렸을 때 같은 제목 창들에 무엇이 떠 있었나(진행 창·안내·멈춘 신청 창) — 다음엔 이걸 보고 고친다
            self.log.warning("반출 신청 창이 안 열림 — 같은 제목 창들: %s", self.same_title_windows())
            raise
        if busy["msg"]:
            self._handle_busy(busy["msg"], busy.get("win"))
        self.dismiss_view_hint("창 열림")

    BUSY_TEXT = "진행 중인 작업"
    #: ★ 11/30 Win10 VM(200.5): 화면이 작아 반출 창이 화면보다 길면 같은 제목('반출 신청')의 안내 창이 뜬다 —
    #:   '아래 키 조합을 사용하여 가려진 대화상자 영역을 볼 수 있습니다(Alt/Shift + 마우스 스크롤)' + '다시 표시하지 않음' + [확인].
    #:   모달이라 [취소]가 안 먹어 반출 창이 여러 개 쌓였다. '다시 표시하지 않음'은 그 PC 설정이라 건드리지 않고 [확인]만.
    VIEW_HINT_TEXT = "가려진 대화상자"

    def dismiss_view_hint(self, when: str = "") -> bool:
        """'가려진 대화상자 영역' 안내가 떠 있으면 [확인]으로 닫는다(기록). 닫았으면 True."""
        from .link_share_dialog import LinkShareDialog
        for win in self._title_windows():
            if self.VIEW_HINT_TEXT not in self._texts(win):
                continue
            closed = LinkShareDialog._close_popup(win)
            self.log.info("반출 창 위 '가려진 대화상자 영역' 안내 닫음(%s) — 화면이 작아 뜨는 안내: %s", when, closed)
            return True
        return False

    @staticmethod
    def _texts(win: Any) -> str:
        try:
            raw = win.raw if hasattr(win, "raw") else win
            return " ".join(t for t in ((x.window_text() or "").strip() for x in raw.descendants(control_type="Text")) if t)
        except Exception:
            return ""

    def _title_windows(self) -> list[Any]:
        """제목이 '반출 신청'인 창 전부(신청 창·'추가중' 진행 창·'진행 중' 안내가 **같은 제목**이다 — 11/24 090144 에서 셋이 함께 떠 있었다)."""
        wins = [self.root]
        try:
            wins += [w for w in self.driver.find_all("export_dialog.window", timeout=0.0) if w is not None]
        except Exception:
            pass
        return wins

    def _busy_text(self) -> tuple[str, Any]:
        """같은 제목 창 중 '현재 진행 중인 작업이 있습니다' 안내가 있으면 (글자, 그 창), 없으면 ('', None)."""
        for win in self._title_windows():
            msg = self._texts(win)
            if self.BUSY_TEXT in msg:
                return msg, win
        return "", None

    def same_title_windows(self) -> list[dict]:
        """같은 제목 창마다 글자·버튼(기록용)."""
        out = []
        for win in self._title_windows()[1:] or self._title_windows():
            try:
                raw = win.raw if hasattr(win, "raw") else win
                buttons = [(b.window_text() or "").strip() for b in raw.descendants(control_type="Button")][:8]
            except Exception:
                buttons = []
            out.append({"text": self._texts(win)[:120], "buttons": buttons})
        return out

    def _handle_busy(self, msg: str, win: Any = None) -> None:
        """안내를 [확인]으로 닫고, 앞 테스트가 남긴 신청 창을 닫은 뒤 **환경 문제로 건너뜀**(제품 막힘이 아님 — 정책 판정 불가).
        다음 반출 신청부터는 남은 창이 없어 정상으로 열린다."""
        from ..leftover_windows import close_leftover_windows
        from .link_share_dialog import LinkShareDialog
        windows = self.same_title_windows()
        popup_closed = LinkShareDialog._close_popup(win if win is not None else self.root)
        done = close_leftover_windows(why="반출 신청이 '진행 중인 작업'으로 거절됨")
        self.log.warning("반출 신청이 '진행 중인 작업'으로 거절됨 — 같은 제목 창 %s · 안내 닫음 %s · 남은 창 %s",
                         windows, popup_closed, done or "없음")
        stuck = [w for w in windows if "추가중" in w["text"]]
        raise PreconditionNotMet(
            f"앞 작업이 남아 반출 신청이 거절됨('{msg[:60]}') — 정책 판정 불가. 안내 {'닫음' if popup_closed else '못 닫음'}"
            + (f" · 남은 창 {len(done)}개 정리({', '.join(d['title'] + ('' if d['how'] else ' 못 닫음') for d in done)[:160]})"
               if done else " · 보이는 남은 창 없음")
            + (" · '파일 또는 폴더를 추가중' 진행 창이 끝나지 않음(버튼 없음 — 에이전트를 다시 켜야 풀릴 수 있음)" if stuck else ""))

    # --- 상태 확인 ---------------------------------------------------------
    def header_text(self) -> str:
        """창 제목(없으면 타이틀바 텍스트)."""
        if self.root.name:
            return self.root.name
        title = self.find_optional("title_text", timeout=1.0)
        return title.name if title else ""

    def assert_opened(self, expected: str = "반출 신청") -> str:
        """창이 기대한 화면인지 확인하고 확인에 사용한 문자열을 반환한다.

        ★ 실측 2026-09-16: 정책 위반 팝업("[일반] 문서는 반출이 금지 됩니다")도 제목이
        '반출 신청'인 #32770 이라, 제목만 보면 본 창으로 오인한다. 그래서 제목과 무관하게
        **'신청' 버튼이 있는지**로 본 창을 확정한다(팝업엔 '확인'만 있고 '신청'이 없다).
        """
        if not self.is_open():
            raise ElementStateError("반출 신청 창이 열려 있지 않습니다.")
        text = self.header_text()
        if not self._main_window_present():
            raise ElementStateError(
                f"반출 신청 본 창이 아니라 팝업입니다(제목={text!r}, '신청' 버튼 없음)."
            )
        return text

    # --- 반출 목록 ---------------------------------------------------------
    def get_export_columns(self) -> list[str]:
        """반출 목록 컬럼 헤더. 실측: 이름 / 크기 / 경로 / 보안등급 / 개인정보"""
        grid = self.find_optional("export_list", timeout=self.driver.timeouts.action)
        if grid is None:
            return []
        return [h.name for h in self.find_all("export_list_header_any", root=grid, visible_only=False) if h.name]

    def get_export_items(self) -> list[str]:
        """반출 목록에 올라간 항목 이름들."""
        return [row.name for row in self.get_export_rows()]

    def get_export_rows(self) -> list[ExportListItem]:
        """반출 목록을 컬럼 단위로 읽는다.

        행의 자식 Text 들이 헤더와 같은 순서로 나열돼 있어 이름으로 매핑한다.
        보안등급 / 개인정보 컬럼으로 문서 종류를 구분할 수 있다.
        """
        grid = self.find_optional("export_list", timeout=self.driver.timeouts.action)
        if grid is None:
            return []

        headers = [h.name for h in self.find_all("export_list_header_any", root=grid, visible_only=False)]
        rows: list[ExportListItem] = []
        for row in self.find_all("export_list_row", root=grid, visible_only=False):
            if not row.name:
                continue
            values = [c.name for c in self.find_all("export_list_cell", root=row, visible_only=False)]
            rows.append(ExportListItem(name=row.name, cells=dict(zip(headers, values))))
        return rows

    # --- 승인권자 (ComboBox) ------------------------------------------------
    @property
    def approver_combo(self) -> UiaElement:
        combo = self.find_optional("approver_list", timeout=self.driver.timeouts.default)
        if combo is None:
            # 진단 리포트를 남기며 실패시킨다.
            return self.find("approver_list", timeout=self.driver.timeouts.default)
        return combo

    def get_approvers(self) -> list[Approver]:
        """승인권자 목록을 읽어 온다.

        ComboBox 라서 항목이 드롭다운(ComboLBox)에 들어 있다. 접혀 있으면
        ExpandCollapsePattern 으로 펼쳐 읽고 원래 상태로 되돌린다.
        """
        combo = self.approver_combo
        elements, expanded = self._approver_elements(combo)
        approvers = [
            Approver.parse(
                element.name or element.value(),
                index=index,
                automation_id=element.automation_id,
                enabled=element.is_enabled(),
            )
            for index, element in enumerate(elements)
            if (element.name or element.value())
        ]
        if expanded:
            self._collapse(combo)
        self.log.info("승인권자 %d명: %s", len(approvers), [a.display for a in approvers])
        return approvers

    def approver_names(self) -> list[str]:
        return [a.name for a in self.get_approvers()]

    def _approver_elements(self, combo: UiaElement) -> tuple[list[UiaElement], bool]:
        """(항목 요소들, 이 호출이 드롭다운을 펼쳤는지 여부)."""
        elements = self.find_all("approver_item_any", root=combo, visible_only=False)
        if elements:
            return elements, False

        combo.expand()
        elements = self.find_all(
            "approver_item_any",
            root=combo,
            timeout=self.driver.timeouts.action,
            minimum=1,
            visible_only=False,
        )
        if elements:
            return elements, True

        # 드롭다운이 별도 팝업(ComboLBox)으로 떨어져 나오는 경우
        listbox = self.find_optional("approver_listbox", timeout=self.driver.timeouts.action)
        if listbox is not None:
            elements = self.find_all("approver_item_any", root=listbox, visible_only=False)
            if elements:
                return elements, True

        raise ElementNotFoundError(
            f"승인권자 항목을 하나도 읽지 못했습니다(컨테이너={combo.description}).",
            timeout=self.driver.timeouts.default,
        )

    @staticmethod
    def _collapse(combo: UiaElement) -> None:
        """드롭다운을 접는다.

        주의: 포커스 없이 ESC 를 보내면 대화상자 전체가 닫힌다(실측 사고).
        ExpandCollapsePattern 을 우선 쓰고, 펼쳐진 상태일 때만 건드린다.
        """
        try:
            if not combo.raw.is_expanded():
                return
        except Exception as exc:
            _log.debug("콤보 접기 실패: %s", exc)
        try:
            combo.raw.collapse()
        except Exception:
            combo.send_keys("{ESC}", focus=True)

    def select_approver(self, name: str | None = None) -> Approver:
        """승인권자를 선택한다.

        이름 / 로그인ID / 표시문자열 중 어느 것으로도 지정할 수 있다.
            select_approver("홍길동")
            select_approver("gdhong")
            select_approver("홍길동(gdhong) - 설계팀1")

        `name` 을 주지 않으면 목록의 첫 번째를 고른다. 승인권자 구성은 환경마다
        달라지므로, 특정 인물이 있어야만 돌아가는 테스트를 만들지 않기 위한 기본값이다.

        Raises:
            PreconditionNotMet: 목록이 비었거나 지정한 사람이 이 환경에 없을 때.
                제품 결함이 아니라 환경 데이터 문제이므로 별도 예외로 구분한다.
        """
        combo = self.approver_combo
        elements, expanded = self._approver_elements(combo)
        approvers = [
            Approver.parse(
                element.name or element.value(),
                index=index,
                automation_id=element.automation_id,
                enabled=element.is_enabled(),
            )
            for index, element in enumerate(elements)
        ]

        if not approvers:
            if expanded:
                self._collapse(combo)
            raise PreconditionNotMet(
                "이 환경의 승인권자 목록이 비어 있습니다. 관리자 정책/계정 설정을 확인하세요."
            )

        if not name:
            target = approvers[0]   # 미지정 -> 첫 번째. 인원 구성에 의존하지 않는다.
            self.log.info("승인권자 미지정이라 목록 첫 번째를 선택합니다: %r", target.display)
        else:
            target = self._match(approvers, name)
        if target is None:
            if expanded:
                self._collapse(combo)
            raise PreconditionNotMet(
                f"지정한 승인권자 '{name}' 이(가) 이 환경의 목록에 없습니다. "
                f"사용 가능: {[a.display for a in approvers]}"
            )
        if not target.enabled:
            raise ElementStateError(f"승인권자 '{target.display}' 은(는) 선택할 수 없는 상태입니다.")

        element = elements[target.index]
        element.scroll_into_view()
        method = element.select()
        self._collapse(combo)
        self._verify_selected(combo, target)
        self.log.info("승인권자 선택: %r (%s)", target.display, method)
        return target

    def selected_approver(self) -> Approver | None:
        """현재 선택된 승인권자. ComboBox 의 ValuePattern 값을 우선 본다."""
        combo = self.approver_combo
        value = combo.value()
        # 콤보의 Name 은 레이블("승인권자(A):")이라 값과 구분해야 한다.
        if value and _normalize(value) != _normalize(combo.name):
            return Approver.parse(value)
        for index, element in enumerate(self.find_all("approver_item_any", root=combo, visible_only=False)):
            if element.is_selected():
                return Approver.parse(element.name or element.value(), index=index)
        return None

    @staticmethod
    def _match(approvers: list[Approver], wanted: str) -> Approver | None:
        """이름 -> 로그인ID -> 표시문자열 -> 이름(ID) 나눠 맞추기 순. 부분일치는 안 한다."""
        needle = _normalize(wanted)
        for approver in approvers:
            if approver.name == wanted or approver.login == wanted or approver.display == wanted:
                return approver
        # '이름(ID)' 로 적은 값 — 목록에 ID 가 보이면 ID 로, 이름만 보이면(200.5) 이름으로(cloudoc_e2e.person, 10/13)
        for approver in approvers:
            if same_person(wanted, approver.name, approver.login, approver.display):
                return approver
        for approver in approvers:
            if needle in (_normalize(approver.name), _normalize(approver.login), _normalize(approver.display)):
                return approver
        # 부분일치(글자가 들어 있으면 같은 사람)는 안 한다 — 이름만 보이는 목록(200.5)에서 '김지원' 이 '김지원2' 를 고른다(10/13)
        return None

    def _verify_selected(self, combo: UiaElement, approver: Approver) -> None:
        try:
            self.driver.wait_for(
                lambda: _normalize(approver.display) in _normalize(combo.value())
                or _normalize(approver.name) in _normalize(combo.value()),
                timeout=self.driver.timeouts.action,
                description=f"승인권자 '{approver.display}' 선택 상태",
            )
        except Exception as exc:
            raise ElementStateError(
                f"승인권자 '{approver.display}' 선택 상태를 UIA 로 확인하지 못했습니다. "
                f"콤보 현재값={combo.value()!r} ({exc})"
            ) from None

    # --- 결재방법 · 파일 목록(10/21) ----------------------------------------
    def approve_method_state(self) -> dict[str, dict | None]:
        """결재방법 라디오 {'선결재': {'enabled','selected'} | None, '후결재': …}. 문서보안등급 반출 정책 조합 측정용.

        로케이터 export_dialog.options.approval_pre / approval_post(9226·9227, 실측). 없으면 None."""
        out: dict[str, dict | None] = {}
        for key, name in (("options.approval_pre", "선결재"), ("options.approval_post", "후결재")):
            el = self.find_optional(key, timeout=0.5)
            if el is None:
                out[name] = None
                continue
            try:
                out[name] = {"enabled": bool(el.is_enabled()), "selected": bool(el.is_selected())}
            except Exception as exc:
                out[name] = {"error": f"{type(exc).__name__}: {exc}"}
        return out

    def button(self, key: str):
        """options.add_file_button / add_folder_button / remove_button 등 — 없으면 None."""
        return self.find_optional(f"options.{key}", timeout=0.5)

    # --- 입력 --------------------------------------------------------------
    def set_request_title(self, text: str) -> bool:
        """제목(S) 입력. 입력란이 없으면 False."""
        return self._set_text("request_title_input", text, label="제목")

    def set_view_password(self, text: str) -> bool:
        """열람 암호 입력.

        정책에 따라 이 값이 없으면 신청이 거절된다(실측 팝업:
        "반출 정책에 따라 비밀번호 입력 시에만 반출이 가능합니다").
        """
        return self._set_text("options.view_password", text, label="열람 암호")

    def set_reason(self, text: str) -> bool:
        """반출 사유 입력(ControlType.Document / Class=Edit).

        ValuePattern -> set_edit_text -> 키보드 순으로 시도한다.
        """
        return self._set_text("reason_input", text, label="반출 사유")

    def _set_text(self, key: str, text: str, label: str) -> bool:
        element = self.find_optional(key, timeout=self.driver.timeouts.action)
        if element is None:
            self.log.info("%s 입력란이 없어 건너뜁니다.", label)
            return False
        method = element.set_text(text)
        self.log.info("%s 입력 (%s)", label, method)
        return True

    # --- 제출 --------------------------------------------------------------
    def is_submit_enabled(self) -> bool:
        button = self.find_optional("submit_button", timeout=self.driver.timeouts.action)
        return bool(button and button.is_enabled())

    def submit(self, *, wait_closed: bool = True) -> dict[str, Any]:
        """'신청' 버튼을 누르고 **실제 결과까지** 판정한다.

        버튼을 눌렀다는 것과 신청이 접수됐다는 것은 다르다.

        판정 기준은 단 하나, **반출 신청 창이 닫혔는가** 다.
        그 사이에 뜨는 팝업(확인 요청이든 거절 안내든)은 문구와 버튼을 기록한 뒤
        긍정 버튼(확인/예)을 눌러 넘긴다. 팝업 문구로 성공/실패를 추측하지 않는다.
        제품이 문구를 바꿔도 판정이 흔들리지 않게 하기 위해서다.

            창이 닫힘            -> submitted
            창이 남고 팝업이 있었음 -> blocked (팝업 문구가 이유)
            창이 남고 팝업도 없음   -> open (판단 불가, 화면 상태를 기록)
        """
        self.dismiss_view_hint("신청 전")   # 11/30: 화면이 작아 뜬 안내가 남아 있으면 신청이 막히고 그 안내를 '막힘 이유'로 오판한다
        button = self.find("submit_button", timeout=self.driver.timeouts.action)
        if not button.is_enabled():
            raise ElementStateError("'신청' 버튼이 비활성 상태입니다. 필수 입력을 확인하세요.")
        method = button.invoke()
        self.log.info("'신청' 실행 (%s). 결과 확인 중...", method)

        dialogs = self._handle_dialogs_until_closed(
            timeout=self.driver.timeouts.dialog if wait_closed else self.driver.timeouts.action
        )
        closed = not self._main_window_present()

        # 늦게 뜨는 정책 위반 팝업 보정(실측 2026-09-16): "반출 정책에 따라 비밀번호
        # 입력 시에만 반출이 가능합니다" / "요청하신 파일 또는 폴더가 존재하지 않습니다"
        # 가 위 루프의 데드라인을 넘겨 나타나, 팝업을 못 잡고 open 으로 오판했다.
        # 그러면 팝업이 본 창 위에 모달로 남아 다음 신청까지 연쇄로 막힌다. 창이 아직
        # 열려 있고 아직 잡은 팝업이 없다면, 한 번 더 기다렸다가 처리한다.
        if wait_closed and not closed and not dialogs:
            late = self._handle_dialogs_until_closed(timeout=self.driver.timeouts.dialog)
            if late:
                dialogs = late
                closed = not self._main_window_present()

        result: dict[str, Any] = {
            "invoked_by": method,
            "closed": closed,
            "dialogs": dialogs,
            "message": dialogs[-1]["message"] if dialogs else None,
        }
        if closed:
            result["status"] = SubmitStatus.SUBMITTED
            self.log.info("반출 신청이 접수되었습니다(창 닫힘).")
        elif dialogs:
            result["status"] = SubmitStatus.BLOCKED
            self.log.warning("반출 신청이 거절되었습니다: %s", result["message"])
        else:
            result["status"] = SubmitStatus.OPEN
            result["screen"] = self._describe_open_dialogs()
            self.log.warning(
                "창이 닫히지도, 팝업이 뜨지도 않았습니다. 화면 상태:\n%s", result["screen"]
            )
        return result

    #: 한 번의 제출에서 처리할 팝업 최대 개수(무한 루프 방지)
    MAX_DIALOGS = 5

    def _handle_dialogs_until_closed(self, timeout: float) -> list[dict[str, Any]]:
        """창이 닫힐 때까지 중간에 뜨는 팝업을 기록하고 넘긴다."""
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._main_window_present():
                return seen
            popup = self._first_popup()
            if popup is not None and len(seen) < self.MAX_DIALOGS:
                seen.append(self._consume_popup(popup))
                continue
            # 폴백: 별도 창이 아니라 본 창의 모달 자식으로 뜬 팝업(확인/예 버튼).
            nested = self._nested_popup_button()
            if nested is not None and len(seen) < self.MAX_DIALOGS:
                seen.append(self._consume_nested_popup(nested))
                continue
            time.sleep(self.driver.timeouts.poll_interval)
        return seen

    def _consume_popup(self, popup: UiaElement) -> dict[str, Any]:
        """팝업의 문구·버튼을 기록하고 긍정 버튼을 눌러 닫는다."""
        info: dict[str, Any] = {
            "title": popup.name,
            "message": self._popup_message(popup),
            "buttons": [b.name for b in self._popup_buttons(popup) if b.name],
            "clicked": None,
        }
        for button in self._popup_buttons(popup):
            if any(text_matches(button.name, word) for word in AFFIRMATIVE_BUTTONS):
                button.invoke()
                info["clicked"] = button.name
                break
        else:
            self.log.warning(
                "팝업에 누를 만한 버튼이 없습니다: %s / %s", info["title"], info["buttons"]
            )
        self.log.info("팝업 처리: %r -> %r 클릭", info["message"], info["clicked"])
        return info

    # --- 창/팝업 식별 --------------------------------------------------------
    def _export_windows(self) -> list[UiaElement]:
        """제품이 띄운 '반출 신청' 창들(본 창 + 팝업)."""
        return self.driver.find_all("export_dialog.window", timeout=0.0)

    def _has_submit_button(self, window: UiaElement) -> bool:
        """이 창에 진짜 '신청' 버튼이 있는가(=본 창).

        ★ 실측 2026-09-16: 정책 위반 팝업의 '확인(O)' 버튼도 AutomationId='1'(IDOK)이라
        submit_button 로케이터(auto_id='1')가 그걸 오매칭한다. 그러면 팝업이 '신청 버튼이
        있는 본 창'으로 잘못 분류돼(예: "[일반] 문서는 반출이 금지 됩니다" 팝업) 팝업
        처리가 안 됐다. 그래서 auto_id 가 아니라 **이름('신청')으로** 본 창을 가른다.
        """
        for b in self.driver.find_all(
            "export_dialog.alert_button_any", root=window, visible_only=False
        ):
            if b.name and text_matches(b.name, "신청"):
                return True
        return False

    def _main_window_present(self) -> bool:
        """본 반출 신청 창('신청' 버튼이 있는 창)이 아직 있는가."""
        return any(self._has_submit_button(w) for w in self._export_windows())

    def _alert_windows(self) -> list[UiaElement]:
        """팝업. 본 창과 제목·클래스가 같아서 '신청 버튼이 없는 창' 으로 구분한다."""
        return [w for w in self._export_windows() if not self._has_submit_button(w)]

    def _first_popup(self) -> UiaElement | None:
        windows = self._alert_windows()
        return windows[0] if windows else None

    def _nested_popup_button(self) -> UiaElement | None:
        """본 반출 신청 창 안에 모달로 뜬 팝업의 긍정 버튼(확인/예).

        실측 2026-09-16: 정책 위반 팝업("반출 정책에 따라 비밀번호 입력 시에만
        반출이 가능합니다", "요청하신 파일 또는 폴더가 존재하지 않습니다")이 별도
        최상위 창이 아니라 **본 창의 모달 자식**으로 떠서, '제출 버튼 없는 창' 방식
        (_first_popup)으로는 못 잡는다(최상위엔 반출 신청 창 하나뿐임을 실측). 본 창은
        원래 확인/예 버튼이 없으므로(신청/취소뿐), 그런 버튼이 보이면 팝업이 뜬 것이다.
        """
        for window in self._export_windows():
            for button in self._popup_buttons(window):
                if button.name and any(
                    text_matches(button.name, word) for word in AFFIRMATIVE_BUTTONS
                ):
                    return button
        return None

    def _nested_popup_message(self) -> str:
        """중첩 팝업의 안내 문구. 본 창엔 라벨이 많으므로 '문장'만 골라낸다.

        제품 안내는 대개 '~니다' 로 끝난다(가능합니다/않습니다/바랍니다). 본 창의
        입력 라벨("제목(S):", "승인권자(A):")은 그렇지 않아 걸러진다.
        """
        for window in self._export_windows():
            for text in self.driver.find_all(
                "export_dialog.alert_message", root=window, visible_only=False
            ):
                name = (text.name or "").strip()
                if name and MESSAGE_SENTENCE_RE.search(name):
                    return name
        return ""

    def _consume_nested_popup(self, button: UiaElement) -> dict[str, Any]:
        """중첩 팝업의 문구를 기록하고 긍정 버튼을 눌러 닫는다."""
        info: dict[str, Any] = {
            "title": "반출 신청(모달 팝업)",
            "message": self._nested_popup_message(),
            "buttons": [button.name],
            "clicked": None,
        }
        button.invoke()
        info["clicked"] = button.name
        self.log.info("모달 팝업 처리: %r -> %r 클릭", info["message"], button.name)
        return info

    def _popup_buttons(self, popup: UiaElement) -> list[UiaElement]:
        return self.driver.find_all("export_dialog.alert_button_any", root=popup, visible_only=False)

    def _popup_message(self, popup: UiaElement) -> str:
        texts = [
            t.name
            for t in self.driver.find_all(
                "export_dialog.alert_message", root=popup, visible_only=False
            )
            if t.name
        ]
        return "\n".join(texts) if texts else popup.name

    def _describe_open_dialogs(self) -> str:
        """판단 불가일 때 화면에 뭐가 떠 있는지 기록한다."""
        lines = []
        for window in self._export_windows():
            buttons = [b.name for b in self._popup_buttons(window) if b.name]
            lines.append(f"  창 {window.name!r} 버튼={buttons}")
        return "\n".join(lines) or "  (반출 신청 창이 하나도 없음)"

    def read_alert(self) -> str | None:
        """지금 떠 있는 팝업 문구. 없으면 None."""
        popup = self._first_popup()
        return self._popup_message(popup) if popup is not None else None

    def dismiss_alert(self) -> bool:
        """팝업의 긍정 버튼을 눌러 닫는다. 닫을 게 없으면 False.

        별도 창 팝업과 본 창의 모달 자식 팝업을 모두 처리한다(teardown 정리가
        모달에 막히지 않도록).
        """
        popup = self._first_popup()
        if popup is not None:
            self._consume_popup(popup)
            return True
        nested = self._nested_popup_button()
        if nested is not None:
            self._consume_nested_popup(nested)
            return True
        return False

    def cancel(self) -> None:
        self.dismiss_view_hint("취소 전")   # 11/30: 안내가 떠 있으면 [취소]가 안 먹는다
        button = self.find_optional("cancel_button", timeout=self.driver.timeouts.action)
        if button is not None:
            button.invoke()
        else:
            self.root.send_keys("{ESC}")
        self.wait_closed(raise_on_timeout=False)

    def result_message(self) -> str | None:
        element = self.find_optional("result_message", timeout=self.driver.timeouts.action)
        return element.name if element else None

    def wait_closed(self, *, raise_on_timeout: bool = True) -> bool:
        """창이 사라졌는지 확인한다.

        파괴된 UIA 요소는 캐시된 속성을 계속 돌려주기도 해서 요소 상태만으로는
        판단이 안 된다(실측: 이미 닫힌 창을 20초 동안 살아 있다고 봄).
        그래서 로케이터로 다시 찾아 없으면 닫힌 것으로 본다.
        """
        try:
            self.driver.wait_for(
                lambda: self.driver.find_optional("export_dialog.window", timeout=0.0) is None,
                timeout=self.driver.timeouts.dialog,
                description="반출 신청 창 닫힘",
            )
            return True
        except Exception:
            if raise_on_timeout:
                raise
            self.log.info("반출 신청 창이 닫히지 않았습니다(후속 확인 창이 있을 수 있음).")
            return False
