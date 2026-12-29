"""승인 권한 점검 — 설정한 승인권자가 문서 종류마다 **신청 창 승인권자 목록에 있는지** 보고, 없으면 어떤 테스트가
제대로 안 도는지 알려 준다(10/13 사용자 요청: "승인권한이 없어서 무슨 테스트는 원활하게 진행 안 된다").

판단 근거 = 반출 신청 창에 실제로 뜨는 승인권자 목록(cloudoc_e2e.doc_survey). 관리자 '승인권자 현황'은 10/7 에 신청 창과
어긋난 사례가 있어 쓰지 않는다. 링크·외부DRM·변경 신청 창의 목록은 반출 창과 다를 수 있어 그쪽 테스트는 '반출 창 기준
추정'으로 표시한다 — 실제 실행 때 목록에 없으면 그 테스트가 이유('권한 있는 사람: …')와 함께 건너뛴다.
"""
from __future__ import annotations

import re
from typing import Any

from .doc_survey import kind_of
from .person import same_person, split_person

KIND_KO = {"general": "일반 문서", "privacy": "개인정보 문서", "security": "보안등급 문서"}

#: (문서 종류, 승인권자 역할, 영향받는 테스트, 반출 창이 아닌 다른 창 목록을 쓰는가)
NEEDS: list[tuple[str, str, str, bool]] = [
    ("general", "approver", "반출 — 다른 사람이 승인(전 구간·결재 방식별·결재 시점·일괄승인)", False),
    ("general", "approver", "문서 종류별 반출 — 일반 문서", False),
    ("general", "approver", "외부DRM — 다른 사람이 승인", True),
    ("general", "approver", "보안·대외용 링크 결재", True),
    ("general", "approver", "보안등급·보존기한 변경 신청", True),
    ("privacy", "privacy_approver", "문서 종류별 반출 — 개인정보 문서(승인·반려)", False),
    ("security", "grade_approver", "문서 종류별 반출 — 보안등급 문서(승인·반려)", False),
    # 4등급(등급 권한 효과 — 링크 보내기) 줄은 10/14 뺐다: 4등급 문서를 찾느라 점검이 폴더 끝까지 갔고,
    # 그 테스트는 문서가 없으면 실행 때 스스로 건너뛴다.
]

#: 점검이 찾으면 멈추는 문서 종류(NEEDS 의 종류)
KINDS_NEEDED = ("general", "privacy", "security")


def approver_setting(settings: Any) -> str:
    """기본 승인권자 이름(이름(아이디)) — test_data.approver, 비어 있으면 test_data.batch_approval.approver.
    ★ 11/09 사용자('일반 문서 줄은 왜 N/T'): test_export_grade[general] 이 test_data.approver 한 칸만 읽어(비어 있음) 승인권자
      '미지정'으로 승인·반려를 못 봤다. 설정은 batch_approval.approver 에만 있었다 — 읽는 곳마다 달라 생긴 일이라 여기 한 곳에서 읽는다
      (tests/test_rules_guard.py 가 다른 곳에서 test_data.approver 를 바로 읽지 못하게 막음)."""
    return str(settings.get("test_data.approver") or settings.get("test_data.batch_approval.approver") or "")


def approver_names(settings: Any) -> dict[str, str]:
    """테스트가 실제로 쓰는 승인권자 이름(각 테스트의 설정 읽는 순서 그대로)."""
    main = approver_setting(settings)
    per = settings.get("test_data.export_grade.approvers") or {}
    ef = settings.get("test_data.grade_permission_effect") or {}
    return {
        "approver": main,
        "grade_approver": str(per.get("security") or main),
        "privacy_approver": str(per.get("privacy") or main),
        "self": str(ef.get("link_approver") or settings.get("test_data.self_approve.login") or ""),
    }


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def in_list(wanted: str, displays: list[str]) -> bool:
    """신청 창이 고르는 방식과 같게(cloudoc_e2e.person.same_person) — export_request_dialog._match."""
    if not wanted:
        return False
    # 부분일치는 안 한다 — 이름만 보이는 목록(200.5)에서 '김지원' 이 '김지원2' 에 걸린다(10/13)
    for d in displays:
        name, login = split_person(d)
        if same_person(wanted, name, login, d):
            return True
    return False


def evaluate(seen: dict[str, dict[str, Any]], names: dict[str, str]) -> dict[str, Any]:
    """읽은 문서들(seen) + 승인권자 이름 → 종류별 결과와 영향받는 테스트."""
    # 종류별 대표 문서 = 테스트가 고르는 것과 같은 순서(이름 순 첫 번째)
    picked: dict[str, tuple[str, dict[str, Any]]] = {}
    for name in sorted(seen):
        info = seen[name]
        if "error" in info:
            continue
        picked.setdefault(kind_of(info), (name, info))

    def doc_for(kind: str):
        if ":" not in kind:
            return picked.get(kind)
        level = kind.split(":", 1)[1]   # 'security:4등급' — 등급 글자가 들어 있는 첫 보안등급 문서
        return next(((n, i) for n, i in sorted(seen.items())
                     if "error" not in i and kind_of(i) == "security" and level in str(i.get("security_level") or "")), None)

    rows, affected, unknown = [], [], []
    for kind, role, test, other_window in NEEDS:
        who = names.get(role, "")
        doc = doc_for(kind)
        label = KIND_KO.get(kind.split(":")[0], kind) + (f"({kind.split(':')[1]})" if ":" in kind else "")
        if not who:
            rows.append({"kind": label, "role": role, "approver": "", "doc": doc[0] if doc else "", "ok": None,
                         "why": "승인권자 미지정", "test": test})
            affected.append({"test": test, "why": "승인권자를 안 적음"})
            continue
        if doc is None:
            rows.append({"kind": label, "role": role, "approver": who, "doc": "", "ok": None,
                         "why": "문서함에 이 종류 문서 없음", "test": test})
            unknown.append({"test": test, "why": f"문서함에 {label}가 없음"})
            continue
        displays = list(doc[1].get("approvers") or [])
        ok = in_list(who, displays)
        rows.append({"kind": label, "role": role, "approver": who, "doc": doc[0], "ok": ok,
                     "approvers": displays, "other_window": other_window, "test": test})
        if not ok:
            affected.append({"test": test, "why": f"'{who}' 가 {label}({doc[0]}) 신청 창 승인권자 목록에 없음"
                                                  + (" — 반출 창 기준 추정" if other_window else ""),
                             "allowed": displays})
    return {"rows": rows, "affected": affected, "unknown": unknown}


#: 등급·개인정보 문서 승인권자 칸 — 목록이 일반 문서와 따로라 종류마다 본다
PICK_KINDS = ("security", "privacy")


def pick_approvers(seen: dict[str, dict[str, Any]], approver: str) -> dict[str, dict[str, Any]]:
    """등급·개인정보 문서 승인권자 = **2단계 승인권자와 같은 사람**, 그 종류 신청 창 목록에 있을 때만(목록 글자 그대로).
    없으면 name='' — 칸을 채우지 않고 권한 있는 사람(allowed)을 알린다. 10/13 사용자: '승인권자에 넣은 사람과 똑같은 이름을
    넣어야지' — 그 전엔 목록 첫 사람(로그인이 없어 결재도 못 하는 사람)을 넣었다.
    반환 {종류: {name, doc, allowed}} — 그 종류 문서가 없으면 빠진다."""
    out: dict[str, dict[str, Any]] = {}
    for kind in PICK_KINDS:
        doc = next(((n, i) for n, i in sorted(seen.items()) if "error" not in i and kind_of(i) == kind), None)
        if doc is None:
            continue
        displays = [d for d in (doc[1].get("approvers") or []) if d]
        hit = next((d for d in displays if approver and in_list(approver, [d])), "")
        out[kind] = {"name": hit, "doc": doc[0], "allowed": displays}
    return out


def summary_lines(result: dict[str, Any]) -> list[str]:
    out = []
    seen_kind = set()
    for r in result["rows"]:
        key = (r["kind"], r["approver"])
        if key in seen_kind:
            continue
        seen_kind.add(key)
        mark = "✅" if r["ok"] else ("❌" if r["ok"] is False else "—")
        extra = r.get("why") or (f"문서 {r['doc']}" if r["ok"] else f"문서 {r['doc']}, 권한 있는 사람: {', '.join(r.get('approvers') or []) or '없음'}")
        out.append(f"{mark} {r['kind']} · 승인권자 '{r['approver'] or '미지정'}' — {extra}")
    if result["affected"]:
        out.append("")
        out.append("제대로 안 도는 테스트(건너뛰거나 결재가 다른 사람에게 감):")
        out += [f"  - {a['test']}: {a['why']}" for a in result["affected"]]
    if result["unknown"]:
        out.append("")
        out.append("확인 못 한 테스트(문서가 없어 그 테스트도 건너뜀):")
        out += [f"  - {u['test']}: {u['why']}" for u in result["unknown"]]
    if not result["affected"] and not result["unknown"]:
        out.append("")
        out.append("승인 권한 때문에 막히는 테스트는 없어요.")
    return out
