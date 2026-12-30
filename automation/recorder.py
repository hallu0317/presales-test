"""증적 기록: 캡처와 사건을 순서대로 쌓고, 타임라인 보고서를 만든다.

결과 폴더에 남는 파일
    캡처/번호_단계.png  매뉴얼과 보고서에 넣을 캡처 (guide)
    실패화면.png      실패했을 때만 남기는 전체 화면
    events.jsonl    사건을 한 줄에 하나씩 기록 (프로그램이 갑자기 꺼져도 남는다)
    timeline.html   캡처와 전체 흐름을 순서대로 보는 보고서
"""
import html
import json
import shutil
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from automation.screenshot import capture, safe_name, wait_settled

SHOT_FOLDER = "캡처"

# 동작의 상태. 동작을 했다는 뜻일 뿐이며, 결과가 맞는지는 단계의 판정(PASS 등)으로 구분한다.
DONE, ERROR, INFO = "수행", "실패", "기록"


def duration_text(seconds: float, digits: int = 2) -> str:
    """소요 시간. 1분이 넘으면 분 단위도 함께 적는다. 예: 114.08초 (1분 54초)"""
    text = f"{seconds:.{digits}f}초"
    whole = round(seconds)
    if whole < 60:
        return text
    hours, minutes = whole // 3600, whole % 3600 // 60
    return f"{text} ({f'{hours}시간 ' if hours else ''}{minutes}분 {whole % 60}초)"


def append_lines(path: Path, waiting: list[str], errors: dict[str, str]) -> None:
    """waiting의 줄을 파일 끝에 쓰고 비운다. 문서함이 잠깐 끊겨도 테스트를 멈추지 않고, 다음에 쓸 때 밀린 줄까지 함께 쓴다."""
    try:
        with open(path, "a", encoding="utf-8") as file:
            file.write("".join(line + "\n" for line in waiting))
    except OSError as error:
        errors[path.name] = str(error)
        return
    waiting.clear()
    errors.pop(path.name, None)


@dataclass
class Event:
    """타임라인의 한 줄."""
    number: int
    time: str           # 2026-12-29 09:10:11.123
    step: str           # 진행 중이던 단계
    kind: str           # 단계 시작 / 동작 / 캡처 / 화면 전환 / 단계 종료
    action: str         # 수행한 액션
    target: str         # 대상 요소
    status: str
    error: str = ""
    screenshot: str = ""    # 결과 폴더 안의 파일 이름


class Recorder:
    """테스트 스레드와 화면 감시 스레드가 함께 쓰므로 잠금(lock)으로 순서를 지킨다."""

    def __init__(self, folder: Path, test_name: str, log, save_errors: dict | None = None):
        self.folder, self.test_name, self.log = folder, test_name, log
        self.events: list[Event] = []
        self.unsaved: list[str] = []    # 아직 events.jsonl에 쓰지 못한 줄
        self.save_errors = {} if save_errors is None else save_errors
        self.step = ""
        self.lock = threading.RLock()
        self.shots = 0              # 저장한 캡처 수
        self.step_shot = ""         # 현재 단계의 마지막 캡처
        self.proved = False
        self.shot_error = ""        # 현재 단계에서 캡처하지 못한 이유
        self.proofs: list[Path] = []    # 완료 보고서에 그대로 보여 줄 증빙 그림
        self.clean = False          # True = 캡처하기 전에 알림과 가린 창을 치운다. 기능 모니터링은 사용자의 화면을 기록하므로 쓰지 않는다.
        self.external = False       # True = 다른 프로그램이 캡처하는 중이라 이쪽에서는 화면을 찍지 않는다.

    def start_step(self, name: str) -> None:
        self.step, self.step_shot, self.shot_error = name, "", ""
        self.proved = False         # True = 결과를 보여 주는 증빙이 이미 있어, 실패해도 전체 화면을 따로 찍지 않는다.

    def record(self, kind: str, action: str, target: str = "", status: str = INFO,
               error: str = "", shot: str = "") -> Event:
        """사건을 글로 남긴다. 화면은 찍지 않는다. 비밀번호 값을 넘기지 말 것."""
        with self.lock:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            event = Event(len(self.events) + 1, now, self.step, kind, action, target, status, error, shot)
            self.events.append(event)
            self.unsaved.append(json.dumps(asdict(event), ensure_ascii=False))
            append_lines(self.folder / "events.jsonl", self.unsaved, self.save_errors)
        self.log(f"  #{event.number:03d} [{kind}] {action}" + (f" → {target}" if target else "")
                 + (f" ({status})" if status != INFO else "") + (f" - {error}" if error else ""))
        return event

    # --- 캡처 ---
    def new_shot(self, suffix: str = ".png") -> str:
        """다음 캡처의 파일 이름. 결과 폴더를 기준으로 한다."""
        self.shots += 1
        name = safe_name(self.step.lstrip("0123456789"))[:50]
        return f"{SHOT_FOLDER}/{self.shots:02d}_{name}{suffix}"

    def guide(self, caption: str, view, front: int = 0, file_name: str = "") -> None:
        """매뉴얼용 캡처 한 장. caption은 그림 아래에 넣을 설명이다.

        view: 캡처 범위를 돌려주는 함수 (guide_shot.py 참고). front: 맨 앞으로 가져올 창.
        file_name: 정하지 않으면 '순서_단계 이름'으로 저장한다.
        실패해도 테스트는 계속하고, 단계가 끝날 때 증빙이 없다고 표시한다.
        """
        from automation import guide_shot
        with self.lock:
            name, error = self.new_shot(), ""
            if file_name:
                name = f"{SHOT_FOLDER}/{safe_name(file_name)[:60]}.png"
            try:
                if front:
                    guide_shot.bring_to_front(front)
                wait_settled()
                shown = view()
                if self.clean:
                    from automation import desktop
                    cleared = desktop.clear(shown["areas"])
                    for title in cleared:
                        self.record("화면 정리", "캡처를 가린 창을 치움", title)
                    if cleared:
                        shown = view()      # 창을 치우는 동안 화면이 달라졌을 수 있다.
                guide_shot.save(self.folder / name, **shown)
                self.step_shot = name
            except Exception as problem:
                name, error = "", f"캡처 실패: {type(problem).__name__}: {problem}"
                self.shots -= 1
                self.shot_error = error
            self.record("캡처", caption, "", ERROR if error else INFO, error, name)

    def drop_shot(self, reason: str) -> None:
        """현재 단계에서 방금 찍은 캡처를 뺀다. 다음 캡처가 같은 번호를 쓴다."""
        with self.lock:
            event = next((v for v in reversed(self.events) if v.screenshot and v.screenshot == self.step_shot), None)
            if event is None:
                return
            (self.folder / event.screenshot).unlink(missing_ok=True)
            event.screenshot, self.step_shot = "", ""
            self.shots -= 1
            self.record("캡처 제외", event.action, reason)

    def failure(self) -> None:
        """실패한 순간의 전체 화면. 원인을 찾는 자료이므로 매뉴얼용 캡처와 따로 둔다."""
        try:
            self.step_shot = capture(self.folder, "실패화면").name
            self.record("실패 화면", "전체 화면 저장", shot=self.step_shot)
        except Exception as problem:  # 화면 잠금 등
            self.record("실패 화면", "전체 화면 저장", "", ERROR, str(problem))

    def attach(self, source: Path, caption: str) -> Event:
        """다른 프로그램이 찍은 캡처를 결과 폴더로 복사하고 보고서에 넣는다."""
        with self.lock:
            name = self.new_shot(source.suffix)
            (self.folder / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(source, self.folder / name)
            self.step_shot = name
            return self.record("캡처", caption, shot=name)

    def prove(self, image, caption: str) -> Path:
        """판정까지 적어 넣은 증빙 그림을 현재 단계의 캡처로 저장한다."""
        with self.lock:
            name = self.new_shot()
            path = self.folder / name
            path.parent.mkdir(exist_ok=True)
            image.save(path)
            self.step_shot, self.proved = name, True
            self.record("캡처", caption, shot=name)
            return path

    @contextmanager
    def action(self, name: str, target: str):
        """클릭이나 입력 하나를 감싸 수행 여부를 기록하고, 화면이 바뀔 때까지 기다린다.

        사용 예:  with recorder.action("클릭", "다음 버튼"): button.press()
        """
        try:
            yield
        except Exception as problem:
            self.record("동작", name, target, ERROR, f"{type(problem).__name__}: {problem}")
            raise
        wait_settled()
        self.record("동작", name, target, DONE)

    def write_timeline(self, results, summary: str) -> Path:
        path = self.folder / "timeline.html"
        with self.lock:
            path.write_text(timeline_html(self.test_name, self.events, results, summary),
                            encoding="utf-8")
        return path


STYLE = """
body{font-family:'맑은 고딕',sans-serif;margin:24px auto;max-width:1200px;padding:0 16px;color:#1f2933}
h1{font-size:22px;margin-bottom:4px} h2{font-size:17px;margin-top:32px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid #d5dae0;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:#f3f5f7;white-space:nowrap}
.PASS,.수행{color:#1b7f3b;font-weight:700} .FAIL,.실패{color:#c62828;font-weight:700}
.WARNING{color:#b26a00;font-weight:700} .NOT_TESTED,.기록{color:#6b7280}
tr.bad{background:#fdecea} tr.step{background:#eef4fb}
td.n,td:first-child,td[class]{white-space:nowrap}
figure{margin:28px 0} figcaption{font-size:15px;font-weight:700;margin-bottom:8px}
img{max-width:100%;border:1px solid #e3e7eb}
"""


def timeline_html(test_name, events, results, summary) -> str:
    e = lambda value: html.escape(str(value))  # 화면의 글자가 HTML로 해석되지 않게 한다.
    rows = []
    for number, r in enumerate(results, start=1):
        reason = " / ".join(x for x in (r.cause, r.error) if x)
        bad = " class=bad" if r.status == "FAIL" else ""
        rows.append(f"<tr{bad}><td>{number}</td><td>{e(r.step_name)}</td><td class={r.status}>{r.status}</td>"
                    f"<td>{e(r.expected)}</td><td>{e(r.actual)}</td><td>{e(reason)}</td>"
                    f"<td class=n>{duration_text(r.seconds, 1)}</td></tr>")
    lines = []
    for v in events:
        style = "bad" if v.status in (ERROR, "FAIL") else "step" if v.kind.startswith("단계") else ""
        image = f'<a href="{e(v.screenshot)}" target="_blank">{e(Path(v.screenshot).name)}</a>' if v.screenshot else ""
        lines.append(f'<tr class="{style}" id="e{v.number}"><td>{v.number}</td><td class=n>{e(v.time[11:])}</td>'
                     f"<td>{e(v.step)}</td><td>{e(v.kind)}</td><td>{e(v.action)}</td><td>{e(v.target)}</td>"
                     f"<td class={v.status}>{e(v.status)}</td><td>{e(v.error)}</td><td>{image}</td></tr>")
    shots = [v for v in events if v.screenshot]
    figures = [f'<figure><figcaption>{n}. {e(v.action)}</figcaption><img loading="lazy" alt="{e(v.action)}" '
               f'src="{e(v.screenshot)}"></figure>' for n, v in enumerate(shots, start=1)]
    started = events[0].time[:19] if events else ""
    return (f"<!DOCTYPE html><html lang=ko><meta charset=utf-8><title>{e(test_name)} 타임라인</title>"
            f"<style>{STYLE}</style><h1>{e(test_name)} 타임라인</h1><p>시작 {e(started)}<br>{e(summary)}</p>"
            "<h2>단계별 판정</h2><table><tr><th>#<th>단계<th>판정<th>기대 결과<th>실제 결과<th>실패 원인<th>시간</tr>"
            f"{''.join(rows)}</table>"
            f"<h2>화면으로 보는 순서</h2>{''.join(figures) or '<p>캡처가 없습니다.</p>'}<h2>전체 기록</h2>"
            "<p>'수행'은 동작을 실행했다는 뜻이며, 결과의 판정은 단계 종료 행에 표시됩니다.</p>"
            "<table><tr><th>#<th>시각<th>단계<th>구분<th>액션<th>대상<th>상태<th>오류<th>캡처</tr>"
            f"{''.join(lines)}</table></html>")
