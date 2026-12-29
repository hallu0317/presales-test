"""관리자 콘솔 — '정책 적용'(*_apply.jsp) 화면들의 공통 베이스.

실측(2026-09-16): 콘솔의 정책 적용 화면들은 **구조가 같다.** total_policy(li_00260)와
self_approve(li_00348)를 대조해 확인 — 같은 조직도 jstree(#jstree_org_policy), 같은
selectPolicy 라디오(value="id,name"), 같은 selectPolicyArr 항목
({userId,userType,beforePolicy,afterPolicyID,afterPolicyName}), 같은 ApplyPolicy(confirm →
POST {applyPolicy:JSON} → "Success"). **화면마다 다른 건 URL 과 POST 엔드포인트뿐.**

그래서 서브클래스는 두 줄이면 된다:

    class TotalPolicyPage(AdminApplyPage):
        apply_path = ".../total_policy_apply.jsp?adminCode=li_00260"
        apply_post = ".../total_policy_apply_policy.jsp"

배포는 되돌릴 수 있어야 한다 → TotalPolicyGuard(어느 서브클래스든 받는다).
계정 하드코딩 금지: 대상 사용자·부서·정책은 전부 인자([[multi-user-no-hardcoded-accounts]]).
★ admin 은 단일 세션(실측). 다른 admin 로그인이 떠 있으면 세션이 밀린다.
"""
from __future__ import annotations

import json
from typing import Any

from ..nav import goto as nav_goto
from ...core.errors import PreconditionNotMet
from .base_page import WebPage
from ...core.logging_setup import get_logger

#: 트리에 상속 정책이 붙는 표기 — 'X - 정책 상속'
INHERITED_SUFFIX = " - 정책 상속"


_log = get_logger("page.admin_apply")


def same_policy(label: str | None, name: str | None) -> bool:
    """트리 표시(label)가 정확히 그 정책인가(직접 지정만). 10/12 전엔 '포함'으로 비교해 비슷한 이름도 맞다고 봤다."""
    return bool(name) and (label or "").strip() == name.strip()


def policy_applies(label: str | None, name: str | None) -> bool:
    """그 정책이 걸려 있나 — 직접 지정 또는 'name - 정책 상속'(부서에서 물려받음)."""
    lab = (label or "").strip()
    return same_policy(lab, name) or (bool(name) and lab == f"{name.strip()}{INHERITED_SUFFIX}")


def is_inherited(label: str | None) -> bool:
    return INHERITED_SUFFIX.strip() in (label or "")


def restore_target(original_label: str | None) -> str:
    """처음 표시가 '<이름> - 정책 상속'(부서에서 물려받음)이면 되돌릴 값은 '지정하지 않음'(''), 아니면 그 이름(11/27 200.5 —
    kmk01 등급 권한이 'qa_tester - 정책 상속' 이라 등급 테스트가 다 건너뛰었다). '' 는 deploy 에서 '지정하지 않음' 라디오."""
    return "" if is_inherited(original_label) else str(original_label or "").strip()


def restored_ok(now_label: str | None, original_label: str | None) -> bool:
    """되돌린 뒤 표시가 처음과 같은가 — 상속이었으면 **표시 글자 그대로**('qa_tester - 정책 상속')여야 한다
    (직접 지정 'qa_tester' 는 원복이 아님). 직접 지정이었으면 같은 이름."""
    if is_inherited(original_label):
        return (now_label or "").strip() == (original_label or "").strip()
    return same_policy(now_label, original_label)

ADMIN_HOME = "/adminsvc/index/index.jsp"
TREE = "#jstree_org_policy"


class AdminApplyError(RuntimeError):
    """적용 POST 가 Success 가 아닐 때."""


class AdminApplyPage(WebPage):
    """정책 적용 화면 공통 로직. 서브클래스가 apply_path/apply_post 만 채운다."""

    apply_path: str = ""   # 화면 URL (adminCode 포함)
    apply_post: str = ""   # 적용 POST 엔드포인트

    def open(self) -> "AdminApplyPage":
        base = self._base()
        nav_goto(self.page, base + self.apply_path, wait_until="domcontentloaded", referer=base + ADMIN_HOME)
        return self

    def is_accessible(self) -> bool:
        try:
            if "index_service" in self.page.url or "do_login" in self.page.url:
                return False
            if self.page.locator("input[type=password]").count() > 0:
                return False
            return bool(self.page.evaluate(f"() => !!(window.jQuery && jQuery('{TREE}').length "
                                           f"&& jQuery('{TREE}').jstree && jQuery('{TREE}').jstree(true))"))
        except Exception:
            return False

    # --- 조직도 ------------------------------------------------------------
    #: 고정 sleep 을 쓰지 않는다 — flaky 의 원인. '노드가 로드될 때까지' 조건으로 기다린다.
    def _timeout_ms(self) -> int:
        return int(self.settings.get("web.timeout", 15000))

    def _install_matcher(self) -> None:
        """조직도에서 사용자 칸 알아보기 — 한 곳에서만 정의한다. 번호가 '…*<계정>' 으로 끝나거나(200.7),
        보이는 이름에 '(<계정>)' 이 있으면(예 '지원1 (jiwon01)') 그 사용자. 10/13 200.5 에서 번호로만 찾다 못 찾았다."""
        self.page.evaluate(
            r"""() => {
                window.__cdIsUser = (n, login) => {
                    const lc = String(login || '').toLowerCase();
                    if (!n || !lc) return false;
                    const id = String(n.id || '').toLowerCase();
                    const text = String(n.text || '').replace(/<[^>]+>/g, ' ').toLowerCase();
                    return id.endsWith('*' + lc) || text.includes('(' + lc + ')');
                };
                // 사람 칸 = 번호 끝('0*test1' 의 test1)이 이름의 '(…)' 와 같다. 나머지는 부서('0*1000…', '0*a').
                window.__cdIsPerson = (n) => {
                    const tail = String(n.id || '').split('*').pop().toLowerCase();
                    const text = String(n.text || '').replace(/<[^>]+>/g, ' ').toLowerCase();
                    return !!tail && text.includes('(' + tail + ')');
                };
                // 부서 팀원 불러오기 = 부서 '+'(.jstree-ocl) DOM 클릭 → 제품이 info_org_policy_chart.jsp 로 받아 붙인다.
                // jstree 의 open_node 만으로는 안 불러온다(그 전엔 부서가 '빈 끝칸'으로 보임 — docs/admin_console_pattern.md, 10/13 200.5).
                // 이미 열린 부서를 누르면 도로 닫히므로 닫혀 있을 때만.
                window.__cdOpenDept = (inst, id) => {
                    if (!inst || inst.is_open(id)) return;
                    try { inst.open_node(id); } catch (e) {}
                    const li = document.getElementById(id);
                    const ocl = li ? (li.querySelector('.jstree-ocl') || li.querySelector('i.jstree-icon')) : null;
                    if (ocl) ocl.click();
                };
            }"""
        )

    def expand_dept(self, dept_id: str, wait_for_login: str) -> str:
        """부서 노드를 펼쳐 팀원을 로드하고, 대상 사용자 노드가 나타날 때까지 기다린다.

        고정 대기 대신 조건 대기. 펼치기는 flaky 하다(open_node+ocl 경합, 이미 열린 노드를
        ocl 클릭이 도로 닫음) → (a) 닫혀 있을 때만 열고 (b) 노드 나타날 때까지 재시도.
        Returns: 사용자 노드 id. 못 찾으면 AdminApplyError.
        """
        try:
            self.page.wait_for_function(
                f"() => !!(window.jQuery && jQuery('{TREE}').length "
                f"&& jQuery('{TREE}').jstree && jQuery('{TREE}').jstree(true))",
                timeout=self._timeout_ms(),
            )
        except Exception as exc:
            raise AdminApplyError(f"jstree 미준비({self.apply_path} 아님/로드 실패): {exc}") from None

        self._install_matcher()
        for _ in range(4):
            found = self._find_user_node(wait_for_login)
            if found:
                return found
            self.page.evaluate(
                r"""({dept, tree}) => window.__cdOpenDept(jQuery(tree).jstree(true), dept)""",
                {"dept": dept_id, "tree": TREE},
            )
            try:
                self.page.wait_for_function(
                    r"""({login, tree}) => {
                        const inst = window.jQuery && jQuery(tree).jstree(true);
                        if (!inst) return false;
                        return inst.get_json('#', {flat:true}).some(n => window.__cdIsUser(n, login));
                    }""",
                    arg={"login": wait_for_login, "tree": TREE},
                    timeout=5000,
                )
            except Exception:
                continue
            found = self._find_user_node(wait_for_login)
            if found:
                return found
        raise AdminApplyError(
            f"부서({dept_id}) 펼친 뒤에도 사용자 '{wait_for_login}' 노드가 안 나타남(재시도 후)."
        )

    def find_user_dept(self, login: str, *, limit: int = 400) -> dict[str, Any]:
        """부서 번호를 몰라도 사용자를 찾는다 — 조직도의 닫힌 부서를 차례로 펼쳐(읽기만) '*<login>' 노드가 나오면 그 부모 = 부서.
        팀원이 부서 번호(예 '0*1000…')를 알 수 없어서(10/13). 펼치는 것만 하고 아무것도 저장하지 않는다.
        반환: {node, dept, opened}. 못 찾으면 node·dept 가 ''."""
        self.page.wait_for_function(
            f"() => !!(window.jQuery && jQuery('{TREE}').length && jQuery('{TREE}').jstree && jQuery('{TREE}').jstree(true))",
            timeout=self._timeout_ms(),
        )
        self._install_matcher()
        return self.page.evaluate(
            r"""async ({login, tree, limit}) => {
                const inst = jQuery(tree).jstree(true);
                const all = () => inst.get_json('#', {flat: true});
                // 10/13 VM 첫 실행: 조직도가 아직 안 불러와진 채(노드 0개) 시작해 '0곳 펼침·못 찾음' 으로 끝났다 → 노드가 생길 때까지 기다림
                for (let i = 0; i < 40 && !all().length; i++) await new Promise(r => setTimeout(r, 250));
                // 못 찾았을 때 원인을 가리게 보이는 칸 전부(최대 300) — 10/13 200.5: 6칸만 남겨 원인을 못 가렸다
                const diag = () => {
                    const a = all();
                    return {total: a.length, nodes: a.slice(0, 300).map(n => ({id: n.id, parent: n.parent,
                             text: (n.text || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 40),
                             open: inst.is_open(n.id), leaf: inst.is_leaf(n.id), loaded: inst.is_loaded(n.id),
                             kids: (inst.get_node(n.id).children || []).length}))};
                };
                // ★ 11/17 200.7: 사용자를 부서 밖(맨 위 바로 아래)으로도 옮겨 둬 같은 사람이 맨 위와 품질보증팀 두 곳에 보였다 —
                //   맨 위 것을 먼저 만나 위 칸 '0*0'(맨 위 = 전체 통합정책)을 부서로 저장했다. → 부서 안에 있는 칸만 '찾음',
                //   맨 위에만 있으면 끝까지 펼쳐 본 뒤 부서 없음(at_root)으로 돌려준다.
                const isTop = (id) => !id || id === '#' || inst.get_parent(id) === '#';
                const hits = () => all().filter(n => window.__cdIsUser(n, login));
                const hit = () => hits().find(n => !isTop(inst.get_parent(n.id)));
                const kids = (id) => (inst.get_node(id).children || []).length;
                const sleep = (ms) => new Promise(r => setTimeout(r, ms));
                // 부서 하나 펼치기: 배포와 같은 방식('+' 클릭)으로 팀원을 불러오고, 팀원이 붙거나 찾는 사람이 나올 때까지 최대 4초.
                // 빈 부서는 아무것도 안 붙는다 → 제품 요청(jQuery ajax)이 끝났으면 0.5초 뒤 다음으로, 모르면 4초.
                const idle = () => !!(window.jQuery && window.jQuery.active === 0);
                const openDept = async (id) => {
                    window.__cdOpenDept(inst, id);
                    for (let i = 0; i < 16 && !kids(id) && !hit() && !(i >= 2 && idle()); i++) await sleep(250);
                };
                const tried = new Set();
                let opened = 0;
                for (;;) {
                    const h = hit();
                    if (h) return {node: h.id, dept: inst.get_parent(h.id) || '', opened};
                    // 펼칠 후보 = 아직 안 펼친 부서(사람 칸 제외). 10/13 전엔 '빈 끝칸'으로 보이는 부서를 건너뛰어 0곳 펼침으로 끝났다.
                    const depts = all().filter(n => !tried.has(n.id) && !window.__cdIsPerson(n) && !inst.is_open(n.id));
                    if (!depts.length || opened >= limit) {
                        for (let i = 0; i < 8 && !hit(); i++) await sleep(250);   // 늦게 붙는 팀원 한 번 더 기다림
                        const late = hit();
                        if (late) return {node: late.id, dept: inst.get_parent(late.id) || '', opened};
                        const top = hits()[0];
                        if (top) return {node: top.id, dept: '', at_root: inst.get_parent(top.id) || '', opened};
                        return {node: '', dept: '', opened, ...diag()};
                    }
                    for (const n of depts) {
                        tried.add(n.id);
                        await openDept(n.id);
                        opened += 1;
                        if (hit() || opened >= limit) break;
                    }
                }
            }""",
            {"login": login, "tree": TREE, "limit": limit},
        )

    def _find_user_node(self, login: str) -> str:
        self._install_matcher()
        return self.page.evaluate(
            r"""({login, tree}) => {
                const inst = window.jQuery && jQuery(tree).jstree(true);
                if (!inst) return '';
                return (inst.get_json('#', {flat:true})
                    .find(n => window.__cdIsUser(n, login)) || {}).id || '';
            }""",
            {"login": login, "tree": TREE},
        )

    def user_display_name(self, login: str) -> dict[str, Any]:
        """조직도에서 그 사용자의 **표시 이름**을 읽는다(읽기만, 11/27 — 디스크락 콘솔 사용자 검색은 이름으로만 돼 설정 칸이
        비면 skip 됐다). find_user_dept 로 부서를 펼친 뒤 노드 글자 '이름(아이디)' 의 이름 부분. 반환 {name, text, dept}."""
        from cloudoc_e2e.person import split_person

        found = self.find_user_dept(login)
        text = ""
        if found.get("node"):
            text = self.page.evaluate(
                r"""({tree, id}) => {
                    const inst = window.jQuery && jQuery(tree).jstree(true);
                    const n = inst && inst.get_node(id);
                    return n ? String(n.text || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim() : '';
                }""",
                {"tree": TREE, "id": found["node"]},
            )
        name, got_login = split_person(text)
        ok = bool(name) and got_login.lower() == login.lower()
        return {"name": name if ok else "", "text": text[:60], "dept": found.get("dept", "")}

    def read_user_policy(self, login: str, policy_name: str) -> dict[str, Any]:
        """사용자 노드 선택 + 대상 정책 라디오 → 제품이 만든 selectPolicyArr 항목을 읽는다.
        (beforePolicy 를 제품이 계산 → 원복 기준). ApplyPolicy 는 안 부르므로 서버 안 바뀜."""
        self._install_matcher()
        pick = self.page.evaluate(
            r"""({login, policyName, tree}) => {
                const inst = jQuery(tree).jstree(true);
                const flat = inst.get_json('#', {flat:true});
                const node = flat.find(n => window.__cdIsUser(n, login));
                if (!node) return {error: 'node_not_found'};
                try { inst.deselect_all(); inst.select_node(node.id); }
                catch(e){ return {error: 'select:'+e, node_id: node.id}; }
                const radios = [...document.querySelectorAll('input[name=selectPolicy]')];
                // 이름이 정확히 같은 정책만(10/12 전엔 '포함'으로 넘어가 '테스트'가 '문서링크_테스트정책'을 골랐을 수 있다)
                const radio = radios.find(r => (r.value||'').split(',').slice(1).join(',') === policyName);
                if (!radio) return {error: 'radio_not_found', node_id: node.id};
                radio.checked = true; radio.click();
                return {node_id: node.id, radio_value: radio.value};
            }""",
            {"login": login, "policyName": policy_name, "tree": TREE},
        )
        if pick.get("error"):
            return pick
        try:
            self.page.wait_for_function(
                "(login) => (window.selectPolicyArr||[]).some(x => x.userId === login)",
                arg=login, timeout=self._timeout_ms(),
            )
        except Exception as exc:
            _log.warning("사용자 정책 목록 로드 대기 시간 초과 — 아래 읽기가 빈 값일 수 있음: %s", exc)
        item = self.page.evaluate(
            "(login) => (window.selectPolicyArr||[]).find(x => x.userId === login) || null", login
        )
        return {"node_id": pick.get("node_id"), "radio_value": pick.get("radio_value"),
                "item": item, "arr_len": self.page.evaluate("() => (window.selectPolicyArr||[]).length")}

    def current_policy_name(self, login: str) -> str:
        """트리 노드에 표시된 현재 정책 이름(검증용). 상속이면 'X - 정책 상속'. expand 후 호출."""
        self._install_matcher()
        return self.page.evaluate(
            r"""({login, tree}) => {
                const inst = jQuery(tree).jstree(true);
                const node = inst.get_json('#', {flat:true}).find(n => window.__cdIsUser(n, login));
                if (!node) return '';
                const p = document.getElementById('pdiv_'+node.id);
                if (!p) return '';
                const c = p.querySelector('[data-content]');
                const raw = c ? c.getAttribute('data-content') : p.textContent;
                return (raw||'').replace(/<[^>]+>/g,'').trim();
            }""",
            {"login": login, "tree": TREE},
        )

    def effective_policy(self, login: str) -> dict[str, Any]:
        """그 사용자에게 **실제로 걸린** 정책 — 사용자 줄이 상속이면 조직도를 위로 올라가며 처음 나오는 직접 지정 이름(읽기만, expand 후).
        ★ 11/09 161513: 사용자 줄이 '- 정책 상속'(이름 없이)이라 정책을 못 읽었다. {name, chain:[(줄, 표시)]} — 못 찾으면 name ''."""
        self._install_matcher()
        chain = self.page.evaluate(
            r"""({login, tree}) => {
                const inst = jQuery(tree).jstree(true);
                let node = inst.get_json('#', {flat:true}).find(n => window.__cdIsUser(n, login));
                const out = [];
                for (let i = 0; node && i < 12; i++) {
                    const p = document.getElementById('pdiv_' + node.id);
                    const c = p ? p.querySelector('[data-content]') : null;
                    const raw = p ? ((c ? c.getAttribute('data-content') : p.textContent) || '') : '';
                    out.push([String(node.text || node.id).replace(/<[^>]+>/g, '').trim().slice(0, 40), raw.replace(/<[^>]+>/g, '').trim()]);
                    const parent = inst.get_node(node.parent || '#');
                    node = (parent && parent.id !== '#') ? parent : null;
                }
                return out;
            }""",
            {"login": login, "tree": TREE},
        ) or []
        name = ""
        for _who, shown in chain:
            base = shown[: -len(INHERITED_SUFFIX)].strip() if shown.endswith(INHERITED_SUFFIX.strip()) else shown.strip()
            base = base.rstrip("-").strip() if base.endswith("-") else base
            if base and "정책 상속" not in base:
                name = base
                break
        return {"name": name, "chain": chain}

    # --- 부서 줄(10/28 — 문서링크 '정책 없음' 시험: 부서 정책을 잠깐 '지정하지 않음'으로, 사용자 허락) ---------
    def node_policy_name(self, node_id: str) -> str:
        """조직도 줄(node_id — 부서 번호 등)에 표시된 지금 정책 이름. 없으면 ''(current_policy_name 의 부서판)."""
        return self.page.evaluate(
            r"""(id) => {
                const p = document.getElementById('pdiv_' + id);
                if (!p) return '';
                const c = p.querySelector('[data-content]');
                return ((c ? c.getAttribute('data-content') : p.textContent) || '').replace(/<[^>]+>/g, '').trim();
            }""", node_id)

    def deploy_node(self, *, node_id: str, policy_name: str, allow_write: bool = False) -> dict[str, Any]:
        """조직도 줄(부서 등)에 정책을 건다 — read_user_policy·deploy 와 같은 방식(줄 고르기 + 정책 라디오 → 제품이 만든
        selectPolicyArr 항목을 POST). policy_name='' = '지정하지 않음(정책 제거·상속)'. {applied, result, before_policy_id}."""
        pick = self.page.evaluate(
            r"""({id, policyName, tree}) => {
                const inst = jQuery(tree).jstree(true);
                if (!inst.get_node(id)) return {error: 'node_not_found'};
                // ★ 11/17: 맨 위 칸(전체 통합정책 '0*0' 등)에는 걸지 않는다 — 부서 번호를 잘못 저장하면 모두의 정책이 바뀐다
                if (inst.get_parent(id) === '#') return {error: 'top_node'};
                try { inst.deselect_all(); inst.select_node(id); } catch (e) { return {error: 'select:' + e}; }
                const radios = [...document.querySelectorAll('input[name=selectPolicy]')];
                const radio = radios.find(r => (r.value || '').split(',').slice(1).join(',') === policyName);
                if (!radio) return {error: 'radio_not_found'};
                radio.checked = true; radio.click();
                return {radio_value: radio.value};
            }""",
            {"id": node_id, "policyName": policy_name, "tree": TREE},
        )
        if pick.get("error") == "top_node":
            raise PreconditionNotMet(f"'{node_id}' 는 조직도 맨 위 칸(전체)이라 정책을 걸지 않습니다 — '내 설정'의 부서 번호를 확인하세요"
                                     "(부서 밖에 놓인 사용자를 찾으면 맨 위가 잡힐 수 있음, 11/17).")
        if pick.get("error"):
            raise AdminApplyError(f"부서 줄/정책 고르기 실패({node_id}, {policy_name!r}): {pick}")
        try:
            self.page.wait_for_function("() => (window.selectPolicyArr||[]).length > 0", timeout=self._timeout_ms())
        except Exception as exc:
            _log.warning("부서 정책 항목 대기 시간 초과: %s", exc)
        items = self.page.evaluate("() => window.selectPolicyArr || []")
        item = next((x for x in items if str(x.get("userId") or "") and node_id.endswith(str(x.get("userId")))), None)             or (items[0] if len(items) == 1 else None)
        if not item:
            raise AdminApplyError(f"부서 정책 항목을 못 읽음: {json.dumps(items, ensure_ascii=False)[:200]}")
        result = self.apply([item], allow_write=allow_write)
        return {"applied": item, "result": result, "before_policy_id": item.get("beforePolicy")}

    def policies(self) -> list[dict[str, str]]:
        """selectPolicy 라디오 목록 [{id, name}]. value 'id,name'. 빈 값은 '정책 제거/상속'."""
        return self.page.evaluate(
            r"""() => [...document.querySelectorAll('input[name=selectPolicy]')].map(r => {
                const v = r.value || ''; const i = v.indexOf(',');
                return i < 0 ? {id: v, name: ''} : {id: v.slice(0,i), name: v.slice(i+1)};
            })"""
        )

    def policy_name_by_id(self, policy_id: str | None) -> str | None:
        if not policy_id:
            return ""
        for p in self.policies():
            if p["id"] == policy_id:
                return p["name"]
        return None

    # --- 적용 --------------------------------------------------------------
    def apply(self, entries: list[dict[str, Any]], *, allow_write: bool = False) -> str:
        """selectPolicyArr 를 POST 해 적용한다. allow_write=False 면 드라이런(안 보냄)."""
        if not allow_write:
            self.log.warning("[드라이런] 적용 안 함(%s). payload=%s", self.apply_post, entries)
            return "DRYRUN"
        result = self.page.evaluate(
            r"""async ([url, data]) => {
                const body = 'applyPolicy=' + encodeURIComponent(JSON.stringify(data));
                const r = await fetch(url, {method:'POST', credentials:'include',
                    headers:{'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'}, body});
                return await r.text();
            }""",
            [self._base() + self.apply_post, entries],
        )
        result = (result or "").strip()
        self.log.info("적용 응답(%s): %r (%d명)", self.apply_post, result[:60], len(entries))
        if "Success" not in result:
            raise AdminApplyError(f"적용 실패: {result[:200]}")
        return result

    def deploy(self, *, dept_id: str, login: str, policy_name: str,
               allow_write: bool = False) -> dict[str, Any]:
        """사용자에게 정책을 적용하고, 원복 정보를 돌려준다."""
        self.expand_dept(dept_id, wait_for_login=login)
        sel = self.read_user_policy(login, policy_name)
        if sel.get("error") in ("radio_not_found", "node_not_found"):
            what = f"정책 '{policy_name}'" if sel["error"] == "radio_not_found" else f"사용자 '{login}'"
            raise PreconditionNotMet(f"{what} 이(가) 이 서버 배포 화면에 없습니다 — 서버마다 이름이 다를 수 있어요.")
        item = sel.get("item")
        if not item:
            raise AdminApplyError(f"사용자/정책 선택 실패: {json.dumps(sel, ensure_ascii=False)[:200]}")
        before_id = item.get("beforePolicy")
        result = self.apply([item], allow_write=allow_write)
        return {
            "applied": item, "result": result, "before_policy_id": before_id,
            "restore_entry": {
                "userId": item["userId"], "userType": item.get("userType", "personal"),
                "beforePolicy": item.get("afterPolicyID"),
                "afterPolicyID": before_id, "afterPolicyName": None,
            },
        }

    def _base(self) -> str:
        return str(self.settings.get("web.base_url") or "").rstrip("/")
