"""ClouDoc 테스트 자동화 - 메인 화면."""
import os
import subprocess
import sys
import threading
import traceback
import warnings

from PySide6.QtCore import QRect, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import config
from automation import clipboard, drives, ui_inspect
from automation.recorder import SHOT_FOLDER
from automation.screenshot import safe_name
from tests import environment_check, export_test, grade_test, link_test, policy_test, share_test, version_test, web_link_test
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, StepFailed, TestRun, detail_text, summary_text

STATUS_COLORS = {PASS: "#1b7f3b", FAIL: "#c62828", WARNING: "#b26a00", NOT_TESTED: "#6b7280"}

# 왼쪽 버튼의 카테고리. (버튼 이름, 실행할 함수 이름). 함수 이름이 없으면 아직 만들지 않은 기능이다.
# 기능을 만들면 None을 함수 이름으로 바꾼다. "policy:"는 보안 정책 테스트에서 그 항목만 실행한다.
CATEGORIES = [
    ("준비", [("환경 점검", "start_environment_check"), ("기능 모니터링", "start_inspect")]),
    ("Basic", [("문서링크", "start_link"), ("폴더 공유", "start_share"),
               ("버전관리 (자동)", "start_version_auto"), ("현재 버전 저장", "start_version_manual")]),
    ("DiskLock", [("문서반출", "start_export")]),
    ("DiskLock Plus", [("화면캡처 금지", "policy:캡처금지"), ("클립보드 복사 제어", "policy:클립보드"),
                       ("프린트 워터마크", "policy:워터마크"), ("인쇄 제어", "policy:인쇄제어"),
                       ("인쇄 로그", None), ("스크린 워터마크", None)]),
    ("PC로그", [("PC로그", None)]),
    ("문서보안등급", [("문서보안등급", "start_grade")]),
    ("대외용 웹링크", [("대외용 웹링크", "start_web_link")]),
    ("외부DRM", [("외부DRM 반출", None)]),
    ("전체 실행", [("보안 정책 전체 (9개)", "start_policy"), ("전체 테스트 실행", None)]),
]
PLANNED_REPORTS = ["Excel 보고서 생성", "PDF 보고서 생성", "과거 이력 조회"]
ACTUAL_COLUMN = 3       # 결과 표에서 누르면 전체 내용이 열리는 칸

class Worker(QThread):
    """테스트를 별도 스레드에서 실행해 화면이 멈추지 않게 한다."""
    log = Signal(str)
    step = Signal(int, int, str)
    result = Signal(object)
    notice = Signal(str, bool)
    crashed = Signal(str)

    def __init__(self, test_name, steps, stop_on_fail, stop_event, watch):
        super().__init__()
        self.stop_event = stop_event
        self.test_run = TestRun(test_name, steps, stop_on_fail=stop_on_fail,
                                stop_event=self.stop_event, watch=watch, on_log=self.log.emit,
                                on_step=self.step.emit, on_result=self.result.emit,
                                on_notice=self.notice.emit)

    def run(self):
        try:
            # Windows UI 자동화(COM)는 사용하는 스레드마다 초기화가 필요하다.
            sys.coinit_flags = 0  # 0 = 멀티스레드 방식
            # 위 설정을 알리는 pywinauto의 안내 문구는 오류가 아니므로 숨긴다.
            warnings.filterwarnings("ignore", message="Apply externally defined coinit_flags")
            import comtypes
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            try:
                self.test_run.execute()
            finally:
                comtypes.CoUninitialize()
        except Exception:
            self.crashed.emit(traceback.format_exc())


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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ClouDoc 테스트 자동화")
        self.resize(1320, 860)
        self.worker = None
        self.preview = QPixmap()
        self.finish_event = None    # 기능 모니터링에서 [기록 종료]를 누르면 켜진다.
        self.timeline = None        # 마지막 실행의 timeline.html
        self.shown_run = None       # 결과 표에 표시된 실행
        self.detail = DetailWindow(self)

        # --- 왼쪽: 카테고리별 실행 버튼 ---
        self.notice_box = None      # 기다리는 동안 띄우는 안내 팝업
        self.start_buttons = []     # 테스트를 실행하는 동안 누를 수 없게 하는 버튼
        self.buttons = {}           # 버튼 이름 → 버튼
        category_layout = QVBoxLayout()
        for title, items in CATEGORIES:
            category_layout.addWidget(self._button_box(title, [self._test_button(*item) for item in items]))

        folder_button = QPushButton("증빙자료 폴더 열기")
        folder_button.clicked.connect(self.open_evidence)
        self.timeline_button = QPushButton("최근 타임라인 열기")
        self.timeline_button.setEnabled(False)
        self.timeline_button.clicked.connect(self.open_timeline)
        category_layout.addWidget(self._button_box("결과 관리", [
            self.timeline_button, folder_button, *[self._test_button(name, None) for name in PLANNED_REPORTS]]))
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

        left = QWidget()
        left.setFixedWidth(340)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(scroll, 1)
        left_layout.addWidget(self.stop_button)

        # --- 오른쪽: 상태, 결과 표, 로그, 최근 캡처 ---
        self.status_label = QLabel("대기 중")
        self.status_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.summary_label = QLabel("아직 실행한 테스트가 없습니다.")

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["단계", "판정", "기대 결과", "실제 결과 (누르면 전체 보기)", "시간(초)"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for column, width in enumerate([170, 100, 260, 300, 70]):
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
    def start_environment_check(self):
        # 점검 항목은 서로 독립적이므로 하나가 실패해도 나머지를 계속 확인한다.
        self.start_test(environment_check.TEST_NAME, environment_check.build_steps(),
                        stop_on_fail=False)

    def start_inspect(self):
        answer = QMessageBox.information(
            self, ui_inspect.TEST_NAME,
            "[확인]을 누르면 화면 기록을 시작합니다.\n"
            "진단할 기능을 처음부터 끝까지 직접 실행하세요. 메뉴, 팝업, 페이지가 바뀔 때마다 "
            "캡처와 UI 구조가 저장됩니다.\n\n"
            f"끝나면 [기록 종료]를 누르세요. {ui_inspect.IDLE_SECONDS}초 동안 변화가 없으면 자동으로 끝납니다.\n\n"
            "이 도구는 읽기만 하며 아무것도 클릭하지 않습니다.\n\n"
            f"저장 경로: {config.EVIDENCE_DIR}\\날짜\\시각_{safe_name(ui_inspect.TEST_NAME)}",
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
            "신청 후 확인 팝업이 뜨면 직접 눌러 주세요.")

    def start_link(self):
        self.confirm_and_start(
            link_test, "실제 문서링크가 ClouDoc 서버에 생성되고, Edge로 접속해 문서를 내려받습니다.",
            f"받는 사람: {config.LINK_RECIPIENT}\n인증: 에이전트 로그인, 패스워드\n"
            f"저장 폴더: {drives.show(config.DOWNLOAD_FOLDER)}",
            "클립보드의 내용이 바뀝니다.")

    def start_web_link(self):
        self.confirm_and_start(
            web_link_test, "실제 결재 신청과 대외용 웹링크가 ClouDoc 서버에 생성되고, "
                           "Edge로 접속해 파일을 내려받습니다.",
            f"받는 사람: {web_link_test.RECIPIENT}\n인증: 패스워드\n"
            f"승인권자: {config.APPROVER_ID or '(미입력)'}\n결재방법: {web_link_test.APPROVAL_METHOD}\n"
            f"저장 폴더: {drives.show(web_link_test.FOLDER)}",
            "클립보드의 내용이 바뀝니다.")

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
            "실행 중에는 마우스와 키보드를 사용하지 마세요.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            stop_event = threading.Event()
            steps = policy_test.build_steps(stop_event, lambda: self.worker.test_run, item)
            # 항목끼리 독립적이라 하나가 실패해도 계속한다. 화면 감시는 캡처금지 판정을 흐릴 수 있어 끈다.
            self.start_test(title, steps, stop_on_fail=False, stop_event=stop_event)

    def confirm_and_start(self, module, effect, details, note, target=""):
        """서버에 영향을 주는 테스트는 내용을 보여 주고 확인을 받은 뒤 시작한다."""
        answer = QMessageBox.warning(
            self, module.TEST_NAME,
            f"{effect}\n\n서버(설정값): {config.SERVER_URL or '(미입력)'}\n"
            f"{target or '파일: ' + drives.show(config.TEST_FILE)}\n{details}\n\n"
            f"실행 중에는 마우스와 키보드를 사용하지 마세요.\n{note}",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            stop_event = threading.Event()
            steps = module.build_steps(stop_event, lambda: self.worker.test_run)
            self.start_test(module.TEST_NAME, steps, stop_event=stop_event, watch="screen")

    def start_test(self, name, steps, stop_on_fail=True, stop_event=None, watch=""):
        if self.worker is not None:
            return
        self.table.setRowCount(0)
        self.progress.setRange(0, len(steps))
        self.progress.setValue(0)
        self.summary_label.setText("실행 중...")
        self.status_label.setText(f"{name} - 시작")
        for button in self.start_buttons:
            button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.worker = Worker(name, steps, stop_on_fail, stop_event or threading.Event(), watch)
        self.shown_run = self.worker.test_run
        self.worker.log.connect(self.log_view.appendPlainText)
        self.worker.step.connect(self.show_step)
        self.worker.result.connect(self.add_result)
        self.worker.crashed.connect(self.show_crash)
        self.worker.notice.connect(self.show_notice)
        self.worker.finished.connect(self.test_finished)
        self.worker.start()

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
            self.status_label.setText(f"{self.worker.test_run.test_name} - {number}/{total} {name}")

    def add_result(self, result):
        row = self.table.rowCount()
        self.table.insertRow(row)
        actual = f"{result.actual} [{result.error}]" if result.error else result.actual
        if result.cause:
            actual = f"[{result.cause}] {actual}"
        for column, text in enumerate([result.step_name, result.status, result.expected, actual,
                                       f"{result.seconds:.2f}"]):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, result.screenshot)
            if column == 1:
                item.setForeground(QColor(STATUS_COLORS[result.status]))
            self.table.setItem(row, column, item)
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
            self.notice_box = QMessageBox(QMessageBox.Icon.Information, self.worker.test_run.test_name, text,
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
        run = self.worker.test_run
        stopped = self.worker.stop_event.is_set()
        self.worker.wait()
        self.worker = None
        self.status_label.setText(f"{run.test_name} - {'중단됨' if stopped else '종료'}")
        self.summary_label.setText(summary_text(run.results))
        for button in self.start_buttons:
            button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.stop_button.setText("중단")
        self.finish_event = None
        # 환경 점검처럼 다른 창을 쓰지 않는 테스트는 이 프로그램의 결과 표를 캡처로 남긴다.
        if run.test_name == environment_check.TEST_NAME:
            folder = run.folder / SHOT_FOLDER
            folder.mkdir(exist_ok=True)
            panel, table = self.table.parentWidget(), self.table    # 제목부터 표의 마지막 줄까지만 담는다.
            rows = table.horizontalHeader().height() + sum(table.rowHeight(r) for r in range(table.rowCount()))
            area = QRect(0, 0, panel.width(), table.y() + min(rows + 4, table.height()) + 10)
            panel.grab(area).save(str(folder / f"01_{run.test_name.replace(' ', '')}.png"))
        self.timeline = run.folder / "timeline.html"
        self.timeline_button.setEnabled(self.timeline.is_file())
        if run.test_name == ui_inspect.TEST_NAME:
            self.show_saved_folder(run.folder)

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
        if column == ACTUAL_COLUMN:
            self.detail.show_result(row + 1, self.shown_run.results[row], self.shown_run.folder)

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

    def open_timeline(self):
        os.startfile(self.timeline)

    def open_evidence(self):
        config.EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(config.EVIDENCE_DIR)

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
