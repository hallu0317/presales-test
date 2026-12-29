"""링크 공유 신청 창 Page Object (에이전트).

우클릭 '링크 공유(L)' 는 셸 확장 **서브메뉴**라 UIA invoke/니모닉으로 항목이 안 잡힌다.
대신 **키보드**로 연다(실측 2026-09-21, docs/coverage_map.md · scripts/probe_link_share.py):

    Shift+F10(키보드 활성으로 메뉴)  → 하이라이트 글자를 UIA 로 읽어 '링크 공유'까지 {DOWN}
    → {RIGHT}(서브메뉴 펼침) → leaf **니모닉**(N/Y/E/X/S/R/P) 1글자로 실행.

승인권자 있는 창(v1 #32770, 승인권자 ComboBox — aid 는 link_share.approver_list YAML):
    E 보안웹링크복사 · X 대외용웹링크복사 · R 보안링크메일 · P 대외용링크메일.
(일반 Y 웹링크복사 · S 링크메일 은 승인권자 없음 — PLAIN_MNEMONICS. N 문서링크복사는 conf 의존.)

AutomationId(승인권자 콤보·취소 버튼 등)는 이 파일에 없다. 전부 config/locators/cloudoc_windows.yaml
(link_share.*) 에 있다. 키보드 네비게이션은 aid 가 없어(메뉴 글자만 읽는다) 여기 남는다.

이 클래스는 창을 **키보드로 열고**(open_via_keyboard), 승인권자 표시명을 읽고
(approver_displays), 닫는다(cancel). 자가승인 cross-surface 등에서 승인권자 목록만
읽을 때 쓴다(보내기 안 함).
"""
from __future__ import annotations

import time
from typing import Any

from ...core.errors import ElementStateError, PreconditionNotMet
from ...person import same_person
from ...core.logging_setup import get_logger
from ...core.text import normalize_ui_text, text_matches
from ..element import UiaElement
from ..settle import wait_foreground, wait_menu_open
from .base import UiaPage
from .export_request_dialog import Approver
from ..ui_ids import ui_id

log = get_logger("page.link_share")

_normalize = normalize_ui_text

#: 신청 결과 팝업에서 눌러도 되는 버튼(긍정). 취소/아니오는 누르지 않는다.
AFFIRMATIVE_BUTTONS = ("확인", "예")


class LinkSubmitStatus:
    """'보내기' 누른 뒤 실제 결과. 반출과 동일 원칙 — 창이 닫혔는가로 판정."""

    SUBMITTED = "submitted"   # 창이 닫힘 = 접수됨
    BLOCKED = "blocked"       # 팝업이 뜨고 창이 남음 = 거절/차단(문구가 이유)
    OPEN = "open"             # 팝업도 없고 창도 그대로 = 판단 불가

LINK_MENU_HINT = "링크 공유"

#: leaf 니모닉(서브메뉴). 승인권자 있는 것(결재 대기가 생김).
MNEMONICS = {
    "보안웹링크복사": "e",
    "대외용웹링크복사": "x",
    "보안링크메일": "r",
    "대외용링크메일": "p",
}

#: 승인권자 없는 일반 링크(결재 없음 — 복사·다운로드 기능만 검증). N 문서링크복사는 conf 로
#  승인권자가 켜질 수 있어 따로 다룬다(docs/automation_map.md).
PLAIN_MNEMONICS = {
    "웹링크복사": "y",
    "링크메일": "s",
}


#: 서브메뉴가 펼쳐졌는지 가리는 기준 — 이 이름들이 보이면 펼쳐진 것(정규화 비교, 니모닉·말줄임 흡수)
_LEAF_HINTS = ("웹링크복사", "링크메일", "문서링크복사", "UNC링크복사")

#: 리뉴얼 마법사 창(대외용 웹링크 복사·대외용 링크메일)에만 있는 버튼 AutomationId.
#: 이 창은 aid 1/2 도 승인권자 콤보도 없어 '본 창이 아니다'로 걸렀고, 그래서 **안 닫혔는데
#: 닫혔다고 보고**했다(10/19 probe 실측 — after_close 에 그대로 남아 있었다).
_RENEWAL_BUTTON_IDS = {ui_id(f"renewal_wizard_ids.{k}") for k in ("next_btn", "back_btn", "send_btn", "cancel_btn")}


def _menu_hosts(desk, cloudoc):
    """메뉴가 붙을 수 있는 곳: 최상위 #32768 · 탐색기 창 밑(Win11 은 창 밑에 붙기도 한다 — 변경 신청 창에서 실측)."""
    hosts = []
    try:
        hosts += [w for w in desk.windows() if (w.element_info.class_name or "") == "#32768"]
    except Exception as exc:
        log.debug("최상위 메뉴 조회 실패: %s", exc)
    try:
        hosts.append(cloudoc.window.raw)
    except Exception as exc:
        log.debug("탐색기 창 조회 실패: %s", exc)
    return hosts


def _wait_submenu_leaves(desk, cloudoc, timeout: float = 3.0) -> list[str]:
    """'링크 공유' 하위 항목이 보일 때까지 기다렸다가 그 이름들을 돌려준다. 못 보면 []."""
    end = time.monotonic() + timeout
    while True:
        found: list[str] = []
        for host in _menu_hosts(desk, cloudoc):
            try:
                for item in host.descendants(control_type="MenuItem"):
                    name = (item.window_text() or "").strip()
                    if any(h in _normalize(name).replace(" ", "") for h in _LEAF_HINTS):
                        found.append(name)
            except Exception:
                continue
        if found:
            return found
        if time.monotonic() >= end:
            return []
        time.sleep(0.1)


def menu_has(leaves: list[str], mnemonic: str) -> bool:
    """서브메뉴 항목 중 니모닉 '(X)' 가 붙은 것이 있나 — 예 '문서링크 복사(N)...'."""
    tag = f"({mnemonic.strip().upper()})"
    return any(tag in (x or "").upper() for x in leaves)


def _focused_menu_text(desk) -> str | None:
    """지금 키보드 포커스가 가 있는 메뉴 항목의 글자. (인덱스로 세지 않는다 — 매번 달라짐.)"""
    for w in desk.windows():
        try:
            if (w.element_info.class_name or "") != "#32768":
                continue
            for d in w.descendants():
                try:
                    if d.element_info.control_type != "MenuItem":
                        continue
                    el = getattr(d.element_info, "element", None)
                    if el is not None and getattr(el, "CurrentHasKeyboardFocus", 0):
                        return (d.window_text() or "").strip()
                except Exception:
                    continue
        except Exception:
            continue
    return None


def _nav_to(desk, keyboard, wanted: str, *, max_steps: int = 40) -> str | None:
    """↓ 를 한 번씩 — 고정 0.15초 대신 포커스 항목이 바뀐 걸 보고 다음 ↓(10/14). 1초 안에 안 바뀌면 그대로 진행."""
    prev = _focused_menu_text(desk)
    for _ in range(max_steps):
        keyboard.send_keys("{DOWN}", pause=0.05)
        end = time.monotonic() + 1.0
        txt = _focused_menu_text(desk)
        while txt == prev and time.monotonic() < end:
            time.sleep(0.05)
            txt = _focused_menu_text(desk)
        if txt and wanted in txt:
            return txt
        prev = txt
    return None


class LinkWindowBlocked(AssertionError):
    """링크 창 대신 정책 막힘 안내만 떴다(11/12) — 막힘을 판정하는 테스트는 shape()=='blocked' 로 먼저 보고, 아닌 테스트는 이 글자로 실패."""


class LinkShareDialog(UiaPage):
    """링크 공유 신청 창(#32770) 하나에 대한 조작. 로케이터는 link_share.* 에 있다."""

    locator_prefix = "link_share"

    #: '앞 작업이 아직 진행 중' 팝업을 만나면 다시 열어 보는 최대 시간(초)과 간격 — 10/20 실측: 링크메일을 보낸 뒤
    #: 창은 닫혔는데 에이전트가 뒤에서 메일 보내기를 계속해, 17초 뒤 연 다음 링크메일이 이 팝업으로 거절됐다.
    #: 끝났다는 신호를 아직 못 찾아(측정 전) **팝업이 안 뜰 때까지** 다시 열어 본다(횟수·걸린 시간 기록).
    BUSY_BUDGET = 90.0
    BUSY_GAPS = (3.0, 5.0, 8.0, 10.0, 15.0)
    BUSY_TEXT = "진행 중인 작업"
    #: 마지막 open_via_keyboard 에서 만난 '진행 중' 팝업 기록(테스트가 run.json 에 남긴다)
    last_busy: dict | None = None
    #: (12/03) 마지막으로 연 '링크 공유' 서브메뉴 항목들 · 원한 니모닉 항목이 **메뉴에 없었나** — 등급 권한 금지로 메뉴가 빠지는 것도
    #: '막힘'이다(사용자: 문서링크 칸 금지 → 막히거나 메뉴가 안 보여야 정상). 없을 땐 니모닉 키를 보내지 않는다(엉뚱한 항목 실행 방지)
    last_leaves: list[str] = []
    last_missing: bool = False

    @classmethod
    def _busy_popup(cls, root) -> str:
        """root 가 '현재 진행 중인 작업이 있습니다' 팝업이면 그 문구, 아니면 ''."""
        try:
            texts = [(t.window_text() or "").strip() for t in root.raw.descendants(control_type="Text")]
        except Exception:
            return ""
        msg = " ".join(t for t in texts if t)
        return msg if cls.BUSY_TEXT in msg else ""

    @staticmethod
    def _close_popup(root) -> bool:
        """팝업을 [확인] 버튼으로 닫고(키 아님) 닫혔는지 본다."""
        from ..settle import wait_window_gone
        try:
            btn = next((b for b in root.raw.descendants(control_type="Button")
                        if (b.window_text() or "").strip().startswith(("확인", "OK"))), None)
            if btn is not None:
                btn.invoke()
            else:
                root.raw.iface_window.Close()
        except Exception as exc:
            log.warning("'진행 중' 팝업 닫기 실패: %s", exc)
        return wait_window_gone(root.raw, 3.0, description="'진행 중' 팝업 닫힘")

    @classmethod
    def open_via_keyboard(cls, cloudoc, target_file: str, mnemonic: str, *,
                          timeout: float = 12.0) -> "LinkShareDialog | None":
        """창을 연다. 제품이 **'현재 진행 중인 작업이 있습니다'** 로 거절하면(앞 링크메일을 뒤에서 보내는 중)
        팝업을 [확인]으로 닫고, 그 팝업이 안 뜰 때까지 BUSY_BUDGET 안에서 다시 연다(10/20)."""
        cls.last_busy = None
        cls.last_leaves, cls.last_missing = [], False
        started = time.monotonic()
        tries, msg = 0, ""
        for gap in (*cls.BUSY_GAPS, *([cls.BUSY_GAPS[-1]] * 20)):
            dlg = cls._open_once(cloudoc, target_file, mnemonic, timeout=timeout)
            busy = cls._busy_popup(dlg.root) if dlg is not None else ""
            if not busy:
                if tries:
                    cls.last_busy = {"tries": tries, "waited_s": round(time.monotonic() - started, 1), "message": msg}
                    log.info("'진행 중' 팝업 %d번 뒤에 창이 열렸습니다(%.1f초).", tries, time.monotonic() - started)
                return dlg
            tries, msg = tries + 1, busy
            log.warning("링크 창 대신 '진행 중' 팝업(%d번째): %s", tries, busy)
            cls._close_popup(dlg.root)
            if time.monotonic() - started + gap > cls.BUSY_BUDGET:
                break
            time.sleep(gap)   # 앞 작업이 끝났다는 신호를 아직 모른다 — 간격을 늘려 가며 다시 열어 본다
        cls.last_busy = {"tries": tries, "waited_s": round(time.monotonic() - started, 1), "message": msg,
                         "gave_up": True}
        log.warning("%.0f초 동안 '진행 중' 팝업만 떠서 포기합니다: %s", cls.BUSY_BUDGET, msg)
        return None

    @classmethod
    def _open_once(cls, cloudoc, target_file: str, mnemonic: str, *,
                   timeout: float = 12.0) -> "LinkShareDialog | None":
        """파일 선택 → Shift+F10 → '링크 공유'(글자 네비) → 서브메뉴 → 니모닉 leaf 실행.
        승인권자 창이 뜨면 감싸서 반환, 아니면 None(창 안 뜨는 leaf/진입 실패)."""
        from pywinauto import Desktop, keyboard

        desk = Desktop(backend="uia")
        cloudoc.explorer.select_file(target_file)
        cloudoc.focus()
        # 고정 대기(0.4·0.9·0.6초) 대신 상태를 보고 다음 키(10/14): 맨 앞 창 → 메뉴 뜸 → 서브메뉴 뜸
        wait_foreground(cloudoc.window.raw)
        keyboard.send_keys("+{F10}", pause=0.05)   # 키보드 활성 컨텍스트 메뉴
        # ★ 10/29 082955: 그날 첫 우클릭은 3초 안에 안 떴다가 늦게 떴다(실패 화면에 메뉴가 열린 채) — 10초까지 보고,
        #   그래도 안 보이면 늦게 뜰 메뉴를 ESC 로 닫고 None
        t0 = time.monotonic()
        if not wait_menu_open(desk, timeout=10.0):
            keyboard.send_keys("{ESC}")
            log.warning("Shift+F10 뒤 메뉴가 10초 안에 안 떴다.")
            return None
        if time.monotonic() - t0 > 3.0:
            log.info("우클릭 메뉴가 %.1f초 만에 떴다(느림).", time.monotonic() - t0)
        if _nav_to(desk, keyboard, LINK_MENU_HINT) is None:
            keyboard.send_keys("{ESC}")
            log.warning("메뉴에서 '링크 공유' 로 이동 실패.")
            return None
        keyboard.send_keys("{RIGHT}", pause=0.05)   # 서브메뉴 펼침
        # ★ '팝업 메뉴 창이 하나 늘었나' 로는 못 가린다(10/19 실측: 눈에는 펼쳐졌는데 안 늘어남 —
        #   Win11 은 같은 #32768 안에서 펼치거나 탐색기 창 밑에 붙는다). **leaf 이름이 보이나**로 본다.
        leaves = _wait_submenu_leaves(desk, cloudoc)
        if not leaves:
            keyboard.send_keys("{ESC}{ESC}")
            log.warning("'링크 공유' 서브메뉴 항목을 못 봤다(펼쳐졌는지 확인 불가) — 니모닉을 보내지 않는다.")
            return None
        log.info("링크 공유 서브메뉴 항목 %d개 확인: %s", len(leaves), leaves)   # 전부 남긴다(10/21 — 6개만 남겨 7번째를 몰랐다)
        cls.last_leaves = list(leaves)
        if not menu_has(leaves, mnemonic):
            cls.last_missing = True
            keyboard.send_keys("{ESC}{ESC}")
            log.warning("'링크 공유' 서브메뉴에 니모닉 (%s) 항목이 없음 — 키를 보내지 않음: %s", mnemonic.upper(), leaves)
            return None
        keyboard.send_keys(mnemonic, pause=0.06)    # 니모닉 = 즉시 실행

        # 창 대기 — 링크/메일 제목의 #32770 을 로케이터(link_share.window)로 찾는다(승인권자 유무 무관).
        root = cloudoc.driver.find_optional("link_share.window", timeout=timeout)
        if root is None:
            log.warning("링크 공유 창(니모닉 %r)이 안 떴다.", mnemonic)
            return None
        return cls(cloudoc.driver, cloudoc.settings, root)

    # --- 창 모양(11/02) --------------------------------------------------------
    #: 마법사 창에서 [다음]·결재 쪽까지 미뤄 두는 값 — 옛 창은 처음 쪽에 칸이 다 있지만 마법사는 마지막 쪽에 승인권자·사유가 있다
    _shape: str | None = None
    #: (11/12) 링크 창 대신 뜬 막힘 안내 글자(shape()=='blocked' 일 때) — 예 '[E2E_링크공통_jiwon01] 정책에 의해 해당 파일은 첨부할 수 없습니다.'
    block_message: str = ""
    #: (11/12) 막힘 안내를 찾을 때 본 창들(손잡이·종류·입력 칸 수·글자) — 진단용
    block_windows: list | None = None
    _want_title: str = ""
    _want_approver: str | None = None
    #: (11/12) _want_approver 가 마법사 목록에 없으면 차례로 볼 사람 — 승인권자 목록은 자가승인 정책 등으로 바뀐다
    _want_approver_fallbacks: tuple[str, ...] = ()
    _want_recipient: str = ""
    #: (11/17) 다운로드 암호 — 마법사는 인증 쪽에서 넣는다(submit 때). 넣은 결과는 submit 결과의 'password'
    _want_password: str = ""

    def shape(self) -> str:
        """'renewal'(WPF 마법사 — [다음]이 보임) / 'legacy'(옛 #32770 창) / 'blocked'(링크 창 대신 **막힘 안내**만 — 글자는
        block_message, 11/12). **서버 설정에 따라 다르고 언제든 바뀔 수 있어**
        고정값으로 두지 않고 창을 열 때마다 본다 — 신청 코드(set_*·select_approver·submit)가 여기서 갈라 간다.
        ★ 11/02: 모양 판단이 창 확인 테스트에만 있어, 서버 쪽 창이 바뀌자 신청 테스트 27개가 옛 창 칸을 찾다 깨졌다."""
        if self._shape is None:
            from ...core.errors import TimeoutExpiredError
            from ...core.waits import wait_until

            def seen():   # 마법사 [다음] 또는 옛 창 [보내기](aid 1) — 창 안 칸이 늦게 그려질 수 있어 둘 중 하나가 보일 때까지
                nxt = self.find_optional("wizard_next", timeout=0.0)
                if nxt is not None and nxt.is_visible():
                    return "renewal"
                # (11/12) 막힘 안내가 뜨면 기다리지 않고 바로 — 전엔 5초를 다 기다린 뒤 '옛 창'으로 봤다
                # ★ 11/16 144659: 옛 창 자리에 '오류' 안내('보안 정책에 의해 1.00MB 이상의 파일은 첨부할 수 없습니다.' [확인(O)])가 떴는데
                #   그 [확인]이 [보내기]와 같은 번호(aid 1)라 '옛 창'으로 보고 칸 8개를 Fail 로 냈다 → 안내(입력 칸 없이 글자+[확인]뿐)를 먼저 본다.
                #   진짜 옛 창은 입력 칸·[취소]가 있어 안내로 안 잡힌다
                msg = self._block_text()
                if msg:
                    self.block_message = msg
                    return "blocked"
                if self.find_optional("send_button", timeout=0.0) is not None:
                    return "legacy"
                return None
            try:
                self._shape = wait_until(seen, timeout=5.0, poll=0.2, description="링크 창 모양([다음]·[보내기])")
            except TimeoutExpiredError:
                # ★ 11/12 093059: 링크 공통 정책이 그 파일을 막으면 창 대신 같은 제목('대외용 웹링크 복사')의 안내만 뜬다
                #   ('[E2E_링크공통_jiwon01] 정책에 의해 해당 파일은 첨부할 수 없습니다.' [확인]) — 이걸 옛 창으로 봐 N/T 가 됐다.
                #   입력 칸 없이 글자만 있는 창이면 '막힘'으로 본다(안내는 닫지 않는다 — 부르는 쪽이 글자를 기록하고 닫는다).
                self._shape = "legacy"
                log.warning("링크 창에서 [다음]도 [보내기]도 못 봄 — 옛 창으로 봅니다(%s). 본 창 %s", self.root.name,
                            getattr(self, "block_windows", None))
            if self._shape == "blocked":
                log.warning("링크 창 대신 막힘 안내(%s): %s", self.root.name, self.block_message[:150])
            log.info("링크 창 모양: %s (%s)", self._shape, self.root.name)
        return self._shape

    def _need_window(self) -> None:
        """링크 창을 조작하기 전 — 창 대신 막힘 안내만 떴으면 옛 창 칸을 찾다 엉뚱하게 깨지지 않게 그 안내 글자로 멈춘다(11/12)."""
        if self.shape() == "blocked":
            self.close_block_notice()   # 연 안내는 닫고 멈춘다(남은 창이 다음 테스트를 막지 않게)
            raise LinkWindowBlocked(f"링크 창 대신 막힘 안내({self.root.name}): {self.block_message[:200]}")

    def _block_text(self) -> str:
        """링크 창 대신(또는 앞에) 뜬 막힘 안내의 글자. 없으면 ''.
        ★ 11/12 094707: 안내는 잡은 창 **안**이 아니라 같은 제목('대외용 웹링크 복사')의 **따로 뜬 창**(WPF — #32770 아님)이었다
          (뒤엔 빈 링크 창). 그래서 잡은 창 + 같은 제목의 최상위 창 전부를 보고, 입력 칸 없이 글자만 있는 창이면 그 글자.
          본 창들은 block_windows 에 남긴다(모양이 또 다르면 그걸 보고 고친다)."""
        try:
            from pywinauto import Desktop
            title = (self.root.name or "").strip()
            raw = getattr(self.root, "raw", None)
            wins = [raw] if raw is not None else []
            try:
                wins += [w for w in Desktop(backend="uia").windows()
                         if (w.window_text() or "").strip() == title and (raw is None or w.handle != raw.handle)]
            except Exception:
                pass
            buttons = ("확인", "취소", "예", "아니오", "닫기")
            seen_wins, found = [], ""
            for w in wins:
                try:
                    if not w.is_visible():
                        continue
                    inputs = [e for t in self._INPUT_TYPES for e in w.descendants(control_type=t)]
                    # 안내 상자 = 단추가 [확인]뿐(제목줄 단추 빼고). 로딩 중인 마법사(글자만 먼저 그려짐)를 막힘으로 보지 않게
                    # ★ 11/12 095726: 안내창 안에 **숨은** [예]·[아니오]·[취소]가 있어(보이는 건 [확인]뿐) 안내로 못 봤다 → 보이는 단추만
                    def _shown(b) -> bool:
                        try:
                            return bool(b.is_visible())
                        except Exception:
                            return False
                    all_btns = list(w.descendants(control_type="Button"))
                    btns = {(b.window_text() or "").replace("&", "").replace("_", "").split("(")[0].strip()
                            for b in all_btns if _shown(b)} - {"", "최소화", "최대화", "닫기", "복원"}
                    names = {(b.window_text() or "").replace("&", "").replace("_", "").split("(")[0].strip() for b in all_btns}
                    # 보이는 단추를 못 가렸으면(모두 안 보임으로 읽힘) — 이름에 [확인]이 있고 마법사 단추([다음]·[복사])가 없으면 안내로
                    only_ok = (bool(btns) and btns <= {"확인"}) or (not btns and "확인" in names and not names & {"다음", "복사", "보내기"})
                    texts = [(e.window_text() or "").strip() for e in w.descendants(control_type="Text")]
                    texts = [t for t in texts if t and t != title
                             and not any(t.replace("&", "").replace("_", "").startswith(b) for b in buttons)]
                    seen_wins.append({"handle": int(w.handle or 0), "class": w.element_info.class_name,
                                      "inputs": len(inputs), "buttons": sorted(btns), "all_buttons": len(all_btns),
                                      "texts": texts[:4]})
                    if texts and not inputs and only_ok and not found:
                        found = " ".join(texts)
                        self._block_win = w
                except Exception as exc:
                    seen_wins.append({"error": f"{type(exc).__name__}"})
            self.block_windows = seen_wins
            return found
        except Exception as exc:
            log.debug("막힘 안내 글자 읽기 실패: %s", exc)
            return ""

    _block_win: Any = None

    def close_block_notice(self) -> str:
        """막힘 안내의 [확인](invoke) → 닫혔나. 안내가 없으면 ''(11/12 — 테스트가 연 창은 닫고 끝낸다)."""
        w = self._block_win
        if w is None:
            return ""
        try:
            oks = [b for b in w.descendants(control_type="Button")
                   if (b.window_text() or "").replace("_", "").strip().startswith("확인")]
            ok = next((b for b in oks if b.is_visible()), oks[0] if oks else None)   # 숨은 단추 말고 보이는 [확인]
            if ok is None:
                return "확인 단추 없음"
            ok.invoke()
            from ..settle import wait_window_gone
            return "닫힘" if wait_window_gone(w, 5.0, description="막힘 안내 닫힘") else "안 닫힘"
        except Exception as exc:
            return f"닫기 오류 {type(exc).__name__}"

    def wizard(self):
        """마법사 창 조작(받는 사람 유형 → … → 결재 → [복사]) — 보안 문서링크 마법사와 같은 칸(secure_doclink.* YAML)."""
        from .secure_doclink_wizard import SecureDoclinkWizard
        return SecureDoclinkWizard(self.root.raw, self.driver.locators)

    # --- 읽기 --------------------------------------------------------------
    def has_approver(self) -> bool:
        """이 창에 승인권자 콤보가 있는가(E/X/R/P 는 있음, 일반 링크 Y/S 는 없음)."""
        return self.find_optional("approver_list", timeout=self.driver.timeouts.action) is not None

    def approver_displays(self) -> list[str]:
        """승인권자 콤보 항목 표시명 목록('이름(login) - 부서'). 접혀 있으면 펴서 읽는다."""
        combo = self.find_optional("approver_list", timeout=self.driver.timeouts.default)
        if combo is None:
            log.warning("승인권자 콤보(link_share.approver_list)를 찾지 못함.")
            return []
        elements, expanded = self._approver_elements(combo)
        displays = [
            (e.name or e.value() or "").strip()
            for e in elements
            if (e.name or e.value())
        ]
        if expanded:
            self._collapse(combo)
        log.info("링크공유 승인권자 %d명: %s", len(displays), displays)
        return displays

    def _approver_elements(self, combo: UiaElement) -> tuple[list[UiaElement], bool]:
        """(항목 요소들, 이 호출이 드롭다운을 펼쳤는지). 반출 신청 창과 동일 패턴."""
        elements = self.find_all("approver_item_any", root=combo, visible_only=False)
        if elements:
            return elements, False
        combo.expand()
        elements = self.find_all(
            "approver_item_any", root=combo,
            timeout=self.driver.timeouts.action, minimum=1, visible_only=False,
        )
        return elements, True

    @staticmethod
    def _collapse(combo: UiaElement) -> None:
        """드롭다운을 접는다. 포커스 없이 ESC 를 보내면 창이 통째로 닫히므로 패턴 우선."""
        try:
            if not combo.raw.is_expanded():
                return
        except Exception as exc:
            log.debug("콤보 접기 실패: %s", exc)
        try:
            combo.raw.collapse()
        except Exception:
            try:
                combo.send_keys("{ESC}", focus=True)
            except Exception as exc:
                log.debug("콤보 ESC 실패: %s", exc)

    # --- 측정(필드 덤프) ---------------------------------------------------
    def inspect_fields(self) -> dict[str, Any]:
        """이 창의 입력 필드/버튼을 훑는다(읽기 전용). 보내기 전에 수신자·필수입력 유무 확인용.

        승인권자 콤보 말고 Edit/CheckBox/RadioButton/Combo 가 더 있는지, 어떤 버튼(보내기·
        취소 외)이 있는지 기록한다. 추측으로 submit 코드를 짜지 않기 위한 근거."""
        edits: list[dict[str, str]] = []
        combos: list[dict[str, str]] = []
        checks: list[dict[str, str]] = []
        buttons: list[dict[str, str]] = []
        for el in self.root.raw.descendants():
            try:
                ct = str(getattr(el.element_info, "control_type", "") or "")
                aid = str(getattr(el.element_info, "automation_id", "") or "")
                nm = (el.window_text() or "").strip()
            except Exception:
                continue
            rec = {"name": nm, "automation_id": aid, "control_type": ct}
            if ct == "Edit":
                edits.append(rec)
            elif ct == "ComboBox":
                combos.append(rec)
            elif ct in ("CheckBox", "RadioButton"):
                checks.append(rec)
            elif ct == "Button":
                buttons.append(rec)
        info = {"title": self.root.name, "edits": edits, "combos": combos,
                "checks": checks, "buttons": buttons}
        log.info("링크공유 창 필드: title=%r edits=%d combos=%d checks=%d buttons=%s",
                 self.root.name, len(edits), len(combos), len(checks),
                 [b["name"] for b in buttons])
        return info

    # --- 입력 --------------------------------------------------------------
    def set_title(self, text: str) -> bool:
        """제목(link_share.request_title_input) 입력. 없으면 False. 필수일 때 보내기 차단 방지.
        마법사 창엔 제목 칸이 없다 — 결재 쪽 신청 사유로 넣는다(submit 때)."""
        self._need_window()
        if self.shape() == "renewal":
            self._want_title = text
            return True
        el = self.find_optional("request_title_input", timeout=self.driver.timeouts.action)
        if el is None:
            log.info("제목 입력란이 없어 건너뜁니다.")
            return False
        method = el.set_text(text)
        log.info("제목 입력 (%s)", method)
        return True

    def set_recipient(self, text: str) -> bool:
        """받는 사람(link_share.recipient_input) 입력. 없으면 False.

        링크메일 계열(대외용 링크메일 등)에만 있고 **필수**다(웹링크복사엔 없음). 비어 있으면
        보내기가 차단된다. 대외 발송이라 값은 호출자(config/CLI)가 준다 — 여기서 만들지 않는다.
        마법사 창은 메일 쪽('보낼 메일을 작성합니다')에서 넣는다 — 값만 기억해 두고 submit 때."""
        self._need_window()
        if self.shape() == "renewal":
            self._want_recipient = text
            return True
        el = self.find_optional("recipient_input", timeout=self.driver.timeouts.action)
        if el is None:
            log.info("받는 사람 입력란이 없어 건너뜁니다(웹링크복사 등).")
            return False
        method = el.set_text(text)
        log.info("받는 사람 입력 (%s)", method)
        return True

    def set_download_password(self, pw: str) -> dict[str, Any]:
        """다운로드 암호(11/17). 옛 창 = 암호 칸(link_share.password_input)에 바로 · 마법사 = 값만 기억해 두고 submit 때 인증 쪽
        '패스워드 인증'을 켜고 넣는다(SecureDoclinkWizard.set_password). 어느 쪽도 칸 값을 다시 읽어 확인하지 않는다(가림 칸) —
        설정됐는지는 받는 쪽이 암호를 묻는지로 본다."""
        self._need_window()
        if self.shape() == "renewal":
            self._want_password = pw
            return {"deferred": True}
        el = self.find_optional("password_input", timeout=self.driver.timeouts.action)
        if el is None:
            return {"error": "다운로드 암호 칸 없음"}
        return {"set_by": el.set_text(pw), "ok": True}

    # --- 다운로드 횟수·사용 만료(10/19 실측 — link_share.count_* / expiry_*) ---------------
    def set_download_limit(self, count: int | None) -> dict[str, Any]:
        """다운로드 횟수. None = '제한 없음', 숫자 = '아래 횟수로 제한' + 그 횟수. 넣은 뒤 **읽어서** 돌려준다."""
        from ...core.waits import wait_until

        out: dict[str, Any] = {"want": count}
        self._need_window()
        if self.shape() == "renewal":   # 마법사: 설정 아이콘 → 횟수 제한 → [완료] → 아래 요약 'N회 제한'
            if count is None:
                shown = self.wizard().summary().get("count", "")
                out.update(selected=True, shown=shown, ok=shown in ("", "제한 없음"), shape="renewal")
                return out
            got = self.wizard().set_count(count)
            out.update(got, selected=bool(got.get("ok")), shape="renewal")
            return out
        radio = self.find_optional("count_unlimited" if count is None else "count_limited",
                                   timeout=self.driver.timeouts.action)
        if radio is None:
            out["error"] = "다운로드 횟수 라디오 없음"
            return out
        radio.select()
        box = self.find_optional("count_input", timeout=self.driver.timeouts.action)
        if count is not None and box is not None:
            try:
                wait_until(box.is_enabled, 2.0, description="횟수 칸 켜짐")
            except Exception:
                out["error"] = "'아래 횟수로 제한'을 골랐는데 횟수 칸이 안 켜짐"
                return out
            box.set_text(str(count))
        out["selected"] = radio.is_selected()
        out["shown"] = (box.value() if box is not None else "") or ""
        out["ok"] = bool(out["selected"]) and (count is None or out["shown"].strip() == str(count))
        log.info("다운로드 횟수 설정: %s", out)
        return out

    def expiry_text(self) -> tuple[str, str]:
        """(날짜 칸 글자, 시각 칸 글자) — 예: ('2026년 10월 20일 화요일', '오후 11:59:59')."""
        def text(key: str) -> str:
            el = self.find_optional(key, timeout=self.driver.timeouts.action)
            if el is None:
                return ""
            for getter in (lambda: el.raw.iface_value.CurrentValue,
                           lambda: el.raw.legacy_properties().get("Value"), lambda: el.raw.window_text()):
                try:
                    val = str(getter() or "").strip()
                    if val:
                        return val
                except Exception:
                    continue
            return ""
        return text("expiry_date_picker"), text("expiry_time_picker")

    def set_expiry(self, when: "Any | None") -> dict[str, Any]:
        """사용 만료. None = '지정하지 않음', datetime = '날짜 지정' + 그 날짜·시각.

        날짜·시각 칸은 Win32 SysDateTimePick32 — UIA 로는 값을 못 넣는다(ValuePattern 없음, 10/19 실측).
        그래서 **그 칸 핸들에 DTM_SETSYSTEMTIME**(pywinauto DateTimePickerWrapper.set_time — 마우스·키 아님)으로
        넣고, 넣은 뒤 칸 글자를 다시 읽어 돌려준다. ★ 이 메시지는 부모에 '바뀜' 알림을 안 보낸다 — 제품이
        보낼 때 칸 값을 직접 읽는지는 **제출 결과(다운로드 페이지의 유효기간)로 확인**한다."""
        from pywinauto.controls.common_controls import DateTimePickerWrapper

        out: dict[str, Any] = {"want": None if when is None else when.strftime("%Y-%m-%d %H:%M:%S")}
        self._need_window()
        if self.shape() == "renewal":   # 마법사는 유효기한을 **날짜만** 고른다(시각 칸 없음, 10/28 실측) — 분 단위 만료는 못 넣는다
            out["shape"] = "renewal"
            if when is not None:
                out.update(error="리뉴얼 마법사 — 유효기한은 날짜만(시각 칸 없음)", date_only=True,
                           shown=(self.wizard().summary().get("expiry", ""),))
            else:
                out.update(selected=True, shown=(self.wizard().summary().get("expiry", ""),))
            return out
        radio = self.find_optional("expiry_none" if when is None else "expiry_date",
                                   timeout=self.driver.timeouts.action)
        if radio is None:
            out["error"] = "사용 만료 라디오 없음"
            return out
        radio.select()
        if when is not None:
            for key in ("expiry_date_picker", "expiry_time_picker"):
                el = self.find_optional(key, timeout=self.driver.timeouts.action)
                handle = int(getattr(el.element_info, "handle", 0) or 0) if el is not None else 0
                if not handle:
                    out["error"] = f"{key} 칸(핸들) 없음"
                    return out
                try:
                    DateTimePickerWrapper(handle).set_time(
                        year=when.year, month=when.month, day_of_week=(when.isoweekday() % 7), day=when.day,
                        hour=when.hour, minute=when.minute, second=when.second)
                except Exception as exc:
                    out["error"] = f"{key} 값 넣기 실패: {exc}"
                    return out
        out["selected"] = radio.is_selected()
        out["shown"] = self.expiry_text()
        log.info("사용 만료 설정: %s", out)
        return out

    # --- 승인권자 선택 -----------------------------------------------------
    def select_approver(self, name: str | None = None, *, fallbacks: tuple[str, ...] = ()) -> Approver:
        """승인권자를 고른다(이름/로그인ID/표시문자열). 미지정이면 첫 번째.

        반출 신청과 동일 패턴(콤보 펼침 → 매칭 → select → 접기). 환경마다 명단이
        달라 특정인이 없으면 PreconditionNotMet(제품 결함 아님).
        마법사 창은 승인권자가 마지막(결재) 쪽에 있다 — 이름만 기억해 두고 submit 때 고른다."""
        self._need_window()
        if self.shape() == "renewal":
            self._want_approver = name
            self._want_approver_fallbacks = tuple(f for f in fallbacks if f)
            return Approver.parse(name or "(마법사 결재 쪽에서 고름)")
        combo = self.find_optional("approver_list", timeout=self.driver.timeouts.default)
        if combo is None:
            combo = self.find("approver_list", timeout=self.driver.timeouts.default)
        elements, expanded = self._approver_elements(combo)
        approvers = [
            Approver.parse(e.name or e.value(), index=i,
                           automation_id=e.automation_id, enabled=e.is_enabled())
            for i, e in enumerate(elements)
        ]
        if not approvers:
            if expanded:
                self._collapse(combo)
            raise PreconditionNotMet(
                "이 환경의 승인권자 목록이 비어 있습니다. 관리자 정책/계정 설정을 확인하세요.")
        target = approvers[0] if not name else self._match(approvers, name)
        if target is None:
            if expanded:
                self._collapse(combo)
            raise PreconditionNotMet(
                f"지정한 승인권자 '{name}' 이(가) 목록에 없습니다. "
                f"사용 가능: {[a.display for a in approvers]}")
        if not target.enabled:
            raise ElementStateError(f"승인권자 '{target.display}' 은(는) 선택할 수 없는 상태입니다.")
        element = elements[target.index]
        element.scroll_into_view()
        method = element.select()
        self._collapse(combo)
        log.info("링크공유 승인권자 선택: %r (%s)", target.display, method)
        return target

    @staticmethod
    def _match(approvers: list[Approver], wanted: str) -> Approver | None:
        needle = _normalize(wanted)
        for a in approvers:
            if a.name == wanted or a.login == wanted or a.display == wanted:
                return a
        for a in approvers:
            if needle in (_normalize(a.name), _normalize(a.login), _normalize(a.display)):
                return a
        # '이름(ID)' 나눠 맞추기(200.5 는 이름만 보임) · 부분일치 금지('김지원'→'김지원2') — cloudoc_e2e.person, 10/13
        for a in approvers:
            if same_person(wanted, a.name, a.login, a.display):
                return a
        return None

    #: 신청 접수 성공을 알리는 완료 팝업 문구 표식(실측). 대외용 웹링크복사는 창이 닫히지만,
    #  ★ 보안 웹링크복사는 복사 후에도 창이 안 닫힌다(실측 2026-09-28) → '창 닫힘'만으론 성공 판정 불가.
    #  그래서 이 완료 팝업("다운로드링크...클립보드에 복사하였습니다")도 접수 성공 신호로 인정한다.
    SUCCESS_POPUP_HINTS = ("복사하였습니다", "클립보드", "신청되었습니다", "신청 되었습니다")

    # --- 보내기(실제 제출) -------------------------------------------------
    def submit(self, *, wait_closed: bool = True) -> dict[str, Any]:
        """'보내기'(aid 1)를 누르고 **결과까지** 판정한다. 되돌릴 수 없는 실제 신청.

        판정: **창이 닫힘** OR **완료 팝업(복사하였습니다)** = 접수 성공(보안 웹링크는 창이 안 닫혀서
        완료 팝업으로 판정). 성공인데 창이 남아 있으면(보안) 취소로 닫아 다음 실행을 방해하지 않는다.
        마법사 창이면 _submit_renewal(결재 쪽까지 [다음] → 승인권자·사유 → [복사])."""
        self._need_window()
        if self.shape() == "renewal":
            return self._submit_renewal()
        body_filled = self._fill_body_if_empty()
        btn = self.find_optional("send_button", timeout=self.driver.timeouts.action)
        if btn is None:
            raise ElementStateError("'보내기' 버튼(send_button)을 찾지 못했습니다.")
        if not btn.is_enabled():
            raise ElementStateError("'보내기' 버튼이 비활성 상태입니다. 필수 입력을 확인하세요.")
        method = btn.invoke()
        log.info("'보내기' 실행 (%s). 결과 확인 중...", method)

        dialogs = self._handle_dialogs_until_closed(
            timeout=self.driver.timeouts.dialog if wait_closed else self.driver.timeouts.action)
        closed = not self._main_window_present()
        if wait_closed and not closed and not dialogs:
            late = self._handle_dialogs_until_closed(timeout=self.driver.timeouts.dialog)
            if late:
                dialogs = late
                closed = not self._main_window_present()

        # 완료 팝업(복사하였습니다 등)이 떴는가 = 접수 성공 신호(보안은 창이 안 닫히므로 필수).
        success_popup = any(
            any(h in (d.get("message") or "") for h in self.SUCCESS_POPUP_HINTS) for d in dialogs)

        result: dict[str, Any] = {
            "invoked_by": method, "closed": closed, "success_popup": success_popup,
            "dialogs": dialogs, "message": dialogs[-1]["message"] if dialogs else None,
        }
        if body_filled:
            result["body_filled"] = body_filled
        if closed or success_popup:
            result["status"] = LinkSubmitStatus.SUBMITTED
            log.info("링크공유 신청 접수됨(closed=%s, 완료팝업=%s).", closed, success_popup)
            if not closed:
                # 보안 웹링크/링크메일: 접수됐지만 창이 남고 필드가 초기화된다(실측) → 확실히 닫는다.
                # 취소→확인 대기→안 닫히면 ESC/닫기까지(초기화 후 취소 버튼이 안 먹는 경우 대비).
                self._force_close()
                result["closed_after"] = not self._main_window_present()
        elif dialogs:
            result["status"] = LinkSubmitStatus.BLOCKED
            log.warning("링크공유 신청 거절/차단: %s", result["message"])
        else:
            result["status"] = LinkSubmitStatus.OPEN
            log.warning("창이 닫히지도 완료 팝업도 없음(판단 불가).")
        return result

    #: 내용 칸이 비었을 때 넣는 글자 — 받는 사람 다운로드 페이지에 보인다
    DEFAULT_BODY = "E2E 자동화 테스트"

    def _fill_body_if_empty(self) -> str:
        """옛 창의 내용 칸(link_share.body_input)이 비었으면 채운다 → 넣은 글자('' = 칸 없음·이미 있음).
        내용이 필수인지는 서버 설정이라 실행마다 다를 수 있다 — 필수가 아니어도 넣어서 해가 없으니 늘 채운다.
        ★ 11/02 실행: 필수인 상태에서 비워 둬 보안 웹링크·웹링크·링크메일 17개가 '내용이 입력되지 않았습니다.'로 막혔다."""
        el = self.find_optional("body_input", timeout=0.5)
        if el is None:
            return ""
        try:
            if (el.value() or "").strip():
                return ""
        except Exception:
            pass
        el.set_text(self.DEFAULT_BODY)
        log.info("내용 칸이 비어 있어 채움: %r", self.DEFAULT_BODY)
        return self.DEFAULT_BODY

    def _submit_renewal(self) -> dict[str, Any]:
        """마법사 창 보내기 — [복사](SendBtn)가 보일 때까지 [다음] → 승인권자(있으면) → 신청 사유(제목) → [복사].
        결과는 옛 창과 같은 모양({status, message, dialogs, closed})으로 돌려준다. 쪽마다 글자를 남긴다(처음 쓰는 경로)."""
        wiz = self.wizard()
        out: dict[str, Any] = {"shape": "renewal", "summary": wiz.summary(), "dialogs": []}
        try:
            out["pages"] = []
            for _ in range(6):   # [복사]·[보내기](SendBtn)가 보일 때까지 — 링크메일은 메일 쪽(받는사람·제목·내용)을 채우고 넘어간다(11/03)
                if wiz._by("send", "Button") is not None:
                    break
                picked = wiz.ensure_approve_method()   # 결재방법 둘 다·안 골라짐이면 골라야 마지막 단추가 뜸(11/13 팀원)
                if picked is not None:
                    out["approve_method"] = picked
                    if picked.get("send_shown"):
                        break
                if self._want_password and "password" not in out and wiz._by("cert_pwd", "CheckBox") is not None:   # 인증 쪽이 보일 때만
                    out["password"] = wiz.set_password(self._want_password)   # 인증 쪽(11/17) — 못 넣었으면 결과만 남기고 부르는 쪽이 판정
                if wiz.is_mail_page():
                    out["mail"] = wiz.fill_mail(self._want_recipient, self._want_title or "E2E 자동화", self.DEFAULT_BODY)
                    if not self._want_recipient:
                        raise RuntimeError("링크메일 받는 사람이 비어 있음 — test_data.link_share.recipient 를 채우세요")
                out["pages"].append(wiz.next_page())
            else:
                raise RuntimeError(f"6쪽을 넘겨도 [복사]가 안 보임 — 지금 쪽 {wiz.texts()[:12]}")
        except Exception as exc:   # [다음]이 꺼짐 — 정책 막힘 안내 창이 떴을 수 있다
            notices = wiz.blocking_notices()
            msg = " ".join(" ".join(n.get("texts") or []) for n in notices) or str(exc)[:200]
            out.update(status=LinkSubmitStatus.BLOCKED if notices else LinkSubmitStatus.OPEN, message=msg,
                       dialogs=[{"title": n.get("title"), "message": " ".join(n.get("texts") or [])} for n in notices],
                       error=str(exc)[:200], texts=wiz.texts()[:20], closed=False)
            try:   # 결재 쪽에서 멈췄으면 결재방법 라디오 상태도 남긴다(11/13 팀원 — 원인 확인용)
                out["approve_methods"] = wiz.approve_methods()
            except Exception as m_exc:
                out["approve_methods"] = f"못 읽음: {m_exc!r}"[:120]
            out["close"] = wiz.close()
            return out
        try:
            out["approver"] = self._pick_wizard_approver(wiz)
            out["reason"] = wiz.set_reason(self._want_title or "E2E 자동화 신청")
        except BaseException:   # 승인권자 없음(PreconditionNotMet) 등 — 마법사 창을 남기지 않는다(11/03 리뷰)
            try:   # 닫기가 실패해도 원래 오류(skip 이유)를 가리지 않는다
                if not wiz.close():
                    self._force_close()
            except Exception as exc:
                log.warning("마법사 창 닫기 실패: %r", exc)
            raise
        res = wiz.send()
        out["send"] = res
        status = res.get("status")
        out["status"] = {"submitted": LinkSubmitStatus.SUBMITTED, "blocked": LinkSubmitStatus.BLOCKED}.get(status, LinkSubmitStatus.OPEN)
        msgs = [*(res.get("popup") or []), *(res.get("inline") or [])]
        out["message"] = " ".join(msgs)[:300] or " ".join(res.get("texts") or [])[:200] or None
        out["dialogs"] = [{"title": "마법사 안내", "message": m} for m in msgs]
        out["closed"] = bool(res.get("closed"))
        if not out["closed"]:
            out["close"] = wiz.close()
        log.info("마법사 링크 보내기: %s · %s", out["status"], out["message"])
        return out

    def _pick_wizard_approver(self, wiz) -> dict[str, Any] | None:
        """결재 쪽 승인권자 — 콤보가 없으면 None(결재 없는 링크). 원하는 사람이 있으면 그 줄, 없으면 이미 골라진 줄 그대로, 아무도 없으면 첫 줄."""
        items = wiz.approver_items()
        if not items:
            return None
        want = self._want_approver
        if want:
            cands = [Approver.parse(it["text"], index=i) for i, it in enumerate(items)]
            hit, used = None, want
            for w in (want, *self._want_approver_fallbacks):   # (11/12) 설정한 사람이 없으면 다음 사람
                hit = self._match(cands, w)
                if hit is not None:
                    used = w
                    break
            if hit is None:
                raise PreconditionNotMet(f"지정한 승인권자 '{want}'(다음 후보 {list(self._want_approver_fallbacks)}) 이(가) 마법사 목록에 없습니다. "
                                         f"사용 가능: {[it['text'] for it in items]}")
            if used != want:
                log.warning("마법사 승인권자 %r 이(가) 목록에 없어 %r 로 고릅니다: %s", want, used, [it["text"] for it in items])
            return {"want": want, "used": used, "picked": items[hit.index]["text"], **wiz.select_approver(hit.index)}
        if any(it.get("selected") for it in items):
            return {"kept": wiz.approver_text(), "picked": " ".join(it["text"] for it in items if it.get("selected"))}
        return {"picked": items[0]["text"], **wiz.select_approver(0)}

    #: 한 번의 제출에서 처리할 팝업 최대 개수(무한 루프 방지)
    MAX_DIALOGS = 5

    def _share_windows(self) -> list[UiaElement]:
        """제품이 띄운 링크공유 계열 창들(본 창 + 팝업). 로케이터로 다시 찾는다."""
        return self.driver.find_all("link_share.window", timeout=0.0)

    #: 본 창에만 있는 입력 컨트롤 종류. 확인/경고 팝업(메시지 상자)은 글자와 버튼뿐이다.
    _INPUT_TYPES = ("Edit", "ComboBox", "CheckBox", "RadioButton")

    def _is_main_window(self, window: UiaElement) -> bool:
        """본 창인가(팝업이 아니라). 두 가지 중 하나면 본 창으로 본다.

        1. **승인권자 콤보**(link_share.approver_list)가 있다 — E/X/R/P(실측 2026-09-23).
           ★ 보내기 버튼 이름이 leaf 마다 달라(대외용웹링크복사=**복사**) 이름으로 가르면 오판한다.
        2. (승인권자 없는 일반 링크 Y/S) **보내기(aid 1)·취소(aid 2) 버튼 + 입력 컨트롤**이 있다.
           메시지 상자는 '확인/취소'가 있어도 입력 컨트롤이 없다. ★ Y/S 창 구조는 아직 실측 전 —
           드라이런(run_link_share_submit --leaf-key y|s) 필드 덤프로 확인할 것."""
        try:
            if self.driver.find_optional("link_share.approver_list", root=window, timeout=0.0) is not None:
                return True
            for el in window.raw.descendants(control_type="Button"):   # 3. 리뉴얼 마법사 창
                if str(getattr(el.element_info, "automation_id", "") or "") in _RENEWAL_BUTTON_IDS:
                    return True
            if self.driver.find_optional("link_share.send_button", root=window, timeout=0.0) is None:
                return False
            if self.driver.find_optional("link_share.cancel_button", root=window, timeout=0.0) is None:
                return False
            for el in window.raw.descendants():
                if str(getattr(el.element_info, "control_type", "") or "") in self._INPUT_TYPES:
                    return True
            return False
        except Exception:
            return False

    def _main_window_present(self) -> bool:
        return any(self._is_main_window(w) for w in self._share_windows())

    def _popup_windows(self) -> list[UiaElement]:
        return [w for w in self._share_windows() if not self._is_main_window(w)]

    def _handle_dialogs_until_closed(self, timeout: float) -> list[dict[str, Any]]:
        """창이 닫힐 때까지, 그리고 **닫힌 뒤 잠깐** 뜨는 완료 팝업까지 삼킨다.

        ★ 실측 2026-09-23: 대외용 웹링크 복사는 본 창이 먼저 닫히고 그 다음
        "다운로드링크 정보를 클립보드에 복사하였습니다" 확인 팝업이 **뒤늦게** 뜬다.
        본 창 사라짐만 보고 빠져나가면 이 팝업이 화면에 남는다. 그래서 본 창이 사라진
        뒤에도 팝업이 안정적으로 없을 때까지(연속 grace 회) 계속 확인/닫는다."""
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        empty_streak = 0
        while time.monotonic() < deadline:
            popup = next(iter(self._popup_windows()), None)
            if popup is not None and len(seen) < self.MAX_DIALOGS:
                seen.append(self._consume_popup(popup))
                empty_streak = 0
                continue
            nested = self._nested_affirmative_button()
            if nested is not None and len(seen) < self.MAX_DIALOGS:
                info = {"title": "링크공유(모달 팝업)", "message": self._nested_message(nested),
                        "buttons": [nested.name], "clicked": nested.name}
                nested.invoke()
                seen.append(info)
                empty_streak = 0
                continue
            # 지금은 팝업이 없다. 본 창도 없고 팝업도 몇 회 연속 없으면 종료(트레일링 팝업 흡수 후).
            if not self._main_window_present():
                empty_streak += 1
                if empty_streak >= 4:   # ~poll*4 동안 새 팝업 안 뜸 = 안정적으로 종료
                    return seen
            else:
                empty_streak = 0
            time.sleep(self.driver.timeouts.poll_interval)
        return seen

    def _consume_popup(self, popup: UiaElement) -> dict[str, Any]:
        buttons = self.driver.find_all("link_share.alert_button_any", root=popup, visible_only=False)
        msgs = [t.name for t in self.driver.find_all("link_share.alert_message", root=popup, visible_only=False) if t.name]
        info: dict[str, Any] = {
            "title": popup.name, "message": "\n".join(msgs) if msgs else popup.name,
            "buttons": [b.name for b in buttons if b.name], "clicked": None,
        }
        for b in buttons:
            name = b.name   # 누르기 전에 읽는다 - 누르면 팝업이 닫혀 이름이 빈 글자로 읽혔다(10/19 기록)
            if any(text_matches(name, w) for w in AFFIRMATIVE_BUTTONS):
                b.invoke()
                info["clicked"] = name
                break
        log.info("링크공유 팝업 처리: %r -> %r", info["message"], info["clicked"])
        return info

    def _nested_affirmative_button(self) -> UiaElement | None:
        for window in self._share_windows():
            for b in self.driver.find_all("link_share.alert_button_any", root=window, visible_only=False):
                if b.name and any(text_matches(b.name, w) for w in AFFIRMATIVE_BUTTONS):
                    return b
        return None

    def _nested_message(self, button: UiaElement | None = None) -> str:
        """링크 창 **안**에 뜬 팝업의 글자. button(그 팝업의 [확인])이 있으면 그 단추가 든 상자의 글자를 먼저 읽는다.
        ★ 11/17 125735: 보안 웹링크 0회 [보내기] → 안내 '값이 0 보다 큰 수여야 합니다.'가 창 안 팝업으로 떴는데
          문장 끝 패턴에 '합니다'가 없어(습니다·바랍니다만) 빈 글자로 남고 '안내 없음 — N/T'가 됐다 → 단추의 부모 상자에서 읽고,
          못 읽으면 '…니다'로 끝나는 글자까지 본다."""
        import re
        raw = getattr(button, "raw", None) if button is not None else None
        try:
            box = raw.parent() if raw is not None else None
            if box is not None:
                texts = [(t.window_text() or "").strip() for t in box.descendants(control_type="Text")]
                texts = [t for t in texts if t and not any(t.replace("&", "").replace("_", "").startswith(b) for b in ("확인", "취소", "닫기"))]
                if texts:
                    return " ".join(texts)
        except Exception as exc:
            log.debug("창 안 팝업 글자(부모 상자) 읽기 실패: %s", exc)
        sent = re.compile(r"(니다|하십시오|하세요)(\.|\s|$)")
        for window in self._share_windows():
            for t in self.driver.find_all("link_share.alert_message", root=window, visible_only=False):
                nm = (t.name or "").strip()
                if nm and sent.search(nm):
                    return nm
        return ""

    # --- 닫기 --------------------------------------------------------------
    def cancel(self) -> None:
        """취소로 닫는다. 보내기(aid=1)는 안 누른다.

        순서: 취소 버튼(aid=2) → **이름이 '취소·닫기'인 버튼** → 제목줄 닫기 → ESC.
        리뉴얼 창(대외용 링크메일·대외용 웹링크 — 뒤로/다음이 있는 마법사)은 aid=2 가 없어 안 닫혔고,
        남은 창을 다음 측정이 자기 창으로 잘못 읽었다(10/19 실측)."""
        btn = self.find_optional("cancel_button", timeout=self.driver.timeouts.action)
        if btn is not None:
            try:
                btn.invoke()
                return
            except Exception as exc:
                log.debug("취소 버튼 invoke 실패, 이름으로 찾아본다: %s", exc)
        try:   # 이름이 '취소'·'닫기'인 버튼(리뉴얼 창)
            for b in self.root.raw.descendants(control_type="Button"):
                name = (b.window_text() or "").strip()
                if name.startswith(("취소", "닫기")) and not name.startswith("보내"):
                    b.invoke()
                    log.info("링크 창을 %r 버튼으로 닫음", name)
                    return
        except Exception as exc:
            log.debug("이름으로 취소 버튼 찾기 실패: %s", exc)
        try:   # 제목줄 닫기(WindowPattern) — 키보다 먼저
            self.root.raw.iface_window.Close()
            return
        except Exception as exc:
            log.debug("제목줄 닫기 실패, ESC 로 폴백: %s", exc)
        try:
            self.root.send_keys("{ESC}", focus=True)
        except Exception as exc:
            log.warning("링크 창 ESC 닫기 실패: %s", exc)

    def _force_close(self, *, attempts: int = 4) -> bool:
        """창이 사라질 때까지 취소→ESC 를 반복(초기화된 링크메일/웹링크 창이 취소 한 번에 안 닫히는 경우 대비).

        보내기(aid=1)는 절대 안 누른다. 반환: 실제로 닫혔는지 — **이 창 핸들이 사라졌는지**로 본다.
        로케이터로 '본 창이 있나' 만 보면 창 모양이 다른 리뉴얼 마법사를 못 알아보고 닫혔다고 한다(10/19)."""
        from ..settle import wait_window_gone, window_gone

        def gone() -> bool:
            try:
                if not window_gone(self.root.raw):
                    return False
            except Exception as exc:
                log.debug("링크 창 핸들 확인 실패(로케이터로 판단): %s", exc)
            return not self._main_window_present()

        for _ in range(attempts):
            if gone():
                return True
            try:
                self.cancel()
            except Exception as exc:
                log.warning("링크 창 취소 실패 — 다른 방법으로 닫기: %s", exc)
            wait_window_gone(self.root.raw, 2.0, description="링크 창 닫힘")
            if not gone():
                for w in self._share_windows():   # 취소가 안 먹으면 창에 직접 ESC
                    if self._is_main_window(w):
                        try:
                            w.send_keys("{ESC}", focus=True)
                        except Exception as exc:
                            log.warning("링크 창 ESC 닫기 실패: %s", exc)
                wait_window_gone(self.root.raw, 1.5, description="링크 창 닫힘(ESC)")
        return gone()
