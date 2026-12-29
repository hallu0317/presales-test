"""도입 모듈 - 모듈 하나가 config/presales/modules 의 파일 하나다. 모듈을 늘릴 때 코드는 고치지 않는다."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parents[3] / "config" / "presales" / "modules"
AUTOMATION = {"auto": "자동", "semi": "반자동", "manual": "수동"}
_TEST_KEYS = ("id", "category", "tag", "name", "description", "criteria", "result_text", "automation", "required", "checks")


class CatalogError(ValueError):
    pass


@dataclass
class Module:
    id: str
    name: str
    order: int
    description: str = ""
    always: bool = False
    policies: list[dict] = field(default_factory=list)
    tests: list[dict] = field(default_factory=list)


@dataclass
class Catalog:
    modules: list[Module]

    def normalize(self, ids: list[str]) -> list[str]:
        """고른 모듈을 정해진 순서로. 늘 포함하는 모듈은 빠져 있어도 넣는다."""
        unknown = set(ids) - {m.id for m in self.modules}
        if unknown:
            raise CatalogError(f"모르는 모듈: {', '.join(sorted(unknown))}")
        return [m.id for m in self.modules if m.always or m.id in ids]

    def items_for(self, ids: list[str]) -> list[dict]:
        chosen = self.normalize(ids)
        return [{**copy.deepcopy(t), "module": m.id} for m in self.modules if m.id in chosen for t in m.tests]


def load(folder: Path = MODULE_DIR) -> Catalog:
    modules, seen = [], {}
    for path in sorted(folder.glob("*.json")):
        try:
            m = Module(**json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError) as exc:
            raise CatalogError(f"{path.name}: 읽을 수 없어요 ({exc})") from exc
        for t in m.tests:
            lack = [k for k in _TEST_KEYS if k not in t]
            if lack or not t.get("checks") or t["automation"] not in AUTOMATION:
                raise CatalogError(f"{path.name}: {t.get('id')} 항목이 잘못됐어요 {lack}")
            if t["id"] in seen:
                raise CatalogError(f"{path.name}: {t['id']} 가 {seen[t['id']]} 에도 있어요")
            seen[t["id"]] = path.name
        modules.append(m)
    return Catalog(sorted(modules, key=lambda m: (m.order, m.id)))
