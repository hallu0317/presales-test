"""관리자 콘솔 — 정책 '값(설정)' 화면 공통 베이스.

실측(2026-09-16~17): 정책 값 화면들은 **구조가 같다.** export(li_00251)와
self_approve(li_00347)를 대조해 확인 — 같은 2단(좌측 정책목록 클릭 → *_item_list.jsp
AJAX → dataPack(list[0], PascalCase 키) → 폼 채움), 같은 라디오/셀렉트 폼, 같은
저장(apply_policy() 버튼 → confirm '설정을 변경하시겠습니까?' → *_policy_save.jsp).
**화면마다 다른 건 URL·AJAX 엔드포인트·필드/키 맵뿐.**

그래서 서브클래스는 클래스 속성 몇 개만 채우면 된다:

    class ExportPolicyPage(AdminPolicyValuePage):
        value_path      = ".../export_policy_settings.jsp?adminCode=li_00251"
        frame_field     = "approve_type"                 # 폼 프레임 식별용 필드
        item_list_ajax  = "export_policy_item_list.jsp"  # 값 로드 AJAX
        save_ajax       = "export_policy_policy_save.jsp" # 저장 응답
        datapack_map    = {...}                           # dataPack 키 -> 폼 필드
        fields          = {...}                           # 필드 -> 허용값

안전: 읽기는 자유. 쓰기(set_field/apply)는 allow_write=True 일 때만(전용 환경 opt-in).
정책은 공유 가변 상태라 PolicyGuard 로 감싸 원복한다.
"""
from __future__ import annotations

import time
from typing import Any

from ..nav import goto as nav_goto
from ...core.errors import PreconditionNotMet
from .base_page import WebPage, dom_click
from ...core.logging_setup import get_logger

ADMIN_HOME = "/adminsvc/index/index.jsp"


_log = get_logger("page.admin_policy_value")


class AdminPolicyValuePage(WebPage):
    """정책 값 화면 공통 로직. 서브클래스가 아래 5개만 채운다."""

    value_path: str = ""
    frame_field: str = ""          # 정책 폼 프레임을 식별하는 필드 이름(첫 라디오 등)
    item_list_ajax: str = ""       # 정책 선택 시 값 로드 AJAX(URL 부분일치)
    save_ajax: str = ""            # 저장 응답(URL 부분일치)
    copy_ajax: str = ""            # '사본 생성' 응답(URL 부분일치). 미지정 시 create_from_copy 불가
    rename_modal_fn: str = "mod_modal"   # ⋮ '이름 변경'이 부르는 전역 함수(정책 화면 공통)
    rename_ajax: str = ""          # 이름변경 저장 응답(선택, 로깅용). 판정은 목록 변경으로 한다
    datapack_map: dict[str, str] = {}   # dataPack 키 -> 폼 필드 이름
    fields: dict[str, tuple[str, ...]] = {}   # 필드 -> 허용값

    # --- 진입 --------------------------------------------------------------
    def open(self) -> "AdminPolicyValuePage":
        base = self._base()
        nav_goto(self.page, base + self.value_path, wait_until="domcontentloaded", referer=base + ADMIN_HOME)
        return self

    def is_accessible(self) -> bool:
        try:
            url = self.page.url
            if "index_service" in url or "do_login" in url:
                return False
            if self.page.locator("input[type=password]").count() > 0:
                return False
            return self._policy_frame() is not None
        except Exception:
            return False

    def _policy_frame(self) -> Any:
        """정책 폼이 든 프레임(값 화면은 iframe 안에 폼을 넣는다 — 실측)."""
        for frame in self.page.frames:
            try:
                if frame.evaluate(
                    "(f) => document.querySelectorAll('[name=\"'+f+'\"]').length > 0",
                    self.frame_field,
                ):
                    return frame
            except Exception:
                continue
        return None

    # --- 정책 목록(2단) ----------------------------------------------------
    def list_policies(self) -> list[dict[str, str]]:
        frame = self._policy_frame() or self.page
        return frame.evaluate(
            r"""() => [...document.querySelectorAll('.list-group li[data-policy-name],[data-policy-name]')]
                .map(li => ({id: li.id || '', name: li.getAttribute('data-policy-name') || ''}))
                .filter(x => x.id && x.name)"""
        )

    #: 정책 값 AJAX 를 기다리는 시간(ms). 10초였는데 200.5 에서 못 받고 등급 권한 정책을 못 읽어 테스트가 건너뛰었다(12/16)
    AJAX_WAIT_MS = 30000
    #: 이보다 오래 걸린 응답은 로그에 남긴다(초)
    SLOW_AJAX_S = 3

    def load_policy(self, *, name: str | None = None, policy_id: str | None = None) -> dict[str, str] | None:
        policies = self.list_policies()
        if not policies:
            self.log.warning("정책 목록이 비어 있습니다.")
            return None
        target = None
        if policy_id:
            target = next((p for p in policies if p["id"] == policy_id), None)
        elif name:
            target = next((p for p in policies if p["name"] == name), None)
        if target is None and (policy_id or name):
            # 10/12: 예전엔 없으면 목록 첫 정책(보통 기본정책)으로 넘어가 그 정책을 바꿀 수 있었다(다른 서버 200.5 등).
            raise PreconditionNotMet(f"정책 '{policy_id or name}' 이 이 서버 정책 목록에 없습니다 — 서버별 설정에 이 서버의 정책 이름을 적으세요.")
        target = target or policies[0]

        frame = self._policy_frame() or self.page
        data = None
        started = time.monotonic()
        try:
            with self.page.expect_response(
                lambda r: self.item_list_ajax in r.url, timeout=self.AJAX_WAIT_MS
            ) as resp_info:
                # ★ 12/02 200.5: 마우스 클릭이 토스트·layout-main 에 가려 15초 넘게 못 눌러 정책 값을 못 읽었다(긴 설명 정책) → DOM click
                dom_click(frame.locator(f"[id=\"{target['id']}\"]"))
            data = resp_info.value.json()
        except Exception as exc:
            self.log.warning("정책 값 AJAX 응답을 받지 못했습니다(%.0f초 기다림): %s", time.monotonic() - started, exc)
            return None
        waited = time.monotonic() - started
        if waited > self.SLOW_AJAX_S:   # 느린 서버(200.5) 측정용 — 대기 시간을 정할 근거
            self.log.info("[정책 값 응답 느림] %.1f초: %s", waited, target["name"])
        self._last_raw = data   # 값 묶음 전부(정책 기준 비교 — snapshot)
        self._loaded_id = target["id"]
        self._loaded_name = target["name"]
        self.log.info("정책 로드: %s (%s)", target["name"], target["id"])
        return self._normalize_datapack(data)

    def _normalize_datapack(self, data: Any) -> dict[str, str]:
        if not isinstance(data, dict):
            if isinstance(data, list) and data and isinstance(data[0], dict):
                data = data[0]
            else:
                return {}
        if "list" in data and isinstance(data["list"], list) and data["list"]:
            data = data["list"][0]
        out: dict[str, str] = {}
        for src, dst in self.datapack_map.items():
            if src in data and data[src] not in (None, ""):
                out[dst] = str(data[src])
        return out

    # --- 읽기 --------------------------------------------------------------
    #: 값 로드 AJAX 를 놓쳤을 때 다시 해 볼 횟수(10/15: 원복 때 한 번 놓쳐 '원복 실패'로 테스트가 깨졌다)
    READ_RETRIES = 3

    def load_policy_retry(self, *, name: str | None = None, policy_id: str | None = None) -> dict[str, str] | None:
        """load_policy 를 못 받으면 화면을 다시 열고 READ_RETRIES 번까지. 정책을 지정하지 않았으면 한 번만."""
        loaded = self.load_policy(name=name, policy_id=policy_id)
        for attempt in range(1, self.READ_RETRIES):
            if loaded is not None or not (name or policy_id):
                break
            self.log.warning("정책 값 로드 실패 — 화면을 다시 열고 재시도(%d/%d)", attempt, self.READ_RETRIES - 1)
            self.open()
            loaded = self.load_policy(name=name, policy_id=policy_id)
        return loaded

    def read(self, *, name: str | None = None, policy_id: str | None = None) -> dict[str, str]:
        loaded = self.load_policy_retry(name=name, policy_id=policy_id)
        if loaded is None and (name or policy_id):
            # 지정한 정책을 못 불러왔는데 화면에 떠 있는 다른 정책 값을 돌려주면 그 정책을 바꾸게 된다(10/12 감사)
            raise PreconditionNotMet(f"정책 '{name or policy_id}' 값을 불러오지 못했습니다(응답 {self.READ_RETRIES}회 없음) — 화면을 확인하세요.")
        if loaded:
            self.log.info("현재 정책값(%s): %s", getattr(self, "_loaded_name", "?"), loaded)
            return loaded
        result: dict[str, str] = {}
        for fname in self.fields:
            value = self._read_field(fname)
            if value is not None:
                result[fname] = value
        return result

    def _read_field(self, name: str) -> str | None:
        frame = self._policy_frame() or self.page
        return frame.evaluate(
            r"""(name) => {
                const radios = [...document.querySelectorAll(`input[type=radio][name="${name}"]`)];
                if (radios.length) { const c = radios.find(r => r.checked); return c ? c.value : null; }
                const sel = document.querySelector(`select[name="${name}"]`);
                if (sel) return sel.value;
                const inp = document.querySelector(`[name="${name}"]`);
                return inp ? inp.value : null;
            }""",
            name,
        )

    # --- 칸 전부(정책 기준 비교, 11/30 — cloudoc_e2e.policy_baseline) -------------
    #: 이름 있는 입력 전부 → {values, labels, options}. 라디오 = 고른 값 · 체크 하나 = on/off · 같은 이름 체크 여럿 = 켠 값들(쉼표)
    #: · 선택 = **보이는 글자**(정책 id 는 서버마다 다름) · 글자 = 값. 숨은 칸·단추·암호는 뺀다. 라벨 = 그 줄 머리글(th/첫 칸) 글자.
    _FORM_SNAPSHOT_JS = r"""() => {
        const values = {}, labels = {}, options = [], groups = {};
        const label = (el) => { const tr = el.closest('tr'); const h = tr && (tr.querySelector('th') || tr.querySelector('td'));
            return h ? (h.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40) : ''; };
        for (const el of document.querySelectorAll('input[name], select[name], textarea[name]')) {
            const n = el.getAttribute('name'); const t = (el.type || '').toLowerCase();
            if (!n || ['hidden', 'button', 'submit', 'reset', 'password', 'file', 'image'].includes(t)) continue;
            if (!(n in labels)) labels[n] = label(el);
            if (t === 'radio') { if (!(n in values)) values[n] = ''; if (el.checked) values[n] = el.value; continue; }
            if (t === 'checkbox') { (groups[n] = groups[n] || []).push(el); continue; }
            if (el.tagName === 'SELECT') { const o = el.options[el.selectedIndex]; values[n] = o ? (o.textContent || '').trim() : '';
                for (const x of el.options) options.push(x.value); continue; }
            values[n] = el.value;
        }
        for (const [n, list] of Object.entries(groups))
            values[n] = list.length === 1 ? (list[0].checked ? 'on' : 'off') : list.filter(e => e.checked).map(e => e.value).sort().join(',');
        return {values, labels, options};
    }"""

    def _form_snapshot(self) -> dict[str, Any]:
        """불러온 정책이 폼에 다 그려질 때까지(같은 값이 두 번 연달아, 최대 6초) 기다렸다 읽는다."""
        from ...core.errors import TimeoutExpiredError
        from ...core.waits import wait_until

        frame = self._policy_frame() or self.page
        seen: dict[str, Any] = {}

        def settled() -> bool:
            now = frame.evaluate(self._FORM_SNAPSHOT_JS)
            same = seen.get("values") is not None and seen["values"] == now["values"]
            seen.update(now)
            return same

        try:
            wait_until(settled, timeout=6.0, poll=0.4, description="정책 칸이 다 그려짐")
        except TimeoutExpiredError:
            self.log.warning("정책 칸이 6초 동안 계속 바뀜 — 마지막에 읽은 값으로 씀")
        return {"values": dict(seen.get("values") or {}), "labels": dict(seen.get("labels") or {}),
                "options": list(seen.get("options") or [])}

    def snapshot(self, *, name: str) -> dict[str, Any]:
        """정책 `name` 의 **칸 전부**(화면 폼 + 서버 값 묶음) → {name, id, values, labels}. 읽기만. 못 불러오면 PreconditionNotMet."""
        from ...policy_baseline import raw_fields

        self._last_raw = None
        loaded = self.load_policy_retry(name=name)
        if loaded is None:
            raise PreconditionNotMet(f"정책 '{name}' 값을 불러오지 못했습니다(값 응답 없음).")
        form = self._form_snapshot()
        raw = raw_fields(self._last_raw, own_id=str(getattr(self, "_loaded_id", "")), own_name=name,
                         form_keys=form["values"], option_values=form["options"], mapped=self.datapack_map)
        return {"name": name, "id": getattr(self, "_loaded_id", ""), "values": {**form["values"], **raw}, "labels": form["labels"]}

    #: {칸 이름: 값} 을 폼에 넣는다(라디오 먼저 — 라디오가 글자 칸을 켜고 끈다). 선택 칸 값은 보이는 글자. → {칸: 'ok'|이유}
    _SET_FORM_JS = r"""(vals) => {
        const res = {};
        const fire = (el) => { ['input', 'change'].forEach(t => el.dispatchEvent(new Event(t, {bubbles: true})));
            if (window.jQuery) window.jQuery(el).trigger('change'); };
        const items = Object.entries(vals).map(([n, v]) => {
            const els = [...document.querySelectorAll('[name]')].filter(e => e.getAttribute('name') === n);
            const t = els.length ? (els[0].type || '').toLowerCase() : '';
            return {n, v, els, rank: t === 'radio' ? 0 : t === 'checkbox' ? 1 : els.length && els[0].tagName === 'SELECT' ? 2 : 3};
        }).sort((a, b) => a.rank - b.rank);
        for (const {n, v, els, rank} of items) {
            if (!els.length) { res[n] = '칸 없음'; continue; }
            if (rank === 0) { const r = els.find(e => e.value === v); if (!r) { res[n] = '선택지 없음'; continue; }
                if (!r.checked) r.click(); res[n] = 'ok'; continue; }
            if (rank === 1) { const want = els.length === 1 ? null : new Set(v ? v.split(',') : []);
                for (const e of els) { const on = want ? want.has(e.value) : v === 'on'; if (e.checked !== on) e.click(); }
                res[n] = 'ok'; continue; }
            if (rank === 2) { const s = els[0]; const o = [...s.options].find(o => (o.textContent || '').trim() === v);
                if (!o) { res[n] = '선택지 없음'; continue; } s.value = o.value; fire(s); res[n] = 'ok'; continue; }
            els[0].value = v; fire(els[0]); res[n] = 'ok';
        }
        return res;
    }"""

    def set_form_values(self, values: dict[str, str], *, allow_write: bool = False) -> dict[str, str]:
        """snapshot 꼴 값({칸: 값})을 폼에 넣는다(저장 전 — apply 로 저장). 세부 설정 창이 뜨면 [확인]으로 닫는다.
        **계정 전용 사본에만** 쓴다(정책 기준 맞추기 — policy_baseline.align)."""
        if not allow_write:
            self.log.warning("[드라이런] 폼 칸 %d개 안 넣음(allow_write=False): %s", len(values), sorted(values))
            return {k: "dryrun" for k in values}
        frame = self._policy_frame() or self.page
        res = frame.evaluate(self._SET_FORM_JS, values)
        self._confirm_open_modal("(기준 맞추기)", ",".join(sorted(values))[:60])
        self.log.info("폼 칸 넣음: %s", res)
        return res

    # --- 쓰기(옵트인) ------------------------------------------------------
    def set_field(self, name: str, value: str, *, allow_write: bool = False) -> bool:
        if name not in self.fields:
            raise ValueError(f"모르는 정책 필드: {name}. 아는 필드: {sorted(self.fields)}")
        allowed = self.fields[name]
        if value not in allowed:
            raise ValueError(f"{name} 의 값은 {allowed} 중 하나여야 합니다: {value!r}")
        current = self._read_field(name)
        if current == value:
            self.log.info("정책 %s 이미 %s. 변경 없음.", name, value)
            return False
        if not allow_write:
            self.log.warning("[드라이런] 정책 %s: %s -> %s (allow_write=False)", name, current, value)
            return False
        frame = self._policy_frame() or self.page
        frame.evaluate(
            r"""({name, value}) => {
                const r = document.querySelector(`input[type=radio][name="${name}"][value="${value}"]`);
                if (r) { r.click(); return; }
                const sel = document.querySelector(`select[name="${name}"]`);
                if (sel) { sel.value = value; sel.dispatchEvent(new Event('change',{bubbles:true})); }
            }""",
            {"name": name, "value": value},
        )
        self.log.info("정책 %s: %s -> %s (선택함, 저장 전)", name, current, value)
        self._confirm_open_modal(name, value)
        return True

    def _confirm_open_modal(self, field: str, value: str) -> None:
        """값을 고른 뒤 세부 설정 모달이 떴으면 [확인]으로 닫는다(10/15).

        실측: security_approve_type=custom 을 고르면 '보안 등급별 세부 설정' 모달이 뜨고, 그 뒤 화면 [적용]이
        모달에 가려 저장이 안 됐다. 모달 안 값은 **건드리지 않는다**(서버에 있던 값 그대로 확인만)."""
        frame = self._policy_frame() or self.page
        try:
            closed = frame.evaluate(r"""() => {
                const vis = e => e && e.offsetParent !== null;
                const modal = [...document.querySelectorAll('.modal')].find(vis);
                if (!modal) return '';
                const btn = [...modal.querySelectorAll('button, input[type=button], input[type=submit]')]
                    .filter(vis).find(e => /^(확인|적용|ok)$/i.test((e.innerText||e.value||'').trim()));
                if (!btn) return 'no_button';
                btn.click();
                return (btn.innerText||btn.value||'').trim();
            }""")
        except Exception as exc:
            self.log.warning("세부 설정 모달 확인 실패(%s=%s): %s", field, value, exc)
            return
        if closed == "no_button":
            self.log.warning("세부 설정 모달이 떴는데 [확인]을 못 찾았습니다(%s=%s) — 저장이 막힐 수 있습니다.", field, value)
        elif closed:
            self.log.info("세부 설정 모달을 %r 로 닫았습니다(%s=%s).", closed, field, value)

    def _ensure_dialog_accept(self) -> list[str]:
        """confirm/alert 자동 수락 핸들러를 한 번만 건다. 눌린 대화상자 문구를 모은 리스트 반환."""
        dialogs = getattr(self, "_apply_dialogs", None)
        if dialogs is None:
            dialogs = []
            self._apply_dialogs = dialogs

            def on_dialog(d: Any) -> None:
                dialogs.append(f"{d.type}: {d.message}")
                try:
                    d.accept()
                except Exception as exc:
                    (_log.debug if "already handled" in str(exc) else _log.warning)("확인창 수락 실패: %s", exc)   # 다른 핸들러가 먼저 수락한 건 실패 아님

            self.page.on("dialog", on_dialog)
        return dialogs

    # --- 이름 변경(옵트인) -------------------------------------------------
    def rename_policy(self, *, policy_id: str, new_name: str, new_info: str | None = None,
                      allow_write: bool = False) -> dict[str, Any]:
        """정책 이름을 바꾼다. **판정은 목록의 data-policy-name 이 실제로 바뀌었나로 한다.**

        실측(2026-09-17, li_00347): ⋮ '이름 변경' → mod_modal(id) →
        self_approve_policy_rename_modal.jsp 모달(#m_policy_name 텍스트 + #m_policy_info) →
        #checkform submit → confirm('변경된 내용을 적용하시겠습니까?') → POST(rename).
        검증: 이름 필수 / 특수문자 `/?,;|)`+<>$%&\\('"` 금지 / 중복 금지 / 255자.

        페이지의 실제 mod_modal→확인 흐름을 태운다. allow_write=False 면 드라이런.
        """
        bad = set("/?,;|)`+<>$%&\\('\"")
        if any(c in bad for c in new_name):
            raise ValueError(f"이름에 사용할 수 없는 특수문자 포함: {new_name!r}")
        if not new_name or len(new_name) > 255:
            raise ValueError("이름은 1~255자여야 합니다.")
        existing = self.list_policies()
        dup = next((p for p in existing if p["name"] == new_name and p["id"] != policy_id), None)
        if dup:
            raise ValueError(f"이미 같은 이름의 정책이 있습니다: {new_name!r} ({dup['id']})")
        cur = next((p for p in existing if p["id"] == policy_id), None)
        if not cur:
            raise ValueError(f"정책 id 를 목록에서 못 찾음: {policy_id}")
        if cur["name"] == new_name and new_info is None:
            self.log.info("정책 이름 이미 %r — 변경 없음.", new_name)
            return {"ok": True, "id": policy_id, "name": new_name, "changed": False}
        if not allow_write:
            self.log.warning("[드라이런] 이름변경 안 함: %r -> %r (allow_write=False)", cur["name"], new_name)
            return {"dryrun": True, "id": policy_id, "from": cur["name"], "to": new_name}

        self._ensure_dialog_accept()
        frame = self._policy_frame() or self.page
        opened = frame.evaluate(
            "([fn,id]) => (typeof window[fn]==='function') ? (window[fn](id), true) : false",
            [self.rename_modal_fn, policy_id],
        )
        if not opened:
            raise ValueError(f"이름변경 함수({self.rename_modal_fn})가 없음.")
        try:
            frame.wait_for_selector("#m_policy_name", state="visible", timeout=8000)
        except Exception as exc:
            raise ValueError(f"이름변경 모달(#m_policy_name)이 뜨지 않음: {exc}") from None
        frame.fill("#m_policy_name", new_name)
        if new_info is not None:   # ★ 11/09 사용자: 같은 창에 정책 설명(#m_policy_info)도 있다 — TC '정책명, 정책 설명 수정가능'
            frame.fill("#m_policy_info", new_info)
        btn = frame.locator(
            "#policyModal button:has-text('확인'), #checkform button[type=submit], "
            "#policyModal input[type=submit], #policyModal #modal_ok"
        )
        resp_text = ""
        # ★ 12/14 VM 로그: 반출 정책 화면은 rename_ajax 가 없어 'rename' 으로 응답을 8초 기다리다 놓치고(resp='') **단추를 한 번 더**
        #   눌렀다(이름 바꾸기 한 번에 17초). 주소를 아는 화면만 응답을 잡고, 모르는 화면은 한 번만 누르고 목록으로 판정한다.
        if self.rename_ajax:
            clicked = False
            try:
                with self.page.expect_response(
                    lambda r: self.rename_ajax in r.url and r.request.method == "POST", timeout=8000
                ) as ri:
                    dom_click(btn)
                    clicked = True
                resp_text = (ri.value.text() or "")[:120]
            except Exception as exc:   # 응답을 못 잡아도 목록으로 최종 판정한다
                if not clicked:
                    _log.warning("이름 변경 버튼 누르기 실패: %s", exc)
        else:
            try:
                dom_click(btn)
            except Exception as exc:
                _log.warning("이름 변경 버튼 누르기 실패: %s", exc)
        # 고정 1초 대신 — 목록에 새 이름이 보이는 순간(최대 5초, 11/03)
        from ...core.waits import watch
        watch(lambda: any(p["id"] == policy_id and p["name"] == new_name for p in self.list_policies()), duration=5.0, poll=0.5,
              description="정책 목록에 새 이름")
        after = self.list_policies()
        now = next((p for p in after if p["id"] == policy_id), None)
        ok = bool(now and now["name"] == new_name)
        self.log.info("이름변경 판정: %r -> %r (목록=%r, resp=%r)",
                      cur["name"], new_name, now["name"] if now else None, resp_text)
        return {"ok": ok, "id": policy_id, "from": cur["name"],
                "name": now["name"] if now else None, "changed": ok, "response": resp_text}

    def read_policy_info(self, *, policy_id: str) -> dict[str, Any]:
        """⋮ '이름 변경' 창을 열어 이름·설명 칸 값을 읽고 [취소]로 닫는다(읽기만) — 설명이 저장됐나 확인용(11/09)."""
        frame = self._policy_frame() or self.page
        opened = frame.evaluate("([fn,id]) => (typeof window[fn]==='function') ? (window[fn](id), true) : false",
                                [self.rename_modal_fn, policy_id])
        if not opened:
            return {"error": f"이름변경 함수({self.rename_modal_fn})가 없음"}
        try:
            frame.wait_for_selector("#m_policy_name", state="visible", timeout=8000)
        except Exception as exc:
            return {"error": f"이름변경 창이 안 뜸: {type(exc).__name__}"}
        out = {"name": frame.input_value("#m_policy_name"), "info": frame.input_value("#m_policy_info")}
        close = frame.locator("#policyModal button:has-text('취소'), #policyModal .close, #policyModal [data-dismiss='modal']")
        try:
            dom_click(close, timeout=3000)
            frame.wait_for_selector("#m_policy_name", state="hidden", timeout=5000)
            out["closed"] = True
        except Exception as exc:
            out["closed"] = False
            out["close_error"] = type(exc).__name__
        return out

    # --- 삭제(옵트인) ------------------------------------------------------
    #: ⋮ '삭제'가 부르는 전역 함수(정책 화면 공통)
    del_modal_fn: str = "del_modal"

    def delete_policy(self, *, policy_id: str = "", name: str = "", allow_write: bool = False) -> dict[str, Any]:
        """정책을 지운다. **되돌릴 수 없다** — 테스트가 만든 정책에만 쓴다.

        실측(2026-10-15, self_approve_policy_del_modal.jsp): ⋮ '삭제' → del_modal(id) → #modal_ok →
        POST `*_del.jsp` {PolicyID}. 응답과 안내:
          'success'          → "삭제되었습니다."
          'apply exists'     → "이미 사용 중인 정책입니다. … 정책 적용 해제한 후 다시 시도" (**배포돼 있으면 못 지운다**)
          'ip apply exists'  → IP 대역 정책에서 사용 중
        판정은 응답이 아니라 **목록에서 사라졌나**로 한다(CLAUDE.md 결과 판정).
        """
        policies = self.list_policies()
        target = next((p for p in policies if (policy_id and p["id"] == policy_id) or (name and p["name"] == name)), None)
        if target is None:
            return {"ok": False, "error": f"지울 정책을 목록에서 못 찾음: {policy_id or name!r}"}
        if not allow_write:
            self.log.warning("[드라이런] 삭제 안 함: %r (allow_write=False)", target["name"])
            return {"dryrun": True, **target}
        dialogs = self._ensure_dialog_accept()
        dialogs.clear()
        frame = self._policy_frame() or self.page
        opened = frame.evaluate(
            "([fn, id]) => (typeof window[fn]==='function') ? (window[fn](id), true) : false",
            [self.del_modal_fn, target["id"]])
        if not opened:
            return {"ok": False, "error": f"삭제 함수({self.del_modal_fn})가 없음", **target}
        try:
            frame.wait_for_selector("#modal_ok", state="visible", timeout=8000)
        except Exception as exc:
            return {"ok": False, "error": f"삭제 모달이 안 뜸: {exc}", **target}
        resp_text = ""
        try:
            with self.page.expect_response(lambda r: "_del.jsp" in r.url and r.request.method == "POST",
                                           timeout=8000) as info:
                dom_click(frame.locator("#modal_ok"))   # 마우스·좌표 금지 → DOM click
            resp_text = (info.value.text() or "").strip()[:60]
        except Exception as exc:
            self.log.warning("삭제 응답을 못 봤습니다(목록으로 판정): %s", exc)
        # 고정 0.5초 대신 — 목록에서 사라지는 순간(최대 5초 — 배포돼 있어 안 지워지면 5초 뒤 판정, 11/03)
        from ...core.waits import watch
        watch(lambda: not any(p["id"] == target["id"] for p in self.list_policies()), duration=5.0, poll=0.5,
              description="정책 목록에서 사라짐")
        gone = not any(p["id"] == target["id"] for p in self.list_policies())
        out = {"ok": gone, "id": target["id"], "name": target["name"], "response": resp_text,
               "dialogs": list(dialogs)}
        if not gone:
            # 배포돼 있으면 제품이 막는다(실측) — 실패가 아니라 그 사유를 그대로 남긴다
            out["refused"] = " / ".join(dialogs) or resp_text
            self.log.info("정책 삭제가 거부됨: %s", out["refused"])
        else:
            self.log.info("정책 삭제됨: %r", target["name"])
        return out

    # --- 생성(사본, 옵트인) -----------------------------------------------
    def create_from_copy(self, *, source_name: str | None = None,
                         source_id: str | None = None,
                         new_name: str | None = None,
                         allow_write: bool = False) -> dict[str, str]:
        """기존 정책을 '사본 생성'해 새 정책을 만든다. **되돌리려면 delete_policy 로 지운다.**

        실측(2026-09-17, li_00347): 값 화면엔 빈 새정책 추가/리네임이 없다. ⋮ 메뉴의
        '사본 생성'(copy_modal) → #modal_ok → POST copy_ajax {PolicyID, PolicyName} →
        응답 'success\\r\\n<새id>\\t<새이름>'.

        new_name 미지정: 페이지의 실제 모달 흐름을 태운다(PolicyName=원본 이름 → 서버가 '…- 사본').
        new_name 지정: 같은 엔드포인트에 PolicyName=new_name 으로 직접 POST(같은 오리진 fetch →
          Referer 는 값 화면 자동). **서버가 그 이름을 그대로 쓰는지는 응답의 name 으로 확인**(실측용).

        Returns: {"id": 새정책id, "name": 서버가 준 이름, ...}. allow_write=False 면 드라이런.
        """
        if not self.copy_ajax:
            # 11/26 200.5: 반출 정책 화면은 사본 주소를 실측해 둔 적이 없어 준비 단계에서 32개가 다 터졌다 →
            #   짐작해 적지 않고 그 화면에서 읽는다(사본 창 HTML 을 가져오기만 — 띄우거나 누르지 않음)
            self.copy_ajax = self._discover_copy_ajax()
        policies = self.list_policies()
        if not policies:
            raise ValueError("정책 목록이 비어 있어 복사할 원본을 찾을 수 없습니다.")
        src = None
        if source_id:
            src = next((p for p in policies if p["id"] == source_id), None)
        elif source_name:
            src = next((p for p in policies if p["name"] == source_name), None)
        if src is None and (source_id or source_name):
            raise PreconditionNotMet(f"복사 원본 정책 '{source_id or source_name}' 이 이 서버에 없습니다.")
        src = src or policies[0]
        if not allow_write:
            self.log.warning("[드라이런] '%s'(%s) 사본 생성 안 함(allow_write=False, new_name=%r).",
                             src["name"], src["id"], new_name)
            return {"dryrun": "1", "source_id": src["id"], "source_name": src["name"],
                    "requested_name": new_name or ""}

        # new_name 지정 시: 모달 없이 직접 POST(PolicyName 을 원하는 이름으로) — 이름 통일 시도
        if new_name:
            path = self.value_path.split("?", 1)[0]
            copy_dir = path.rsplit("/", 1)[0]
            copy_url = self._base() + copy_dir + "/" + self.copy_ajax
            text = self.page.evaluate(
                r"""async ([url, pid, pname]) => {
                    const body = 'PolicyID=' + encodeURIComponent(pid) + '&PolicyName=' + encodeURIComponent(pname);
                    const r = await fetch(url, {method:'POST', credentials:'include',
                        headers:{'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'}, body});
                    return await r.text();
                }""",
                [copy_url, src["id"], new_name],
            )
            result = self._parse_copy_result((text or "").strip(), src)
            result["requested_name"] = new_name
            return result

        frame = self._policy_frame() or self.page
        self._ensure_dialog_accept()   # 확인창(alert '정보가 없습니다' 등) 자동 수락
        frame.evaluate("(id) => (typeof copy_modal==='function') && copy_modal(id)", src["id"])
        try:
            frame.wait_for_selector("#modal_ok", state="visible", timeout=8000)
        except Exception as exc:
            raise ValueError(f"복사 모달(#modal_ok)이 뜨지 않음: {exc}") from None
        with self.page.expect_response(lambda r: self.copy_ajax in r.url, timeout=10000) as resp_info:
            dom_click(frame.locator("#modal_ok"))
        text = (resp_info.value.text() or "").strip()
        return self._parse_copy_result(text, src)

    #: 화면 스크립트에서 'copy' 가 든 .jsp 이름을 모으고, 사본 창(…copy…modal….jsp)은 HTML 을 가져와(POST, 읽기만)
    #: 그 안의 .jsp 이름도 모은다 — probe_value_page_endpoints.py 와 같은 방법을 실행 때 한다.
    _COPY_JSP_JS = r"""async (pid) => {
        const pick = (text) => [...(text || '').matchAll(/['"`]([^'"`\s]*?copy[^'"`\s]*?\.jsp)/gi)].map(m => m[1]);
        const page = [];
        for (const s of document.querySelectorAll('script')) page.push(...pick(s.textContent));
        const modal = {};
        for (const name of new Set(page.filter(n => /modal/i.test(n)))) {
            try {
                const r = await fetch(new URL(name, location.href), {method: 'POST', credentials: 'include',
                    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
                    body: 'policyid=' + encodeURIComponent(pid) + '&PolicyID=' + encodeURIComponent(pid)});
                modal[name] = pick(await r.text());
            } catch (e) { modal[name] = ['(가져오기 실패) ' + e]; }
        }
        return {page: [...new Set(page)], modal};
    }"""

    def _discover_copy_ajax(self) -> str:
        """이 값 화면의 '사본 생성' 확인 단추가 부르는 .jsp 이름을 화면에서 읽는다. 하나로 안 정해지면 PreconditionNotMet."""
        policies = self.list_policies()
        pid = policies[0]["id"] if policies else ""
        frame = self._policy_frame() or self.page
        found = frame.evaluate(self._COPY_JSP_JS, pid) or {}
        names = list(found.get("page") or [])
        for got in (found.get("modal") or {}).values():
            names += got
        cands = sorted({n.rsplit("/", 1)[-1] for n in names if "modal" not in n.lower() and not n.startswith("(")})
        self.log.info("사본 주소 찾기(%s): 화면 %s · 사본 창 %s → 후보 %s",
                      type(self).__name__, found.get("page"), found.get("modal"), cands)
        if len(cands) != 1:
            raise PreconditionNotMet(f"{type(self).__name__}: 사본 생성 주소를 화면에서 하나로 못 정함(후보 {cands}) — "
                                     f"py scripts/probe_value_page_endpoints.py --path '{self.value_path}' 로 실측해 copy_ajax 에 적으세요.")
        return cands[0]

    def _parse_copy_result(self, text: str, src: dict[str, str]) -> dict[str, str]:
        """'success\\r\\n<id>\\t<name>' 파싱. 실패면 ValueError."""
        self.log.info("사본 생성 응답: %r", text[:120])
        if "success" not in text:
            # 응답이 비면 보통 copy_ajax(엔드포인트 이름)가 그 화면과 안 맞는 것이다 — 모달 HTML 이 아니라
            # 모달 안 확인 버튼이 POST 하는 .jsp 여야 한다(10/15 외부DRM: *_copy_modal.jsp 로 적어 두어 실패).
            raise ValueError(f"사본 생성 실패(응답 {text[:200]!r}) — 이 화면의 copy_ajax={self.copy_ajax!r} 가 맞는지 "
                             f"확인하세요: py scripts/probe_value_page_endpoints.py --path '{self.value_path}'")
        parts = text.replace("\r\n", "\n").split("\n")
        info = parts[1].split("\t") if len(parts) > 1 else []
        new_id = info[0] if info else ""
        new_name = info[1] if len(info) > 1 else ""
        self.log.info("새 정책 생성: %s (%s) — 원본 %s", new_name, new_id, src["name"])
        return {"id": new_id, "name": new_name, "source_id": src["id"], "source_name": src["name"]}

    def apply(self, *, allow_write: bool = False) -> bool:
        """정책을 실제 저장(적용)한다. **되돌릴 수 없다.** allow_write=True 일 때만.

        apply_policy() 는 동기 confirm() 을 부른다. evaluate 로 부르면 데드락 → 실제 '적용'
        버튼을 클릭하고(비동기) dialog 핸들러가 confirm 을 수락한다.
        """
        if not allow_write:
            self.log.warning("[드라이런] 정책 저장 안 함(allow_write=False).")
            return False
        dialogs = getattr(self, "_apply_dialogs", None)
        if dialogs is None:
            dialogs = []
            self._apply_dialogs = dialogs

            def on_dialog(d: Any) -> None:
                dialogs.append(f"{d.type}: {d.message}")
                try:
                    d.accept()
                except Exception as exc:
                    (_log.debug if "already handled" in str(exc) else _log.warning)("확인창 수락 실패: %s", exc)   # 다른 핸들러가 먼저 수락한 건 실패 아님

            self.page.on("dialog", on_dialog)
        dialogs.clear()
        try:
            with self.page.expect_response(self._is_save_response, timeout=10000) as resp_info:
                frame = self._policy_frame() or self.page
                btn = frame.locator("button:has-text('적용'), input[value='적용']")
                if btn.count():
                    dom_click(btn)   # 마우스·좌표 금지 + 모달 뒤에 가려도 눌린다(10/15 custom 저장 실패)
                else:
                    self.page.evaluate(
                        "() => setTimeout(() => (typeof apply_policy==='function') && apply_policy(), 0)"
                    )
            resp = resp_info.value
            self.log.info("정책 저장 응답: %s %s / dialogs=%s", resp.status, resp.url.split("?")[0].rsplit("/", 1)[-1], dialogs)
            self._last_apply_dialogs = list(dialogs)
            return resp.ok
        except Exception as exc:
            self.log.warning("정책 저장 응답 없음: %s / 대화상자=%s", exc, dialogs)
            self._last_apply_dialogs = list(dialogs)
            return False

    def _is_save_response(self, r: Any) -> bool:
        """[적용](저장) 응답인가 — 기본은 save_ajax 부분일치. 저장 주소를 못 잰 화면은 덮어쓴다."""
        return bool(self.save_ajax) and self.save_ajax in r.url

    def _base(self) -> str:
        return str(self.settings.get("web.base_url") or "").rstrip("/")
