"""판정 규칙 - 확인 항목마다 넣은 결과로 테스트의 결과를 정한다. 사람이 '정상'을 직접 고르지 않는다."""
from __future__ import annotations

LABEL = {"pass": "정상", "fail": "실패", "nt": "N/T", "skip": "Skip"}
CHECK_VALUES = ("pass", "fail", "nt")


def judge(item: dict, result: dict) -> str:
    """하나라도 실패면 실패, 모두 정상일 때만 정상, 하나도 안 했으면 Skip, 나머지(일부만 확인·N/T 포함)는 N/T."""
    checks = result.get("checks") or {}
    got = [checks.get(c["id"]) for c in item["checks"]]
    if "fail" in got:
        return "fail"
    if got and all(v == "pass" for v in got):
        return "pass"
    if not any(got):
        return "skip"
    return "nt"


def remark(item: dict, result: dict) -> str:
    """정상이 아닌 이유. 적은 사유가 없으면 상태로 알 수 있는 것만 말한다."""
    reason = (result.get("reason") or "").strip()
    v = judge(item, result)
    if v == "pass" or reason:
        return reason
    if v == "skip":
        return "실행하지 않음"
    checks = result.get("checks") or {}
    left = [c["text"] for c in item["checks"] if not checks.get(c["id"])]
    if v == "nt" and left:
        return "확인하지 않은 항목: " + ", ".join(left)
    return ""


def summary(items: list[dict], results: dict[str, dict]) -> dict[str, int]:
    out = {"total": len(items), "pass": 0, "fail": 0, "nt": 0, "skip": 0}
    for it in items:
        out[judge(it, results.get(it["id"]) or {})] += 1
    return out
