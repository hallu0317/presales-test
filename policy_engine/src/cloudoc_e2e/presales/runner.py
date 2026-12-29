"""자동 테스트 실행과 결과 합치기.

실행은 결과를 폴더 하나(result.json 과 캡처)에 항목마다 남기고, 도구가 그 폴더를 프로젝트에 합친다.
다른 PC 에서 돌린 결과(zip)도 같은 방법으로 합친다. 중간에 끊겨도 그때까지의 결과는 남는다.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import threading
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import urlparse

from . import accounts, area, policy_apply, policy_status, policy_template
from .project import Project, ProjectError, _write_json, now
from .scenarios import AUTO, Ctx

RUNS = "runs"
STOP = "stop"
RESULT = "result.json"
NOTE = "시험 계정에는 원본 정책에 자동 테스트용 python 허용 1개를 더한 복사본을 적용함"   # 결과서에 적는다
MAX_ZIP = 200 * 1024 * 1024   # 푼 크기


class RunError(ValueError):
    pass


def plan_of(p: Project, only: list[str] | None = None) -> dict:
    """실행할 것. 다른 PC 로 옮길 수 있게 프로젝트 없이도 돌 만큼만 담는다. 비밀번호는 없다."""
    login = str(p.info.get("applicant_id") or "")
    rec = policy_apply.load(p.folder, p.info["server_url"], login)
    ready = [k for k, v in rec["policies"].items() if rec["finished"] and v["state"] in ("reused", "made", "kept")]
    ids = [it["id"] for it in p.active() if it["id"] in AUTO and (not only or it["id"] in only)]
    if not ids:
        raise ProjectError("자동으로 돌릴 수 있는 테스트가 없어요")
    ids.sort(key=lambda i: AUTO[i].last)   # 저장 차단, 캡처 금지, 인쇄 순으로 맨 뒤
    return {"project": p.folder.name, "server_url": p.info["server_url"], "login": login, "name": accounts.LABELS["user_a"], "area": area.load(p.folder), "applied": ready,
            "disklock": rec["policies"].get("local_save", {}).get("name", "") if "local_save" in ready else "", "printers": policy_status.pdf_printer(p.folder, p.info["server_url"]),
            "items": [{"id": i, "name": p.item(i)["name"]} for i in ids]}


class Store:
    """결과 폴더. 저장이 막히면 문서함에 대신 남긴다."""

    def __init__(self, out: Path, spare: Path | None, say: Callable[[str], None]):
        self.out, self.spare, self.say, self.images, self.moved = out, spare, say, {}, False

    def _write(self, folder: Path, data: dict) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for name, body in self.images.items():
            if not (folder / name).is_file() or (folder / name).stat().st_size != len(body):
                (folder / name).write_bytes(body)
        _write_json(folder / RESULT, data)

    def save(self, data: dict) -> None:
        if not self.moved:
            try:
                return self._write(self.out, data)
            except OSError as exc:
                if self.spare is None:
                    raise
                self.moved = True
                self.say(f"결과 폴더에 저장하지 못해 문서함에 남깁니다: {self.spare} ({exc})")
        self._write(self.spare, data)


def ready(pc: Any, plan: dict, say: Callable[[str], None] = lambda _t: None, personal: bool = True) -> dict:
    """시작하기 전에 확인한다 → PC 상태. 안 되면 RunError. personal = 개인문서함이 보여야 로그인한 것으로 본다."""
    import socket

    url = plan["server_url"]
    f, host = pc.facts(), urlparse(url if "://" in url else "http://" + url).hostname or ""   # 주소만 적은 프로젝트도 있다
    if not f["version"]:
        raise RunError("이 PC에 ClouDoc이 설치돼 있지 않아요")
    if not f["running"] or (personal and not f["personal"]):
        raise RunError(f"ClouDoc에 로그인돼 있지 않아요. {plan['login'] or '신청자'} 계정으로 로그인한 뒤 다시 눌러 주세요")

    def ip(name: str) -> str:
        try:
            return socket.gethostbyname(name)
        except OSError:
            return name
    # 실제 연결이 보이면 그것으로만 판단한다. 가만히 있는 에이전트는 연결이 없어 저장된 서버를 본다
    seen, saved = f["servers"], f.get("saved_server", "")
    if ip(host) not in (seen or [ip(saved)]):
        raise RunError(f"이 PC의 ClouDoc이 {host}에 연결돼 있지 않아요(지금: {', '.join(seen) or '보이는 연결 없음, 저장된 서버 ' + (saved or '없음')})")
    if not seen:
        say(f"지금 보이는 연결이 없어 저장된 서버({saved})로 확인했어요")
    if f.get("saved_login") and plan["login"] and f["saved_login"].lower() != plan["login"].lower():
        say(f"확인 필요: ClouDoc에 저장된 계정은 {f['saved_login']}인데 이 테스트는 {plan['login']}용이에요")
    return f


def why_blocked(plan: dict) -> str:
    """시험 폴더에 못 쓸 때 볼 것. 폴더 권한과 python 차단은 오류가 같아서 둘 다 알린다."""
    used, copy = plan.get("disklock", ""), policy_template.TEST_COPY
    first = "1_folder.bat으로 폴더관리자를 지정했는지 확인해 주세요. "
    if used and used != copy:
        return first + f"지정했다면 정책이 python.exe를 막은 거예요: 신청자에게 python 허용이 없는 '{used}'이 적용돼 있으니 '{copy}'을 서버에 넣고 정책을 다시 적용해 주세요"
    return first + ("지정했다면 정책이 python.exe를 막은 거예요: 관리자 화면의 PC 보안 모듈 관리 > DiskLock > 로컬저장금지 > 애플리케이션 카테고리 자동등록에서 [자동등록 실행]을 누르고, "
                    "ClouDoc에서 정책을 새로고침한 뒤 다시 실행해 주세요")


def _within(fn: Callable[[], None], seconds: float, late: Callable[[], None]) -> tuple[bool, str]:
    """(끝났나, 오류). 시간이 넘으면 late 로 풀어 보고 조금 더 기다린다. Word 와 탐색기를 다루려면 스레드마다 COM 을 켜야 한다."""
    box = {"error": ""}

    def work() -> None:
        import pythoncom

        pythoncom.CoInitialize()
        try:
            fn()
        except Exception as exc:   # noqa: BLE001 - 한 항목이 안 돼도 다음 항목은 돈다
            box["error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())}"[:200]
        finally:
            pythoncom.CoUninitialize()
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(seconds)
    if th.is_alive():
        late()
        th.join(20)
        box["error"] = f"{seconds:g}초 안에 끝나지 않음"
    return not th.is_alive(), box["error"]


def run(plan: dict, pc: Any, out: Path, local_root: Path, say: Callable[[str], None], stop: Callable[[], bool] = lambda: False) -> dict:
    say("ClouDoc 로그인과 서버 연결을 확인하고 있어요")
    facts = ready(pc, plan, say)
    try:
        root = area.place(facts["drives"], plan["area"])
    except area.AreaError as exc:
        raise RunError(str(exc)) from None
    say(f"시험 폴더: {root}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    work, local = root / stamp, local_root / stamp
    data: dict[str, Any] = {"schema": 1, "server_url": plan["server_url"], "login": plan["login"], "project": plan["project"], "run": out.name, "started": now(),
                            "finished": "", "stopped": "", "agent": facts["version"], "disklock": plan.get("disklock", ""), "items": {}}
    store = Store(out, root / "결과" / stamp, say)
    try:
        for folder, what in ((work, "부서문서함의 시험 폴더"), (local, "PC의 시험 폴더")):
            try:
                folder.mkdir(parents=True)
                (folder / "확인.txt").write_text("ok", encoding="utf-8")
                (folder / "확인.txt").unlink()
            except OSError as exc:
                raise RunError(f"{what}에 파일을 만들 수 없어요({exc.strerror or exc}). {why_blocked(plan)}") from exc
        store.save(data)
        if why := pc.refresh():
            say("정책 새로고침을 누르지 못했어요. 지금 걸려 있는 정책으로 테스트합니다: " + why)
        for n, it in enumerate(plan["items"], 1):
            if stop():
                data["stopped"] = "사용자가 멈춤"
                break
            say(f"{n}/{len(plan['items'])} {it['name']} (길면 {AUTO[it['id']].seconds / 60:.0f}분)")
            if not _item(it["id"], plan, pc, facts, work, local, store, data):
                data["stopped"] = f"{it['name']}이 끝나지 않아 멈춤"
                break
        data["finished"] = now()
        store.save(data)
    finally:
        left = [str(d) for d in (work, local) if not _remove(d)]
        if left:
            say("지우지 못한 시험 폴더: " + ", ".join(left))
    return {**data, "saved_to": str(store.spare if store.moved else out)}


def _item(item_id: str, plan: dict, pc: Any, facts: dict, work: Path, local: Path, store: Store, data: dict) -> bool:
    """한 항목을 돌려 남긴다 → 다음으로 가도 되는가."""
    s = AUTO[item_id]
    mine = [d / item_id for d in (work, local)]
    for d in mine:
        d.mkdir()
    c = Ctx(pc, facts, *mine, applied=not s.policy or s.policy in plan["applied"], printers=plan.get("printers"))
    before = pc.office_now()
    seen: list[Any] = []

    def late() -> None:
        try:
            seen.extend(pc.stuck())
        finally:
            pc.close_office(before)   # 멈춘 Word 를 끝내면 기다리던 일도 풀린다
    done, error = _within(lambda: s.fn(c), s.seconds, late)
    if seen and seen[0]:
        error += f" (떠 있던 창: {seen[0]})"
        c.shot(seen[1], "시간이 넘었을 때 떠 있던 창")
    captures = []
    for n, (image, caption) in enumerate(list(c.shots), 1):
        buf, name = io.BytesIO(), f"{item_id}_{n}.png"
        image.save(buf, "PNG")
        store.images[name] = buf.getvalue()
        captures.append({"file": name, "caption": caption})
    data["items"][item_id] = {"at": now(), "error": error, "human": c.human or s.human, "captures": captures,
                              "checks": {k: {"value": v, "text": t} for k, (v, t) in dict(c.checks).items()}}
    store.save(data)
    return done


def _remove(folder: Path) -> bool:
    """이번 실행이 만든 폴더만 지운다."""
    from .pc_ops import until

    def go() -> bool:
        shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()
    return bool(until(go, 8, "시험 폴더 정리", 0.6))


# --------------------------------------------------------------------------
# 합치기
# --------------------------------------------------------------------------
def merge(p: Project, folder: Path) -> dict:
    """실행 결과를 프로젝트에 넣는다. 사람이 넣은 캡처, 도구가 보지 않은 확인 항목, 사람이 쓴 사유는 그대로 둔다."""
    try:
        data = json.loads((folder / RESULT).read_text(encoding="utf-8"))
        items = data["items"]
        if data["server_url"] != p.info["server_url"] or data["project"] != p.folder.name:
            raise ProjectError(f"다른 프로젝트의 결과예요: {data['project']} ({data['server_url']})")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, ProjectError):
            raise
        raise ProjectError("실행 결과를 읽을 수 없어요") from None
    known, done, skipped = {it["id"]: it for it in p.active()}, 0, []
    for item_id, got in items.items():
        if item_id not in known:
            skipped.append(item_id)
            continue
        r, ids = p.result(item_id), [c["id"] for c in known[item_id]["checks"]]
        seen = {k: v for k, v in got["checks"].items() if k in ids}
        was = r.get("auto") or {}
        checks = {k: v for k, v in r["checks"].items() if was.get("checks", {}).get(k, {}).get("value") != v}   # 지난 자동 값은 버리고 사람이 넣거나 고친 값은 둔다
        checks.update({k: v["value"] for k, v in seen.items()})
        why = [v["text"] for v in seen.values() if v["value"] != "pass"]
        if got["error"]:
            why.append("자동 실행이 끝나지 않음: " + got["error"])
            for k in ids:
                checks.setdefault(k, "nt")
        left = [c["text"] for c in known[item_id]["checks"] if c["id"] not in checks]
        if left:
            why.append("사람이 확인할 항목: " + (got.get("human") or ", ".join(left)))
        reason = " / ".join(why)[:500]
        if r["reason"] and r["reason"] != was.get("reason"):
            keep = r["reason"]
        else:
            keep = reason
        p.set_result(item_id, checks=checks, actual=r["actual"], reason=keep, tested_on=str(got["at"])[:10])
        r["note"] = NOTE if item_id == "UNIT-TEST-010" and data.get("disklock") == policy_template.TEST_COPY else ""
        p.set_captures(item_id, [c for c in r["captures"] if not c.get("run")])   # 지난 자동 캡처는 .trash 로
        for cap in got["captures"]:
            name = PurePosixPath(str(cap["file"])).name
            if (folder / name).is_file():
                p.add_capture(item_id, (folder / name).read_bytes(), str(cap["caption"])[:80])["run"] = data["run"]
        p.result(item_id)["auto"] = {"run": data["run"], "at": got["at"], "reason": reason, "checks": seen}
        done += 1
    p.save()
    return {"run": data["run"], "count": done, "stopped": data["stopped"], "skipped": skipped}


def unpack(p: Project, raw: bytes) -> Path:
    """다른 PC 에서 가져온 zip 을 runs 에 푼다. result.json 과 PNG 만, 폴더 없이."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = {PurePosixPath(i.filename.replace("\\", "/")).name: i for i in z.infolist() if not i.is_dir()}
    except zipfile.BadZipFile:
        raise ProjectError("결과 zip 파일이 아니에요") from None
    good = {n: i for n, i in names.items() if n == RESULT or re.fullmatch(r"[A-Z0-9-]+_\d+\.png", n)}
    if RESULT not in good or sum(i.file_size for i in good.values()) > MAX_ZIP:
        raise ProjectError("자동 테스트 결과 zip이 아니에요")
    folder = p.folder / RUNS / f"{datetime.now():%Y%m%d_%H%M%S_%f}_가져옴"
    folder.mkdir(parents=True)
    for n, i in good.items():
        (folder / n).write_bytes(z.read(i))
    return folder


def pack(folder: Path, target: Path) -> Path:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.iterdir()):
            if f.name == RESULT or f.suffix == ".png":
                z.write(f, f.name)
    return target
