"""관리자 '사용자 PC 정책 현황 및 갱신 이력'(li_00084) — 읽기만(12/14).

12/14 200.5 측정(tests/e2e/test_policy_apply_signal.py): 트레이 [정책 새로고침]을 누를 때마다 그 사용자 줄의
**갱신 시각**이 약 2초 안에 바뀌었다(7번 중 7번) = 에이전트가 서버에서 정책을 받아 간 시각(서버 시계).
'받아 감'까지만 — 반출 정책은 이 줄에 안 나와 '적용됨'은 아니다. 서버 시계라 VM 시각과 비교하지 말고 **전 값과 다른가**로 본다.
"""
from __future__ import annotations

import re
from typing import Any

from .admin_history_page import AdminHistoryPage

#: 줄 끝쪽의 갱신 시각 칸 '2026-12-14\n16:28:43'
_STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")


class PcPolicyHistoryPage(AdminHistoryPage):
    HISTORY_PATH = "/adminsvc/mgmt_common/user_pc_policy_apply_history.jsp?adminCode=li_00084"

    def rows_for(self, login: str) -> dict[str, Any]:
        """사용자 ID 로 검색해 머리글과 그 아이디가 든 행 글자를 읽는다(검색칸 값은 화면의 '사용자 ID' 항목에서 찾음)."""
        col = self.page.evaluate(
            "() => { const s=document.querySelector('select[name=likeColumn]'); if(!s) return '';"
            " const o=[...s.options].find(o=>o.text.replace(/\\s/g,'')==='사용자ID'); return o?o.value:''; }")
        if col:
            self.search(like_column=col, like_value=login)
        got = self.page.evaluate(
            "(login) => { const out={head:[],rows:[]}; for (const t of document.querySelectorAll('table')) {"
            " const th=[...t.querySelectorAll('th')].map(x=>x.innerText.trim()).filter(Boolean); if(th.length>out.head.length) out.head=th;"
            " for (const tr of t.querySelectorAll('tr')) { const td=[...tr.querySelectorAll('td')].map(x=>x.innerText.trim());"
            " if (td.length>2 && td.join(' ').includes(login)) out.rows.push(td.join(' | ')); } } return out; }", login)
        return {"column_value": col, **got}

    def fetched_at(self, login: str) -> str | None:
        """그 사용자 줄의 갱신 시각('YYYY-MM-DD HH:MM:SS', 서버 시계). 화면에 못 들어가거나 줄이 없으면 None."""
        self.open()
        if not self.is_accessible():
            return None
        for row in self.rows_for(login).get("rows", []):
            stamps = _STAMP.findall(row)
            if stamps:
                return " ".join(stamps[-1])
        return None
