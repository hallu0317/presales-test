"""테스트 선택실행의 순서와 이어서 하기 확인. 화면을 조작하지 않는다.

실행: python -m unittest discover -s unit_tests -t .
"""
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import config
from automation.recorder import duration_text
from tests import batch
from tests.base import FAIL, NOT_TESTED, PASS, Step, StepFailed, StopRequested, TestRun


class BatchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(config, "EVIDENCE_DIR", Path(folder.name)),
                      mock.patch.object(batch, "close_left_menu"),
                      mock.patch.object(TestRun, "close_explorers"),
                      mock.patch("tests.base.wait_settled"),
                      mock.patch("automation.recorder.Recorder.failure")):
            patch.start()
            self.addCleanup(patch.stop)
        self.events, self.stop = [], threading.Event()

    def item(self, name, seconds=0.0, error=None, **options):
        def act():
            self.events.append(name)
            time.sleep(seconds)
            if error:
                raise error
            return PASS, "ok"
        return batch.Item(name, name, lambda stop, run: [Step(name, "", act)], watch="", **options)

    def waiting(self, wait=0.4, first=None):
        """버전관리 (자동)처럼 저장 → 기다림 → 확인으로 된 테스트."""
        def build(stop, get_run):
            saved = []

            def save():
                self.events.append("저장")
                saved.append(datetime.now())
                if first:
                    raise first
                return PASS, "ok"

            def ready():
                return saved[0] + timedelta(seconds=wait)

            def pause():
                stop.wait(max(0, (ready() - datetime.now()).total_seconds()))
                self.assertGreaterEqual(datetime.now(), ready())
                return PASS, "ok"

            def check():
                self.events.append("확인")
                return PASS, "ok"
            return [Step("저장", "", save), Step("대기", "", pause, ready, True), Step("확인", "", check)]
        return batch.Item("자동", "자동", build, watch="", order=batch.WAITING)

    def run_batch(self, *items, **callbacks):
        run = batch.BatchRun(list(items), self.stop, on_log=lambda _: None, **callbacks)
        run.execute()
        return run, {e.item.name: e.status for e in run.entries}

    def test_others_run_while_waiting(self):
        run, status = self.run_batch(self.item("A"), self.waiting(), self.item("B"), self.item("점검", order=batch.FIRST))
        self.assertEqual(self.events, ["점검", "저장", "A", "B", "확인"])
        self.assertEqual(set(status.values()), {PASS})
        auto = next(e.run for e in run.entries if e.item.name == "자동")
        self.assertEqual([r.step_name for r in auto.results], ["저장", "대기", "확인"])     # 한 폴더에 이어서 쌓인다.
        self.assertTrue((auto.folder / "timeline.html").is_file())
        self.assertIn("타임라인 열기", run.report.read_text(encoding="utf-8"))

    def test_resumes_after_running_test_before_next(self):
        self.run_batch(self.waiting(0.2), self.item("A", seconds=0.4), self.item("B"))
        self.assertEqual(self.events, ["저장", "A", "확인", "B"])

    def test_same_file_test_waits(self):
        self.run_batch(self.item("수동", hold=True), self.waiting(0.2), self.item("A"))
        self.assertEqual(self.events, ["저장", "A", "확인", "수동"])

    def test_failure_does_not_stop_others(self):
        _, status = self.run_batch(self.waiting(first=StepFailed("원인", "실패")), self.item("수동", hold=True),
                                   self.item("A", error=RuntimeError("x")), self.item("B"))
        self.assertEqual(self.events, ["저장", "수동", "A", "B"])       # 저장에 실패하면 기다리지 않는다.
        self.assertEqual(status, {"자동": FAIL, "수동": PASS, "A": FAIL, "B": PASS})

    def test_build_error(self):
        def broken(stop, run):
            raise ValueError("설정 오류")
        _, status = self.run_batch(batch.Item("깨짐", "깨짐", broken), self.item("B"))
        self.assertEqual(status, {"깨짐": FAIL, "B": PASS})

    def test_stop_while_paused(self):
        def stop_now(run, verdict, until):
            if run.test_name == "A":
                self.stop.set()
        run, status = self.run_batch(self.waiting(60), self.item("A"), self.item("B"), on_done=stop_now)
        self.assertEqual(self.events, ["저장", "A"])
        self.assertEqual(status, {"자동": NOT_TESTED, "A": PASS, "B": NOT_TESTED})
        auto = run.entries[0].run
        self.assertEqual([r.actual for r in auto.results[1:]], ["사용자가 중단함"] * 2)
        self.assertTrue((auto.folder / "timeline.html").is_file())

    def stop_after(self, name):
        def done(run, verdict, until):
            if run.test_name == name and not until:
                self.stop.set()
        return done

    def test_continue_runs_only_the_rest(self):
        run, _ = self.run_batch(self.item("A"), self.item("실패", error=RuntimeError("x")), self.item("B"), self.item("C"),
                                on_done=self.stop_after("실패"))
        self.assertEqual([e.item.name for e in run.remaining()], ["B", "C"])
        self.stop.clear()
        run.execute()
        self.assertEqual(self.events, ["A", "실패", "B", "C"])      # 끝난 테스트는 실패했어도 다시 하지 않는다.
        self.assertEqual(run.remaining(), [])

    def test_continue_keeps_saved_version(self):
        run, _ = self.run_batch(self.waiting(0.6), self.item("A"), self.item("B"), on_done=self.stop_after("A"))
        folder = run.entries[0].run.folder
        self.stop.clear()
        run.execute()
        self.assertEqual(self.events, ["저장", "A", "B", "확인"])      # 다시 저장하지 않는다.
        self.assertEqual([r.status for r in run.entries[0].run.results], [PASS] * 3)
        self.assertEqual(run.entries[0].run.folder, folder)

    def test_continue_after_stop_during_wait(self):
        threading.Timer(0.3, self.stop.set).start()

        run = batch.BatchRun([self.interruptible()], self.stop, on_log=lambda _: None)
        run.execute()
        self.assertTrue(run.entries[0].run.interrupted)
        self.stop.clear()
        run.execute()
        self.assertEqual(self.events, ["저장", "확인"])
        self.assertEqual(run.entries[0].status, PASS)

    def interruptible(self):
        item = self.waiting(0.8)
        build = item.build

        def wrapped(stop, get_run):
            steps = build(stop, get_run)
            pause = steps[1].action

            def act():
                if stop.wait(0.4):
                    raise StopRequested
                return pause()
            steps[1].action = act
            return steps
        item.build = wrapped
        return item

    def test_continue_restarts_interrupted_test(self):
        def build(stop, get_run):
            def first():
                self.events.append("처음")
                if self.events.count("처음") == 1:
                    stop.set()
                return PASS, "ok"

            def second():
                self.events.append("다음")
                return PASS, "ok"
            return [Step("처음", "", first), Step("다음", "", second)]
        run, _ = self.run_batch(batch.Item("T", "T", build, watch=""))
        self.stop.clear()
        run.execute()
        self.assertEqual(self.events, ["처음", "처음", "다음"])
        self.assertEqual(len(run.results()), 2)

    def test_report_is_live(self):
        seen = {}

        def look(run, verdict, until):
            seen[run.test_name + ("(멈춤)" if until else "")] = batch_run.report.read_text(encoding="utf-8")
        batch_run = batch.BatchRun([self.waiting(0.3), self.item("A"), self.item("B")], self.stop,
                                   on_log=lambda _: None, on_done=look)
        batch_run.execute()
        self.assertIn("이후 이어서 진행", seen["자동(멈춤)"])
        self.assertIn("<td>A<td class=PASS>PASS", seen["A"])
        self.assertIn("<td>B<td class=NOT_TESTED>대기 중", seen["A"])
        self.assertTrue(all("http-equiv=refresh" in text and ">NOT_TESTED<" not in text for text in seen.values()))
        final = batch_run.report.read_text(encoding="utf-8")
        self.assertNotIn("http-equiv=refresh", final)
        self.assertIn("3개 중 3개 완료", final)

    def test_duration(self):
        self.assertEqual([duration_text(s) for s in (0.5, 59.4, 60, 114.08, 714.33, 3725)],
                         ["0.50초", "59.40초", "60.00초 (1분 0초)", "114.08초 (1분 54초)", "714.33초 (11분 54초)",
                          "3725.00초 (1시간 2분 5초)"])

    def test_single_run_does_not_pause(self):
        item = self.waiting(0.2)
        holder = {}
        holder["run"] = TestRun("자동", item.build(self.stop, lambda: holder["run"]), on_log=lambda _: None)
        self.assertEqual([r.status for r in holder["run"].execute()], [PASS] * 3)


if __name__ == "__main__":
    unittest.main()
