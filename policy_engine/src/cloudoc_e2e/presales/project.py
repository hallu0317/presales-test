"""고객사 프로젝트 저장 - 저장소 밖 폴더 하나가 프로젝트 하나다(cloudoc-test-automation 의 저장 방식을 옮겨 고침).

  <프로젝트>/project.json       기본 정보, 고른 모듈, 테스트 항목, 결과
  <프로젝트>/captures/<ID>/     항목별 캡처(저장하는 순간 테스트 번호와 이어진다)
  <프로젝트>/report/            만든 결과서
  <프로젝트>/.backup/ .trash/   자동 백업, 뺀 캡처

- 다 쓴 뒤에 바꿔치기해서 저장 중 꺼져도 반쪽 파일이 남지 않는다. 읽을 수 없으면 가장 최근 백업으로 연다.
- 모듈을 빼도 결과와 캡처는 남겨 두고 숨기기만 한다. 다시 고르면 그대로 돌아온다.
- 비밀번호는 저장하지 않는다. 정해 둔 칸만 받는다.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .catalog import Catalog
from .verdict import CHECK_VALUES, judge, summary

SCHEMA = 1
BACKUP_EVERY = 300   # 초
BACKUP_KEEP = 30
MAX_IMAGE = 30 * 1024 * 1024
_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "BMP": ".bmp", "GIF": ".gif"}

#: 기본 정보 칸: 이름 → (화면 글자, 꼭 필요한가)
INFO = {
    "customer": ("고객사명", True), "project": ("프로젝트명", True),
    "server_url": ("ClouDoc 서버 주소", True), "server_kind": ("서버 구분", True),
    "environment": ("테스트 환경", False), "place": ("시험장소", False),
    "date_from": ("시험 시작일", True), "date_to": ("시험 종료일", False),
    "tester": ("시험담당", True), "reviewer": ("확인자", False),
    "applicant_id": ("신청자 계정", False), "approver_id": ("승인권자 계정", False), "admin_id": ("관리자 계정", False),
    "note": ("비고", False),
}
SERVER_KIND = {"test": "테스트 서버", "production": "운영 서버"}


class ProjectError(ValueError):
    """화면에 그대로 보여 줄 수 있는 문구."""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def default_root() -> Path:
    return Path(os.environ.get("CLOUDOC_PRESALES_ROOT") or Path.home() / "Documents" / "ClouDoc_프로젝트")


def safe_name(text: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", text or "").strip(" .")[:60].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", text):
        text = "_" + text
    return text or "프로젝트"


def _date(value: str, label: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ProjectError(f"{label}은 2026-12-28 같은 날짜로 넣어 주세요") from exc


def check_info(raw: dict) -> dict:
    info = {k: str(raw.get(k) or "").strip() for k in INFO}
    lack = [label for k, (label, need) in INFO.items() if need and not info[k]]
    if lack:
        raise ProjectError(f"비어 있는 칸: {', '.join(lack)}")
    if info["server_kind"] not in SERVER_KIND:
        raise ProjectError("서버 구분은 테스트 서버나 운영 서버 중에서 골라 주세요")
    info["date_from"] = _date(info["date_from"], "시험 시작일")
    info["date_to"] = _date(info["date_to"], "시험 종료일") if info["date_to"] else info["date_from"]
    if info["date_to"] < info["date_from"]:
        raise ProjectError("시험 종료일이 시작일보다 빨라요")
    return info


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@dataclass
class Project:
    folder: Path
    info: dict = field(default_factory=dict)
    modules: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)      # 뺀 선택 테스트
    items: list[dict] = field(default_factory=list)        # 한 번이라도 고른 모듈의 항목(그때 문구 그대로)
    results: dict[str, dict] = field(default_factory=dict)
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    recovered_from: str = ""

    @property
    def path(self) -> Path:
        return self.folder / "project.json"

    @property
    def report_dir(self) -> Path:
        return self.folder / "report"

    # --- 항목 ---
    def selected(self) -> list[dict]:
        """고른 모듈의 항목 전부(뺀 선택 테스트 포함)."""
        return [it for it in self.items if it["module"] in self.modules]

    def active(self) -> list[dict]:
        """실제로 테스트하고 결과서에 넣는 항목."""
        return [it for it in self.selected() if it["id"] not in self.excluded]

    def item(self, item_id: str) -> dict:
        for it in self.selected():
            if it["id"] == item_id:
                return it
        raise ProjectError(f"이 프로젝트에 없는 테스트예요: {item_id}")

    def result(self, item_id: str) -> dict:
        return self.results.setdefault(item_id, {"checks": {}, "actual": "", "reason": "", "tested_on": "", "judged_by": "",
                                                 "updated_at": "", "captures": []})

    def summary(self) -> dict[str, int]:
        return summary(self.active(), self.results)

    def set_modules(self, catalog: Catalog, ids: list[str], excluded: list[str] | None = None) -> None:
        self.modules = catalog.normalize(ids)
        known = {it["id"] for it in self.items}
        self.items += [it for it in catalog.items_for(self.modules) if it["id"] not in known]
        order = {it["id"]: n for n, it in enumerate(catalog.items_for([m.id for m in catalog.modules]))}
        self.items.sort(key=lambda it: order.get(it["id"], len(order)))
        by_id = {it["id"]: it for it in self.selected()}
        excluded = self.excluded if excluded is None else excluded
        need = [i for i in excluded if i in by_id and by_id[i]["required"]]
        if need:
            raise ProjectError(f"필수 테스트는 뺄 수 없어요: {', '.join(need)}")
        self.excluded = sorted(set(excluded))

    def set_result(self, item_id: str, *, checks: dict, actual: str = "", reason: str = "", tested_on: str = "") -> dict:
        it = self.item(item_id)
        ids = {c["id"] for c in it["checks"]}
        clean = {k: v for k, v in checks.items() if v}
        if set(clean) - ids or any(v not in CHECK_VALUES for v in clean.values()):
            raise ProjectError("확인 항목의 값이 잘못됐어요")
        for text, limit, label in ((actual, 40, "시험 결과"), (reason, 500, "사유")):
            if len(text.strip()) > limit:
                raise ProjectError(f"{label}는 {limit}자까지 넣을 수 있어요")
        r = self.result(item_id)
        if clean != r["checks"]:   # 판정이 바뀐 때만 누가 했는지 새로 적는다
            r["judged_by"] = self.info.get("tester", "") if clean else ""
            if clean and not tested_on:
                tested_on = date.today().isoformat()
        r.update(checks=clean, actual=actual.strip(), reason=reason.strip(), updated_at=now(),
                 tested_on=_date(tested_on, "시험일") if tested_on else "")
        if judge(it, r) == "pass" and r["reason"] == (r.get("auto") or {}).get("reason"):
            r["reason"] = ""   # 남은 확인을 사람이 마치면 자동으로 적힌 사유는 뺀다
        return r

    # --- 캡처 ---
    def capture_dir(self, item_id: str) -> Path:
        return self.folder / "captures" / safe_name(item_id)

    def capture_path(self, item_id: str, name: str) -> Path:
        self.item(item_id)
        if name not in {c["file"] for c in self.result(item_id)["captures"]}:
            raise ProjectError("없는 캡처예요")
        return self.capture_dir(item_id) / name

    def add_capture(self, item_id: str, data: bytes, caption: str = "", group: str = "") -> dict:
        from PIL import Image, ImageOps

        self.item(item_id)
        if len(data) > MAX_IMAGE:
            raise ProjectError("그림이 너무 커요(30MB까지)")
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                ext, size = _FORMATS.get(im.format or ""), im.size
                if im.getexif().get(0x0112, 1) != 1:   # 휴대폰 사진은 돌려서 저장 - PPT 는 회전 정보를 안 본다
                    turned, buf = ImageOps.exif_transpose(im), io.BytesIO()
                    turned.save(buf, im.format, quality=95)
                    data, size = buf.getvalue(), turned.size
        except Exception as exc:
            raise ProjectError("그림 파일로 읽을 수 없어요. PNG나 JPG로 넣어 주세요") from exc
        if not ext:
            raise ProjectError("PNG, JPG, BMP, GIF만 넣을 수 있어요")
        folder = self.capture_dir(item_id)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{safe_name(item_id)}_{datetime.now():%Y%m%d_%H%M%S_%f}{ext}"
        (folder / name).write_bytes(data)
        cap = {"file": name, "caption": caption.strip(), "group": group.strip(), "width": size[0], "height": size[1], "created": now()}
        self.result(item_id)["captures"].append(cap)
        return cap

    def set_captures(self, item_id: str, rows: list[dict]) -> None:
        """설명·구분·순서를 바꾼다. 목록에서 빠진 캡처는 지우지 않고 .trash 로 옮긴다."""
        self.item(item_id)
        r = self.result(item_id)
        old = {c["file"]: c for c in r["captures"]}
        names = [str(x.get("file")) for x in rows]
        if set(names) - set(old) or len(set(names)) != len(names):
            raise ProjectError("캡처 목록이 바뀌었어요. 화면을 새로고침해 주세요")
        for name in set(old) - set(names):
            src = self.capture_dir(item_id) / name
            if src.exists():
                trash = self.folder / ".trash" / safe_name(item_id)
                trash.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(trash / name))
        if any(len(str(x.get(k) or "")) > 80 for x in rows for k in ("caption", "group")):
            raise ProjectError("캡처 설명과 구분은 80자까지 넣을 수 있어요")
        r["captures"] = [{**old[str(x["file"])], "caption": str(x.get("caption") or "").strip(), "group": str(x.get("group") or "").strip()}
                         for x in rows]

    # --- 저장 ---
    def to_dict(self) -> dict:
        return {"schema": SCHEMA, "info": self.info, "modules": self.modules, "excluded": self.excluded, "items": self.items,
                "results": self.results, "created_at": self.created_at, "updated_at": self.updated_at}

    def save(self) -> None:
        self.updated_at = now()
        self._backup()
        _write_json(self.path, self.to_dict())

    def _backup(self) -> None:
        folder = self.folder / ".backup"
        olds = sorted(folder.glob("project_*.json"))
        if not self.path.exists() or (olds and time.time() - olds[-1].stat().st_mtime < BACKUP_EVERY):
            return
        try:
            json.loads(self.path.read_text(encoding="utf-8"))   # 깨진 파일이 좋은 백업을 밀어내지 않게
        except ValueError:
            return
        folder.mkdir(exist_ok=True)
        shutil.copyfile(self.path, folder / f"project_{datetime.now():%Y%m%d_%H%M%S}.json")
        for p in olds[:-(BACKUP_KEEP - 1)]:
            p.unlink(missing_ok=True)

    @classmethod
    def load(cls, folder: Path) -> "Project":
        path = folder / "project.json"
        for p in [path, *sorted((folder / ".backup").glob("project_*.json"), reverse=True)]:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                proj = cls(folder=folder, **{k: d[k] for k in ("info", "modules", "excluded", "items", "results", "created_at", "updated_at")})
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if d.get("schema", 0) > SCHEMA:
                raise ProjectError("더 새로운 버전에서 저장한 프로젝트예요. 도구를 업데이트해 주세요")
            if p != path:
                proj.recovered_from = p.name
                if path.exists():
                    path.replace(folder / f"project_깨짐_{datetime.now():%Y%m%d_%H%M%S}.json")
                _write_json(path, proj.to_dict())
            return proj
        raise ProjectError(f"프로젝트를 읽을 수 없고 백업도 없어요: {folder.name}")


class Repository:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or default_root())

    def _folder(self, project_id: str) -> Path:
        # 이름 하나만 받는다 - 경로를 섞어 프로젝트 폴더 밖을 열지 못하게
        if not project_id or safe_name(project_id) != project_id or not (self.root / project_id).is_dir():
            raise ProjectError("없는 프로젝트예요")
        return self.root / project_id

    def open(self, project_id: str) -> Project:
        return Project.load(self._folder(project_id))

    def list(self) -> list[dict]:
        out = []
        for d in self.root.iterdir() if self.root.is_dir() else ():
            if not d.is_dir() or not ((d / "project.json").exists() or (d / ".backup").is_dir()):
                continue
            try:
                p = Project.load(d)
                out.append({"id": d.name, **{k: p.info.get(k, "") for k in ("customer", "project", "server_url", "server_kind")},
                            "summary": p.summary(), "updated_at": p.updated_at})
            except ProjectError as exc:
                out.append({"id": d.name, "customer": d.name, "project": "", "error": str(exc), "updated_at": ""})
        return sorted(out, key=lambda x: x["updated_at"], reverse=True)

    def create(self, catalog: Catalog, info: dict, modules: list[str]) -> Project:
        info = check_info(info)
        base = safe_name(f"{safe_name(info['customer'])}_{safe_name(info['project'])}")
        folder, n = self.root / base, 2
        while folder.exists():
            folder, n = self.root / f"{base}_{n}", n + 1
        p = Project(folder=folder, info=info)
        p.set_modules(catalog, modules)
        folder.mkdir(parents=True)
        p.save()
        return p
