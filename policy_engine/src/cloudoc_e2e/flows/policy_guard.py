"""정책 가드 — 공유 가변 상태인 정책을 안전하게 다룬다.

CLAUDE.md 의 가장 중요한 제약을 코드로 옮긴 것.

    1. 시나리오가 필요한 정책을 **선언**한다        require(approve_type="previous")
    2. 현재를 읽어 **다를 때만** 변경하고 기록한다   (같으면 안 건드림)
    3. 세션 끝에 **원복**한다                        with 블록 종료 시
    4. 정책 바꾸는 시나리오는 **직렬**로만            (호출자 책임 - 병렬 금지)

왜 필요한가(실측 2026-09-16)
--------------------------
반출 정책이 우리 모르게 바뀌어 테스트가 깨졌다(오전엔 통과, 09:21 "비밀번호 필수"
팝업으로 막힘 - 팀원이 바꾼 듯). 정책을 테스트가 통제하지 않으면 결과가 조용히
틀린다. 이 가드가 시작 시 정책을 맞추고 끝에 되돌려 그 문제를 없앤다.

안전
----
- 정책 변경(apply)은 **되돌릴 수 없다.** allow_write=True(전용 환경 명시 opt-in)일
  때만 실제로 바꾼다. 기본은 드라이런: 무엇을 바꿀지 로그만 남기고 실제로는 안 바꾼다.
- 원복도 allow_write 를 따른다. 실제로 바꿨을 때만 실제로 되돌린다.
- 정책 화면은 2단 구조다(목록 선택 -> 값 로드). 어느 정책인지 policy_name 으로 지정.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger

log = get_logger("flow.policy_guard")


@dataclass
class PolicyChange:
    """한 필드의 변경 기록(원복용)."""

    field: str
    was: str          # 원래 값
    to: str           # 바꾼 값
    applied: bool      # 실제로 적용됐는가(allow_write=True)


@dataclass
class PolicyGuard:
    """정책을 선언대로 맞추고, 나갈 때 원복하는 컨텍스트 매니저.

        with PolicyGuard(admin.policy, policy_name="00000.기본정책") \
                .require(approve_type="previous", allow_write=True):
            ... 선결재 정책이 필요한 테스트 ...
        # 여기서 원래 정책으로 원복
    """

    policy_page: Any
    policy_name: str | None = None
    allow_write: bool = False
    #: 선언한 목표 정책 {필드: 값}
    _wanted: dict[str, str] = field(default_factory=dict)
    #: 실제 변경 기록(원복용)
    _changes: list[PolicyChange] = field(default_factory=list)
    _original: dict[str, str] = field(default_factory=dict)
    #: 원복 결과(재확인). {needed, ok, mismatch/error}. __exit__ 후 조회 가능.
    _restore: dict[str, Any] = field(default_factory=dict)
    #: 저장 직후 재확인 결과(진단) — saved_check
    _saved_check: dict[str, Any] = field(default_factory=dict)

    def require(self, *, allow_write: bool | None = None, **fields: str) -> "PolicyGuard":
        """필요한 정책을 선언한다. 예) require(approve_type="previous")."""
        if allow_write is not None:
            self.allow_write = allow_write
        self._wanted.update(fields)
        return self

    def __enter__(self) -> "PolicyGuard":
        if self.allow_write and not self.policy_name:
            # 이름이 비면 값 화면이 목록 첫 정책(보통 기본정책)을 골라 그걸 바꾼다 — 10/12 감사
            raise PreconditionNotMet("PolicyGuard: 바꿀 정책 이름이 비어 있어 멈춤(첫 정책을 건드리지 않게).")
        self.policy_page.open()
        # 현재 정책을 읽어 저장(원복 기준)
        self._original = self.policy_page.read(name=self.policy_name)
        log.info("정책 가드 진입. 현재=%s, 목표=%s", self._original, self._wanted)

        changed_any = False
        for field_name, target in self._wanted.items():
            current = self._original.get(field_name)
            if current == target:
                continue  # 이미 맞음 - 안 건드린다
            allowed = (getattr(self.policy_page, "fields", {}) or {}).get(field_name)
            if allowed and current is not None and current not in allowed:
                # 화면에서 고를 수 없는 값(10/14 200.5: default_approve_type='all_previous')이면 바꾼 뒤 되돌릴 수 없다 → 안 바꿈
                raise PreconditionNotMet(
                    f"PolicyGuard: '{self.policy_name}' 의 {field_name} 현재 값 {current!r} 이 화면 선택지 {allowed} 에 없어 "
                    f"바꾸면 원복할 수 없음 — 바꾸지 않고 멈춤.")
            applied = self.policy_page.set_field(
                field_name, target, allow_write=self.allow_write
            )
            self._changes.append(
                PolicyChange(field=field_name, was=current or "", to=target, applied=applied)
            )
            changed_any = changed_any or applied

        if changed_any:
            saved = self.policy_page.apply(allow_write=self.allow_write)
            log.info("정책 변경 저장: %s (변경 %d건)", saved, len(self._changes))
            self._check_saved()
        elif self._changes:
            log.warning(
                "[드라이런] 정책 변경 필요하지만 allow_write=False 라 실제로 바꾸지 않음: %s",
                [(c.field, c.was, c.to) for c in self._changes],
            )
        else:
            log.info("정책이 이미 목표와 일치. 변경 없음.")
        return self

    def _check_saved(self) -> None:
        """저장 직후 값을 다시 읽어 **저장이 정말 됐는지** 남긴다(12/17: 200.5 에서 approve_type=block 을 저장했다는데 신청이 접수돼
        '저장이 안 됐나·늦게 반영되나·제품 결함이냐'를 못 가렸다). 다르면 경고 — 판정은 건드리지 않는다."""
        try:
            after = self.policy_page.read(name=self.policy_name)
        except Exception as exc:   # noqa: BLE001 - 진단이 테스트를 깨지 않게
            self._saved_check = {"ok": None, "error": str(exc)[:160]}
            return
        wrong = {f: {"want": want, "got": after.get(f)} for f, want in self._wanted.items() if after.get(f) != want}
        self._saved_check = {"ok": not wrong, "mismatch": wrong}
        if wrong:
            log.warning("[정책 저장 확인] 저장 직후 다시 읽으니 목표와 다름: %s", wrong)

    @property
    def saved_check(self) -> dict[str, Any]:
        """저장 직후 재확인 결과 {ok, mismatch}. 저장하지 않았으면 빈 값."""
        return dict(self._saved_check)

    def __exit__(self, *exc: Any) -> bool:
        """실제로 바꾼 필드만 원래 값으로 되돌리고, **원복이 됐는지 재확인**한다."""
        applied_changes = [c for c in self._changes if c.applied]
        if not applied_changes:
            log.info("원복할 실제 변경 없음.")
            self._restore = {"needed": False, "ok": True}
            return False
        try:
            self.policy_page.open()
            self.policy_page.read(name=self.policy_name)  # 정책 선택(폼 로드)
            for c in applied_changes:
                self.policy_page.set_field(c.field, c.was, allow_write=self.allow_write)
            restored = self.policy_page.apply(allow_write=self.allow_write)
            # ★ 원복이 실제로 됐는지 다시 읽어 확인한다(로그에만 남기지 않고 결과로 남김).
            after = self.policy_page.read(name=self.policy_name)
            mismatch = {c.field: {"want": c.was, "got": after.get(c.field)}
                        for c in applied_changes if after.get(c.field) != c.was}
            self._restore = {
                "needed": True, "ok": not mismatch, "applied": restored,
                "fields": [c.field for c in applied_changes], "mismatch": mismatch,
            }
            if mismatch:
                log.error("정책 원복 확인 실패! 안 돌아간 필드: %s", mismatch)
            else:
                log.info("정책 원복 확인 OK: %s (%d건)", restored, len(applied_changes))
        except Exception as ex:  # 원복 실패는 크게 알린다(다음 테스트가 오염됨)
            log.error("정책 원복 실패! 다음 테스트가 오염될 수 있습니다: %s", ex)
            self._restore = {"needed": True, "ok": False, "error": str(ex)}
        return False  # 예외를 삼키지 않는다

    # --- 조회 --------------------------------------------------------------
    @property
    def changes(self) -> list[dict[str, Any]]:
        return [
            {"field": c.field, "was": c.was, "to": c.to, "applied": c.applied}
            for c in self._changes
        ]

    @property
    def original(self) -> dict[str, str]:
        return dict(self._original)

    @property
    def restore(self) -> dict[str, Any]:
        """원복 결과(재확인). __exit__ 뒤에 조회. {needed, ok, mismatch/error}."""
        return dict(self._restore)
