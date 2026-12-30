"""ClouDoc 테스트 자동화 - 메인 화면."""
import os
import subprocess
import sys
import threading
import traceback
import warnings

from PySide6.QtCore import QRect, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QComboBox, QFormLayout, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import config
from automation import clipboard, desktop, drives, settings_file, ui_inspect
from automation.recorder import SHOT_FOLDER, duration_text
from automation.report_window import ReportWindow
from automation.screenshot import safe_name
from tests import (batch, capture_block_test, copy_block_test, environment_check, export_test, grade_test, link_test, policy_test, print_block_test, report,
                   screen_watermark_test, share_test, version_test, watermark_test, web_link_test)
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, StepFailed, TestRun, check_result_folder, detail_text, result_root, summary_text

STATUS_COLORS = {PASS: "#1b7f3b", FAIL: "#c62828", WARNING: "#b26a00", NOT_TESTED: "#6b7280"}

# 왼쪽 버튼의 카테고리. (버튼 이름, 실행할 함수 이름). 함수 이름이 없으면 아직 만들지 않은 기능이다.
# 기능을 만들면 None을 함수 이름으로 바꾼다. "policy:"는 보안 정책 테스트에서 그 항목만 실행한다.
CATEGORIES = [
    ("준비", [("설정", "open_settings"), ("환경 점검", "start_environment_check"), ("기능 모니터링", "start_inspect")]),
    ("일반 모듈 관리", [("문서링크", "start_link"), ("폴더 공유", "start_share"),
                  ("버전관리 (자동)", "start_version_auto"), ("현재 버전 저장", "start_version_manual"),
                  ("개인정보보호", None)]),
    ("DiskLock", [("문서반출", "start_export"), ("탐색기 복사/이동 통제", "start_copy_block"),
                  ("웹반출 예외정책", None), ("파일수집", None)]),
    ("DiskLock Plus", [("화면캡처 금지", "start_capture_block"), ("클립보드 복사 제어", "policy:클립보드"),
                       ("프린트 워터마크", "start_watermark"), ("인쇄 제어", "start_print_block"),
                       ("인쇄 로그", None), ("스크린 워터마크", "start_screen_watermark")]),
    ("PC로그", [("PC로그", None)]),
    ("문서보안등급", [("문서보안등급", "start_grade")]),
    ("대외용 웹링크", [("대외용 웹링크", "start_web_link")]),
    ("외부DRM", [("외부DRM 반출", None)]),
    ("백업모듈관리", [("PC백업", None), ("프로젝트버전관리", None)]),
    ("전체 실행", [("보안 정책 전체 (9개)", "start_policy"), ("테스트 선택실행", "start_batch")]),
]
HALF_WIDTH = [("PC로그", "문서보안등급"), ("대외용 웹링크", "외부DRM")]      # 한 줄에 나란히 놓는 카테고리
PLANNED_REPORTS = ["Excel 보고서 생성", "PDF 보고서 생성"]
SETTINGS_FILE = config.DATA_DIR / "config_local.py"
# [설정] 창에서 바꾸는 값. (config.py의 이름, 화면에 보일 이름, 도움말). 여기 없는 값은 [고급 설정]의 메모장에서 바꾼다.
SETTINGS = [
    ("CUSTOMER_NAME", "고객사 이름", "보고서와 기록에 적힙니다."),
    ("SERVER_URL", "서버 주소", "기록용입니다. 실제 접속 서버는 ClouDoc 클라이언트에서 바꾸세요."),
    ("REQUESTER_ID", "신청자 계정 ID", "이 PC의 ClouDoc에 로그인한 계정"),
    ("APPROVER_ID", "승인권자 계정 ID", ""),
    ("SHARE_SEARCH_NAMES", "신청자, 승인권자 이름", "폴더 공유에서 검색할 이름. ClouDoc에 등록된 이름을 쉼표로 나누어 적습니다."),
    ("TEST_FOLDER", "테스트 폴더", r"탐색기에 보이는 문서함 이름으로 적습니다. 예: 부서문서함\자동화도구테스트"),
    ("SHARE_NAME", "공유 이름", "폴더 공유에서 만들 공유의 이름"),
    ("APPROVAL_METHOD", "결재방법", "문서반출과 대외용 웹링크"),
    ("LINK_RECIPIENT", "문서링크 받는 사람", "문서링크 창에 표시된 이름"),
    ("LINK_PASSWORD", "문서링크 암호", "테스트 링크에만 쓰는 암호. 실제 비밀번호를 적지 마세요."),
    ("WEBLINK_RECIPIENT", "웹링크 받는 사람", "대외용 웹링크 창에 표시된 이름"),
    ("WEBLINK_PASSWORD", "웹링크 암호", "테스트 링크에만 쓰는 암호. 실제 비밀번호를 적지 마세요."),
]
SETTING_CHOICES = {"APPROVAL_METHOD": ["후결재", "선결재"]}
ACTUAL_COLUMN = 3       # 결과 표에서 누르면 전체 내용이 열리는 칸

# 테스트 선택실행의 목록에 넣지 않는 버튼. 기능 모니터링은 사람이 직접 화면을 넘겨야 한다.
NOT_IN_BATCH = ("open_settings", "start_inspect", "start_batch")
POLICY_ALL = "보안 정책 전체 (9개)"
CATEGORY_OF = {name: title for title, buttons in CATEGORIES for name, _ in buttons}      # 버튼 이름 → 카테고리


def report_lines(job, button) -> list | None:
    """완료 보고서에 넣을 테스트들. 중단했거나 아직 남은 테스트가 있으면 완료가 아니므로 None.

    button: 테스트 하나만 실행했을 때 누른 버튼의 이름
    """
    if isinstance(job, batch.BatchRun):
        return None if job.remaining() else [report.line_of(CATEGORY_OF[entry.item.name], entry.item.name, entry.run, entry.status, entry.error)
                                             for entry in job.entries]
    if job.test_name == ui_inspect.TEST_NAME or not job.completed:      # 기능 모니터링은 성공과 실패를 가리는 테스트가 아니다.
        return None
    return [report.line_of(CATEGORY_OF.get(button, ""), button or job.test_name, job)]


def save_problems(job) -> list[str]:
    """저장하지 못한 결과 파일과 이유. 화면에는 판정이 보여도 파일이 없을 수 있어 따로 알린다."""
    runs = [entry.run for entry in job.entries if entry.run] if isinstance(job, batch.BatchRun) else [job]
    return [f"{getattr(owner, 'test_name', batch.BATCH_NAME)} - {name}: {reason}"
            for owner in dict.fromkeys([*runs, job]) for name, reason in owner.save_errors.items()]


def module_item(name, module, **options):
    return batch.Item(name, module.TEST_NAME, module.build_steps, **options)


def batch_item(name, action):
    """버튼에 해당하는 선택실행 항목과, 고르기 전에 알아야 할 내용."""
    if action == "start_policy" or action.startswith("policy:"):
        only = action.partition(":")[2]
        return batch.Item(name, name if only else policy_test.TEST_NAME,
                          lambda stop, get_run: policy_test.build_steps(stop, get_run, only),
                          stop_on_fail=False, watch=""), "정책은 바꾸지 않음. 열려 있는 문서를 모두 닫아야 함"
    return {
        "start_environment_check": lambda: (
            batch.Item(name, environment_check.TEST_NAME, lambda *_: environment_check.build_steps(),
                       stop_on_fail=False, watch="", order=batch.FIRST), "가장 먼저 실행"),
        "start_link": lambda: (module_item(name, link_test), "실제 문서링크 생성"),
        "start_share": lambda: (module_item(name, share_test), "실제 폴더 공유 설정. 이미 공유 중이면 실패하므로 먼저 해제"),
        "start_version_auto": lambda: (
            module_item(name, version_test.AUTO_BATCH, order=batch.WAITING),
            f"먼저 저장해 두고, 다른 테스트를 진행하다가 {version_test.RESUME_MINUTES}분 뒤 이어서 확인"),
        "start_version_manual": lambda: (module_item(name, version_test.MANUAL, hold=True),
                                         "버전관리 (자동)과 같은 파일을 쓰므로 함께 고르면 그 뒤에 실행"),
        "start_export": lambda: (module_item(name, export_test), "실제 반출 신청 등록"),
        "start_grade": lambda: (module_item(name, grade_test), "예시 파일에 실제 등급 지정. 열려 있는 Office 문서를 닫아야 함"),
        "start_watermark": lambda: (module_item(name, watermark_test), "테스트 파일을 PDF로 인쇄해 확인. 테스트 파일이 열려 있으면 먼저 닫아야 함"),
        "start_copy_block": lambda: (module_item(name, copy_block_test, watch="", stop_on_fail=False),
                                     "문서함의 파일을 바탕화면으로 복사해 막히는지 확인. 클립보드가 바뀜. 미적용이면 실패로 보지 않음"),
        "start_print_block": lambda: (module_item(name, print_block_test), "등록하지 않은 프린터로 인쇄를 시도해 막히는지 확인. 테스트 파일이 열려 있으면 먼저 닫아야 함"),
        "start_screen_watermark": lambda: (module_item(name, screen_watermark_test, watch=""),
                                           "정책 보기에서 적용 여부를 확인하고, 적용됐으면 흰 화면을 잠깐 띄워 확인. 미적용이면 실패로 보지 않음"),
        "start_capture_block": lambda: (module_item(name, capture_block_test, watch="", stop_on_fail=False),
                                        "Word 문서를 열어 캡처를 시도. 약 30초 걸리고 클립보드가 바뀔 수 있음. 미적용이면 실패로 보지 않음"),
        "start_web_link": lambda: (module_item(name, web_link_test), "실제 결재 신청과 대외용 웹링크 생성"),
    }[action]()


CLEAR_NOTE = "\n열려 있는 탐색기 창은 닫고, 다른 창은 최소화했다가 끝나면 되돌립니다." if config.CLEAR_SCREEN else ""


class Worker(QThread):
    """테스트 하나(TestRun) 또는 고른 테스트들(BatchRun)을 별도 스레드에서 실행해 화면이 멈추지 않게 한다."""
    log = Signal(str)
    step = Signal(int, int, str)
    result = Signal(object)
    notice = Signal(str, bool)
    crashed = Signal(str)
    started_run = Signal(object)            # 선택실행: 시작하거나 이어서 하는 테스트
    done_run = Signal(object, str, object)  # 선택실행: 끝나거나 멈춘 테스트, 판정, 이어서 할 시각

    def __init__(self, stop_event, make_job):
        """make_job(콜백들): 실행할 TestRun이나 BatchRun을 만든다."""
        super().__init__()
        self.stop_event = stop_event
        self.job = make_job(stop_event=stop_event, on_log=self.log.emit, on_step=self.step.emit,
                            on_result=self.result.emit, on_notice=self.notice.emit)

    @property
    def test_run(self):
        """지금 실행 중인 테스트."""
        return self.job.current if isinstance(self.job, batch.BatchRun) else self.job

    def run(self):
        try:
            # Windows UI 자동화(COM)는 사용하는 스레드마다 초기화가 필요하다.
            sys.coinit_flags = 0  # 0 = 멀티스레드 방식
            # 위 설정을 알리는 pywinauto의 안내 문구는 오류가 아니므로 숨긴다.
            warnings.filterwarnings("ignore", message="Apply externally defined coinit_flags")
            import comtypes
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            # 기능 모니터링(tree)은 사용자가 쓰는 화면을 기록하므로 창을 치우지 않는다.
            clean = config.CLEAR_SCREEN and getattr(self.job, "watch", "") != "tree"
            try:
                if clean:
                    self.tidy_screen()
                self.job.execute()
            finally:
                if clean:
                    desktop.restore()
                comtypes.CoUninitialize()
        except Exception:
            self.crashed.emit(traceback.format_exc())


    def tidy_screen(self):
        try:
            self.log.emit(desktop.tidy())
        except Exception:       # 창을 치우지 못해도 테스트는 할 수 있다.
            self.log.emit(f"화면을 정리하지 못함\n{traceback.format_exc()}")


class DetailWindow(QDialog):
    """단계 하나의 전체 내용과 관련 로그를 보여 주는 메모장 모양의 창."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(820, 600)
        self.file = None        # [메모장으로 열기]를 누르면 저장할 파일
        self.view = QPlainTextEdit(readOnly=True)
        self.copy_button = QPushButton("전체 복사")
        self.copy_button.clicked.connect(self.copy_all)
        notepad_button = QPushButton("메모장으로 열기")
        notepad_button.clicked.connect(self.open_notepad)
        close_button = QPushButton("닫기")
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for button in (self.copy_button, notepad_button, close_button):
            button.setMinimumHeight(30)
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.view, 1)
        layout.addLayout(buttons)

    def show_result(self, number, result, folder):
        self.file = folder / "상세결과" / f"{number:02d}_{safe_name(result.step_name)}.txt"
        self.setWindowTitle(f"{result.test_name} - {result.step_name} ({result.status})")
        self.view.setPlainText(detail_text(result, folder))
        self.copy_button.setText("전체 복사")
        self.show()
        self.raise_()
        self.activateWindow()

    def copy_all(self):
        try:        # 메모장에서도 줄이 나뉘도록 Windows의 줄바꿈으로 넣는다.
            clipboard.write_text(self.view.toPlainText().replace("\n", "\r\n"))
        except Exception as error:      # 다른 프로그램이 클립보드를 계속 쓰고 있는 경우 등
            QMessageBox.warning(self, "전체 복사", f"복사하지 못했습니다. 다시 눌러 주세요.\n{error}")
            return
        self.copy_button.setText("복사됨")

    def open_notepad(self):
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(self.view.toPlainText(), encoding="utf-8-sig")
            subprocess.Popen(["notepad.exe", str(self.file)])
        except OSError as error:
            QMessageBox.warning(self, "메모장으로 열기", f"파일을 저장하거나 열지 못했습니다.\n{error}")


class SettingsWindow(QDialog):
    """설정: 자주 바꾸는 값을 코드나 파일을 열지 않고 바꾼다. 값은 config_local.py에 저장된다."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("설정")
        self.resize(680, 0)
        self.inputs = {}
        form = QFormLayout()
        for name, label, note in SETTINGS:
            if name in SETTING_CHOICES:
                box = QComboBox()
                box.addItems(SETTING_CHOICES[name])
                box.setCurrentText(self.shown(name))
            else:
                box = QLineEdit(self.shown(name))
                box.setPlaceholderText(note)
            box.setToolTip(note)
            self.inputs[name] = box
            form.addRow(label, box)
        note = QLabel("ClouDoc 로그인 비밀번호는 적지 마세요. 칸에 마우스를 올리면 설명이 보입니다.\n"
                      f"저장 위치: {SETTINGS_FILE}")
        note.setWordWrap(True)
        note.setStyleSheet("color: #6b7280;")
        advanced, save, cancel = QPushButton("고급 설정 (메모장)"), QPushButton("저장하고 다시 시작"), QPushButton("취소")
        advanced.clicked.connect(self.open_notepad)
        save.clicked.connect(self.save)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        for button in (advanced, None, save, cancel):
            if button is None:
                buttons.addStretch()
                continue
            button.setMinimumHeight(32)
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addLayout(buttons)

    @staticmethod
    def shown(name) -> str:
        value = getattr(config, name)
        return ", ".join(value) if isinstance(value, (list, tuple)) else str(value)

    def changed(self) -> dict:
        """바꾼 값만."""
        values = {}
        for name, box in self.inputs.items():
            text = (box.currentText() if isinstance(box, QComboBox) else box.text()).strip()
            if name == "TEST_FOLDER":
                text = text.rstrip("\\")
            if text != self.shown(name):
                values[name] = [part.strip() for part in text.split(",")] if name == "SHARE_SEARCH_NAMES" else text
        return values

    def save(self):
        values = self.changed()
        if not values.get("TEST_FOLDER", config.TEST_FOLDER) or not all(values.get("SHARE_SEARCH_NAMES", ["이름"])):
            QMessageBox.warning(self, "설정", "테스트 폴더와 이름은 비워 둘 수 없습니다.")
            return
        if len(values.get("SHARE_SEARCH_NAMES", config.SHARE_SEARCH_NAMES)) != 2:
            QMessageBox.warning(self, "설정", "이름은 신청자, 승인권자 순서로 두 개를 적어 주세요.")
            return
        if values:
            try:
                settings_file.save(SETTINGS_FILE, values)
            except (OSError, ValueError, SyntaxError, NameError) as error:
                QMessageBox.warning(self, "설정", f"저장하지 못했습니다. [고급 설정]에서 파일을 확인하세요.\n{error}")
                return
        self.accept()

    def open_notepad(self):
        try:
            if not SETTINGS_FILE.exists():
                SETTINGS_FILE.write_bytes((config.BASE_DIR / "config_local.example.py").read_bytes())
            subprocess.Popen(["notepad.exe", str(SETTINGS_FILE)])
        except OSError as error:
            QMessageBox.warning(self, "설정", f"설정 파일을 열지 못했습니다.\n{error}")
            return
        self.reject()
        QMessageBox.information(self.parent(), "설정", "메모장에서 저장한 뒤 프로그램을 다시 시작하면 반영됩니다.")


class SelectWindow(QDialog):
    """테스트 선택실행: 실행할 테스트를 체크한 뒤 [실행]을 누른다. 누르기 전에는 아무것도 시작하지 않는다."""

    def __init__(self, parent, chosen):
        super().__init__(parent)
        self.setWindowTitle(batch.BATCH_NAME)
        self.resize(720, 760)
        self.boxes, self.items = {}, {}         # 버튼 이름 → 체크 상자, 실행할 항목
        listing = QVBoxLayout()
        for title, buttons in CATEGORIES:
            buttons = [(name, action) for name, action in buttons if action not in NOT_IN_BATCH]
            if not buttons:
                continue
            group = QGroupBox(title)
            grid = QGridLayout(group)
            grid.setColumnStretch(1, 1)
            for row, (name, action) in enumerate(buttons):
                box, note = QCheckBox(name), "아직 만들지 않은 기능"
                if action:
                    self.items[name], note = batch_item(name, action)
                    if "policy" in action:
                        try:
                            policy_test.load_plan(action.partition(":")[2])
                        except StepFailed as error:
                            note = f"실행할 수 없음: {error.cause}"
                            del self.items[name]
                box.setEnabled(name in self.items)
                box.setChecked(name in self.items and name in chosen)
                box.toggled.connect(self.refresh)
                label = QLabel(note)
                label.setWordWrap(True)
                label.setStyleSheet("color: #6b7280;")
                grid.addWidget(box, row, 0)
                grid.addWidget(label, row, 1)
                self.boxes[name] = box
            grid.setColumnMinimumWidth(0, 170)
            listing.addWidget(group)
        listing.addStretch()
        inner = QWidget()
        inner.setLayout(listing)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)

        self.order_label = QLabel()
        self.order_label.setWordWrap(True)
        warning = QLabel(f"서버(설정값): {config.SERVER_URL or '(미입력)'}   신청자: {config.REQUESTER_ID or '(미입력)'}   "
                         f"승인권자: {config.APPROVER_ID or '(미입력)'}\n"
                         "[실행]을 눌러야 시작합니다. 실제 신청, 링크, 공유가 서버에 등록되고 클립보드의 내용이 바뀝니다.\n"
                         "실행 중에는 마우스와 키보드를 사용하지 마세요. 기다리는 안내 팝업이 떠 있는 동안에는 사용해도 됩니다." + CLEAR_NOTE)
        warning.setWordWrap(True)
        self.run_button = QPushButton("실행")
        self.run_button.clicked.connect(self.accept)
        all_button, none_button, cancel_button = QPushButton("전체 선택"), QPushButton("전체 해제"), QPushButton("취소")
        all_button.clicked.connect(lambda: self.check_all(True))
        none_button.clicked.connect(lambda: self.check_all(False))
        cancel_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        for button in (all_button, none_button, None, self.run_button, cancel_button):
            if button is None:
                buttons.addStretch()
                continue
            button.setMinimumHeight(32)
            button.setAutoDefault(False)        # Enter로 실수로 시작하지 않게 한다.
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        for widget in (self.order_label, warning):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.refresh()

    def check_all(self, checked):
        for name in self.items:
            self.boxes[name].setChecked(checked)

    def refresh(self):
        # '보안 정책 전체'에는 DiskLock Plus의 항목이 들어 있으므로 같은 테스트를 두 번 하지 않게 한다.
        every = self.boxes[POLICY_ALL].isChecked()
        for _title, buttons in CATEGORIES:
            for name, action in buttons:
                if (action or "").startswith("policy:") and name in self.items:
                    if every:
                        self.boxes[name].setChecked(False)
                    self.boxes[name].setEnabled(not every)
        names = [item.name for item in batch.in_order(self.selected())]
        self.order_label.setText(f"선택한 테스트 {len(names)}개" + (": " + " → ".join(names) if names else ""))
        self.run_button.setEnabled(bool(names))

    def selected(self):
        return [item for name, item in self.items.items() if self.boxes[name].isChecked()]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ClouDoc 테스트 자동화")
        self.resize(1320, 860)
        self.worker = None
        self.stopped_batch = None   # 중단되어 이어서 할 수 있는 선택실행
        self.shown_worker = None    # 결과 표에 표시된 실행
        self.preview = QPixmap()
        self.finish_event = None    # 기능 모니터링에서 [기록 종료]를 누르면 켜진다.
        self.timeline = None        # 마지막 실행의 timeline.html
        self.report = None          # 마지막으로 완료된 실행의 보고서
        self.pressed = ""           # 마지막으로 누른 테스트 버튼의 이름
        self.shown_run = None       # 결과 표에 마지막으로 표시한 실행
        self.rows = []              # 결과 표의 줄마다 (단계 번호, 결과, 결과 폴더). 테스트 이름 줄은 None
        self.titles = {}            # 선택실행: 테스트 → 이름을 적은 마지막 줄
        self.chosen = set()         # 선택실행에서 지난번에 고른 테스트
        self.detail = DetailWindow(self)
        self.viewer = ReportWindow(self)    # 보고서와 타임라인을 보여 주는 창

        # --- 왼쪽: 카테고리별 실행 버튼 ---
        self.notice_box = None      # 기다리는 동안 띄우는 안내 팝업
        self.start_buttons = []     # 테스트를 실행하는 동안 누를 수 없게 하는 버튼
        self.buttons = {}           # 버튼 이름 → 버튼
        category_layout = QVBoxLayout()
        boxes = {title: self._button_box(title, [self._test_button(*item) for item in items]) for title, items in CATEGORIES}
        for title, box in boxes.items():
            pair = next((p for p in HALF_WIDTH if title in p), None)
            if pair is None:
                category_layout.addWidget(box)
            elif title == pair[0]:      # 두 번째 카테고리는 첫 번째와 같은 줄에 넣는다.
                line = QHBoxLayout()
                for name in pair:
                    line.addWidget(boxes[name], 1)
                category_layout.addLayout(line)

        folder_button = QPushButton("증빙자료 폴더 열기")
        folder_button.clicked.connect(self.open_evidence)
        self.timeline_button = QPushButton("최근 타임라인 열기")
        self.timeline_button.setEnabled(False)
        self.timeline_button.clicked.connect(self.open_timeline)
        self.report_button = QPushButton("최근 결과 보고서 열기")
        self.report_button.setEnabled(False)
        self.report_button.clicked.connect(self.open_report)
        category_layout.addWidget(self._button_box("결과 관리", [
            self.report_button, self.timeline_button, folder_button, *[self._test_button(name, None) for name in PLANNED_REPORTS]]))
        category_layout.addStretch()

        # 버튼이 많아 화면이 낮은 PC에서도 보이도록 스크롤 영역에 넣고, [중단]은 항상 보이게 아래에 둔다.
        categories = QWidget()
        categories.setLayout(category_layout)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(categories)
        self.stop_button = QPushButton("중단")
        self.stop_button.setMinimumHeight(36)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_test)
        self.continue_button = QPushButton("이어서 진행")
        self.continue_button.setMinimumHeight(36)
        self.continue_button.clicked.connect(self.continue_batch)

        left = QWidget()
        left.setFixedWidth(340)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(scroll, 1)
        bottom_line = QHBoxLayout()
        bottom_line.addWidget(self.stop_button, 1)
        bottom_line.addWidget(self.continue_button, 1)
        left_layout.addLayout(bottom_line)
        self.refresh_continue()

        # --- 오른쪽: 상태, 결과 표, 로그, 최근 캡처 ---
        self.status_label = QLabel("대기 중")
        self.status_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.summary_label = QLabel("아직 실행한 테스트가 없습니다.")
        self.summary_label.setWordWrap(True)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["단계", "판정", "기대 결과", "실제 결과 (누르면 전체 보기)", "소요 시간"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for column, width in enumerate([170, 100, 240, 300, 140]):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(ACTUAL_COLUMN, QHeaderView.ResizeMode.Stretch)
        # 표에서 행을 고르면 그 단계의 캡처를 보여준다.
        self.table.itemSelectionChanged.connect(self.show_selected_capture)
        self.table.cellClicked.connect(self.show_detail)

        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(5000)
        self.image_label = QLabel("캡처 없음")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(320, 180)

        bottom = QSplitter(Qt.Orientation.Horizontal)
        bottom.addWidget(self._titled("실행 로그", self.log_view))
        bottom.addWidget(self._titled("최근 캡처", self.image_label))
        bottom.setSizes([500, 420])

        right = QWidget()
        right_layout = QVBoxLayout(right)
        for widget in (self.status_label, self.progress, self.summary_label):
            right_layout.addWidget(widget)
        right_layout.addWidget(self.table, 1)
        right_layout.addWidget(bottom, 1)

        root = QWidget()
        layout = QHBoxLayout(root)
        layout.addWidget(left)
        layout.addWidget(right, 1)
        self.setCentralWidget(root)

    # --- 화면 구성 도우미 ---
    def _test_button(self, name, action):
        """action이 없으면 누를 수 없는 버튼을 만든다."""
        button = QPushButton(name)
        self.buttons[name] = button
        if action is None:
            button.setEnabled(False)
            button.setToolTip("아직 만들지 않은 기능입니다.")
            return button
        button.clicked.connect(lambda: setattr(self, "pressed", name))      # 아래의 시작 함수보다 먼저 불린다.
        if action.startswith("policy:"):
            item = action.split(":")[1]
            button.clicked.connect(lambda: self.start_policy(name, item))
        else:
            start = getattr(self, action)
            button.clicked.connect(lambda: start())
        self.start_buttons.append(button)
        return button

    @staticmethod
    def _button_box(title, buttons):
        box = QGroupBox(title)
        layout = QGridLayout(box)       # 한 줄에 두 개씩
        for index, button in enumerate(buttons):
            button.setMinimumHeight(30)
            alone = index == len(buttons) - 1 and index % 2 == 0    # 마지막에 하나만 남으면 두 칸을 쓴다.
            layout.addWidget(button, index // 2, index % 2, 1, 2 if alone else 1)
        return box

    @staticmethod
    def _titled(title, widget):
        box = QGroupBox(title)
        QVBoxLayout(box).addWidget(widget)
        return box

    # --- 테스트 실행 ---
    def open_settings(self):
        if SettingsWindow(self).exec() != QDialog.DialogCode.Accepted:
            return
        # 설정은 시작할 때 한 번 읽으므로 같은 방법으로 다시 띄운다.
        subprocess.Popen([sys.executable, *sys.orig_argv[1:]])
        self.close()

    def start_environment_check(self):
        # 점검 항목은 서로 독립적이므로 하나가 실패해도 나머지를 계속 확인한다.
        self.start_test(environment_check.TEST_NAME, environment_check.build_steps(),
                        stop_on_fail=False)

    def results_ready(self) -> bool:
        """결과를 저장할 수 없으면 이유를 알리고 테스트를 시작하지 않는다."""
        try:
            check_result_folder()
        except StepFailed as error:
            self.log_view.appendPlainText(f"[{error.cause}] {error}")
            QMessageBox.warning(self, "결과를 저장할 수 없음", f"테스트를 시작하지 않았습니다.\n\n{error}")
            return False
        return True

    def start_inspect(self):
        if not self.results_ready():
            return
        answer = QMessageBox.information(
            self, ui_inspect.TEST_NAME,
            "[확인]을 누르면 화면 기록을 시작합니다.\n"
            "진단할 기능을 처음부터 끝까지 직접 실행하세요. 메뉴, 팝업, 페이지가 바뀔 때마다 "
            "캡처와 UI 구조가 저장됩니다.\n\n"
            f"끝나면 [기록 종료]를 누르세요. {ui_inspect.IDLE_SECONDS}초 동안 변화가 없으면 자동으로 끝납니다.\n\n"
            "이 도구는 읽기만 하며 아무것도 클릭하지 않습니다.\n\n"
            f"저장 경로: {drives.show(config.RESULT_FOLDER)}\\날짜\\시각_{safe_name(ui_inspect.TEST_NAME)}",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            finish_event = threading.Event()
            steps = ui_inspect.build_steps(finish_event, lambda: self.worker.test_run)
            self.start_test(ui_inspect.TEST_NAME, steps, watch="tree")
            self.finish_event = finish_event
            self.stop_button.setText("기록 종료")
            self.summary_label.setText(f"저장 경로: {self.worker.test_run.folder}")

    def start_export(self):
        self.confirm_and_start(
            export_test, "실제 반출 신청이 ClouDoc 서버에 등록됩니다.",
            f"승인권자: {config.APPROVER_ID or '(미입력)'}\n결재방법: {export_test.APPROVAL_METHOD}",
            "신청 후 확인 팝업이 뜨면 직접 눌러 주세요.", f"파일: {drives.show(config.EXPORT_FILE)}")

    def start_link(self):
        self.confirm_and_start(
            link_test, "실제 문서링크가 ClouDoc 서버에 생성되고, Edge로 접속해 문서를 내려받습니다.",
            f"받는 사람: {config.LINK_RECIPIENT}\n인증: 에이전트 로그인, 패스워드\n"
            f"저장 폴더: {drives.show(config.DOWNLOAD_FOLDER)}",
            "클립보드의 내용이 바뀝니다.", f"파일: {drives.show(config.LINK_FILE)}")

    def start_web_link(self):
        self.confirm_and_start(
            web_link_test, "실제 결재 신청과 대외용 웹링크가 ClouDoc 서버에 생성되고, "
                           "Edge로 접속해 파일을 내려받습니다.",
            f"받는 사람: {web_link_test.RECIPIENT}\n인증: 패스워드\n"
            f"승인권자: {config.APPROVER_ID or '(미입력)'}\n결재방법: {web_link_test.APPROVAL_METHOD}\n"
            f"저장 폴더: {drives.show(web_link_test.FOLDER)}",
            "클립보드의 내용이 바뀝니다.", f"파일: {drives.show(config.WEBLINK_FILE)}")

    def start_share(self):
        self.confirm_and_start(
            share_test, "실제 폴더 공유가 ClouDoc 서버에 설정됩니다. 테스트가 끝나도 공유는 해제되지 않습니다.",
            f"공유 이름: {share_test.SHARE_NAME}\n"
            f"공유 대상: {', '.join(f'{account or "(미입력)"} ({name})' for name, account in share_test.TARGETS)}\n사용 권한: 모든 권한 허용",
            "이미 공유된 폴더이면 바꾸지 않고 멈춥니다.", f"폴더: {drives.show(share_test.FOLDER)}")

    def start_grade(self):
        graded = "\n".join(f"{name} → {grade}" for name, grade in grade_test.GRADED)
        self.confirm_and_start(
            grade_test, "예시 파일에 실제 문서보안등급을 지정한 뒤, 열 때 취급 권한 알림이 뜨는지 확인합니다.",
            f"{graded}\n{grade_test.PLAIN} → 지정하지 않음",
            "이전 실행에서 지정한 등급은 해제한 뒤 다시 지정합니다. 열려 있는 Office 문서는 저장하고 닫아 주세요.",
            f"폴더: {drives.show(grade_test.FOLDER)}")

    def start_watermark(self):
        self.confirm_and_start(
            watermark_test, f"테스트 파일을 Excel에서 {watermark_test.PRINTER}로 인쇄하고, PDF에 워터마크가 있는지 확인합니다.",
            f"저장 위치: {drives.show(watermark_test.PDF_FILE)}",
            "이전에 저장한 같은 이름의 PDF는 새 파일로 바뀝니다. 테스트 파일이 열려 있으면 닫아 주세요.",
            f"파일: {drives.show(config.WATERMARK_SOURCE_FILE)}")

    def start_copy_block(self):
        names = copy_block_test.item_names(config.COPY_BLOCK_ITEMS, config.TEST_FILE_NAMES, drives.resolve(config.TEST_FOLDER),
                                           drives.resolve(config.RESULT_FOLDER))
        self.confirm_and_start(
            copy_block_test, "탐색기 복사/이동 정책이 적용된 계정이면, 문서함의 파일을 복사해 막히는지 확인합니다.",
            f"복사할 항목: {', '.join(names)}\n붙여 넣을 곳: {config.COPY_BLOCK_TARGET_FOLDER}\n방법: 복사/붙여넣기, 드래그 앤 드롭",
            "막히지 않으면 생긴 사본은 지웁니다. 흰 화면이 뜨고 클립보드의 내용이 바뀔 수 있습니다.",
            f"원본: {drives.show(config.TEST_FOLDER)}", watch="", stop_on_fail=False)

    def start_print_block(self):
        self.confirm_and_start(
            print_block_test, f"테스트 파일을 Excel에서 {print_block_test.PRINTER}로 인쇄해, 인쇄가 막히고 안내 팝업이 뜨는지 확인합니다.",
            f"{print_block_test.PRINTER}가 ClouDoc 웹페이지에 등록되어 있지 않아야 합니다.",
            "인쇄가 막히지 않으면 저장하지 않고 취소합니다. 테스트 파일이 열려 있으면 닫아 주세요.",
            f"파일: {drives.show(config.PRINT_BLOCK_FILE)}")

    def start_screen_watermark(self):
        """서버와 파일을 바꾸지 않고 몇 초면 끝나므로, 확인 창 없이 바로 시작한다."""
        stop_event = threading.Event()
        self.start_test(screen_watermark_test.TEST_NAME, screen_watermark_test.build_steps(stop_event, lambda: self.worker.test_run),
                        stop_event=stop_event)

    def start_capture_block(self):
        names = "\n".join(config.CAPTURE_BLOCK_FILES)
        self.confirm_and_start(
            capture_block_test, "화면 캡처 금지 정책이 적용된 계정이면, 문서를 열고 세 가지 방법으로 캡처를 시도합니다.",
            f"{names}\n캡처 방법: {', '.join(capture_block_test.METHODS)}\n걸리는 시간: 약 30초",
            "흰 화면이 뜨고 클립보드의 내용이 바뀔 수 있습니다. 열려 있는 다른 문서와 캡처 도구는 닫지 않습니다.",
            f"폴더: {drives.show(config.CAPTURE_BLOCK_FOLDER)}", watch="", stop_on_fail=False)

    def start_version_auto(self):
        minutes = version_test.WAIT_MINUTES
        self.confirm_and_start(
            version_test.AUTO, f"테스트 파일을 Excel로 수정하고, 약 {minutes}분 뒤 자동으로 생긴 버전을 확인해 복원합니다.",
            f"걸리는 시간: 약 {minutes + 2}분 (늦게 반영되면 {version_test.EXTRA_MINUTES}분까지 더 기다림)",
            "기다리는 동안에는 안내 팝업이 뜨며, 그때는 PC를 사용해도 됩니다.\n복원된 파일은 같은 폴더에 남습니다.",
            f"파일: {drives.show(version_test.FILE)}")

    def start_version_manual(self):
        self.confirm_and_start(
            version_test.MANUAL, "테스트 파일을 Excel로 수정하고 현재 버전을 저장한 뒤, 그 버전을 복원하고 삭제합니다.",
            "삭제하는 것은 이번에 저장한 버전 하나이며, 이전 버전은 지우지 않습니다.",
            "복원된 파일은 같은 폴더에 남습니다.", f"파일: {drives.show(version_test.FILE)}")

    def start_policy(self, title=policy_test.TEST_NAME, item=""):
        """보안 정책 테스트를 실행한다. item이 있으면 그 항목 하나만 실행한다."""
        try:
            plan = policy_test.load_plan(item)
        except StepFailed as error:
            QMessageBox.warning(self, title, str(error))
            return
        other = ("" if plan["login"].lower() == config.REQUESTER_ID.lower()
                 else f"\n주의: config_local.py의 신청자({config.REQUESTER_ID or '미입력'})와 다릅니다.")
        answer = QMessageBox.warning(
            self, title,
            f"{plan['login']} 계정에 걸린 정책이 동작하는지 확인합니다. 정책은 바꾸지 않습니다.{other}\n\n"
            f"서버: {plan['server_url']}\n시험 폴더: {plan['area']['box']} › {plan['area']['folder']}\n"
            f"테스트: {len(plan['items'])}개\n\n"
            "열려 있는 문서를 저장하고 모두 닫아 주세요. 클립보드의 내용이 바뀝니다.\n"
            "실행 중에는 마우스와 키보드를 사용하지 마세요." + CLEAR_NOTE,
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            stop_event = threading.Event()
            steps = policy_test.build_steps(stop_event, lambda: self.worker.test_run, item)
            # 항목끼리 독립적이라 하나가 실패해도 계속한다. 화면 감시는 캡처금지 판정을 흐릴 수 있어 끈다.
            self.start_test(title, steps, stop_on_fail=False, stop_event=stop_event)

    def confirm_and_start(self, module, effect, details, note, target, watch="screen", stop_on_fail=True):
        """서버에 영향을 주는 테스트는 내용을 보여 주고 확인을 받은 뒤 시작한다."""
        answer = QMessageBox.warning(
            self, module.TEST_NAME,
            f"{effect}\n\n서버(설정값): {config.SERVER_URL or '(미입력)'}\n"
            f"{target}\n{details}\n\n"
            f"실행 중에는 마우스와 키보드를 사용하지 마세요.{CLEAR_NOTE}\n{note}",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            stop_event = threading.Event()
            steps = module.build_steps(stop_event, lambda: self.worker.test_run)
            self.start_test(module.TEST_NAME, steps, stop_on_fail=stop_on_fail, stop_event=stop_event, watch=watch)

    def start_batch(self):
        window = SelectWindow(self, self.chosen)
        if window.exec() != QDialog.DialogCode.Accepted:
            return
        items = window.selected()
        self.chosen = {item.name for item in items}
        self.start_worker(batch.BATCH_NAME, len(items), threading.Event(), lambda stop_event, **callbacks: batch.BatchRun(
            items, stop_event, on_start=lambda run: self.worker.started_run.emit(run),
            on_done=lambda *args: self.worker.done_run.emit(*args), **callbacks))

    def start_test(self, name, steps, stop_on_fail=True, stop_event=None, watch=""):
        self.start_worker(name, len(steps), stop_event or threading.Event(), lambda **callbacks: TestRun(
            name, steps, stop_on_fail=stop_on_fail, watch=watch, **callbacks))

    def continue_batch(self):
        """중단된 선택실행에서 끝나지 않은 테스트만 이어서 한다."""
        worker = self.stopped_batch
        if self.worker is not None or worker is None or not self.results_ready():
            return
        if self.shown_worker is not worker:     # 그 사이에 다른 테스트를 했으면 표를 비우고 시작한다.
            self.clear_results(worker)
        self.progress.setRange(0, len(worker.job.entries))
        self.progress.setValue(len(worker.job.entries) - len(worker.job.remaining()))
        worker.stop_event.clear()
        self.launch(worker, f"{batch.BATCH_NAME} - 이어서 진행")

    def refresh_continue(self):
        left = [entry.item.name for entry in self.stopped_batch.job.remaining()] if self.stopped_batch else []
        self.continue_button.setEnabled(bool(left) and self.worker is None)
        self.continue_button.setToolTip(f"남은 테스트 {len(left)}개: {', '.join(left)}" if left
                                        else "테스트 선택실행을 중단하면 남은 테스트부터 이어서 할 수 있습니다.")
        return left

    def clear_results(self, worker):
        self.table.clearSpans()
        self.table.setRowCount(0)
        self.rows, self.titles = [], {}
        self.shown_worker = worker

    def start_worker(self, name, count, stop_event, make_job):
        if self.worker is not None or not self.results_ready():
            return
        worker = Worker(stop_event, make_job)
        self.clear_results(worker)
        self.progress.setRange(0, count)
        self.progress.setValue(0)
        worker.log.connect(self.log_view.appendPlainText)
        worker.step.connect(self.show_step)
        worker.result.connect(self.add_result)
        worker.crashed.connect(self.show_crash)
        worker.notice.connect(self.show_notice)
        worker.started_run.connect(self.batch_started)
        worker.done_run.connect(self.batch_done)
        worker.finished.connect(self.test_finished)
        self.launch(worker, f"{name} - 시작")

    def launch(self, worker, status):
        self.viewer.close()     # 테스트하는 화면을 가리거나 캡처에 찍히지 않게 한다.
        self.summary_label.setText("실행 중...")
        self.status_label.setText(status)
        for button in self.start_buttons:
            button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.worker = worker
        self.shown_run = worker.test_run
        self.refresh_continue()
        worker.start()

    def stop_test(self):
        if self.finish_event is not None:  # 기능 모니터링은 중단이 아니라 정상 종료로 처리한다.
            self.finish_event.set()
            self.stop_button.setEnabled(False)
            self.status_label.setText("기록을 정리하는 중")
        elif self.worker is not None:
            self.worker.stop_event.set()
            self.stop_button.setEnabled(False)
            self.status_label.setText("중단 요청됨 - 현재 단계가 끝나면 멈춥니다")

    def show_step(self, number, total, name):
        if not self.worker.stop_event.is_set():
            self.status_label.setText(f"{self.shown_run.test_name} - {number}/{total} {name}")

    # --- 테스트 선택실행 ---
    def add_title(self, text) -> int:
        """결과 표에 테스트 이름만 적은 줄을 넣는다."""
        row = self.table.rowCount()
        self.table.insertRow(row)
        item = QTableWidgetItem(text)
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        item.setBackground(QColor("#eef4fb"))
        item.setForeground(QColor("#1f2933"))
        self.table.setItem(row, 0, item)
        self.table.setSpan(row, 0, 1, self.table.columnCount())
        self.rows.append(None)
        self.table.scrollToBottom()
        return row

    def batch_started(self, run):
        resumed = run in self.titles
        self.shown_run = run
        self.timeline = self.worker.job.report      # 끝난 테스트부터 바로 볼 수 있다.
        self.timeline_button.setEnabled(self.timeline.is_file())
        self.titles[run] = self.add_title(f"{run.test_name}{' (이어서)' if resumed else ''}")

    def batch_done(self, run, status, until):
        if run is None:         # 단계를 만들지 못한 경우. 이유는 실행 로그에 있다.
            self.add_title(f"실행하지 못한 테스트가 있습니다 - {status}. 실행 로그를 확인하세요.")
        else:
            title = self.table.item(self.titles[run], 0)
            title.setText(f"{title.text()} - " + (f"{until:%H:%M} 이후 이어서 진행" if until else
                                                  f"{status} · {duration_text(sum(r.seconds for r in run.results), 1)}"))
            if not until:
                title.setForeground(QColor(STATUS_COLORS[status]))
        if until:
            self.summary_label.setText(f"실행 중... {run.test_name}은(는) {until:%H:%M} 이후에 이어서 진행합니다.")
            return
        if run is None or not run.interrupted:
            self.progress.setValue(self.progress.value() + 1)
        if run and run.test_name == environment_check.TEST_NAME:
            self.save_table(run)

    def add_result(self, result):
        row = self.table.rowCount()
        self.table.insertRow(row)
        number = next(n for n, r in enumerate(self.shown_run.results, start=1) if r is result)
        self.rows.append((number, result, self.shown_run.folder))
        actual = f"{result.actual} [{result.error}]" if result.error else result.actual
        if result.cause:
            actual = f"[{result.cause}] {actual}"
        for column, text in enumerate([result.step_name, result.status, result.expected, actual,
                                       duration_text(result.seconds)]):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, result.screenshot)
            if column == 1:
                item.setForeground(QColor(STATUS_COLORS[result.status]))
            self.table.setItem(row, column, item)
        if not self.titles:     # 선택실행의 진행률은 테스트 단위로 센다.
            self.progress.setValue(row + 1)
        if result.screenshot:
            self.show_capture(result.screenshot)

    def show_notice(self, text, popup):
        """테스트가 오래 기다릴 때의 안내 팝업. text가 비면 닫고, popup이면 닫혀 있어도 새로 띄운다."""
        if not text:
            if self.notice_box is not None:
                self.notice_box.close()
                self.notice_box = None
            return
        if popup and (self.notice_box is None or not self.notice_box.isVisible()):
            self.notice_box = QMessageBox(QMessageBox.Icon.Information, self.shown_run.test_name, text,
                                          QMessageBox.StandardButton.Ok, self)
            self.notice_box.setWindowModality(Qt.WindowModality.NonModal)      # 떠 있어도 [중단]을 누를 수 있다.
            self.notice_box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            self.notice_box.show()
        elif self.notice_box is not None:
            self.notice_box.setText(text)

    def show_crash(self, details):
        self.log_view.appendPlainText(details)
        QMessageBox.critical(self, "실행 오류", "테스트를 실행하지 못했습니다. 실행 로그를 확인하세요.")

    def test_finished(self):
        job, stopped = self.worker.job, self.worker.stop_event.is_set()
        worker = self.worker
        worker.wait()
        self.worker = None
        selected = isinstance(job, batch.BatchRun)
        name, results = (batch.BATCH_NAME, job.results()) if selected else (job.test_name, job.results)
        self.status_label.setText(f"{name} - {'중단됨' if stopped else '종료'}")
        self.summary_label.setText(summary_text(results))
        if selected:
            verdicts = [entry.status for entry in job.entries]
            self.summary_label.setText(f"테스트 {len(verdicts)}개 · " + " · ".join(
                f"{word} {verdicts.count(status)}" for word, status in
                (("성공", PASS), ("실패", FAIL), ("경고", WARNING), ("미실행", NOT_TESTED))) + f" · 총 소요 시간 {duration_text(job.total_seconds(), 0)}"
                f"\n단계: {summary_text(results)}")
        for button in self.start_buttons:
            button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.stop_button.setText("중단")
        self.finish_event = None
        if selected:
            self.stopped_batch = worker if job.remaining() else None
        left = self.refresh_continue()
        if selected and left:
            self.summary_label.setText(f"{self.summary_label.text()}\n남은 테스트 {len(left)}개: {', '.join(left)}. 테스트가 연 "
                                       "신청 창이나 공유 창이 남아 있으면 닫고 [이어서 진행]을 누르세요.")
        if selected:
            self.timeline = job.report
        else:
            self.timeline = job.folder / "timeline.html"
            if job.test_name == environment_check.TEST_NAME and job.results:
                self.save_table(job)
        self.timeline_button.setEnabled(self.timeline.is_file())
        if name == ui_inspect.TEST_NAME:
            self.show_saved_folder(job.folder)
        self.show_report(job, name)
        problems = save_problems(job)
        if problems:
            self.log_view.appendPlainText("저장하지 못한 결과:\n" + "\n".join(problems))
            QMessageBox.warning(self, "결과를 저장하지 못함", f"일부 결과 파일을 저장하지 못했습니다. 화면의 판정은 그대로 볼 수 있습니다.\n"
                                f"저장 폴더: {job.folder}\n\n" + "\n".join(problems[:10]))

    def show_report(self, job, name):
        """테스트가 완료되면 총 소요 시간과 카테고리별 결과를 적은 보고서를 만들어 연다."""
        lines = report_lines(job, self.pressed)
        if lines is None:
            return
        seconds = job.total_seconds() if isinstance(job, batch.BatchRun) else sum(r.seconds for r in job.results)
        try:
            self.report = report.save(job.folder, name, lines, [title for title, _ in CATEGORIES], seconds)
        except OSError as error:
            job.save_errors[config.REPORT_FILE_NAME] = str(error)      # test_finished가 창으로 알린다.
            return
        self.report_button.setEnabled(True)
        self.log_view.appendPlainText(f"결과 보고서: {self.report}")
        if config.OPEN_REPORT:
            self.open_report()

    def save_table(self, run):
        """환경 점검처럼 다른 창을 쓰지 않는 테스트는 이 프로그램의 결과 표를 캡처로 남긴다."""
        folder = run.folder / SHOT_FOLDER
        name = f"01_{run.test_name.replace(' ', '')}.png"
        try:
            folder.mkdir(exist_ok=True)
        except OSError as error:
            run.save_errors[name] = str(error)
            return
        panel, table = self.table.parentWidget(), self.table    # 제목부터 표의 마지막 줄까지만 담는다.
        rows = table.horizontalHeader().height() + sum(table.rowHeight(r) for r in range(table.rowCount()))
        area = QRect(0, 0, panel.width(), table.y() + min(rows + 4, table.height()) + 10)
        if not panel.grab(area).save(str(folder / name)):
            run.save_errors[name] = "캡처를 저장하지 못함"

    def show_saved_folder(self, folder):
        """기능 모니터링이 끝나면 캡처와 UI 구조가 저장된 위치를 알려 준다."""
        self.summary_label.setText(f"{self.summary_label.text()}\n저장 경로: {folder}")
        box = QMessageBox(QMessageBox.Icon.Information, ui_inspect.TEST_NAME, f"기록을 저장했습니다.\n\n저장 경로: {folder}",
                          QMessageBox.StandardButton.Ok, self)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)     # 경로를 복사할 수 있게 한다.
        open_button = box.addButton("폴더 열기", QMessageBox.ButtonRole.ActionRole)
        box.exec()
        if box.clickedButton() is open_button:
            os.startfile(folder)

    def show_detail(self, row, column):
        """'실제 결과' 칸을 누르면 잘리지 않은 전체 내용과 그 단계의 로그를 연다."""
        if column == ACTUAL_COLUMN and self.rows[row]:
            self.detail.show_result(*self.rows[row])

    # --- 캡처 미리보기 ---
    def show_selected_capture(self):
        items = self.table.selectedItems()
        if items:
            path = self.table.item(items[0].row(), 0).data(Qt.ItemDataRole.UserRole)
            self.show_capture(path)

    def show_capture(self, path):
        self.preview = QPixmap(path) if path else QPixmap()
        self.refresh_preview()

    def refresh_preview(self):
        if self.preview.isNull():
            self.image_label.setText("캡처 없음")
            return
        self.image_label.setPixmap(self.preview.scaled(
            self.image_label.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def open_report(self):
        self.viewer.open(self.report)

    def open_timeline(self):
        self.viewer.open(self.timeline)

    def open_evidence(self):
        try:
            folder = result_root()
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except (StepFailed, OSError) as error:
            QMessageBox.warning(self, "증빙자료 폴더 열기", f"결과 폴더를 열지 못했습니다.\n{error}")

    def closeEvent(self, event):
        # 실행 중에 창을 닫으면 먼저 중단을 요청하고, 끝난 뒤 다시 닫게 한다.
        if self.worker is not None:
            self.stop_test()
            QMessageBox.information(self, "실행 중", "중단을 요청했습니다. 테스트가 멈춘 뒤 창을 닫아 주세요.")
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
