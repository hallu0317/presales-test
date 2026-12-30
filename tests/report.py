"""테스트 완료 보고서: 총 소요 시간과 카테고리별 성공/실패를 한 장으로 보여 주는 HTML.

단계와 캡처까지 보는 자세한 기록은 테스트마다 있는 timeline.html에 있고, 여기서는 그 링크만 넣는다.
"""
import html
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import config
from automation.recorder import duration_text
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, TestRun, note_of, overall

WORDS = {PASS: "성공", FAIL: "실패", WARNING: "경고", NOT_TESTED: "미실행"}

STYLE = """
body{font-family:'맑은 고딕',sans-serif;margin:32px auto;max-width:960px;padding:0 20px;color:#1f2933}
h1{font-size:24px;margin:0 0 4px} h2{font-size:17px;margin:32px 0 8px} p{margin:4px 0;color:#52606d;font-size:13px}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin-top:20px}
.tile{flex:1 1 90px;border:1px solid #d5dae0;border-radius:6px;padding:12px 16px}
.tile.time{flex:3 1 240px;background:#f3f5f7}
.tile span{display:block;font-size:13px;color:#52606d} .tile b{font-size:24px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid #d5dae0;padding:9px 10px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:#f3f5f7;white-space:nowrap} .n{text-align:right;white-space:nowrap} .w{white-space:nowrap}
.PASS{color:#1b7f3b;font-weight:700} .FAIL{color:#c62828;font-weight:700}
.WARNING{color:#b26a00;font-weight:700} .NOT_TESTED{color:#52606d;font-weight:700} .zero{color:#9aa5b1}
h3{font-size:14px;margin:12px 0 6px} img{max-width:100%}
@media print{body{margin:0} a{color:inherit}}
"""


@dataclass
class Line:
    """보고서에 넣을 테스트 하나."""
    category: str
    name: str
    status: str
    results: list = field(default_factory=list)
    folder: Path | None = None      # timeline.html이 있는 결과 폴더
    proofs: list = field(default_factory=list)      # 보고서에 바로 보여 줄 증빙 그림
    error: str = ""                 # 테스트를 실행하지 못한 이유

    @property
    def seconds(self) -> float:
        return sum(r.seconds for r in self.results)


def line_of(category: str, name: str, run: TestRun | None, status: str = "", error: str = "") -> Line:
    if run is None:
        return Line(category, name, status or NOT_TESTED, error=error)
    return Line(category, name, status or overall(run.results), run.results, run.folder, list(run.recorder.proofs), error)


def counts(lines: list[Line]) -> dict:
    return {status: sum(line.status == status for line in lines) for status in WORDS}


def by_category(lines: list[Line], order: list[str]) -> list[tuple[str, list[Line]]]:
    """(카테고리, 테스트들). 화면 왼쪽 버튼의 순서를 따르고, 실행하지 않은 카테고리는 넣지 않는다."""
    names = sorted(dict.fromkeys(line.category for line in lines), key=lambda n: order.index(n) if n in order else len(order))
    return [(name, [line for line in lines if line.category == name]) for name in names]


def report_html(title: str, lines: list[Line], order: list[str], total_seconds: float, base: Path) -> str:
    """base: 보고서를 저장할 폴더. 타임라인 링크를 여기서부터의 상대 경로로 적는다."""
    e = lambda value: html.escape(str(value))
    groups, total = by_category(lines, order), counts(lines)

    def number(status, count):
        return f'<td class="n {status if count else "zero"}">{count}</td>'

    tiles = f'<div class="tile time"><span>총 소요 시간</span><b>{duration_text(total_seconds, 0)}</b></div>' + "".join(
        f'<div class=tile><span>{word}</span><b class={status if total[status] else "zero"}>{total[status]}</b></div>'
        for status, word in WORDS.items())
    category_rows = "".join(
        f"<tr><td>{e(name)}</td>{''.join(number(s, n) for s, n in counts(group).items())}"
        f"<td class=n>{duration_text(sum(line.seconds for line in group), 0)}</td></tr>" for name, group in groups)

    test_rows, problems = [], []
    for name, group in groups:
        for line in group:
            link = ""
            if line.folder and (line.folder / "timeline.html").is_file():
                target = Path(os.path.relpath(line.folder / "timeline.html", base)).as_posix()
                link = f'<a href="{e(target)}">타임라인</a>'
            word = WORDS[line.status] + (f" ({e(note_of(line.results))})" if note_of(line.results) else "")
            passed = sum(r.status == PASS for r in line.results)
            test_rows.append(f"<tr><td>{e(name)}</td><td>{e(line.name)}</td><td class='w {line.status}'>{word}</td>"
                             f"<td>{f'{len(line.results)}단계 중 {passed}단계 성공' if line.results else ''}</td>"
                             f"<td class=n>{duration_text(line.seconds, 0)}</td><td class=w>{link}</td></tr>")
            if line.error:
                problems.append((line.name, "", FAIL, line.error))
            problems += [(line.name, r.step_name, r.status, f"[{r.cause}] {r.actual}" if r.cause else r.actual)
                         for r in line.results if r.status in (FAIL, WARNING) or r.cause]
    problem_rows = "".join(f"<tr><td>{e(test)}</td><td>{e(step)}</td><td class='w {status}'>{WORDS[status]}</td><td>{e(reason)}</td></tr>"
                           for test, step, status, reason in problems)
    problem_table = (f"<h2>확인이 필요한 단계</h2><table><tr><th>테스트<th>단계<th>결과<th>내용</tr>{problem_rows}</table>"
                     if problems else "")
    proofs = "".join(f'<h3>{e(line.name)}</h3><img alt="{e(line.name)} 증빙" src="{e(Path(os.path.relpath(p, base)).as_posix())}">'
                     for line in lines for p in line.proofs)
    proof_part = f"<h2>증빙 자료</h2>{proofs}" if proofs else ""
    customer = f"{e(config.CUSTOMER_NAME)} · " if config.CUSTOMER_NAME.strip() else ""
    note = ("<p>총 소요 시간에는 테스트 사이의 준비 시간과 기다린 시간이 들어 있어 카테고리별 시간의 합과 다를 수 있습니다.</p>"
            if len(lines) > 1 else "")
    return (f"<!DOCTYPE html><html lang=ko><meta charset=utf-8><title>테스트 완료 보고서 - {e(title)}</title><style>{STYLE}</style>"
            f"<h1>테스트 완료 보고서</h1><p>{customer}{e(title)} · {datetime.now():%Y-%m-%d %H:%M} 완료 · 테스트 {len(lines)}개</p>"
            f"<div class=tiles>{tiles}</div>"
            f"<h2>카테고리별 결과</h2><table><tr><th>카테고리{''.join(f'<th class=n>{word}' for word in WORDS.values())}<th class=n>소요 시간</tr>"
            f"{category_rows}</table>{note}"
            f"<h2>테스트별 결과</h2><table><tr><th>카테고리<th>테스트<th>결과<th>단계<th class=n>소요 시간<th>자세히</tr>{''.join(test_rows)}</table>"
            f"{proof_part}{problem_table}</html>")


def save(folder: Path, title: str, lines: list[Line], order: list[str], total_seconds: float) -> Path:
    path = folder / config.REPORT_FILE_NAME
    path.write_text(report_html(title, lines, order, total_seconds, folder), encoding="utf-8")
    return path
