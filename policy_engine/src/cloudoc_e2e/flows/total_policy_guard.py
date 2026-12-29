"""통합정책 배포 가드 — 사용자에게 통합정책을 걸고, 끝나면 원복한다.

PolicyGuard(정책 '값' 관리)의 배포판. 정책은 공유 가변 상태라는 같은 제약을 따른다.

    with TotalPolicyGuard(total_page, dept_id="0*...", login="<신청자ID>") \
            .require(policy_name="autotest_matrix", allow_write=True):
        ... 신청자가 autotest_matrix(반출=Autotest)의 지배를 받는 상태로 테스트 ...
    # 여기서 신청자를 원래 통합정책으로 원복

동작
----
    1. 시나리오가 필요한 배포를 **선언**한다        require(policy_name="autotest_matrix")
    2. 사용자의 **현재 정책을 읽어**(제품이 beforePolicy 계산) 다를 때만 배포한다
    3. 세션 끝에 **원복**한다(원래 정책으로 다시 배포)
    4. 배포는 직렬로만 — admin 단일 세션이라 병렬 금지

안전
----
- 사용자의 통합정책을 바꾸면 그 사용자의 **모든 모듈 정책**이 바뀐다. 신중히.
- 실제 적용/원복은 allow_write=True 일 때만(전용 VM). 기본 드라이런.
- 원복 실패는 크게 알린다(다음 테스트가 오염된다).
- 계정은 인자로만 — 팀원마다 다르다([[multi-user-no-hardcoded-accounts]]).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.logging_setup import get_logger

log = get_logger("flow.total_policy_guard")


@dataclass
class TotalPolicyGuard:
    total_page: Any          # TotalPolicyPage
    dept_id: str             # 사용자가 속한 부서 노드 id ("0*<num>")
    login: str               # 대상 사용자 로그인(에이전트 계정, config)
    allow_write: bool = False
    _target: str = ""        # 선언한 통합정책 이름
    _applied: dict[str, Any] | None = None   # 실제 적용한 항목(원복 필요 여부)
    _original_id: str | None = None
    _original_name: str | None = None

    def require(self, *, policy_name: str, allow_write: bool | None = None) -> "TotalPolicyGuard":
        if allow_write is not None:
            self.allow_write = allow_write
        self._target = policy_name
        return self

    def __enter__(self) -> "TotalPolicyGuard":
        page = self.total_page
        page.open()
        page.expand_dept(self.dept_id, wait_for_login=self.login)
        # 사용자 노드 선택 + 목표 정책 라디오 → 제품이 selectPolicyArr 항목(beforePolicy 포함) 생성
        sel = page.read_user_policy(self.login, self._target)
        item = sel.get("item")
        if not item:
            raise RuntimeError(
                f"통합정책 가드: '{self.login}' 선택/정책 매칭 실패 — {sel}"
            )
        self._original_id = item.get("beforePolicy")
        self._original_name = page.policy_name_by_id(self._original_id)
        target_id = item.get("afterPolicyID")
        log.info("통합정책 가드 진입. %s 현재=%s(%s) 목표=%s",
                 self.login, self._original_name, self._original_id, self._target)

        if self._original_id == target_id:
            log.info("이미 목표 통합정책을 쓰고 있음 — 배포 없음.")
            return self

        result = page.apply([item], allow_write=self.allow_write)
        if self.allow_write and "Success" in str(result):
            self._applied = item
            log.info("통합정책 배포: %s -> %s (%s)", self.login, self._target, result)
        elif not self.allow_write:
            log.warning("[드라이런] 배포 필요하지만 allow_write=False — 안 바꿈: %s -> %s",
                        self.login, self._target)
        return self

    def __exit__(self, *exc: Any) -> bool:
        if not self._applied:
            log.info("원복할 실제 배포 없음.")
            return False
        if self._original_name is None:
            log.error("원복 실패! 원래 정책 이름을 못 구함(id=%s). 수동 확인 필요: %s",
                      self._original_id, self.login)
            return False
        try:
            page = self.total_page
            page.open()
            page.expand_dept(self.dept_id, wait_for_login=self.login)
            # 원래 정책 라디오를 골라 다시 배포(제품이 원복 항목 생성). ""=정책 제거/상속.
            sel = page.read_user_policy(self.login, self._original_name)
            item = sel.get("item")
            if not item:
                raise RuntimeError(f"원복 항목 생성 실패 — {sel}")
            result = page.apply([item], allow_write=self.allow_write)
            log.info("통합정책 원복: %s -> %s (%s)", self.login, self._original_name or "제거/상속", result)
        except Exception as ex:
            log.error("통합정책 원복 실패! 다음 테스트가 오염될 수 있음(%s): %s", self.login, ex)
        return False

    @property
    def deployed(self) -> dict[str, Any] | None:
        return self._applied
