"""로케이터 모델 및 YAML 저장소.

로케이터는 코드가 아니라 데이터다. Cloudoc 클라이언트 버전이 바뀌면
`config/locators/*.yaml` 만 고치고 Page Object / 테스트는 건드리지 않는 것이 목표.
AutomationId 는 어떤 테스트 코드에도 등장하지 않는다.

좌표/이미지 기반 항목은 스키마 자체에 존재하지 않는다. 허용되는 키는
control_type / name / name_re / automation_id / class_name / found_index / depth / scope 뿐이다.

== 자동 fallback ==
한 로케이터에 아는 정보를 모두 적어 두면(AutomationId + ControlType + Name + ClassName)
탐색 엔진이 아래 순서의 탐색 단계(SearchStep)로 스스로 펼쳐 시도한다.

    1. automation_id + control_type      가장 안정적
       (automation_id_stable: false 면 1·2단계를 건너뛴다 - 셸 컨텍스트 메뉴 등)
    2. automation_id                     ControlType 이 바뀐 경우 대비
    3. name + control_type               AutomationId 가 바뀐 경우 대비
    4. 정규화 스캔(완전일치)             "반출 신청" -> "반출 신청(X)..." 대응
                                         니모닉/말줄임/공백만 무시한다. 접두·부분 일치 없음.
    5. name_re + control_type            부분 매칭이 필요하면 여기서 명시적으로
    6. class_name + control_type         식별 정보가 전혀 없을 때만
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterator, Mapping

import yaml

from .errors import ConfigError

_ALLOWED_KEYS = {
    "control_type",
    "name",
    "name_re",
    "automation_id",
    "class_name",
    "found_index",
    "depth",
    "scope",
    "automation_id_stable",
}

_SCOPES = {"window", "desktop"}

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


class Tier:
    """탐색 단계 이름. 로그/진단 메시지에 그대로 찍힌다."""

    AUTOMATION_ID = "automation_id+control_type"
    AUTOMATION_ID_ONLY = "automation_id"
    NAME = "name+control_type"
    NORMALIZED_SCAN = "normalized-name-scan"
    NAME_RE = "name_re+control_type"
    CLASS_NAME = "class_name+control_type"
    AS_GIVEN = "as-given"


@dataclass(frozen=True)
class SearchStep:
    """실제로 UIA 에 던지는 한 번의 탐색.

    `scan_name` 이 있으면 criteria 로 후보를 모은 뒤 Python 쪽에서
    정규화 이름 비교로 거르는 방식(정규화 스캔)을 쓴다.
    """

    tier: str
    scope: str
    criteria: dict[str, Any] = field(default_factory=dict)
    scan_name: str | None = None

    def describe(self) -> str:
        parts = [f"{k}={v!r}" for k, v in self.criteria.items()]
        if self.scan_name:
            parts.append(f"~name={self.scan_name!r}")
        return f"[{self.tier}] [{self.scope}] " + (", ".join(parts) if parts else "<조건 없음>")

    def _identity(self) -> tuple:
        return (self.scope, tuple(sorted(self.criteria.items(), key=str)), self.scan_name)


@dataclass(frozen=True)
class Locator:
    """단일 UIA 요소의 식별 정보.

    아는 정보를 모두 채워 두는 것을 권장한다. 좁은 조건부터 넓은 조건까지
    fallback_chain() 이 자동으로 만들어 준다.
    """

    control_type: str | None = None
    name: str | None = None
    name_re: str | None = None
    automation_id: str | None = None
    class_name: str | None = None
    found_index: int | None = None
    depth: int | None = None
    scope: str = "window"
    #: False 면 automation_id 를 탐색에 쓰지 않는다(진단 참고용으로만 남는다).
    #: Windows 탐색기 셸 컨텍스트 메뉴처럼 실행 때마다 ID 가 재할당되는 경우에 쓴다.
    automation_id_stable: bool = True

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, path: str) -> "Locator":
        unknown = set(data) - _ALLOWED_KEYS
        if unknown:
            raise ConfigError(
                f"로케이터 '{path}' 에 허용되지 않는 키가 있습니다: {sorted(unknown)}. "
                f"사용 가능: {sorted(_ALLOWED_KEYS)}"
            )
        scope = str(data.get("scope", "window"))
        if scope not in _SCOPES:
            raise ConfigError(f"로케이터 '{path}' 의 scope 는 {_SCOPES} 중 하나여야 합니다: {scope!r}")
        if not (set(data) - {"scope", "depth"}):
            raise ConfigError(f"로케이터 '{path}' 에 검색 조건이 하나도 없습니다.")
        return cls(
            control_type=_opt_str(data.get("control_type")),
            name=_opt_str(data.get("name")),
            name_re=_opt_str(data.get("name_re")),
            automation_id=_opt_str(data.get("automation_id")),
            class_name=_opt_str(data.get("class_name")),
            found_index=_opt_int(data.get("found_index"), path, "found_index"),
            depth=_opt_int(data.get("depth"), path, "depth"),
            scope=scope,
            automation_id_stable=bool(data.get("automation_id_stable", True)),
        )

    def format(self, **params: Any) -> "Locator":
        r"""`{name}` / `{name_re}` 같은 자리표시자를 치환한 새 Locator 를 만든다.

        `name="보고서.docx"` 를 넘기면 `{name}` 은 원문으로, `{name_re}` 는
        정규식 이스케이프된 형태로 치환된다. 정규식 안의 `\d{2}` 같은 중괄호는
        알려진 파라미터 이름만 치환하므로 그대로 남는다.
        """
        if not params:
            return self
        table: dict[str, str] = {}
        for key, value in params.items():
            text = str(value)
            table[key] = text
            table.setdefault(f"{key}_re", re.escape(text))

        def sub(text: str | None) -> str | None:
            if text is None:
                return None
            return _PLACEHOLDER.sub(lambda m: table.get(m.group(1), m.group(0)), text)

        return replace(
            self,
            name=sub(self.name),
            name_re=sub(self.name_re),
            automation_id=sub(self.automation_id),
            class_name=sub(self.class_name),
        )

    # --- 탐색 단계 전개 ----------------------------------------------------
    def fallback_chain(self) -> list[SearchStep]:
        """이 로케이터를 좁은 조건 -> 넓은 조건 순의 탐색 단계로 펼친다."""
        steps: list[SearchStep] = []
        common = self._common_criteria()

        def add(tier: str, extra: dict[str, Any], scan_name: str | None = None) -> None:
            steps.append(
                SearchStep(tier=tier, scope=self.scope, criteria={**common, **extra}, scan_name=scan_name)
            )

        ctrl = {"control_type": self.control_type} if self.control_type else {}

        # automation_id_stable: false 면 ID 단계를 아예 만들지 않는다.
        # 불안정한 ID 로 탐색하면 "못 찾는" 게 아니라 "엉뚱한 요소를 찾는" 사고가 난다.
        if self.automation_id and self.automation_id_stable:
            add(Tier.AUTOMATION_ID, {"auto_id": self.automation_id, **ctrl})
            if ctrl:
                add(Tier.AUTOMATION_ID_ONLY, {"auto_id": self.automation_id})

        if self.name:
            add(Tier.NAME, {"title": self.name, **ctrl})
            # 니모닉/말줄임/공백만 다른 경우를 흡수한다("반출 신청" -> "반출 신청(X)...").
            # 정규화 후에도 '완전일치' 만 인정한다. 접두/부분 일치는 하지 않는다.
            #   실측 사고: 접두 단계가 "새 텍스트 문서" 로 "새 텍스트 문서 (2)" 를 집었다.
            #   의도적인 부분 매칭이 필요하면 로케이터에 name_re 를 명시한다.
            add(Tier.NORMALIZED_SCAN, dict(ctrl), scan_name=self.name)

        if self.name_re:
            add(Tier.NAME_RE, {"title_re": self.name_re, **ctrl})

        # ★ class_name 은 식별자가 아니라 '종류'다.
        #   name/automation_id 가 있는데 class_name 단독 단계를 만들면 그 단계가
        #   식별 조건을 통째로 버려서 같은 종류의 아무 요소나 집어 온다.
        #   (실측 사고: ListItem+UIItem 단계가 파일명을 무시하고 첫 항목을 선택)
        #   따라서 다른 식별 정보가 하나도 없을 때만 class_name 으로 찾는다.
        if self.class_name and not self._has_identity():
            add(Tier.CLASS_NAME, {"class_name": self.class_name, **ctrl})

        if not steps:
            # control_type(+class_name) 만 주어진 경우
            fallback = dict(ctrl)
            if self.class_name:
                fallback["class_name"] = self.class_name
            add(Tier.AS_GIVEN, fallback)

        return _dedupe(steps)

    def _has_identity(self) -> bool:
        """이 요소를 '개별적으로' 지목하는 정보가 있는가."""
        return bool(self.automation_id or self.name or self.name_re)

    def _common_criteria(self) -> dict[str, Any]:
        """모든 단계에 공통으로 붙는 조건(위치 한정자)."""
        common: dict[str, Any] = {}
        if self.found_index is not None:
            common["found_index"] = self.found_index
        if self.depth is not None:
            common["depth"] = self.depth
        return common

    def to_criteria(self) -> dict[str, Any]:
        """주어진 정보를 그대로 합친 조건(진단 출력용)."""
        criteria: dict[str, Any] = {}
        if self.control_type is not None:
            criteria["control_type"] = self.control_type
        if self.name is not None:
            criteria["title"] = self.name
        if self.name_re is not None:
            criteria["title_re"] = self.name_re
        if self.automation_id is not None:
            criteria["auto_id"] = self.automation_id
        if self.class_name is not None:
            criteria["class_name"] = self.class_name
        criteria.update(self._common_criteria())
        return criteria

    def describe(self) -> str:
        parts = [f"{k}={v!r}" for k, v in self.to_criteria().items()]
        if self.automation_id and not self.automation_id_stable:
            parts.append("automation_id=<불안정: 탐색에 사용 안 함>")
        return f"[{self.scope}] " + (", ".join(parts) if parts else "<빈 조건>")


@dataclass(frozen=True)
class LocatorSet:
    """같은 요소를 가리키는 후보 로케이터 묶음.

    제품 버전에 따라 요소 구조 자체가 다른 경우(예: List vs ComboBox)에만
    candidates 를 여러 개 둔다. 같은 요소의 AutomationId/Name 조합은
    candidates 가 아니라 한 항목에 모두 적고 fallback_chain 에 맡긴다.
    """

    key: str
    candidates: tuple[Locator, ...]

    def __iter__(self) -> Iterator[Locator]:
        return iter(self.candidates)

    def __len__(self) -> int:
        return len(self.candidates)

    def format(self, **params: Any) -> "LocatorSet":
        return LocatorSet(self.key, tuple(c.format(**params) for c in self.candidates))

    def steps(self) -> list[SearchStep]:
        """모든 후보의 탐색 단계를 순서대로 펼친 목록."""
        steps: list[SearchStep] = []
        for candidate in self.candidates:
            steps.extend(candidate.fallback_chain())
        return _dedupe(steps)

    def describe(self) -> str:
        return f"{self.key} (" + " | ".join(c.describe() for c in self.candidates) + ")"


class LocatorRepository:
    """YAML 로케이터 파일을 점 표기 키로 조회한다."""

    def __init__(self, data: Mapping[str, Any], source: str = "<memory>"):
        self._data = data
        self._source = source
        self._cache: dict[str, LocatorSet] = {}

    @classmethod
    def from_file(cls, path: str | Path) -> "LocatorRepository":
        file_path = Path(path)
        if not file_path.exists():
            raise ConfigError(f"로케이터 파일이 없습니다: {file_path}")
        with file_path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if not isinstance(data, Mapping):
            raise ConfigError(f"로케이터 파일 최상위는 매핑이어야 합니다: {file_path}")
        return cls(data, source=str(file_path))

    @property
    def source(self) -> str:
        return self._source

    def get(self, key: str, **params: Any) -> LocatorSet:
        """`"explorer.file_item"` 형태의 키로 LocatorSet 을 얻는다."""
        if key not in self._cache:
            self._cache[key] = self._build(key)
        return self._cache[key].format(**params)

    def has(self, key: str) -> bool:
        try:
            self.get(key)
            return True
        except ConfigError:
            return False

    def keys(self, prefix: str = "") -> list[str]:
        """정의된 로케이터 키 목록(진단/문서화용)."""
        found: list[str] = []

        def walk(node: Any, path: str) -> None:
            if not isinstance(node, Mapping):
                return
            if "candidates" in node or (set(node) & _ALLOWED_KEYS):
                found.append(path)
                return
            for name, child in node.items():
                walk(child, f"{path}.{name}" if path else str(name))

        walk(self._data, "")
        return sorted(k for k in found if k.startswith(prefix))

    def _build(self, key: str) -> LocatorSet:
        node: Any = self._data
        for part in key.split("."):
            if not isinstance(node, Mapping) or part not in node:
                raise ConfigError(f"로케이터 키를 찾을 수 없습니다: {key!r} ({self._source})")
            node = node[part]

        if isinstance(node, Mapping) and "candidates" in node:
            raw_candidates = node["candidates"]
            if not isinstance(raw_candidates, list) or not raw_candidates:
                raise ConfigError(f"로케이터 '{key}' 의 candidates 는 비어 있지 않은 리스트여야 합니다.")
            scope_default = node.get("scope")
            candidates = []
            for index, item in enumerate(raw_candidates):
                if not isinstance(item, Mapping):
                    raise ConfigError(f"로케이터 '{key}.candidates[{index}]' 는 매핑이어야 합니다.")
                merged = dict(item)
                if scope_default and "scope" not in merged:
                    merged["scope"] = scope_default
                candidates.append(Locator.from_mapping(merged, path=f"{key}.candidates[{index}]"))
            return LocatorSet(key, tuple(candidates))

        if isinstance(node, Mapping):
            return LocatorSet(key, (Locator.from_mapping(node, path=key),))

        raise ConfigError(f"로케이터 '{key}' 는 매핑이어야 합니다(현재: {type(node).__name__}).")


def _dedupe(steps: list[SearchStep]) -> list[SearchStep]:
    seen: set[tuple] = set()
    result: list[SearchStep] = []
    for step in steps:
        identity = step._identity()
        if identity in seen:
            continue
        seen.add(identity)
        result.append(step)
    return result


def _opt_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _opt_int(value: Any, path: str, field_name: str) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"로케이터 '{path}' 의 {field_name} 는 정수여야 합니다: {value!r}") from exc
