"""사람 이름 맞추기 — '김지원2(jiwon02)' · 'jiwon02' · '김지원2' 를 신청 창 승인권자 목록의 한 줄과 비교한다.

신청 창이 승인권자를 고를 때(export_request_dialog._match)와 승인 권한 점검(approver_check.in_list)이 같이 쓴다.
서버마다 목록 모양이 다르다(실측):
    200.7  '김지원02(jiwon02) - 품질보증팀'   이름 + ID + 부서
    200.5  '김지원2'                          이름만 (10/13 — 설정값 '김지원2(jiwon02)' 를 통째로 비교해 못 골랐다)
그래서 설정값을 이름·ID 로 나눠, 목록에 ID 가 보이면 **ID 로**, 이름만 보이면 **이름으로** 맞춘다.
"""
from __future__ import annotations

import re

_PERSON = re.compile(r"^\s*(?P<name>[^()]*?)\s*\((?P<login>[^()]*)\)")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def split_person(text: str) -> tuple[str, str]:
    """'김지원2(jiwon02) - 품질보증팀' → ('김지원2', 'jiwon02'), '김지원2 - 품질보증팀' → ('김지원2', ''), 'jiwon02' → ('jiwon02', '')."""
    m = _PERSON.match(text or "")
    if m:
        return m.group("name").strip(), m.group("login").strip()
    return (text or "").split(" - ")[0].strip(), ""


def same_person(wanted: str, name: str, login: str = "", display: str = "") -> bool:
    """설정값(wanted)이 목록의 그 사람(name·login·display)인가.
    둘 다 ID 가 있으면 ID 로만(동명이인 방지), 목록에 이름만 있으면 이름으로, 설정값이 한 덩어리면 이름·ID·원문 중 하나와 같을 때."""
    if not wanted:
        return False
    w_name, w_login = split_person(wanted)
    if w_login:
        if login:
            return _norm(w_login) == _norm(login)
        return bool(w_name) and _norm(w_name) == _norm(name)
    w = _norm(wanted)
    return w in (_norm(name), _norm(login), _norm(display))
