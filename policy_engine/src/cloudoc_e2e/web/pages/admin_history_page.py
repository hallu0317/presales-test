"""관리자 콘솔 — 반출/DRM 신청 처리 이력(로그) 조회. e2e 5단계(로그 확인)용.

실측(2026-09-28): 반출 li_00107 / DRM li_00211 둘 다 같은 구조. 검색은 **파일명/신청자/승인권자**로만
되고(제목=상관ID 로는 검색 불가, 표시만), 결과 행에 **제목·결재 상태** 컬럼이 있다. 그래서 파일명(또는
신청자)로 좁혀 검색한 뒤, 제목이 상관ID인 행의 **결재 상태**를 읽어 승인/반려가 로그에 남았는지 확인한다.

admin 세션·VM. GET·검색만(값 변경 없음). 화면 직접 이동은 referer(index.jsp)가 있어야 안 튕긴다.
"""
from __future__ import annotations

from typing import Any

from ..nav import goto as nav_goto
from .approval_page import STATUS_ROW_JS
from .base_page import WebPage
from ...core.logging_setup import get_logger

ADMIN_HOME = "/adminsvc/index/index.jsp"


_log = get_logger("page.admin_history")


class AdminHistoryPage(WebPage):
    """신청 처리 이력 조회 공통. 서브클래스가 HISTORY_PATH 만 채운다."""

    HISTORY_PATH: str = ""
    #: 검색 트리거 함수 후보(있는 것 먼저).
    SEARCH_FNS = ("SearchData", "search")

    def _base(self) -> str:
        return str(self.settings.get("web.base_url") or "").rstrip("/")

    def open(self) -> "AdminHistoryPage":
        base = self._base()
        nav_goto(self.page, base + self.HISTORY_PATH, wait_until="domcontentloaded",
                       referer=base + ADMIN_HOME)
        try:
            self.page.wait_for_selector("select[name=likeColumn]", timeout=6000)
        except Exception as exc:
            _log.warning("이력 화면 검색칸 대기 시간 초과: %s", exc)
        return self

    def is_accessible(self) -> bool:
        try:
            if "index_service" in (self.page.url or "") or "index.jsp" in (self.page.url or ""):
                return False
            return self.page.locator("select[name=likeColumn]").count() > 0
        except Exception:
            return False

    def search(self, *, like_column: str = "FileName", like_value: str = "") -> None:
        """파일명/신청자 등으로 검색. 기간=전체·상태=전체로 넓게(대기/승인/반려 다 보이게)."""
        self.page.evaluate(
            r"""([col, val, fns]) => {
                // 기간 전체: #btnAllDay 있으면 클릭, 없으면(대외링크 이력 등) StartDate/EndDate 를 넓게.
                const all=document.querySelector('#btnAllDay');
                if(all){ all.click(); }
                else {
                    const sd=document.querySelector('input[name=StartDate],#StartDate');
                    const ed=document.querySelector('input[name=EndDate],#EndDate');
                    if(sd) sd.value='2020-01-01';
                    if(ed){ const d=new Date(); ed.value=d.getFullYear()+'-12-31'; }
                }
                // 상태 전체(체크박스/셀렉트 어느 쪽이든 넓게).
                const chk=document.querySelector('#ApprchkAll'); if(chk && !chk.checked) chk.click();
                document.querySelectorAll("[id^=chkAll], input[name^=equalValue]").forEach(c=>{
                    try{ if(c.type==='checkbox' && !c.checked){ c.checked=true; c.dispatchEvent(new Event('change',{bubbles:true})); } }catch(e){}
                });
                const sel=document.querySelector('select[name=likeColumn],#likeColumn'); if(sel) sel.value=col;
                const box=document.querySelector('input[name=likeValue],#likeValue'); if(box) box.value=val;
                for (const nm of fns) { if (typeof window[nm]==='function') { window[nm](); return; } }
                const f=document.forms['search']||document.forms[0]; if(f) f.submit();
            }""",
            [like_column, like_value, list(self.SEARCH_FNS)],
        )
        try:
            self.page.wait_for_function(
                "() => document.querySelectorAll('table tr td').length > 0", timeout=8000)
        except Exception as exc:
            _log.warning("이력 검색 결과 표 대기 시간 초과 — 빈 결과일 수 있음: %s", exc)

    def status_of(self, correlation_id: str, *, like_column: str = "FileName",
                  like_value: str = "") -> str | None:
        """제목=상관ID 인 행의 결재 상태를 돌려준다. 없으면 None.

        검색은 파일명/신청자로 좁힌다(제목 검색 불가). like_value 비면 전체에서 스캔."""
        self.search(like_column=like_column, like_value=like_value)
        # 상태 정규화(완료/반려 우선)는 목록 공용 JS 재사용. [[approval_page.STATUS_ROW_JS]]
        return self.page.evaluate(STATUS_ROW_JS, correlation_id)


class ExportHistoryPage(AdminHistoryPage):
    """문서반출 신청 처리 이력(li_00107)."""
    HISTORY_PATH = "/adminsvc/mgmt_export/doc_export_list.jsp?adminCode=li_00107"


class DrmHistoryPage(AdminHistoryPage):
    """외부DRM 신청 처리 이력(li_00211)."""
    HISTORY_PATH = "/adminsvc/mgmt_drm/drm_export_list.jsp?adminCode=li_00211"


class ProxyLinkHistoryPage(AdminHistoryPage):
    """대외용-링크메일/웹링크 이력(li_00319). **제목(Subject)로 검색 가능**(실측).

    #btnAllDay 가 없어(기본 날짜범위가 좁음) 오늘 만든 건이 안 걸린다 → base.search 가 StartDate/EndDate
    를 넓게 잡고, 여기선 제목으로 직접 검색해 정확히 찾는다."""
    HISTORY_PATH = "/adminsvc/mgmt_link/proxylink_list.jsp?adminCode=li_00319"

    def status_of(self, correlation_id: str, *, like_column: str = "Subject",
                  like_value: str = "") -> str | None:
        # 제목으로 검색(비면 상관ID 로). 대외링크 이력은 제목 검색을 지원한다.
        return super().status_of(correlation_id, like_column=like_column,
                                 like_value=like_value or correlation_id)
