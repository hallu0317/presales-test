"""관리자 콘솔 — 통합정책 **관리**(li_00259 — 통합정책 하나가 모듈마다 어느 정책을 묶나). 적용(배포)은 TotalPolicyPage.

실측(10/29 test_total_policy_probe 123232·123418, 200.7):
  목록 [data-policy-name] → 고르면 total_policy_item_list.jsp {selectID, PolicyName} → JSON(clipboardPolicyID·tempfolderPolicyID …).
  칸 = select(name = clipboard_copy_policy · screen_capture_policy · watermark_policy · print_policy · disklock_policy …, 값 = 모듈 정책 id).
  저장 = [적용] apply_policy() → confirm('설정을 변경하시겠습니까?') → POST total_policy_app_setting.jsp(ItemsetForm 직렬화) → alert(결과).
  사본 = total_policy_copy.jsp {PolicyID, PolicyName} → 'success\\r\\n<id>\\t<이름>' · 삭제 = total_policy_delete.jsp {PolicyID}
  ('apply exists' = 배포돼 있으면 못 지움) · 이름 = total_policy_rename.jsp.
  ★ 10/29 관찰: 200.7 엔 '임시 폴더 보호 정책' 칸이 화면에 없다(ItemsetForm.TempFolderPolicy 숨은 값만 — 관리자 설정 페이지에서 모듈을 켜야 함).
다른 정책 값 화면과 같은 틀이라 AdminPolicyValuePage 를 쓰고, 칸 값(정책 id)은 **보이는 이름**으로 고른다(서버마다 id 가 다름).
"""
from __future__ import annotations

from typing import Any

from .admin_policy_value_page import AdminPolicyValuePage
from .total_policy_page import TotalPolicyPage


class TotalPolicyMgmtPage(AdminPolicyValuePage):
    value_path = TotalPolicyPage.mgmt_path
    frame_field = "disklock_policy"
    item_list_ajax = "total_policy_item_list.jsp"
    save_ajax = "total_policy_app_setting.jsp"
    copy_ajax = "total_policy_copy.jsp"
    rename_ajax = "total_policy_rename"

    def choose(self, select_name: str, option_text: str, *, allow_write: bool = False) -> dict[str, Any]:
        """칸(select name)을 **보이는 글자**로 고른다(저장은 apply). 고른 뒤 칸 값·글자와 저장 폼(ItemsetForm)에 들어간 값을 돌려준다.
        선택지에 그 글자가 없으면 {'error', 'options'}."""
        if not allow_write:
            self.log.warning("[드라이런] 통합정책 %s → %r (allow_write=False)", select_name, option_text)
            return {"dryrun": True}
        frame = self._policy_frame() or self.page
        res = frame.evaluate(r"""([name, text]) => {
            const s = document.querySelector(`select[name="${name}"], select#${name}`);
            if (!s) return {error: '칸 없음'};
            const opts = [...s.options].map(o => (o.textContent || '').trim());
            const o = [...s.options].find(o => (o.textContent || '').trim() === text);
            if (!o) return {error: '선택지 없음', options: opts};
            s.value = o.value;
            ['input', 'change'].forEach(t => s.dispatchEvent(new Event(t, {bubbles: true})));
            if (window.jQuery) window.jQuery(s).trigger('change');
            const f = document.forms['ItemsetForm'];
            const form = f ? [...f.elements].filter(e => e.value === o.value).map(e => e.name) : [];
            return {value: o.value, shown: (s.options[s.selectedIndex].textContent || '').trim(), form_fields: form};
        }""", [select_name, option_text])
        self.log.info("통합정책 칸 %s → %r: %s", select_name, option_text, res)
        return res

    def options(self, select_name: str) -> list[str]:
        """칸의 선택지(보이는 글자) — 서버마다 이름이 달라 실행 때 읽어 고른다."""
        frame = self._policy_frame() or self.page
        return frame.evaluate(r"""(name) => { const s = document.querySelector(`select[name="${name}"], select#${name}`);
            return s ? [...s.options].map(o => (o.textContent || '').trim()) : []; }""", select_name)

    def shown(self, select_name: str) -> str:
        """칸에 지금 보이는 글자(정책 이름)."""
        frame = self._policy_frame() or self.page
        return frame.evaluate(r"""(name) => { const s = document.querySelector(`select[name="${name}"], select#${name}`);
            const o = s && s.options[s.selectedIndex]; return o ? (o.textContent || '').trim() : ''; }""", select_name)
