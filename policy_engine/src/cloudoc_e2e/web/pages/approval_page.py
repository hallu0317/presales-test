"""반출 결재 Page Object (사용자 웹) — **상세 페이지 승인** 방식.

실측(2026-09-18, 200.7): 문서반출·외부DRM 결재 모두 **상세 페이지에서 승인**한다(목록 일괄승인은
쓰면 안 된다 — 사용자 확인). 두 모듈이 구조가 같다:

  1. 결재함 목록에서 제목(=상관 ID)으로 검색
  2. 제목 링크(문서반출 `view_info2(...)` / 외부DRM `view(...)`) 클릭 → 상세 페이지 이동
  3. 상세의 **`#approve`(승인)** 클릭 → 사유 모달(`/filtersvc2/approval_doc_export_reason_modal.jsp`)
     → `input[name=reason]` 채우고 **`#btnSelect`(확인)** → 승인 확정 (alert "승인 처리되었습니다")
  4. 판정은 동작으로: 목록 재조회해 상태가 '대기'에서 빠졌는가

모듈별 차이는 경로·검색함수·상세링크함수뿐이라 클래스 속성으로 뺐다.
문서반출=이 클래스, 외부DRM=DrmExportApprovalPage(경로만 override).

주의: 승인/반려는 되돌릴 수 없는 실제 결재다. 호출자가 승인받고 쓴다.
"""
from __future__ import annotations

import re
import time
from typing import Any

from ...config import Settings
from .base_page import dom_click, WebPage
from ...core.logging_setup import get_logger

#: 제목 검색 컬럼 값(실측)
LIKE_COLUMN_SUBJECT = "Subject"

#: 제목=상관ID 행의 결재 상태를 정규화해 돌려주는 JS(목록 화면 공용).
#  ★ 실측 2026-09-28: 결재함 상태 표시는 "승인 완료 / 승인 반려 / 승인 대기" 라 **뒤 단어가 구분자**다.
#    '승인' 을 먼저 매치하면 반려도 '승인' 으로 오판(사용자 지적) → 완료/반려/취소/기간만료/대기 우선.
#    승인완료→'승인', 승인반려→'반려', 승인대기→'대기'. 관리자 이력·신청 내역도 같은 규칙으로 안전.
STATUS_ROW_JS = r"""(needle) => {
    const norm = e => ((e.innerText||e.textContent||'')).replace(/\s+/g,' ').trim();
    const pick = (t) => {
        if (/취소/.test(t)) return '취소';
        if (/기간\s*만료/.test(t)) return '기간만료';
        if (/반려/.test(t)) return '반려';
        if (/완료/.test(t)) return '승인';
        if (/대기/.test(t)) return '대기';
        if (/승인/.test(t)) return '승인';
        return null;
    };
    for (const tr of document.querySelectorAll('table tr')) {
        const cells = [...tr.querySelectorAll('td')].map(norm);
        if (cells.length < 3) continue;
        if (!cells.some(c => c === needle || c.includes(needle))) continue;
        for (const c of cells) { const s = pick(c); if (s) return s; }
        return cells.join(' | ').slice(0, 120);
    }
    return null;
}"""


_log = get_logger("page.approval")


class ApprovalResult:
    APPROVED = "approved"       # 목록 '대기'에서 빠짐 / "승인 처리되었습니다"
    REJECTED = "rejected"       # 반려 확정(상태 '반려')
    NOT_FOUND = "not_found"     # 결재함에 그 건이 없음
    NO_CONFIRM = "no_confirm"   # 눌렀지만 확정 신호 못 봄(판단 보류)


class ExportApprovalPage(WebPage):
    """문서반출 반출 결재함 — 상세 페이지에서 승인."""

    #: 결재함 목록 경로(설정으로 덮어씀). settings 키는 서브클래스가 지정.
    DEFAULT_PATH = "/filtersvc2/approval_doc_export_list.jsp"
    SETTINGS_KEY = "web.approval.doc_export"
    #: 상세 URL 에 이 조각이 있으면 상세 진입 성공으로 본다.
    DETAIL_HINT = "approval_doc_export_view"
    #: 검색 트리거 함수 후보(있는 것 먼저 호출).
    SEARCH_FNS = ("ApprovalSearchData", "RequestSearchData", "SearchData")
    #: 제목 링크(상세 진입)의 href 에 들어있는 함수 조각. 문서반출은 view_info2(.
    VIEW_MATCH = "view_info2("
    #: 검색 컬럼(likeColumn). 문서반출·DRM·대외링크는 제목=Subject. 문서링크는 Subject 없음 → override.
    LIKE_COLUMN = "Subject"

    def __init__(self, page: Any, settings: Settings):
        super().__init__(page, settings)
        self.path = str(settings.get(self.SETTINGS_KEY) or self.DEFAULT_PATH)
        self._dialogs: list[str] = []
        #: 상세 페이지에서 승인이 제자리로 확정됐는가(대외링크는 AJAX 라 alert·목록 없이 여기서만 보인다).
        self._detail_confirmed = False
        page.on("dialog", self._on_dialog)

    def _on_dialog(self, dialog: Any) -> None:
        self._dialogs.append(f"{dialog.type}: {dialog.message}")
        try:
            dialog.accept()
        except Exception as exc:
            (_log.debug if "already handled" in str(exc) else _log.warning)("확인창 수락 실패: %s", exc)   # 다른 핸들러가 먼저 수락한 건 실패 아님

    # --- 진입/상태 --------------------------------------------------------
    def _referer(self) -> str:
        base = str(self.settings.get("web.base_url") or "").rstrip("/")
        return base + "/websvc/index/main.jsp"

    def open(self) -> "ExportApprovalPage":
        ref = self._referer()
        for _ in range(3):
            try:
                self.page.goto(self.path, wait_until="domcontentloaded", referer=ref)
                # 검색 폼(#likeValue)이 뜰 때까지만 대기(최대 5초). 고정 sleep 대신.
                try:
                    self.page.wait_for_selector("#likeValue", timeout=5000)
                except Exception as exc:
                    _log.warning("결재함 검색칸 대기 시간 초과: %s", exc)
                return self
            except Exception:
                time.sleep(1.0)
        self.page.goto(self.path, wait_until="commit", referer=ref)
        return self

    def is_authenticated(self) -> bool:
        try:
            if self.page.locator("input[type=password]").count() > 0:
                return False
            return "index_service" not in (self.page.url or "").lower()
        except Exception:
            return False

    def search(self, correlation_id: str) -> None:
        """제목(=상관 ID)로 검색. 결재 상태 전체 체크(대기만이면 승인/반려 건이 안 보임).

        고정 sleep 대신 결과 테이블이 렌더될 때까지 조건 대기(최대 6초)."""
        self.page.evaluate(
            """([needle, fns, col]) => {
                const all=document.querySelector('#btnAllDay'); if(all) all.click();
                const chk=document.querySelector('#ApprchkAll'); if(chk && !chk.checked) chk.click();
                document.querySelectorAll("[id^=chkAll], input[name^=equalValue]").forEach(c=>{
                    try{ if(c.type==='checkbox' && !c.checked){ c.checked=true; c.dispatchEvent(new Event('change',{bubbles:true})); } }catch(e){}
                });
                // 검색 컬럼/값: 화면마다 id(#likeColumn) 또는 name(select[name=likeColumn]) 을 쓴다.
                // 반출=id, 대외링크=name(id 없음). 실측 2026-09-23: id 만 보면 proxy 에서 컬럼 지정 실패
                // → 기본 컬럼(발송자ID)에서 제목을 찾아 0건. 그래서 id → name 폴백.
                const sel=document.querySelector('#likeColumn') || document.querySelector('[name=likeColumn]');
                if(sel) sel.value=col;
                const box=document.querySelector('#likeValue') || document.querySelector('[name=likeValue]');
                if(box) box.value=needle;
                for (const nm of fns) { if (typeof window[nm]==='function') { window[nm](); return; } }
                const f=document.forms[0]; if(f) f.submit();
            }""",
            [correlation_id, list(self.SEARCH_FNS), self.LIKE_COLUMN],
        )
        # 결과 행(td)이 나타날 때까지 대기. 결과가 비어도 6초면 넘어간다.
        try:
            self.page.wait_for_function(
                "() => document.querySelectorAll('table tr td').length > 0", timeout=6000)
        except Exception as exc:
            _log.warning("결재함 검색 결과 표 대기 시간 초과 — 빈 결과일 수 있음: %s", exc)
        self.log.info("결재함 검색: 제목=%r (%s)", correlation_id, self.path)

    def status_of(self, correlation_id: str) -> str | None:
        self.search(self.search_needle(correlation_id))   # 검색은 느슨하게, 행 판정은 전체 제목으로
        return self.page.evaluate(STATUS_ROW_JS, correlation_id)

    #: 검색창에 넣으면 결과가 0건이 되는 글자(10/15 실측). 제목이 기존 문서 이름이면 공백·괄호가 들어간다
    #: — '개인정보 (2).txt' 로 검색하면 0건, '개인정보' 로는 나온다. 그래서 **검색은 느슨하게, 판정은 전체 이름으로** 한다.
    SEARCH_STOP_CHARS = " ()[]{}%'\"+&?#"

    @classmethod
    def search_needle(cls, title: str) -> str:
        """검색창에 넣을 글자 — 제목 앞부분에서 특수문자·공백 직전까지. 빈 값이면 원래 제목 그대로."""
        out = []
        for ch in (title or ""):
            if ch in cls.SEARCH_STOP_CHARS:
                break
            out.append(ch)
        return "".join(out) or (title or "")

    def _find_view_anchor(self, correlation_id: str, *, timeout: float = 12.0):
        """제목(상관ID)을 담은 상세 진입 앵커(a[href*=VIEW_MATCH])를 폴링으로 찾는다.

        검색 결과가 AJAX 로 늦게 뜨거나(레이아웃 테이블 때문에 즉시 대기가 안 먹음), 신청 직후
        반영이 늦을 수 있어 **나타날 때까지 재검색**(최대 timeout초). 없으면 None."""
        import time as _t
        end = _t.monotonic() + timeout
        first = True
        while True:
            if not first:
                self.open()
            first = False
            self.search(self.search_needle(correlation_id))   # 검색은 느슨하게(공백·괄호 전까지)
            try:
                # ★ 상세 링크가 href 가 아니라 **onclick** 에 있는 화면이 있다(10/15 외부DRM v2 실측:
                #   a[href*='view'] 로는 0건 → 결재함에 건이 보이는데도 not_found 였다).
                #   그래서 제목이 든 **행(tr)** 을 찾고, 그 행 안에서 href·onclick 어디든 VIEW_MATCH 가 든
                #   요소를 고른다. 찾으면 표식을 달아 locator 로 돌려준다(마우스 안 씀 — dom_click 으로 누른다).
                found = self.page.evaluate(
                    r"""([needle, hint, hint2]) => {
                        document.querySelectorAll('[data-cd-view]').forEach(e => e.removeAttribute('data-cd-view'));
                        // 대소문자·함수 이름 차이를 흡수한다(detailView·fn_view 등). 상세 주소 조각(hint2)도 받는다
                        const has = e => {
                            const v = ((e.getAttribute('href') || '') + ' ' + (e.getAttribute('onclick') || '')).toLowerCase();
                            return v.includes(hint.toLowerCase()) || (hint2 && v.includes(hint2.toLowerCase()));
                        };
                        for (const tr of document.querySelectorAll('tr')) {
                            const text = (tr.innerText || '').replace(/\s+/g, ' ');
                            if (!text.includes(needle)) continue;
                            const el = [...tr.querySelectorAll('a,button,td')].find(has);
                            if (el) { el.setAttribute('data-cd-view', '1'); return true; }
                        }
                        return false;
                    }""",
                    [correlation_id, self.VIEW_MATCH, self.DETAIL_HINT])
                if found:
                    return self.page.locator("[data-cd-view='1']").first
                self._last_row_probe = self.page.evaluate(
                    r"""(needle) => {
                        for (const tr of document.querySelectorAll('tr')) {
                            const text = (tr.innerText || '').replace(/\s+/g, ' ');
                            if (!text.includes(needle)) continue;
                            return {row: text.slice(0, 120),
                                    els: [...tr.querySelectorAll('a,button,td,div,span')]
                                        .map(e => ((e.getAttribute('href') || '') + '|' + (e.getAttribute('onclick') || '')))
                                        .filter(v => v !== '|').slice(0, 8)};
                        }
                        return {row: "", els: [], note: "제목이 든 행이 없음"};
                    }""", correlation_id)
            except Exception as exc:
                _log.debug("상세 링크 후보 읽기 실패: %s", exc)
            if _t.monotonic() >= end:
                return None
            _t.sleep(1.5)

    # --- 결재(상세 페이지) — 승인/반려 공용 ---------------------------------
    def approve(self, correlation_id: str, reason: str = "E2E 자동화 승인", *,
                request_reason: str = "") -> dict[str, Any]:
        """제목으로 대기 건을 찾아 **상세 페이지에서 승인**한다. 실제 결재(되돌릴 수 없음).

        request_reason 을 주면 상세 화면에 **신청자가 쓴 신청 사유가 그대로 보이는지** 확인해 결과에 남긴다
        (10/16: 신청 사유를 넣기만 하고 보이는지는 아무도 안 봤다). 결재 사유(reason)와 다른 값이다."""
        return self._decide(correlation_id, "approve", reason, request_reason=request_reason)

    def reject(self, correlation_id: str, reason: str = "E2E 자동화 반려", *,
               request_reason: str = "") -> dict[str, Any]:
        """제목으로 대기 건을 찾아 **상세 페이지에서 반려**한다. 실제 결재(되돌릴 수 없음).

        대외링크 실측: #reject → 같은 사유모달 → #btnSelect → get_weblink_approve_reject.jsp(AJAX),
        상태 '반려'. 반려 사유는 대개 필수라 reason 을 반드시 채운다. [[approval-tests-need-approve-and-reject]]"""
        return self._decide(correlation_id, "reject", reason, request_reason=request_reason)

    def _wait_detail(self, timeout: float = 15.0) -> bool:
        """상세 화면이 됐나 — **지금 주소를 직접 보고**(상세 주소) + 결재 버튼(#approve·#reject)이 붙을 때까지.
        ★ 11/19 151831: wait_for_url(..., 'commit')도 Playwright 기록에 '상세 주소로 이동함(navigated to …view.jsp)'이 찍히고도
          15초를 다 채워 시간 초과(두 번 다) — 같은 화면에서 정리 승인은 #approve 를 바로 눌렀다. 이 화면에선 주소 대기 자체를
          믿지 않고 page.url 을 본다(084159 의 'load' 문제와 같은 줄기). 주소가 바뀌면 버튼은 최대 10초 더 기다린다(없음도 결과)."""
        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until
        # ★ 11/19 153331: page.url 만 읽으니 15초 내내 '목록 주소' — 동기 Playwright 는 브라우저와 주고받을 때만 상태를 새로 받는다
        #   (10/29 alert 와 같은 줄기). 매번 브라우저에 지금 주소를 직접 묻는다(location.href — 왕복이라 상태도 새로 받음)
        def at_detail():
            try:
                href = self.page.evaluate("() => location.href")
            except Exception:   # 이동 중엔 문맥이 바뀌어 실패할 수 있다 — 다음 확인에서 다시
                return None
            return self.DETAIL_HINT in (href or "") or None
        try:
            wait_until(at_detail, timeout=timeout, poll=0.3, description="결재 상세 주소")
        except TimeoutExpiredError:
            return False
        try:
            self.page.wait_for_selector("#approve, #reject", state="attached", timeout=10000)
        except Exception:
            pass
        return True

    def detail_buttons(self, correlation_id: str) -> dict[str, Any]:
        """제목으로 건을 찾아 **상세 화면만 열고** 결재 버튼(id·글자)을 읽는다 — 누르지 않는다(10/21).
        후결재 반출은 상세에 [승인]·[목록]만 있고 [반려]가 없다(10/20~21 실측 3회, 사용자 확인 '원래 없는 게 맞다')."""
        self.open()
        anchor = self._find_view_anchor(correlation_id, timeout=12.0)
        if anchor is None:
            return {"found": False, "buttons": [], "ids": []}
        dom_click(anchor)
        # ★ 11/19 084159: 상세로 0.05초 만에 넘어갔고 화면도 다 그려졌는데('상세보기' 녹화), 브라우저 'load' 신호가 15초 안에 안 와
        #   (페이지 스크립트 오류 '$ is not defined' 등) detail=False → 버튼 [] → Fail 이 됐다. 판정에 필요한 건 '주소가 상세로
        #   바뀜(commit)' + 아래 결재 버튼이 붙음뿐이라 'load' 는 기다리지 않는다.
        if not self._wait_detail():
            return {"found": True, "detail": False, "url": self.page.url, "buttons": [], "ids": []}
        # 결재 버튼(#approve·#reject)이 **붙을 때까지**(보일 때까지가 아님 — 10/21 첫 실행: 'button' 첫 일치가 모바일 메뉴
        #   버튼(navbar-toggler, PC 에선 숨김)이라 '보임'을 10초 기다리다 실패). 둘 다 없으면 그대로 읽는다(버튼 없음도 결과).
        try:
            self.page.wait_for_selector("#approve, #reject", state="attached", timeout=10000)
        except Exception:
            pass
        buttons = self.page.evaluate("""() => [...document.querySelectorAll('button, a.btn, input[type=button]')]
            .filter(e => e.offsetWidth || e.offsetHeight || e.getClientRects().length)
            .map(e => ({id: e.id || '', text: (e.innerText || e.value || '').trim()}))""")
        return {"found": True, "detail": True, "url": self.page.url, "buttons": buttons,
                "ids": [b["id"] for b in buttons if b["id"]]}

    #: 동작별 표식 — (본 창 버튼 id, 최종 상태 단어)
    _ACTIONS = {"approve": ("#approve", "승인"), "reject": ("#reject", "반려")}

    def read_request_reason(self) -> str:
        """상세 화면에서 '신청 사유'로 보이는 글자(10/16 추가). 라벨을 못 찾으면 화면 전체 글자를 돌려준다
        — 판정은 '우리가 쓴 사유가 그 안에 있나'로 하므로 라벨 이름을 단정하지 않아도 된다."""
        try:
            return self.page.evaluate(
                r"""() => {
                    const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
                    for (const el of document.querySelectorAll('th,td,label,dt,div,span')) {
                        if (!/신청\s*사유|사유/.test(txt(el)) || txt(el).length > 20) continue;
                        const near = el.nextElementSibling || el.parentElement;
                        const v = near ? txt(near) : '';
                        if (v && v.length < 400) return v;
                    }
                    return txt(document.body).slice(0, 1500);
                }""")
        except Exception as exc:
            _log.warning("신청 사유 읽기 실패: %s", exc)
            return ""

    def _decide(self, correlation_id: str, action: str, reason: str, *,
                request_reason: str = "") -> dict[str, Any]:
        """승인/반려 공통 흐름: 대기 건 찾기 → 상세 진입 → 확정 → 판정(동작 근거)."""
        btn_id, word = self._ACTIONS[action]
        self._dialogs.clear()
        self._detail_confirmed = False
        self.open()
        # 제목 링크(상세 진입 앵커)를 **나타날 때까지 폴링**(재검색). 검색 AJAX 반영 지연·직후 제출
        # 반영 지연을 흡수한다(최대 timeout초). 없으면 그 세션 결재함에 없는 것(승인권자 불일치 등).
        anchor = self._find_view_anchor(correlation_id, timeout=12.0)
        if anchor is None:
            probe = getattr(self, "_last_row_probe", None)
            if probe:   # 왜 못 찾았는지 — 그 행에 있던 링크들을 결과에 남긴다(10/15)
                _log.warning("상세 링크를 못 찾음 — 행=%r 링크후보=%s", probe.get("row"), probe.get("els"))
            self.log.warning("결재함에 대기 건 없음(상세 링크 못 찾음): %s", correlation_id)
            return {"status": ApprovalResult.NOT_FOUND, "action": action,
                    "dialogs": list(self._dialogs), "detail_url": None,
                    "row_probe": getattr(self, "_last_row_probe", None)}   # 왜 못 찾았나(결과에 남김)

        try:
            dom_click(anchor)   # 마우스·좌표 금지 — 요소의 DOM click
        except Exception as exc:
            self.log.warning("상세 링크 클릭 실패: %s", exc)
        self._wait_detail()   # 11/19 — 위 detail_buttons 와 같은 이유(주소를 직접 본다)
        detail_url = self.page.url
        if self.DETAIL_HINT not in detail_url:
            return {"status": ApprovalResult.NO_CONFIRM, "action": action,
                    "dialogs": list(self._dialogs), "detail_url": detail_url, "note": "상세 진입 실패"}

        # 결재하기 **전에** 신청 사유를 읽는다(결재 뒤엔 화면이 바뀐다)
        seen_reason = self.read_request_reason() if request_reason else ""
        reason_ok = bool(request_reason) and request_reason in seen_reason

        trace = self._confirm_on_detail(reason, action)

        # 판정: 목록 재조회해 '대기'에서 빠지고 목표 상태(승인/반려)가 됐는가.
        try:
            self.open()
            status = self.status_of(correlation_id)
        except Exception:
            status = None
        done = (status is not None and "대기" not in status and word in status)
        if not done and any(word in d and "처리" in d for d in self._dialogs):
            done = True
        # 대외링크는 AJAX 제자리 결재(alert 없음)이고 목록 GET 이 캐시돼 '대기'로 보일 수 있다
        # (실측 2026-09-23). 상세에서 제자리 확정 신호를 봤으면 인정한다.
        if not done and self._detail_confirmed:
            done = True
        ok_status = ApprovalResult.APPROVED if action == "approve" else ApprovalResult.REJECTED
        result = ok_status if done else ApprovalResult.NO_CONFIRM
        self.log.info("%s 결과: %s (status=%r, dialogs=%s)", word, result, status, self._dialogs)
        out = {"status": result, "action": action, "dialogs": list(self._dialogs),
               "detail_url": detail_url, "list_status": status, "trace": trace}
        if request_reason:   # 신청 사유가 결재 화면에 그대로 보였나(10/16)
            out["request_reason"] = {"want": request_reason, "found": reason_ok, "seen": seen_reason[:200]}
        return out

    def _confirm_on_detail(self, reason: str, action: str = "approve") -> list[str]:
        """상세 페이지: #approve|#reject → 사유 모달(input[name=reason]) → #btnSelect(확인)."""
        btn_id, word = self._ACTIONS[action]
        trace: list[str] = []
        try:
            self.page.locator(btn_id).first.click(timeout=8000)
            trace.append(f"{btn_id} clicked")
        except Exception as exc:
            trace.append(f"{btn_id} fail: {exc}")
            # 진단(10/20 — 200.7 후결재 반려에서 #reject 를 8초간 못 찾음, 원인 미확정): 그 순간 상세 페이지의
            #   주소·버튼(id·글자)을 남긴다. 다음에 같은 일이 나면 버튼이 없었는지·이름이 달랐는지 바로 보인다.
            try:
                trace.append("detail buttons: " + str(self.page.evaluate(
                    """() => ({url: location.pathname + location.search.slice(0, 80),
                              buttons: [...document.querySelectorAll('button,a.btn,input[type=button]')]
                                .filter(e => e.offsetParent !== null)
                                .map(e => (e.id ? '#' + e.id + ' ' : '') + (e.innerText || e.value || '').trim().slice(0, 20))
                                .slice(0, 25)})"""))[:900])
            except Exception as diag_exc:
                trace.append(f"detail buttons 진단 실패: {diag_exc}")
            try:
                self.page.get_by_role("button", name=word).first.click()
                trace.append(f"{word} role clicked")
            except Exception:
                return trace
        try:
            self.page.wait_for_selector("input[name=reason]", timeout=8000)
            trace.append("reason 모달")
        except Exception:
            trace.append("reason 모달 안 뜸")
        try:
            box = self.page.locator("input[name=reason]").first
            if box.count():
                box.fill(reason or f"E2E {word}")
                trace.append("사유 입력")
        except Exception as exc:
            trace.append(f"사유 실패: {exc}")
        try:
            self.page.locator("#btnSelect").first.click(timeout=8000)
            trace.append("#btnSelect clicked")
        except Exception as exc:
            trace.append(f"#btnSelect fail: {exc}")
            try:
                self.page.get_by_role("button", name="확인").first.click()
                trace.append("확인 role clicked")
            except Exception as exc:
                _log.debug("'확인' 버튼(역할) 누르기 실패 — 다른 방법으로: %s", exc)
        # 확정 신호 대기(최대 8초). 두 경로 — (1) 반출/DRM: "…처리되었습니다" alert,
        # (2) 대외링크: AJAX 제자리 갱신(#approve·#reject 제거 · #status 목표상태 · "승인/반려 사유" 행).
        end = time.monotonic() + 8.0
        while time.monotonic() < end:
            if any(word in d and "처리" in d for d in self._dialogs):
                trace.append(f"{word} 처리 alert 확인")
                self._detail_confirmed = True
                break
            if self._detail_success_signal(word):
                trace.append(f"상세 제자리 {word} 확인(AJAX)")
                self._detail_confirmed = True
                break
            time.sleep(0.3)
        self.log.info("%s trace: %s (detail_confirmed=%s)", word, trace, self._detail_confirmed)
        return trace

    def _detail_success_signal(self, word: str = "승인") -> bool:
        """상세 페이지가 제자리로 결재 확정(word=승인|반려)을 보였는가(대외링크 AJAX). 상세 URL 일 때만."""
        try:
            if self.DETAIL_HINT not in (self.page.url or ""):
                return False
            return bool(self.page.evaluate(
                r"""([word]) => {
                    const rows=[...document.querySelectorAll('table tr')]
                        .map(tr=>((tr.innerText||tr.textContent||'')).replace(/\s+/g,' ').trim());
                    const st=(document.querySelector('#status')||{});
                    const stTxt=((st.innerText||st.textContent)||'');
                    // 승인 성공 핸들러가 #approve·#reject 를 둘 다 제거한다(실측).
                    const btnsGone = !document.querySelector('#approve') && !document.querySelector('#reject');
                    const reasonRow = rows.some(r=>/승인\s*\/\s*반려\s*사유/.test(r));
                    const statusHit = stTxt.includes(word) && !/대기/.test(stTxt);
                    return (reasonRow || statusHit) && btnsGone;
                }""",
                [word],
            ))
        except Exception:
            return False

    # --- 일괄 결재(목록) — 단건 상세 결재와 **별개 기능** ---------------------------
    #  단건 e2e 는 상세 페이지로 한다. 일괄승인은 그 자체가 독립 기능이라 따로 테스트한다
    #  (사용자 확인 2026-09-18). 흐름은 2026-09-15 실측(docs/web_approval.md, 1건으로만 확인):
    #    목록 체크박스 input[name=ApproveData] force 클릭(opacity:0 커스텀) → '일괄승인' →
    #    인페이지 사유 모달 → **'확인'**(모달에 '일괄승인'도 있어 그걸 누르면 확정 안 됨) → alert.
    #  ★ 문서반출 결재함 목록 버튼은 '검색'·'일괄승인' 뿐 — **일괄반려 없음**(실측 2026-10-06, 200.7).
    #  여러 건 동시 선택은 미측정 → 일괄승인 e2e 로 확인.

    #: 동작별 목록 버튼 이름 패턴(정규식). reject 는 다른 결재함·버전 대비(문서반출엔 버튼 없음).
    _BATCH_BUTTONS = {"approve": r"일괄\s*승인", "reject": r"일괄\s*반려"}

    def list_controls(self) -> dict[str, Any]:
        """(읽기 전용) 결재함 목록의 버튼·체크박스 구성. 일괄 결재 측정용."""
        self.open()
        return self.page.evaluate(
            r"""() => {
                const vis = e => e && e.offsetParent !== null;
                const txt = e => ((e.innerText||e.value||'')).replace(/\s+/g,' ').trim();
                const buttons = [...document.querySelectorAll('button, input[type=button], input[type=submit], a.btn')]
                    .filter(vis).map(e => ({text: txt(e), id: e.id||'', onclick: (e.getAttribute('onclick')||'').slice(0,80)}))
                    .filter(b => b.text);
                const boxes = [...document.querySelectorAll('input[type=checkbox]')];
                const names = {};
                for (const b of boxes) { const k = b.name || ('#' + (b.id||'?')); names[k] = (names[k]||0) + 1; }
                return {url: location.pathname, buttons, checkbox_names: names,
                        approve_data: document.querySelectorAll('input[name=ApproveData]').length};
            }"""
        )

    def has_batch_button(self, action: str) -> bool:
        pat = self._BATCH_BUTTONS[action]
        return any(re.search(pat, b.get("text", "")) for b in self.list_controls()["buttons"])

    def _pending_values(self, keys: list[str]) -> dict[str, str]:
        """keys(제목=상관 키) 중 현재 목록에 **대기 체크박스**(ApproveData)가 있는 것 → 그 값."""
        return self.page.evaluate(
            """(keys) => {
                const vals = [...document.querySelectorAll("input[name=ApproveData]")].map(c => c.value||'');
                const out = {};
                for (const k of keys) { const v = vals.find(x => x.includes(k)); if (v) out[k] = v; }
                return out;
            }""",
            keys,
        )

    def batch_decide(self, keys: list[str], search_text: str, action: str = "approve",
                     reason: str = "", *, find_timeout: float = 20.0) -> dict[str, Any]:
        """목록에서 keys 를 **한꺼번에** 체크하고 일괄승인/일괄반려. 실제 결재(되돌릴 수 없음).

        search_text 는 keys 가 모두 걸리는 공통 제목 조각(예: 배치 접두). 판정은 동작으로:
        건마다 목록 상태를 다시 읽어 목표 상태(승인/반려)인지. 반환 dict 의 statuses 가 근거."""
        word = self._ACTIONS[action][1]
        reason = reason or f"E2E 자동화 일괄{word}"
        self._dialogs.clear()
        trace: list[str] = []

        # 1) 모든 건이 대기로 보일 때까지 재검색(신청 직후 반영 지연 흡수).
        end = time.monotonic() + find_timeout
        found: dict[str, str] = {}
        while True:
            self.open()
            self.search(search_text)
            found = self._pending_values(keys)
            if len(found) == len(keys) or time.monotonic() >= end:
                break
            time.sleep(1.5)
        trace.append(f"대기 {len(found)}/{len(keys)}건 보임")
        missing = [k for k in keys if k not in found]
        if missing:
            return {"status": ApprovalResult.NOT_FOUND, "action": action, "missing": missing,
                    "found": list(found), "trace": trace, "dialogs": list(self._dialogs)}

        # 2) 건마다 체크(커스텀 체크박스라 force).
        #  실측(2026-10-06): 3건 중 1건이 force 클릭 뒤에도 체크 안 됨(예외 없음, 원인 미확정).
        #  → 건마다 클릭 전/후 상태를 남기고(원인 측정용), 이미 체크돼 있으면 누르지 않고(누르면 풀림),
        #    클릭으로 안 되면 한 번만 JS 로 checked+change 를 준다. 어느 경로로 됐는지 trace 에 남긴다.
        checked = []
        for k, v in found.items():
            try:
                cb = self.page.locator(f"input[name=ApproveData][value='{v}']").first
                before = cb.is_checked()
                if not before:
                    cb.click(force=True)
                after = cb.is_checked()
                how = "이미 체크" if before else ("클릭" if after else "")
                if not after:
                    cb.evaluate("c => { c.checked = true; c.dispatchEvent(new Event('change', {bubbles: true})); }")
                    after = cb.is_checked()
                    how = "JS" if after else "실패"
                trace.append(f"체크 {k[-6:]}: 전={before} 후={after} ({how})")
                if after:
                    checked.append(k)
            except Exception as exc:
                trace.append(f"체크 실패 {k}: {exc}")
        trace.append(f"체크 {len(checked)}/{len(keys)}건")
        if len(checked) != len(keys):
            return {"status": ApprovalResult.NO_CONFIRM, "action": action, "checked": checked,
                    "trace": trace, "dialogs": list(self._dialogs), "note": "체크박스 선택 실패"}

        # 3) 일괄승인/일괄반려 → 사유 모달 → '확인'.
        pat = re.compile(self._BATCH_BUTTONS[action])
        btn = None
        for cand in self.page.locator("button, input[type=button], a").all():
            try:
                if cand.is_visible() and pat.search((cand.inner_text() or cand.get_attribute("value") or "")):
                    btn = cand
                    break
            except Exception:
                continue
        if btn is None:
            return {"status": ApprovalResult.NO_CONFIRM, "action": action, "trace": trace,
                    "dialogs": list(self._dialogs), "note": f"'일괄{word}' 버튼 없음"}
        btn.click()
        trace.append(f"일괄{word} 클릭")
        try:   # 고정 1.5초 대신 사유 모달의 '확인' 이 보일 때까지(10/14)
            self.page.wait_for_function(
                r"""() => [...document.querySelectorAll('button, input[type=button], input[type=submit], a')]
                    .some(e => e.offsetParent !== null && /^(확인|예|ok|확 인)$/i.test((e.innerText||e.value||'').replace(/\s+/g,' ').trim()))""",
                timeout=8000)
        except Exception as exc:
            trace.append(f"사유 모달 '확인' 대기 시간 초과: {str(exc)[:80]}")
        trace.append(self._confirm_batch_modal(reason))

        # 4) 확정 신호(alert) 대기 후, 건마다 상태 재조회 — 판정 근거.
        end = time.monotonic() + 8.0
        while time.monotonic() < end and not any("처리" in d for d in self._dialogs):
            time.sleep(0.3)
        statuses = {}
        for k in keys:
            try:
                self.open()
                statuses[k] = self.status_of(k)
            except Exception:
                statuses[k] = None
        done = all(s is not None and word in s and "대기" not in s for s in statuses.values())
        ok_status = ApprovalResult.APPROVED if action == "approve" else ApprovalResult.REJECTED
        result = ok_status if done else ApprovalResult.NO_CONFIRM
        self.log.info("일괄%s 결과: %s statuses=%s dialogs=%s", word, result, statuses, self._dialogs)
        return {"status": result, "action": action, "statuses": statuses, "trace": trace,
                "dialogs": list(self._dialogs)}

    def _confirm_batch_modal(self, reason: str) -> str:
        """일괄 결재 사유 모달: 사유 입력 → **'확인'**. 모달에 '일괄승인' 버튼도 있어 그건 제외(실측 2026-09-15)."""
        return self.page.evaluate(
            r"""(reason) => {
                const vis = e => e && e.offsetParent !== null;
                const txt = e => (e.innerText||e.value||'').replace(/\s+/g,' ').trim();
                const area = [...document.querySelectorAll('textarea, input[type=text]')].filter(vis)
                    .find(e => /reason|사유|의견|comment/i.test((e.name||'')+(e.id||'')+(e.placeholder||'')));
                if (area) { area.value = reason; area.dispatchEvent(new Event('input',{bubbles:true})); }
                const btns = [...document.querySelectorAll('button, input[type=button], input[type=submit], a')]
                    .filter(vis).filter(e => !/취소|닫기|cancel|close|일괄/i.test(txt(e)));
                const b = btns.find(e => /^(확인|예|ok|확 인)$/i.test(txt(e)));
                if (b) { b.click(); return `사유=${!!area} 확인 클릭(${b.id||txt(b)})`; }
                return `사유=${!!area} 확인 버튼 못 찾음: ${btns.map(txt).slice(0,10).join(',')}`;
            }""",
            reason,
        )

    @property
    def dialogs(self) -> list[str]:
        return list(self._dialogs)
