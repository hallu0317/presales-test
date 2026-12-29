"""알림 관리 창 Page Object.

승인권자가 웹에서 반출을 승인하면, **신청자 에이전트**에 알림이 뜬다.
이 창을 읽어 "내 반출이 승인됐다" 를 확인한다 — 실제 테스트 흐름 5단계 중
"양쪽 계정으로 로그 확인" 의 신청자 쪽.

실측 구조(2026-09-15, VM)
------------------------
    Window '알림 관리' (#32770)   ← 반출 신청 창과 같은 종류
      List '알림 목록(L):' ← 반출 목록과 같은 컨트롤 ID(로케이터 YAML 에)
        헤더: 구분 | 제목 | 알림 발생 일시 | 알림 만료 일시 | 중요
        ListItem '[알림] 반출 승인(선결재)'   승인 완료 알림
        ListItem '[요청] 반출 승인 요청(선결재)' 아직 대기
      상세(웹뷰, Document > Table > DataItem):
        신청자 / 신청일 / 제목(=상관 ID) / 내용 / 승인 사유 / 파일 이름(=상관 ID)
      Button 내려받기 / 새로고침 / 삭제 / 닫기 (AutomationId 는 로케이터 YAML 에)

목록의 [알림] 항목 제목은 안내문구라 상관 ID 가 없다. 하지만 항목을 클릭하면
상세 웹뷰에 제목·파일 이름으로 상관 ID 가 나오고, UIA 로 읽힌다. 그래서
**항목을 하나씩 선택해 상세에서 상관 ID 를 대조**한다.

이 창을 여는 것(트레이 우클릭)은 아직 자동화하지 않았다. 사람이 열어 둔 창을
읽는다. AutomationId 는 이 파일에 없다. 전부 로케이터 YAML 에 있다.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ...config import Settings
from ...core.errors import ElementNotFoundError
from ...core.ids import extract_correlation_id
from ...core.text import normalize_ui_text
from ..element import UiaElement
from ..uia_driver import UiaDriver
from .base import UiaPage

#: 구분 컬럼이 이 문구를 담으면 '승인 완료 알림'
KIND_APPROVAL = "반출 승인"
#: '[알림]' 은 완료, '[요청]' 은 아직 대기
MARK_DONE = "[알림]"
MARK_PENDING = "[요청]"
#: '알림 발생 일시' 형식(실측 2026-10-07: '2026-10-07 11:15:53' = 웹 승인 시각과 일치)
OCCURRED_FORMAT = "%Y-%m-%d %H:%M:%S"
#: 서버에서 지워진 알림의 상세 문구(12/15 실측 — 목록엔 남고 내용 칸엔 이 글만 뜸)
DELETED_TEXT = "해당 알림은 삭제되었습니다"
#: since 로 거를 때 시계 차이(에이전트 PC ↔ 서버) 여유
SINCE_MARGIN = timedelta(minutes=2)


@dataclass(frozen=True)
class NotificationDetail:
    """알림 상세(웹뷰)에서 읽은 신청 정보.

    라벨-값 쌍으로 들어오며, 우리 건 식별은 correlation_id(제목·파일명)로 한다.
    """

    fields: dict[str, str] = field(default_factory=dict)
    #: 상세 웹뷰의 모든 텍스트(라벨·값 원문). DRM 등 라벨이 다른 화면에서도 상관 ID 를
    #: 놓치지 않도록 전체를 담아 둔다(_id_matches 가 여기서도 찾는다).
    text: str = ""

    @property
    def deleted(self) -> bool:
        """서버에서 지워진 알림인가(내용 칸에 삭제 안내만 뜸)."""
        return DELETED_TEXT in self.text

    @property
    def applicant(self) -> str:
        return self.fields.get("신청자", "")

    @property
    def subject(self) -> str:
        return self.fields.get("제목", "")

    @property
    def file_name(self) -> str:
        return self.fields.get("파일 이름", "")

    @property
    def approve_reason(self) -> str:
        return self.fields.get("승인 사유", "")

    @property
    def correlation_id(self) -> str:
        """제목 또는 파일 이름에서 상관 ID. 한 신청이면 둘이 같은 ID 를 가리킨다."""
        return (
            extract_correlation_id(self.subject)
            or extract_correlation_id(self.file_name)
            or ""
        )

    def to_dict(self) -> dict[str, Any]:
        return {"fields": self.fields, "correlation_id": self.correlation_id}


@dataclass(frozen=True)
class Notification:
    """알림 목록의 한 항목."""

    kind: str          # 구분 컬럼 원문. 예: "[알림] 반출 승인(선결재)"
    title: str         # 제목 컬럼. [알림] 이면 안내문구, [요청] 이면 상관 ID
    occurred_at: str = ""
    detail: NotificationDetail | None = None
    index: int = -1

    @property
    def is_approval(self) -> bool:
        return KIND_APPROVAL.replace(" ", "") in normalize_ui_text(self.kind)

    @property
    def is_done(self) -> bool:
        """승인 완료 알림([알림])인가. 아직 대기([요청])와 구분한다."""
        return MARK_DONE in self.kind

    def occurred(self) -> datetime | None:
        """'알림 발생 일시' 를 datetime 으로. 형식이 다르면 None."""
        try:
            return datetime.strptime((self.occurred_at or "").strip(), OCCURRED_FORMAT)
        except ValueError:
            return None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "title": self.title,
            "occurred_at": self.occurred_at,
            "is_approval": self.is_approval,
            "is_done": self.is_done,
            "index": self.index,
        }
        if self.detail is not None:
            payload["detail"] = self.detail.to_dict()
        return payload


def summarize_notifications(notes: list[Notification]) -> dict[str, Any]:
    """알림 목록 요약 — 승인 알림을 못 찾았을 때 '목록에 뭐가 있었나'를 한 줄로(12/17: 200.5 에서 12건이 매번 같았다).
    {count, kinds(구분별 건수), newest·oldest(알림 발생 일시), unparsed(시각을 못 읽은 건수)}."""
    kinds: dict[str, int] = {}
    for n in notes:
        kinds[n.kind] = kinds.get(n.kind, 0) + 1
    times = [t for t in (n.occurred() for n in notes) if t is not None]
    fmt = OCCURRED_FORMAT
    return {"count": len(notes), "kinds": kinds,
            "newest": max(times).strftime(fmt) if times else "", "oldest": min(times).strftime(fmt) if times else "",
            "unparsed": len(notes) - len(times)}


class NotificationCenterPage(UiaPage):
    locator_prefix = "notification_center"
    #: 찾았을 때 창 상태(최소화·활성·보임) — 기록용(10/12 비활성 창 실측)
    window_state: dict[str, Any] = {}
    #: 마지막으로 승인 알림을 못 찾았을 때의 목록 요약(summarize_notifications) — 진단용
    last_miss: dict[str, Any] | None = None

    # --- 생성 --------------------------------------------------------------
    @classmethod
    def find_open(cls, driver: UiaDriver, settings: Settings, wait: float = 0.0) -> "NotificationCenterPage | None":
        """열려 있는 알림 관리 창을 찾는다. 없으면 None(사람이 열어야 한다). wait = 막 열었을 때 뜰 때까지 기다릴 초."""
        root = driver.find_optional("notification_center.window", timeout=wait)
        if root is None:
            return None
        page = cls(driver, settings, root)
        page.ensure_restored()
        return page

    def ensure_restored(self) -> bool:
        """창이 **최소화**돼 있으면 원래 크기로 되돌린다(마우스 아님).

        실측(2026-10-06, Win11 VM): 최소화된 알림 관리 창은 UIA 트리에 목록(notification_center.list)·웹뷰가 아예 없다 →
        '알림 목록 컨트롤 아직 없음'만 반복하다 승인 알림 검증 실패. 복원하니 목록·알림이 그대로 보였다.

        10/12 실측(results/probe/notification_window_20261012-1008~1012): 창이 **비활성(EnableWindow FALSE)** 이면
        UIA WindowPattern 복원이 COM 오류(-2146233079)로 거부된다 → 같은 실패. 막는 모달·팝업은 없었고(GetLastActivePopup·
        소유 창 0), 비활성이어도 복원만 되면 목록은 UIA 로 읽혔다 → 1차 WindowPattern, 실패하면 Win32 ShowWindow(SW_RESTORE)
        (창 상태 API — element.bring_to_front 와 같은 방식, 입력 아님). 비활성 여부는 기록만(원인 미확정).
        반환: 복원했으면 True."""
        handle = getattr(self.root.raw.element_info, "handle", None)
        self.window_state = self._win32_state(handle)
        if self.window_state.get("enabled") is False:
            self.log.warning("알림 관리 창이 비활성(enabled=False)입니다 — 막는 창 없이 남은 상태(10/12 실측). 기록만 합니다.")
        try:
            raw = self.root.raw
            if raw.iface_window.CurrentWindowVisualState != 2:   # 2 = Minimized
                return False
            raw.restore()
            self.log.info("알림 관리 창이 최소화돼 있어 복원했습니다.")
            return True
        except Exception as exc:
            self.log.info("알림 관리 창 UIA 복원 실패(%s) — Win32 복원 시도", exc)
        try:
            import win32con
            import win32gui

            if handle and win32gui.IsIconic(handle):
                win32gui.ShowWindow(handle, win32con.SW_RESTORE)
                restored = not win32gui.IsIconic(handle)
                self.log.info("알림 관리 창 Win32 복원: %s", restored)
                return restored
            return False
        except Exception as exc:
            self.log.info("알림 관리 창 Win32 복원 실패: %s", exc)
            return False

    @staticmethod
    def _win32_state(handle: Any) -> dict[str, Any]:
        """창 상태(기록용). 실패하면 빈 dict."""
        if not handle:
            return {}
        try:
            import win32gui

            return {"minimized": bool(win32gui.IsIconic(handle)),
                    "enabled": bool(win32gui.IsWindowEnabled(handle)),
                    "visible": bool(win32gui.IsWindowVisible(handle))}
        except Exception:
            return {}

    @classmethod
    def require_open(cls, driver: UiaDriver, settings: Settings, wait: float = 0.0) -> "NotificationCenterPage":
        page = cls.find_open(driver, settings, wait=wait)
        if page is None:
            raise ElementNotFoundError(
                "알림 관리 창이 열려 있지 않습니다. 트레이 아이콘 우클릭 -> 알림 관리 로 여세요.",
                driver.timeouts.default,
            )
        page.wait_ready()
        return page

    def wait_ready(self, timeout: float | None = None) -> None:
        """목록이 실제로 나타날 때까지 기다린다.

        ★ 창 껍데기(버튼·라벨)는 먼저 뜨는데 목록(List 컨트롤)은 나중에 채워진다
        (실측 2026-09-16: 트레이로 막 연 직후엔 'List' 가 트리에 아예 없다가 잠시 뒤 생김).
        목록이 없는 상태로 읽으면 '알림 0건' 으로 오판한다. 그래서 목록이 보일 때까지 기다린다.
        """
        timeout = self.driver.timeouts.dialog if timeout is None else timeout
        try:
            self.driver.wait_for(
                lambda: self.find_optional("list", timeout=0.0) is not None,
                timeout=timeout,
                description="알림 목록 컨트롤 생성",
            )
        except Exception:
            self.log.warning("알림 목록이 제한 시간 내에 나타나지 않았습니다(빈 목록일 수 있음).")

    # --- 목록 --------------------------------------------------------------
    def refresh(self) -> None:
        """새로고침(R). 방금 승인한 건이 아직 안 떴을 때."""
        button = self.find_optional("refresh_button", timeout=self.driver.timeouts.action)
        if button is not None:
            button.invoke()

    def _list(self) -> UiaElement:
        return self.find("list", timeout=self.driver.timeouts.default)

    def _headers(self, listbox: UiaElement) -> list[str]:
        return [h.name for h in self.find_all("list_header_any", root=listbox, visible_only=False) if h.name]

    def notifications(self, *, with_detail: bool = False, limit: int | None = None) -> list[Notification]:
        """알림 목록을 읽는다.

        with_detail=True 면 각 항목을 선택해 상세(상관 ID)까지 읽는다.
        상세를 읽으려면 항목을 클릭해야 하므로 선택 상태가 바뀐다(읽기 목적).
        limit 을 주면 위에서 그만큼만 읽는다 — 새 알림은 맨 위로 온다. 10/27: 53건을 다 읽는 데 7~9초씩 걸렸다.
        """
        listbox = self._list()
        headers = self._headers(listbox)
        items = self.find_all("item_any", root=listbox, visible_only=False)
        if limit is not None:
            items = items[:limit]
        result: list[Notification] = []
        for index, item in enumerate(items):
            cells = [c.name for c in self.find_all("item_cell", root=item, visible_only=False)]
            mapping = dict(zip(headers, cells))
            kind = mapping.get("구분") or item.name or (cells[0] if cells else "")
            title = mapping.get("제목") or (cells[1] if len(cells) > 1 else "")
            occurred = mapping.get("알림 발생 일시") or (cells[2] if len(cells) > 2 else "")
            detail = None
            if with_detail:
                detail = self._read_detail(item, index=index, listbox=listbox)
            result.append(
                Notification(
                    kind=kind, title=title, occurred_at=occurred, detail=detail, index=index
                )
            )
        self.log.info("알림 %d건: %s", len(result), [n.kind for n in result])
        return result

    def approvals(self, *, with_detail: bool = True) -> list[Notification]:
        """승인 완료([알림] 반출 승인) 알림만."""
        return [n for n in self.notifications(with_detail=with_detail) if n.is_approval and n.is_done]

    def find_approval(self, correlation_id: str, *, since: datetime | None = None) -> Notification | None:
        """상관 ID 로 우리 건의 승인 알림을 찾는다.

        목록 제목엔 상관 ID 가 없으므로 각 [알림] 항목을 선택해 상세의
        제목·파일 이름으로 대조한다. 못 찾으면 None.

        since(신청 시각)를 주면 '알림 발생 일시' 가 그 이후(시계 차이 여유 SINCE_MARGIN)인 알림만 본다 —
        실측(2026-10-07): 알림이 51건 쌓여 있으면 새 알림이 오기 전 예전 반출 승인 알림 7개를 하나씩
        선택해 보느라 이 단계가 74~78초 걸렸다. 발생 일시를 못 읽은 알림은 거르지 않는다(놓치지 않게).
        """
        wanted = extract_correlation_id(correlation_id) or correlation_id
        base = re.match(r"(\d{8}-\d{6}-[0-9a-f]{4})", wanted)
        base_id = base.group(1) if base else None

        def _hit(s: str | None) -> bool:
            return bool(s) and (wanted in s or (base_id is not None and base_id in s))

        notes = [n for n in self.notifications(with_detail=False) if n.is_approval and n.is_done]
        if since is not None:
            cutoff = since - SINCE_MARGIN
            kept = [n for n in notes if (n.occurred() is None or n.occurred() >= cutoff)]
            self.log.info("신청 시각(%s) 이후 승인 알림 %d건만 확인(전체 %d건).",
                          since.strftime(OCCURRED_FORMAT), len(kept), len(notes))
            notes = kept

        # 1) **목록 행**(제목=반출 문서 이름, 구분)에서 바로 매칭 — 상세 클릭 불필요(빠름).
        for note in notes:
            if _hit(note.title) or _hit(note.kind):
                self.log.info("승인 알림 확인(목록 제목 매칭): %s", wanted)
                detail = self._read_detail_by_index(note.index)  # 기록용(매칭된 것만 1회)
                return Notification(
                    kind=note.kind, title=note.title, occurred_at=note.occurred_at,
                    detail=detail, index=note.index,
                )

        # 2) 폴백: 목록에 없으면 각 항목 상세를 열어 대조(라벨 다른 화면 대비, 느림).
        for note in notes:
            detail = self._read_detail_by_index(note.index)
            if detail and _id_matches(detail, wanted):
                self.log.info("승인 알림 확인(상세 매칭): %s", wanted)
                return Notification(
                    kind=note.kind, title=note.title, occurred_at=note.occurred_at,
                    detail=detail, index=note.index,
                )
        self.log.info("상관 ID '%s' 의 승인 알림을 찾지 못했습니다.", wanted)
        return None

    def await_approval(self, correlation_id: str, *, attempts: int = 4,
                       interval: float = 3.0, since: datetime | None = None) -> Notification | None:
        """승인 알림을 **새로고침 먼저** 하고 폴링으로 찾는다(최대 attempts회).

        빈 목록에서 무한정 매달리지 않는다 — 매 회 새로고침(R) 후 짧게 보고, 없으면 다시.
        승인 직후 알림이 아직 안 뜬 경우를 흡수하되 상한(attempts×interval)에서 끊는다.
        """
        import time as _t
        for i in range(attempts):
            self.refresh()                       # ★ 새로고침 먼저(빈 목록에서 오래 안 기다림)
            _t.sleep(interval)
            if self.find_optional("list", timeout=2.0) is None:
                self.log.info("알림 목록 컨트롤 아직 없음 — 재시도 %d/%d", i + 1, attempts)
                continue
            note = self.find_approval(correlation_id, since=since)
            if note is not None:
                return note
            self.log.info("승인 알림 폴링 %d/%d — 아직 없음, 새로고침 재시도", i + 1, attempts)
        try:   # 끝내 못 찾았다 — 목록에 뭐가 있었는지 남긴다(제품이 안 보낸 건지, 목록 읽기 문제인지 가르려고)
            self.last_miss = {"wanted": correlation_id, **summarize_notifications(self.notifications(with_detail=False))}
            self.log.warning("[승인 알림 못 찾음] 목록 %d건 · 구분별 %s · 가장 새 알림 %s · 가장 오래된 알림 %s · 시각 못 읽음 %d건",
                             self.last_miss["count"], self.last_miss["kinds"], self.last_miss["newest"] or "-",
                             self.last_miss["oldest"] or "-", self.last_miss["unparsed"])
        except Exception as exc:   # noqa: BLE001 - 진단이 판정을 깨지 않게
            self.log.info("승인 알림 못 찾음 요약 실패: %s", exc)
        return None

    # --- 상세 --------------------------------------------------------------
    def read_detail_fresh(self, index: int) -> NotificationDetail | None:
        """index 줄의 상세를 **확실히 그 줄 것으로** 읽는다. 10/27 실측: 새 알림이 0번 줄(원래 골라져 있던 자리)로 들어오면
        0번을 골라도 상세가 안 바뀌어 예전 건을 읽었다 → 다른 줄을 먼저 골랐다가 그 줄을 고른다(마우스 아님 — 선택 메시지)."""
        listbox = self._list()
        items = self.find_all("item_any", root=listbox, visible_only=False)
        if not (0 <= index < len(items)):
            return None
        other = 1 if index == 0 else 0
        if other < len(items):   # 다른 줄 상세가 다 바뀔 때까지 읽어 둔다 — 덜 바뀐 채 넘어가면 그 줄 글자를 우리 줄로 읽는다
            self._read_detail(items[other], index=other, listbox=listbox)
        return self._read_detail(items[index], index=index, listbox=listbox)

    def _read_detail_by_index(self, index: int) -> NotificationDetail | None:
        listbox = self._list()
        items = self.find_all("item_any", root=listbox, visible_only=False)
        if not (0 <= index < len(items)):
            return None
        return self._read_detail(items[index], index=index, listbox=listbox)

    def _select_item(self, item: UiaElement, index: int | None, listbox: UiaElement | None) -> str:
        """알림 항목 선택. UIA Select 가 안 되면 win32 리스트뷰 메시지(LVM_SETITEMSTATE)로 — 둘 다 마우스 아님.

        실측(2026-10-06, Win11 VM): UIA SelectionItem.Select() 가 COMError 0x80040200(요소 비활성)로 실패 →
        상세가 안 바뀌어 DRM 승인 알림을 상관 ID 로 못 짝지었다. win32 메시지로 고르니 상세가 바뀌고
        Document > Table > DataItem('반출목록' = 파일명)이 읽혔다. 반환: 쓴 방법(기록용)."""
        try:
            item.raw.select()
            return "uia"
        except Exception as exc:
            if index is None or listbox is None:
                self.log.debug("알림 항목 선택 실패(UIA, 인덱스 없음): %s", exc)
                return ""
        try:
            from pywinauto.controls.common_controls import ListViewWrapper
            ListViewWrapper(listbox.raw.handle).get_item(index).select()
            return "win32"
        except Exception as exc:
            self.log.info("알림 항목 선택 실패(UIA·win32 둘 다): %s", exc)
            return ""

    def _read_detail(self, item: UiaElement, *, index: int | None = None,
                     listbox: UiaElement | None = None) -> NotificationDetail | None:
        """항목을 선택하고 상세 웹뷰의 라벨-값을 읽는다.

        상세는 EdgeBrowserHost 웹뷰지만 UIA 로 Document > Table > DataItem 이
        읽힌다(실측). DataItem 이 라벨/값 번갈아 나오므로 쌍으로 묶는다.
        """
        # ★ 상세 웹뷰는 선택 **뒤에 비동기로** 바뀐다. 이미 이전 항목의 상세(Document)가 떠 있으면
        #   '웹뷰가 있나'만 기다려서는 곧바로 **이전 항목 내용**을 읽는다(가설 — 2026-10-06 DRM other 케이스:
        #   목록엔 승인 알림이 있는데 상관 ID 대조 실패, 같은 실행의 self 는 성공). 선택 전 글자를 기억해 두고
        #   바뀔 때까지 기다린다. 같은 항목을 다시 고른 경우처럼 안 바뀌면 시간 상한 뒤 그대로 읽는다.
        before = self._detail_names()
        self._select_item(item, index, listbox)
        end = time.monotonic() + max(3.0, float(self.driver.timeouts.action))
        names = before
        while time.monotonic() < end:
            time.sleep(0.3)
            names = self._detail_names()
            if names and names != before:
                break
        else:
            self.log.info("알림 상세 글자가 선택 뒤에도 그대로입니다(같은 항목이거나 갱신 지연, index=%s).", index)
        if not names:
            return None
        return NotificationDetail(
            fields=_pair_labels(names),
            text=" ".join(n for n in names if n and n.strip()),
        )

    def _detail_names(self) -> list[str]:
        """상세 웹뷰의 글. 표(DataItem)가 있으면 그 칸들, 없으면 본문 글(Text).

        12/15 실측: 반출·웹링크 알림은 신청 정보 표지만, 보안해제·랜섬웨어·반출 요청·삭제된 알림은 표 없이 Text 뿐이다."""
        root = self.find_optional("detail_root", timeout=0.0)
        if root is None:
            return []
        try:
            names = [d.name for d in self.find_all("detail_item_any", root=root, visible_only=False)]
            if not any(n and n.strip() for n in names):
                names = [t.name for t in self.find_all("detail_text_any", root=root, visible_only=False)]
        except Exception:
            return []
        return [n for n in names if n is not None]

    # --- 조작(승인 필요 — 여기서는 정의만) ---------------------------------
    def download(self, note: Notification | None = None) -> UiaElement:
        """내려받기. 반출물을 지정 폴더로 내보낸다.

        ★ 실제 조작이다. 폴더 선택 창이 뜬다. 호출자가 승인받고 쓴다.
        """
        if note is not None:
            self._read_detail_by_index(note.index)  # 대상 선택
        button = self.find("download_button", timeout=self.driver.timeouts.action)
        button.invoke()
        return button


# --- 순수 함수 ---------------------------------------------------------------


def _pair_labels(names: list[str]) -> dict[str, str]:
    r"""DataItem 이름 나열을 라벨->값 딕셔너리로 묶는다.

    구조(실측): [ '', '신청자', '김지원[jiwon01]', '', '제목', 'E2E-...', ... ]
    빈 문자열(행 컨테이너)은 건너뛰고, 알려진 라벨 뒤 항목을 값으로 본다.

    >>> _pair_labels(['', '신청자', '홍길동', '', '제목', 'E2E-1'])
    {'신청자': '홍길동', '제목': 'E2E-1'}
    """
    labels = {"신청자", "신청일", "제목", "내용", "승인 사유", "만료일", "파일 이름"}
    out: dict[str, str] = {}
    i = 0
    filtered = [n for n in names if n and n.strip()]
    while i < len(filtered) - 1:
        if filtered[i] in labels:
            out[filtered[i]] = filtered[i + 1]
            i += 2
        else:
            i += 1
    return out


def _id_matches(detail: NotificationDetail, wanted: str) -> bool:
    """상세의 상관 ID(제목/파일명)가 원하는 ID 와 맞는가.

    한 신청이 제목·파일명에 서로 다른 seq 를 가질 수 있어(과거 버그 흔적) 둘 다 본다.
    """
    # 제목·파일이름뿐 아니라 상세 웹뷰 **전체 텍스트**에서 찾는다(DRM 등 라벨이 달라도).
    hay = f"{detail.subject} {detail.file_name} {detail.text}"
    if wanted in hay:
        return True
    # 상관 ID 의 시각+프로세스 부분(끝 seq 제외)까지 같으면 같은 신청으로 본다.
    base = re.match(r"(\d{8}-\d{6}-[0-9a-f]{4})", wanted)
    return bool(base and base.group(1) in hay)
