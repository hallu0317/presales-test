"""문서반출 신청 내역 Page Object (사용자 웹, 신청자 관점).

신청자가 자기 반출 신청의 상태를 보는 화면. `/filtersvc2/request_doc_export_list.jsp`(crawl 실측).
DRM 신청목록(DrmExportRequestListPage)의 문서반출 판 — 제목(=상관ID)으로 건을 찾아 결재 상태를 읽는다.

e2e 5단계(양쪽 계정 로그 확인) 중 **신청자 관점**. 관리자 이력(AdminHistoryPage)·승인권자 결재함
(ExportApprovalPage)과 짝. GET·검색만(값 변경 없음).
"""
from __future__ import annotations

import time
from typing import Any

from ...config import Settings
from .approval_page import STATUS_ROW_JS
from .base_page import WebPage
from ...core.logging_setup import get_logger

DEFAULT_PATH = "/filtersvc2/request_doc_export_list.jsp"


_log = get_logger("page.export_request_list")


class ExportRequestListPage(WebPage):
    """문서반출 신청 내역. 제목으로 신청 건의 결재 상태를 얻는다."""

    def __init__(self, page: Any, settings: Settings):
        super().__init__(page, settings)
        self.path = str(settings.get("web.request.doc_export") or DEFAULT_PATH)

    def _referer(self) -> str:
        base = str(self.settings.get("web.base_url") or "").rstrip("/")
        return base + "/websvc/index/main.jsp"

    def open(self) -> "ExportRequestListPage":
        for _ in range(3):
            try:
                self.page.goto(self.path, wait_until="domcontentloaded", referer=self._referer())
                try:
                    self.page.wait_for_selector("#likeValue, select[name=likeColumn]", timeout=5000)
                except Exception as exc:
                    _log.warning("반출 신청 목록 검색칸 대기 시간 초과: %s", exc)
                return self
            except Exception:
                time.sleep(1.0)
        self.page.goto(self.path, wait_until="commit", referer=self._referer())
        return self

    def is_authenticated(self) -> bool:
        try:
            if self.page.locator("input[type=password]").count() > 0:
                return False
            return "index_service" not in (self.page.url or "").lower()
        except Exception:
            return False

    def _search(self, needle: str) -> None:
        """기간=전체·상태=전부로 넓게 조회(승인/반려 다 보이게). 제목 검색 가능하면 제목으로 좁힌다."""
        self.page.evaluate(
            r"""(needle) => {
                const all=document.querySelector('#btnAllDay'); if(all) all.click();
                const chk=document.querySelector('#ApprchkAll'); if(chk && !chk.checked) chk.click();
                document.querySelectorAll("[id^=chkAll], input[name^=equalValue]").forEach(c=>{
                    try{ if(c.type==='checkbox' && !c.checked){ c.checked=true; c.dispatchEvent(new Event('change',{bubbles:true})); } }catch(e){}
                });
                // 제목 검색이 되면 씀(likeColumn 에 Subject 옵션 있을 때). 없으면 값만 비우고 전체.
                const sel=document.querySelector('select[name=likeColumn],#likeColumn');
                if(sel){ const opt=[...sel.options].find(o=>/Subject|제목/i.test(o.value+o.text)); if(opt) sel.value=opt.value; }
                const box=document.querySelector('input[name=likeValue],#likeValue'); if(box) box.value = sel && /Subject/i.test(sel.value) ? needle : '';
                for (const nm of ['SearchData','search','RequestSearchData']) { if (typeof window[nm]==='function') { window[nm](); return; } }
                const f=document.forms[0]; if(f) f.submit();
            }""",
            needle,
        )
        try:
            self.page.wait_for_function(
                "() => document.querySelectorAll('table tr td').length > 0", timeout=6000)
        except Exception as exc:
            _log.warning("반출 신청 목록 검색 결과 표 대기 시간 초과 — 빈 결과일 수 있음: %s", exc)

    def status_of(self, correlation_id: str, *, timeout: float = 12.0) -> str | None:
        """제목=상관ID 인 신청 건의 결재 상태. 반영 지연 흡수(최대 timeout초 폴링). 없으면 None."""
        end = time.monotonic() + timeout
        first = True
        while True:
            if not first:
                self.open()
            first = False
            self._search(correlation_id)
            status = self.page.evaluate(STATUS_ROW_JS, correlation_id)
            if status is not None:
                return status
            if time.monotonic() >= end:
                return None
            time.sleep(1.5)
