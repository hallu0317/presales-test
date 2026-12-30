"""보안 정책 테스트: 로그인, 업로드, 오피스 편집, 탐색기, PC 저장금지, 클립보드, 워터마크, 캡처금지, 인쇄제어.

테스트 자체는 policy_engine 폴더의 프로그램이 별도 프로세스로 실행한다. 이 파일은 시작, 중단, 결과 옮기기만 맡는다.
정책은 바꾸지 않는다. 무엇을 적용했는지는 프리세일즈 도구가 만든 plan.json에서 읽는다.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import config
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, Step, StepFailed, StopRequested

TEST_NAME = "보안 정책 테스트"
ENGINE = config.BASE_DIR / "policy_engine"
PLAN_FILE = Path(getattr(config, "PLAN_FILE", config.BASE_DIR / "plan.json"))
SILENT_LIMIT = 15 * 60  # 이 시간(초) 동안 새 소식이 없으면 멈춘 것으로 본다. 한 항목은 길어도 4분이다.

# (번호, 단계 이름, 기대 결과). 번호는 프리세일즈 결과서의 번호와 같다. 실행 순서대로 적는다.
# 저장금지, 캡처금지, 인쇄는 다른 테스트에 영향을 줄 수 있어 맨 뒤에 둔다.
ITEMS = [
    ("UNIT-TEST-003", "로그인", "ClouDoc에 로그인되어 있고 문서함이 보임"),
    ("UNIT-TEST-004", "업로드", "PC의 파일이 문서함에 같은 내용으로 올라감"),
    ("UNIT-TEST-005", "오피스편집", "문서함의 Word 문서를 편집하고 저장할 수 있음"),
    ("UNIT-TEST-006", "탐색기", "문서함에서 생성, 이동, 이름 변경, 삭제가 됨"),
    ("UNIT-TEST-013", "클립보드", "보안 앱에서 복사한 글자가 다른 앱에 붙지 않음"),
    ("UNIT-TEST-010", "PC저장금지", "PC 저장은 막히고 문서함 저장은 됨"),
    ("UNIT-TEST-015", "캡처금지", "캡처한 화면에 Word 창이 나오지 않음"),
    ("UNIT-TEST-014", "워터마크", "인쇄한 PDF에 워터마크가 찍힘"),
    ("UNIT-TEST-016", "인쇄제어", "등록된 프린터는 인쇄되고 등록하지 않은 프린터는 막힘"),
]


def selected(item: str = "") -> list[tuple]:
    """실행할 항목. item(단계 이름)이 없으면 9개 모두."""
    return [entry for entry in ITEMS if item in ("", entry[1])]


def load_plan(item: str = "") -> dict:
    """plan.json을 읽어 이 프로그램이 실행할 항목만 남긴다."""
    if not PLAN_FILE.is_file():
        raise StepFailed("plan.json 없음", f"프리세일즈 도구에서 만든 plan.json을 이 위치에 넣으세요: {PLAN_FILE}")
    try:
        plan = json.loads(PLAN_FILE.read_text(encoding="utf-8-sig"))
        missing = [k for k in ("server_url", "login", "project", "area", "applied", "items") if k not in plan]
        known = {item["id"]: item for item in plan["items"]} if not missing else {}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise StepFailed("plan.json 오류", f"plan.json을 읽을 수 없음: {error}") from error
    if missing:
        raise StepFailed("plan.json 오류", f"plan.json에 빠진 값: {', '.join(missing)}")
    plan["items"] = [known[number] for number, _name, _expected in selected(item) if number in known]
    if not plan["items"]:
        raise StepFailed("plan.json 오류", f"plan.json에 {item or '이 프로그램이 실행할'} 테스트가 없음")
    return plan


def judge(item: dict) -> tuple:
    """엔진의 결과를 (판정, 실제 결과, 원인)으로 바꾼다. 확인하지 못한 것을 PASS로 세지 않는다."""
    checks = list(item["checks"].values())
    text = " / ".join(c["text"] for c in checks if c["text"])
    if any(c["value"] == "fail" for c in checks):
        return FAIL, text, "기대와 다름"
    if item["error"]:
        return WARNING, f"{text} / {item['error']}".strip(" /"), "끝까지 실행하지 못함"
    if not checks or any(c["value"] != "pass" for c in checks):
        return WARNING, text or "확인한 항목이 없음", "확인하지 못함"
    if item["human"]:
        return WARNING, f"{text} / 사람이 확인할 것: {item['human']}", "추가 확인 필요"
    return PASS, text


class PolicyTest:
    def __init__(self, stop_event, get_run, only=""):
        self.only = only                # 하나만 실행할 때의 단계 이름
        self.stop_event, self.get_run = stop_event, get_run
        self.plan = {}
        self.process = None
        self.reader = None
        self.lines: list[str] = []      # 엔진이 출력한 줄
        self.old_results: set = set()
        self.heard = 0.0                # 마지막으로 새 소식이 온 시각

    @property
    def recorder(self):
        return self.get_run().recorder

    def steps(self) -> list[Step]:
        return [Step("준비", "plan.json을 읽고 로그인, 서버, 시험 폴더를 확인함", self.prepare),
                *[Step(name, expected, lambda number=number: self.item(number)) for number, name, expected in selected(self.only)],
                Step("결과파일", "프리세일즈 도구로 가져갈 결과 zip이 저장됨", self.finish)]

    # --- 엔진 실행 ---
    def start(self) -> None:
        run_plan = ENGINE / "run_plan.json"
        run_plan.write_text(json.dumps(self.plan, ensure_ascii=False, indent=1), encoding="utf-8")
        results = ENGINE / "결과"
        self.old_results = set(results.iterdir()) if results.is_dir() else set()
        self.process = subprocess.Popen(
            [sys.executable, "-u", "scripts/presales_run_tests.py", "--plan", run_plan.name], cwd=ENGINE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.heard = time.monotonic()
        self.get_run().cleanup = self.close
        self.reader = threading.Thread(target=self.read_output, daemon=True)
        self.reader.start()

    def read_output(self) -> None:
        for line in self.process.stdout:
            line = line.replace("python.exe", Path(sys.executable).name)      # 엔진의 안내를 정책에 등록할 실제 이름으로 바꾼다.
            if line.strip():
                self.lines.append(line.strip())
                self.heard = time.monotonic()
                self.get_run().log("  " + line.strip())

    def close(self) -> None:
        """단계와 단계 사이에 중단해도 엔진을 남기지 않는다. 그때까지의 결과 zip도 챙긴다."""
        if self.running():
            self.get_run().log("진행 중인 항목이 끝나기를 기다리는 중")
            (ENGINE / "stop").touch()
            self.wait(lambda: False)
        self.save_zip()

    def save_zip(self) -> Path | None:
        made = self.said("결과 파일:")
        if not made or not Path(made).is_file():
            return None
        target = self.get_run().folder / Path(made).name
        if not target.exists():
            shutil.copyfile(made, target)
        return target

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def wait(self, condition):
        """condition이 참이 되거나 엔진이 끝날 때까지 기다린다. 중단을 누르면 진행 중인 항목까지 마치고 끝난다."""
        while True:
            alive = self.running()      # 끝나기 직전에 남긴 결과를 놓치지 않게 먼저 본다
            if not alive:
                self.reader.join(5)
            found = condition()
            if not alive or (found and not self.stop_event.is_set()):
                return found
            if self.stop_event.is_set():
                (ENGINE / "stop").touch()
            if time.monotonic() - self.heard > SILENT_LIMIT:
                self.process.terminate()
                self.process.wait(10)
                raise StepFailed("응답 없음", f"{SILENT_LIMIT // 60}분 동안 진행되지 않아 멈춤. 열려 있는 Word 창을 확인하세요")
            time.sleep(0.3)

    def said(self, prefix: str) -> str:
        return next((line[len(prefix):].strip() for line in reversed(self.lines) if line.startswith(prefix)), "")

    def result_folder(self) -> Path | None:
        """결과를 PC에 저장하지 못하면 엔진이 문서함에 남기고 그 위치를 알린다."""
        for line in self.lines:
            moved = re.search(r"남깁니다: (.+[\\/]\d{8}_\d{6})", line)
            if moved:
                return Path(moved[1])
        results = ENGINE / "결과"
        new = [p for p in results.iterdir() if p.is_dir() and p not in self.old_results] if results.is_dir() else []
        return max(new, default=None)

    def result(self, number: str) -> dict | None:
        folder = self.result_folder()
        try:
            return json.loads((folder / "result.json").read_text(encoding="utf-8"))["items"].get(number) if folder else None
        except (OSError, ValueError):   # 쓰는 중이면 다음에 다시 읽는다
            return None

    # --- 단계 ---
    def prepare(self):
        self.plan = load_plan(self.only)
        self.start()
        self.recorder.external = True   # 엔진이 도는 동안에는 이쪽에서 화면을 캡처하지 않는다
        started = self.wait(lambda: any(line.startswith("진행: 1/") for line in self.lines))
        if not started:
            self.recorder.external = False
            if self.stop_event.is_set():
                raise StopRequested
            self.process = None     # 뒤 단계는 모두 '실행하지 않음'으로 남긴다
            raise StepFailed("시작하지 못함", self.said("오류:") or (self.lines[-1] if self.lines else "엔진이 아무 말 없이 끝남"))
        message = f"신청자 {self.plan['login']}, 시험 폴더 {self.said('진행: 시험 폴더:')}"
        other = self.said("진행: 확인 필요:")
        if other:
            return WARNING, f"{message}. {other}", "계정 확인 필요"
        return PASS, message

    def item(self, number: str):
        if self.process is None:
            return NOT_TESTED, "준비 단계가 끝나지 않아 실행하지 않음"
        if number not in [i["id"] for i in self.plan["items"]]:
            return NOT_TESTED, "plan.json에 없는 테스트"
        found = self.wait(lambda: self.result(number))
        if not found:
            if self.stop_event.is_set():
                raise StopRequested
            return NOT_TESTED, "실행되지 않음. " + (self.said("오류:") or "엔진이 먼저 끝남")
        folder = self.result_folder()
        for capture in found["captures"]:
            source = folder / Path(capture["file"]).name
            if source.is_file():
                self.recorder.attach(source, capture["caption"])
        status, *rest = judge(found)
        if status == PASS and not self.recorder.step_shot:  # 증빙이 없으면 PASS로 확정하지 않는다.
            return WARNING, rest[0], "증빙 화면 없음"
        return (status, *rest)

    def finish(self):
        if self.process is None:
            return NOT_TESTED, "준비 단계가 끝나지 않아 결과가 없음"
        self.wait(lambda: False)        # 엔진이 시험 폴더를 정리하고 끝날 때까지
        self.recorder.external = False  # 다시 화면을 캡처한다
        target = self.save_zip()
        if target is None:
            raise StepFailed("결과 파일 없음", self.said("오류:") or "엔진이 결과 zip을 만들지 못함")
        return PASS, f"프리세일즈 도구의 '4 테스트 결과'에서 가져올 파일: {target}"


def build_steps(stop_event, get_run, item="") -> list[Step]:
    return PolicyTest(stop_event, get_run, item).steps()
