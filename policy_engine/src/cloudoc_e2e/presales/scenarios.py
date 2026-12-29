"""항목별 자동 테스트. 정책은 바꾸지 않고, 지금 걸린 정책대로 되는지만 본다.

'차단됨'은 같은 자리에서 되는 일을 함께 확인했을 때만 정상이다. 다른 까닭으로 안 된 것을 차단으로 세지 않기 위해서다.
자동으로 못 본 확인 항목은 비워 둔다. 비어 있으면 그 테스트는 정상이 되지 않는다.
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from . import pdf_view
from .pc_ops import BLOCK_WORDS, make_docx, retry, until

AUTO: dict[str, "Scenario"] = {}
MARK = "CLOUDOC-AUTOTEST"


class Scenario:
    def __init__(self, fn: Callable[["Ctx"], None], policy: str, last: int, seconds: float, human: str):
        self.fn, self.policy, self.last, self.seconds, self.human = fn, policy, last, seconds, human


def auto(item_id: str, policy: str = "", last: int = 0, seconds: float = 180, human: str = ""):
    """policy = 이 테스트가 기대하는 정책. last = 큰 것일수록 뒤에(다른 테스트에 영향을 주거나 멈출 수 있는 것). human = 사람이 마저 볼 것."""
    def deco(fn: Callable[["Ctx"], None]) -> Callable[["Ctx"], None]:
        AUTO[item_id] = Scenario(fn, policy, last, seconds, human)
        return fn
    return deco


class Ctx:
    """시나리오 하나가 쓰는 것. work = 문서함의 시험 폴더, local = C: 의 시험 폴더."""

    def __init__(self, pc: Any, facts: dict, work: Path, local: Path, applied: bool, printers: dict | None = None):
        self.pc, self.facts, self.work, self.local, self.applied = pc, facts, work, local, applied
        self.printers = printers   # 서버가 PDF 프린터를 어떻게 보는지 {registered, watermark_on}. 모르면 None
        self.human = ""
        self.checks: dict[str, tuple[str, str]] = {}
        self.shots: list[tuple[Any, str]] = []

    def put(self, check: str, value: str, text: str) -> None:
        self.checks[check] = (value, text)

    def ok(self, check: str, good: bool, text: str) -> None:
        self.put(check, "pass" if good else "fail", text)

    def shot(self, image: Any, caption: str) -> None:
        if image is not None:
            self.shots.append((image, caption))

    def folder(self, where: Path | str, caption: str) -> None:
        self.shot(self.pc.folder_shot(where), caption)

    def doc(self, name: str, text: str = "ClouDoc 자동 테스트 문서") -> Path:
        """C: 에 만들어 문서함으로 옮긴 시험 문서."""
        src = make_docx(self.local / name, f"{text}\n{MARK}")
        retry(lambda: shutil.copyfile(src, self.work / name))
        src.unlink()
        return self.work / name

    def blocked(self, check: str, what: str, tried: Any, control: bool, control_text: str) -> None:
        """막혀야 하는 일. 함께 한 일(control)이 안 됐으면 막힌 것인지 알 수 없다."""
        if tried.ok:
            if self.applied:
                self.put(check, "fail", f"{what}: 막히지 않음")
            else:
                self.put(check, "nt", f"{what}: 막히지 않음. 도구로 정책을 적용한 기록이 없어 판정하지 않음")
        elif control or tried.notice:
            self.put(check, "pass", f"{what}: 차단됨" + (f" ({tried.why})" if tried.why else ""))
        else:
            self.put(check, "nt", f"{what}: 안 됐지만 {control_text} 차단인지 알 수 없음" + (f" ({tried.why})" if tried.why else ""))


@auto("UNIT-TEST-001", human="웹페이지에서 내려받아 설치하는 과정")
def installed(c: Ctx) -> None:
    got = c.pc.shortcuts()
    both = all(any(s.startswith(k) for s in got) for k in ("바탕화면", "시작메뉴"))
    c.ok("c2", both, ", ".join(got) or "바로가기를 찾지 못함")
    c.folder("shell:AppsFolder", "설치된 앱 목록")


@auto("UNIT-TEST-003")
def login(c: Ctx) -> None:
    c.ok("c1", c.facts["running"], f"에이전트 {c.facts['version']} 로그인 상태")
    c.ok("c2", bool(c.facts["personal"]), "표시된 문서함: " + ", ".join(f"{k}({v})" for k, v in c.facts["drives"].items()))
    c.folder("shell:MyComputerFolder", "윈도우 탐색기의 문서함")


@auto("UNIT-TEST-004")
def upload(c: Ctx) -> None:
    src = c.local / "업로드 원본"
    src.mkdir()
    (src / "메모.txt").write_text("업로드 시험", encoding="utf-8")
    (src / "표.csv").write_text("항목,값\n시험,1\n", encoding="utf-8-sig")
    files = [src / "메모.txt", src / "표.csv", make_docx(src / "문서.docx", "업로드 시험 문서")]
    c.folder(src, "PC의 원본 파일")
    bad = []
    for f in files:
        t = c.pc.copy(f, c.work)
        if not t.ok or (c.work / f.name).read_bytes() != f.read_bytes():
            bad.append(f"{f.name} {t.why}".strip())
    c.folder(c.work, "문서함에 업로드된 파일")
    c.ok("c1", not bad, "업로드 실패: " + ", ".join(bad) if bad else f"{len(files)}개 업로드, 내용이 원본과 같음")


@auto("UNIT-TEST-005")
def office(c: Ctx) -> None:
    path, mark = c.doc("편집 시험.docx"), "편집 " + uuid.uuid4().hex[:6]
    with c.pc.word() as w:
        d = w.open(path)
        c.ok("c1", not d.ReadOnly, "읽기 전용으로 열림" if d.ReadOnly else "편집할 수 있게 열림")
        w.add(d, mark)
        t = w.save(d)
        c.shot(w.shot(d), "문서함의 문서를 편집하고 저장")
        s = w.save_as(d, c.work / "다른 이름으로 저장.docx")
    with c.pc.word() as w:   # 저장됐다는 표시가 아니라 다시 열어 내용으로 확인한다
        kept = mark in w.text(w.open(path))
        other = s.ok and mark in w.text(w.open(c.work / "다른 이름으로 저장.docx"))
    c.ok("c2", t.ok and kept, "다시 열어 편집 내용 확인" if kept else f"편집 내용이 저장되지 않음 {t.why}")
    c.ok("c3", other, "다른 이름으로 저장한 문서에서 내용 확인" if other else f"저장되지 않음 {s.why}")
    c.folder(c.work, "저장된 문서")


@auto("UNIT-TEST-006")
def explorer(c: Ctx) -> None:
    w, sub = c.work, c.work / "이동한 곳"

    def step(check: str, name: str, act: Callable[[], Any], seen: Callable[[], bool]) -> None:
        try:
            retry(act)
            good, why = bool(until(seen, 8, name)), "결과가 보이지 않음"
        except OSError as exc:
            good, why = False, str(exc)
        c.ok(check, good, f"{name} 됨" if good else f"{name} 안 됨: {why}"[:150])
    step("c2", "폴더 생성", lambda: (w / "새 폴더").mkdir(), lambda: (w / "새 폴더").is_dir())
    step("c3", "파일 생성", lambda: (w / "새 파일.txt").write_text(MARK, encoding="utf-8"), lambda: (w / "새 파일.txt").is_file())
    names = {p.name for p in w.iterdir()}
    c.ok("c1", {"새 폴더", "새 파일.txt"} <= names, "목록: " + ", ".join(sorted(names)))
    c.folder(w, "폴더와 파일 생성")

    def move() -> None:
        sub.mkdir(exist_ok=True)
        (w / "새 파일.txt").replace(sub / "새 파일.txt")
    step("c4", "이동", move, lambda: (sub / "새 파일.txt").is_file() and not (w / "새 파일.txt").exists())
    step("c5", "이름 변경", lambda: (sub / "새 파일.txt").rename(sub / "바꾼 이름.txt"), lambda: (sub / "바꾼 이름.txt").read_text(encoding="utf-8") == MARK)
    c.folder(sub, "이동하고 이름을 바꾼 파일")
    step("c6", "삭제", lambda: (sub / "바꾼 이름.txt").unlink(), lambda: not (sub / "바꾼 이름.txt").exists())
    c.folder(sub, "삭제한 뒤")


@auto("UNIT-TEST-010", "local_save", last=1)
def save_block(c: Ctx) -> None:
    a, b = c.doc("PC 저장 시도.docx"), c.doc("문서함 저장 시도.docx")
    with c.pc.word() as w:
        local = w.save_as(w.open(a), c.local / "PC에 저장.docx")
        c.shot(local.image, "PC에 저장할 때 뜬 안내")
        server = w.save_as(w.open(b), c.work / "문서함에 저장.docx")
    c.blocked("c1", "Word에서 PC에 저장", local, server.ok, "문서함 저장도 안 돼")
    c.ok("c2", server.ok, "Word에서 문서함에 저장됨" if server.ok else f"문서함에 저장되지 않음 {server.why}")
    c.folder(c.local, "PC 폴더")
    c.folder(c.work, "문서함 폴더")


@auto("UNIT-TEST-012", "explorer_copy", human="반출 받은 파일을 로컬디스크로 복사")
def download(c: Ctx) -> None:
    doc, src = c.doc("다운로드 시도.docx"), c.local / "원본"
    dst = c.local / "받는 곳"
    src.mkdir()
    dst.mkdir()
    (src / "PC 파일.txt").write_text("PC 안에서 복사", encoding="utf-8")
    same = c.pc.copy(src / "PC 파일.txt", dst)
    t = c.pc.copy(doc, dst)
    c.shot(t.image, "문서함에서 PC로 복사할 때 뜬 안내")
    c.folder(dst, "PC의 받는 폴더")
    c.blocked("c1", "문서함에서 PC로 복사", t, same.ok, "PC 안에서 복사도 안 돼")


@auto("UNIT-TEST-013", "clipboard")
def clipboard(c: Ctx) -> None:
    """등록하지 않은 앱끼리는 Word 를 쓰기 전에 먼저 본다. 차단 안내가 뜨면 닫아야 다음 붙여 넣기가 된다."""
    def word_text() -> str:
        return "보안문서-" + uuid.uuid4().hex[:8]
    first, plain = word_text(), "일반글자-" + uuid.uuid4().hex[:8]
    a, b = c.doc("클립보드 A.docx", first), c.doc("클립보드 B.docx", "붙여 넣을 문서")
    missed: list[bool] = []
    closed = None
    with c.pc.notices() as n:
        pad = c.pc.plain_app()
        try:
            c.pc.clipboard(plain)
            tries = [pad.paste(plain).get("pasted")]
            while not tries[-1] and len(tries) < 3:   # 붙여 넣기가 한 번씩 빠지는 일이 있다(11/05)
                tries.append(pad.paste(plain).get("pasted"))
            free, early = True if True in tries else False if False in tries else None, len(n.found)
            c.put("c3", {True: "pass", False: "fail" if early else "nt"}.get(free, "nt"),
                  {True: "등록하지 않은 앱끼리 붙여 넣어짐", False: "등록하지 않은 앱끼리 붙여 넣어지지 않음" + (f" ({n.found[0][0][:120]})" if early else "")}.get(free, "붙여 넣어 볼 Edge 창을 다루지 못함"))
            with c.pc.word() as w:
                da, db = w.open(a), w.open(b)
                w.copy(da)
                w.paste(db)
                inside = first in w.text(db)
                c.ok("c1", inside, "Word 문서끼리 붙여 넣어짐" if inside else "Word 문서끼리 붙여 넣어지지 않음")
                c.shot(w.shot(db), "보안 앱끼리 붙여 넣은 결과")

                def once() -> bool:
                    """앱을 켠 직후 몇 초는 붙는 것이 정상이라, 안내와 함께 막히거나 세 번 이어서 안 붙을 때까지 본다."""
                    text = word_text()
                    w.add(da, text)
                    w.copy(da)
                    if not until(lambda: text in c.pc.clipboard(), 2, "복사한 글자가 클립보드에"):
                        return False   # 복사가 안 된 것은 세지 않는다
                    got = pad.paste(text).get("pasted")
                    if got is not None:
                        missed.append(not got)
                    return got is False and (len(n.found) > early or len(missed) >= 3 and all(missed[-3:]))
                closed = until(once, 45, "Edge에 붙여 넣기 차단", 1.0) if free else None   # 견줄 것이 없으면 재지 않는다
                c.shot(pad.shot(), "Word에서 복사한 글자가 등록하지 않은 앱에 붙여 넣어지지 않은 화면" if closed else "등록하지 않은 앱에 붙여 넣은 결과")
        finally:
            pad.close()
    said = n.found[early:]
    if said:
        c.shot(said[0][1], "붙여 넣을 때 뜬 차단 안내")
    if closed:
        c.put("c2", "pass", "Word에서 복사한 글자가 Edge에 붙여 넣어지지 않음" + (f" ({' '.join(said[0][0].split())[:120]})" if said else ". 세 번 이어서 확인"))
    elif missed and not all(missed[-3:]):
        c.put("c2", "fail" if c.applied else "nt", "Word에서 복사한 글자가 Edge에 붙여 넣어짐" + ("" if c.applied else ". 도구로 정책을 적용한 기록이 없어 판정하지 않음"))
    else:
        c.put("c2", "nt", "Edge가 다른 글자도 받지 못해 차단인지 알 수 없음")


@auto("UNIT-TEST-015", "capture", last=1)
def capture_block(c: Ctx) -> None:
    from io import BytesIO

    from PIL import Image

    v = c.pc.view("word", 10, False, press=True)
    black = "black_at" in v
    c.shot(Image.open(BytesIO(v["image"])), "Word를 띄우고 캡처한 화면")
    if black:
        c.put("c1", "pass", "캡처한 그림에 Word 창이 나오지 않음(창에 캡처 금지가 걸려 있음)" if v.get("affinity") else "캡처한 Word 창이 검게 나옴")
    elif not v.get("foreground"):
        c.put("c1", "nt", "Word 창이 앞에 오지 않아 판정하지 못함")
    else:
        c.put("c1", "fail" if c.applied else "nt", "캡처한 Word 창이 그대로 보임" + ("" if c.applied else ". 도구로 정책을 적용한 기록이 없어 판정하지 않음"))
    key = v.get("prtsc") or {}
    said = [t for t in [*key.get("closed", []), *key.get("new_windows", [])] if any(word in t for word in BLOCK_WORDS)]
    if key.get("image"):
        c.shot(Image.open(BytesIO(key["image"])), "Print Screen을 누른 뒤 화면")
    if said:
        c.put("c2", "pass", " ".join(said[0].split())[:150])
    else:
        c.put("c2", "nt", "차단 안내 창을 읽지 못함. 캡처한 화면에서 확인 필요. 새로 뜬 창: " + (", ".join(key.get("new_windows", []))[:100] or "없음"))


PDF = "Microsoft Print to PDF"


def print_doc(c: Ctx, name: str) -> Any:
    path = c.doc(name + ".docx")
    with c.pc.word() as w:
        return w.print_pdf(w.open(path), c.work / (name + ".pdf"), c.local / (name + ".pdf"))


@auto("UNIT-TEST-014", last=2, seconds=180)
def watermark(c: Ctx) -> None:
    """프린터가 없어도 되게 Word 에서 PDF 로 인쇄해, 글이 없는 자리에 찍힌 것이 있는지 본다."""
    t = print_doc(c, "워터마크")
    if not t.data:
        c.shot(t.image, "Word에서 PDF로 인쇄할 때 뜬 창")
        c.put("c1", "nt", "Word에서 PDF로 인쇄하지 못해 확인하지 못함" + (f" ({t.why})" if t.why else ""))
        return
    img = c.pc.pdf_image(t.data)
    seen = pdf_view.watermark(img)
    c.shot(img, "Word에서 PDF로 인쇄한 결과")
    if seen:
        c.put("c1", "pass", "Word에서 PDF로 인쇄한 문서에 워터마크가 찍힘")
    elif seen is None:
        c.put("c1", "nt", "PDF에 시험 글도 보이지 않아 워터마크를 확인하지 못함")
    else:
        off = c.printers and c.printers["watermark_on"] is False
        c.put("c1", "nt", "Word에서 PDF로 인쇄한 문서에 워터마크가 보이지 않음. " + ("서버에서 PDF 프린터는 워터마크를 찍지 않게 되어 있음" if off else "워터마크 정책과 등록한 이미지를 확인해야 함"))


@auto("UNIT-TEST-016", "print_control", last=3, seconds=180, human="등록된 프린터와 등록하지 않은 프린터로 인쇄")
def print_block(c: Ctx) -> None:
    """PDF 프린터가 서버에 등록돼 있으면 허용을, 아니면 차단을 볼 수 있다."""
    t = print_doc(c, "인쇄 시도")
    listed = c.printers and c.printers["registered"]
    if t.data:
        c.shot(c.pc.pdf_image(t.data), f"{PDF}로 인쇄한 결과")
    else:
        c.shot(t.image, f"{PDF}로 인쇄할 때 뜬 창")
    if listed:
        c.human = "등록하지 않은 프린터로 인쇄"
        what = f"등록된 프린터({PDF})로 인쇄"
        if t.ok:
            c.put("c1", "pass", what + ": 인쇄됨")
        elif t.notice and c.applied:
            c.put("c1", "fail", f"{what}: 막힘 ({t.why})")
        else:
            c.put("c1", "nt", f"{what}: 인쇄되지 않았지만 까닭을 알 수 없음" + (f" ({t.why})" if t.why else ""))
    elif listed is None and t.ok:
        c.put("c2", "nt", f"{PDF}로 인쇄됨. 서버에 등록된 프린터인지 몰라 판정하지 않음")
    else:
        c.human = "등록된 프린터로 인쇄"
        c.blocked("c2", f"등록하지 않은 프린터({PDF})로 인쇄", t, False, "차단 안내가 보이지 않아")
