"""ClouDoc 테스트 자동화 - 메인 화면."""
import os
import sys
import threading
import traceback
import warnings

from PySide6.QtCore import QRect, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QApplication, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import config
from automation import test_data, ui_inspect
from automation.recorder import SHOT_FOLDER
from tests import environment_check, export_test, link_test, policy_test, share_test, web_link_test
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, StepFailed, TestRun, summary_text

STATUS_COLORS = {PASS: "#1b7f3b", FAIL: "#c62828", WARNING: "#b26a00", NOT_TESTED: "#6b7280"}

# 아직 구현하지 않은 기능. 구현이 끝나면 여기서 빼고 실제 버튼으로 바꾼다.
PLANNED_TESTS = [("전체 테스트 실행", "4단계")]
PLANNED_REPORTS = [("Excel 보고서 생성", "5단계"), ("PDF 보고서 생성", "5단계"),
                   ("과거 이력 조회", "5단계")]


class Worker(QThread):
    """테스트를 별도 스레드에서 실행해 화면이 멈추지 않게 한다."""
    log = Signal(str)
    step = Signal(int, int, str)
    result = Signal(object)
    crashed = Signal(str)

    def __init__(self, test_name, steps, stop_on_fail, stop_event, watch):
        super().__init__()
        self.stop_event = stop_event
        self.test_run = TestRun(test_name, steps, stop_on_fail=stop_on_fail,
                                stop_event=self.stop_event, watch=watch, on_log=self.log.emit,
                                on_step=self.step.emit, on_result=self.result.emit)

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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ClouDoc 테스트 자동화")
        self.resize(1180, 760)
        self.worker = None
        self.preview = QPixmap()
        self.finish_event = None    # UI 진단에서 [기록 종료]를 누르면 켜진다.
        self.timeline = None        # 마지막 실행의 timeline.html

        # --- 왼쪽: 실행 버튼 ---
        self.check_button = QPushButton("환경 점검")
        self.check_button.clicked.connect(self.start_environment_check)
        self.inspect_button = QPushButton("UI 진단")
        self.inspect_button.clicked.connect(self.start_inspect)
        self.export_button = QPushButton("반출 신청")
        self.export_button.clicked.connect(self.start_export)
        self.data_button = QPushButton("테스트 데이터 생성")
        self.data_button.clicked.connect(self.start_test_data)
        self.link_button = QPushButton("문서링크")
        self.link_button.clicked.connect(self.start_link)
        self.web_link_button = QPushButton("대외용 웹링크")
        self.web_link_button.clicked.connect(self.start_web_link)
        self.share_button = QPushButton("폴더 공유")
        self.share_button.clicked.connect(self.start_share)
        self.policy_button = QPushButton("보안 정책 테스트")
        self.policy_button.clicked.connect(self.start_policy)
        self.start_buttons = [self.check_button, self.inspect_button, self.data_button,
                              self.export_button, self.link_button, self.web_link_button,
                              self.share_button, self.policy_button]
        self.stop_button = QPushButton("중단")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_test)
        run_box = self._button_box("테스트 실행", [*self.start_buttons,
                                              *self._planned(PLANNED_TESTS),
                                              self.stop_button])

        folder_button = QPushButton("증빙자료 폴더 열기")
        folder_button.clicked.connect(self.open_evidence)
        self.timeline_button = QPushButton("최근 타임라인 열기")
        self.timeline_button.setEnabled(False)
        self.timeline_button.clicked.connect(self.open_timeline)
        report_box = self._button_box("결과 관리", [self.timeline_button, folder_button, *self._planned(PLANNED_REPORTS)])

        left = QWidget()
        left.setFixedWidth(210)
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(run_box)
        left_layout.addWidget(report_box)
        left_layout.addStretch()

        # --- 오른쪽: 상태, 결과 표, 로그, 최근 캡처 ---
        self.status_label = QLabel("대기 중")
        self.status_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.summary_label = QLabel("아직 실행한 테스트가 없습니다.")

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["단계", "판정", "기대 결과", "실제 결과", "시간(초)"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for column, width in enumerate([170, 100, 260, 300, 70]):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        # 표에서 행을 고르면 그 단계의 캡처를 보여준다.
        self.table.itemSelectionChanged.connect(self.show_selected_capture)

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
    @staticmethod
    def _planned(items):
        buttons = []
        for name, stage in items:
            button = QPushButton(f"{name} ({stage})")
            button.setEnabled(False)
            button.setToolTip(f"{stage}에서 구현 예정")
            buttons.append(button)
        return buttons

    @staticmethod
    def _button_box(title, buttons):
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        for button in buttons:
            button.setMinimumHeight(32)
            layout.addWidget(button)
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
            self, "UI 진단",
            "[확인]을 누르면 화면 기록을 시작합니다.\n"
            "진단할 기능을 처음부터 끝까지 직접 실행하세요. 메뉴, 팝업, 페이지가 바뀔 때마다 "
            "캡처와 UI 구조가 저장됩니다.\n\n"
            f"끝나면 [기록 종료]를 누르세요. {ui_inspect.IDLE_SECONDS}초 동안 변화가 없으면 자동으로 끝납니다.\n\n"
            "이 도구는 읽기만 하며 아무것도 클릭하지 않습니다.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            finish_event = threading.Event()
            steps = ui_inspect.build_steps(finish_event, lambda: self.worker.test_run)
            self.start_test(ui_inspect.TEST_NAME, steps, watch="tree")
            self.finish_event = finish_event
            self.stop_button.setText("기록 종료")

    def start_test_data(self):
        self.start_test(test_data.TEST_NAME, test_data.build_steps())

    def start_export(self):
        self.confirm_and_start(
            export_test, "실제 반출 신청이 ClouDoc 서버에 등록됩니다.",
            f"승인권자: {config.APPROVER_ID or '(미입력)'}\n결재방법: {export_test.APPROVAL_METHOD}",
            "신청 후 확인 팝업이 뜨면 직접 눌러 주세요.")

    def start_link(self):
        self.confirm_and_start(
            link_test, "실제 문서링크가 ClouDoc 서버에 생성되고, Edge로 접속해 문서를 내려받습니다.",
            f"받는 사람: {config.LINK_RECIPIENT}\n인증: 에이전트 로그인, 패스워드\n"
            f"저장 폴더: {config.DOWNLOAD_FOLDER or '(미입력)'}",
            "클립보드의 내용이 바뀝니다.")

    def start_web_link(self):
        self.confirm_and_start(
            web_link_test, "실제 결재 신청과 대외용 웹링크가 ClouDoc 서버에 생성되고, "
                           "Edge로 접속해 파일을 내려받습니다.",
            f"받는 사람: {web_link_test.RECIPIENT}\n인증: 패스워드\n"
            f"승인권자: {config.APPROVER_ID or '(미입력)'}\n결재방법: {web_link_test.APPROVAL_METHOD}\n"
            f"저장 폴더: {web_link_test.FOLDER or '(미입력)'}",
            "클립보드의 내용이 바뀝니다.")

    def start_share(self):
        self.confirm_and_start(
            share_test, "실제 폴더 공유가 ClouDoc 서버에 설정됩니다. 테스트가 끝나도 공유는 해제되지 않습니다.",
            f"공유 이름: {share_test.SHARE_NAME}\n"
            f"공유 대상: {' > '.join([*share_test.DEPARTMENTS, share_test.TARGET])}\n사용 권한: 모든 권한 허용",
            "이미 공유된 폴더이면 바꾸지 않고 멈춥니다.", f"폴더: {share_test.FOLDER or '(미입력)'}")

    def start_policy(self):
        try:
            plan = policy_test.load_plan()
        except StepFailed as error:
            QMessageBox.warning(self, policy_test.TEST_NAME, str(error))
            return
        other = ("" if plan["login"].lower() == config.REQUESTER_ID.lower()
                 else f"\n주의: config.py의 신청자({config.REQUESTER_ID or '미입력'})와 다릅니다.")
        answer = QMessageBox.warning(
            self, policy_test.TEST_NAME,
            f"{plan['login']} 계정에 걸린 정책이 동작하는지 확인합니다. 정책은 바꾸지 않습니다.{other}\n\n"
            f"서버: {plan['server_url']}\n시험 폴더: {plan['area']['box']} › {plan['area']['folder']}\n"
            f"테스트: {len(plan['items'])}개\n\n"
            "열려 있는 문서를 저장하고 모두 닫아 주세요. 클립보드의 내용이 바뀝니다.\n"
            "실행 중에는 마우스와 키보드를 사용하지 마세요.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            stop_event = threading.Event()
            steps = policy_test.build_steps(stop_event, lambda: self.worker.test_run)
            # 항목끼리 독립적이라 하나가 실패해도 계속한다. 화면 감시는 캡처금지 판정을 흐릴 수 있어 끈다.
            self.start_test(policy_test.TEST_NAME, steps, stop_on_fail=False, stop_event=stop_event)

    def confirm_and_start(self, module, effect, details, note, target=""):
        """서버에 영향을 주는 테스트는 내용을 보여 주고 확인을 받은 뒤 시작한다."""
        answer = QMessageBox.warning(
            self, module.TEST_NAME,
            f"{effect}\n\n서버(설정값): {config.SERVER_URL or '(미입력)'}\n"
            f"{target or '파일: ' + (config.TEST_FILE or '(미입력)')}\n{details}\n\n"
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
        self.worker.log.connect(self.log_view.appendPlainText)
        self.worker.step.connect(self.show_step)
        self.worker.result.connect(self.add_result)
        self.worker.crashed.connect(self.show_crash)
        self.worker.finished.connect(self.test_finished)
        self.worker.start()

    def stop_test(self):
        if self.finish_event is not None:  # UI 진단은 중단이 아니라 정상 종료로 처리한다.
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
        if run.test_name in (environment_check.TEST_NAME, test_data.TEST_NAME):
            folder = run.folder / SHOT_FOLDER
            folder.mkdir(exist_ok=True)
            panel, table = self.table.parentWidget(), self.table    # 제목부터 표의 마지막 줄까지만 담는다.
            rows = table.horizontalHeader().height() + sum(table.rowHeight(r) for r in range(table.rowCount()))
            area = QRect(0, 0, panel.width(), table.y() + min(rows + 4, table.height()) + 10)
            panel.grab(area).save(str(folder / f"01_{run.test_name.replace(' ', '')}.png"))
        self.timeline = run.folder / "timeline.html"
        self.timeline_button.setEnabled(self.timeline.is_file())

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
