"""프린트 워터마크 테스트: Excel 문서를 PDF로 인쇄하고, 워터마크가 찍혔는지 확인한다.

테스트문서1.xlsx 실행 → 인쇄 → Microsoft Print to PDF 선택 → 인쇄 → PDF 저장 → Excel 종료 → PDF 확인
창 제목과 요소 이름은 VM의 기능 모니터링 기록(2026-12-30 09:56)에서 확인했다.
"""
import re
import time
from datetime import datetime, timedelta
from pathlib import PureWindowsPath

import config
from automation import drives, guide_shot, pdf_page, uia
from automation.edge import Edge
from automation.screenshot import wait_settled
from automation.explorer import same_path
from automation.window_control import DIALOG_CLASS, find_button, window_texts
from tests.base import FAIL, PASS, WARNING, Step, StepFailed, require_box
from tests.common import windows_of
from tests.excel_print import BM_CLICK, EXCEL, OPEN_TIMEOUT, PRINT_TIMEOUT, PRINTER, SAVE_TITLE, ExcelPrintTest

TEST_NAME = "프린트 워터마크"
PDF_FILE = config.WATERMARK_FILE
PDF_NAME, FOLDER_NAME = PureWindowsPath(PDF_FILE).name, PureWindowsPath(PDF_FILE).parent.name

ID_NAME, ID_SAVE = 1001, 1      # 저장 창의 파일 이름 칸(주소 표시줄도 같은 번호), [저장]


def same_letters(text: str) -> str:
    """글자 인식이 헷갈리는 글자(0과 O, 1과 I와 l)와 띄어쓰기, 기호의 차이를 없앤다."""
    return re.sub(r"[\W_]", "", text).lower().translate(str.maketrans("oil", "011"))


def check_image(page) -> tuple[str, str, tuple | None]:
    """가운데의 ClouDoc 이미지. (판정, 설명, 찍힌 영역)을 돌려준다."""
    box = pdf_page.marks_in(page, pdf_page.CENTER)
    if not box:
        return FAIL, "가운데 이미지 없음", None
    match = pdf_page.logo_match(page, box)
    if match >= pdf_page.LOGO_MATCH:
        return PASS, f"가운데 Cloudoc 이미지 있음 (모양 일치 {match:.0%})", box
    return WARNING, f"가운데에 찍힌 것이 있지만 Cloudoc 이미지인지 확인하지 못함 (모양 일치 {match:.0%})", box


def check_text(page, account: str, days) -> tuple[str, str, tuple | None]:
    """좌측 하단의 텍스트. 로그인 계정이나 인쇄한 날짜(days)가 읽혀야 워터마크로 확정한다."""
    box = pdf_page.marks_in(page, pdf_page.LOWER_LEFT)
    if not box:
        return FAIL, "좌측 하단 텍스트 없음", None
    try:
        text = pdf_page.text_in(page, box)
    except pdf_page.PdfError as error:
        return WARNING, f"좌측 하단에 찍힌 것이 있지만 글자를 읽지 못함 ({error})", box
    letters = same_letters(text)
    found = [name for name, wanted in [("계정", [account]), ("날짜", [f"{day:%Y%m%d}" for day in days])]
             if any(same_letters(w) and same_letters(w) in letters for w in wanted)]
    if found:
        return PASS, f"좌측 하단 텍스트 있음 ({', '.join(found)} 확인): {text}", box
    return WARNING, f"좌측 하단에 찍힌 것이 있지만 계정이나 날짜가 읽히지 않음: {text or '읽은 글자 없음'}", box


class WatermarkTest(ExcelPrintTest):
    file_setting = "WATERMARK_SOURCE_FILE"

    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.pdf = drives.resolve(PDF_FILE)
        self.edge = None
        self.printed_at = datetime.now()

    def steps(self) -> list[Step]:
        return [
            Step("파일실행", "테스트 파일이 Excel에서 열림", self.open_file),
            Step("인쇄화면", "파일 → 인쇄 화면이 표시됨", self.open_print),
            Step("프린터선택", f"프린터 목록에서 {PRINTER}가 선택됨", self.choose_printer),
            Step("PDF저장", f"저장 창에서 {FOLDER_NAME} 폴더를 선택하고 {PDF_NAME}로 저장됨", self.save_pdf),
            Step("엑셀종료", "테스트가 연 Excel 문서가 닫힘", self.close_excel),
            Step("PDF열기", f"{PDF_NAME}가 Edge에서 열림", self.open_pdf),
            Step("워터마크확인", "가운데에 Cloudoc 이미지, 좌측 하단에 텍스트가 있음", self.check_watermark),
        ]

    # --- 1. 파일 실행 ---
    def open_file(self):
        self.find_file()
        self.pdf = require_box(PDF_FILE, "WATERMARK_FILE")
        if self.pdf.suffix.lower() != ".pdf":
            raise StepFailed("설정 오류", f"WATERMARK_FILE은 pdf 파일이어야 함: {self.pdf}")
        self.check_closed()
        try:
            self.pdf.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StepFailed("저장 폴더 생성 실패", f"{self.pdf.parent}를 만들지 못함: {error}") from error
        return self.open_excel()

    # --- 4. 인쇄와 저장 ---
    @staticmethod
    def address_bar(dialog: int):
        """저장 창 위쪽의 주소 표시줄. 이름은 '주소: Y:\\자동화도구테스트' 형태이다."""
        return uia.only([b for b in uia.elements(dialog, "ToolBar") if b.element_info.automation_id == str(ID_NAME)])

    def choose_folder(self, dialog: int) -> None:
        """저장 창의 주소 표시줄로 저장할 폴더를 연다. 파일 이름 칸에는 경로를 넣지 않는다."""
        import win32con
        import win32gui
        from pywinauto.keyboard import send_keys

        def shown():
            bar = self.address_bar(dialog)
            return bool(bar) and same_path(uia.name_of(bar).partition(": ")[2], self.pdf.parent)

        if shown():
            return
        before = self.controls(dialog, "Edit")
        guide_shot.bring_to_front(dialog)
        send_keys("%d")         # Alt+D: 주소 표시줄을 입력 칸으로 바꾼다.
        box = self.wait(lambda: uia.only([h for h in self.controls(dialog, "Edit") if h not in before]), 5)
        if not box:
            raise StepFailed("화면 구성 다름", "저장 창의 주소 표시줄에 입력할 수 없음")
        with self.recorder.action("폴더 선택", str(self.pdf.parent)):
            win32gui.SendMessage(box, win32con.WM_SETTEXT, 0, str(self.pdf.parent))
            if not guide_shot.in_front(dialog):
                raise StepFailed("창 조작 실패", "저장 창이 맨 앞에 있지 않아 폴더를 선택하지 않음")
            send_keys("{ENTER}")
        if not self.wait(shown):
            raise StepFailed("폴더 선택 실패", f"저장 창이 {self.pdf.parent} 폴더로 이동하지 않음")

    def finished(self) -> bool:
        """PDF가 끝까지 쓰였는지. 이전 실행의 파일과 헷갈리지 않게 시각도 본다."""
        try:
            if self.pdf.stat().st_mtime < self.printed_at.timestamp() - 2:
                return False
            return b"%%EOF" in self.pdf.read_bytes()[-1024:]
        except OSError:         # 아직 없거나 쓰는 중
            return False

    def save_pdf(self):
        import win32con
        import win32gui
        known = self.window_keys()
        self.press_print()
        dialog = self.wait(self.save_dialog, PRINT_TIMEOUT)
        if not dialog:
            others = [f"[{w['title']}] {window_texts(w['handle'])}" for w in self.new_windows(known)]
            raise StepFailed("저장 화면 미표시", f"인쇄했지만 '{SAVE_TITLE}' 창이 열리지 않음. 새로 뜬 창: {' / '.join(others) or '없음'}")
        name = self.wait(lambda: self.dialog_item(dialog, ID_NAME, "Edit"), 10)
        save = self.dialog_item(dialog, ID_SAVE, "Button")
        if not name or not save:
            raise StepFailed("화면 구성 다름", "저장 창에서 파일 이름 칸이나 [저장]을 찾지 못함")
        self.choose_folder(dialog)
        with self.recorder.action("입력", f"파일 이름: {self.pdf.name}"):
            win32gui.SendMessage(name, win32con.WM_SETTEXT, 0, self.pdf.name)
        if uia.window(name).iface_value.CurrentValue != self.pdf.name:
            raise StepFailed("입력 실패", "파일 이름 칸의 내용이 저장할 이름과 다름")
        self.shoot_window(f"{FOLDER_NAME} 폴더를 선택하고 파일 이름({PDF_NAME})을 입력한 뒤 [저장] 버튼을 누릅니다.",
                          dialog, self.address_bar(dialog), name, save)
        existed = self.pdf.exists()
        self.printed_at = datetime.now()
        with self.recorder.action("클릭", "저장"):
            win32gui.PostMessage(save, BM_CLICK, 0, 0)
        if existed:
            self.confirm_overwrite(dialog)
        if not self.wait(self.finished, PRINT_TIMEOUT):
            raise StepFailed("PDF 저장 실패", f"{PRINT_TIMEOUT}초 안에 PDF가 만들어지지 않음: {self.pdf}")
        return PASS, f"저장됨: {self.pdf} ({self.pdf.stat().st_size:,}바이트)" + (" (이전 실행의 파일을 바꿈)" if existed else "")

    def confirm_overwrite(self, dialog: int) -> None:
        """이전 실행에서 만든 PDF가 있으면 바꿀지 묻는 창에서 [예]를 누른다. 이 파일을 묻는 창일 때만 누른다."""
        import win32gui

        def question():
            return uia.only([w["handle"] for w in windows_of((EXCEL,)) if w["class"] == DIALOG_CLASS and w["handle"] != dialog
                             and PDF_NAME in window_texts(w["handle"]) and find_button(w["handle"], "예")])

        box = self.wait(question, 10)
        if not box:
            raise StepFailed("화면 구성 다름", f"같은 이름의 파일을 바꿀지 묻는 창을 찾지 못함: {self.pdf}")
        with self.recorder.action("클릭", "예 (이전 실행의 PDF 바꾸기)"):
            win32gui.PostMessage(find_button(box, "예"), BM_CLICK, 0, 0)

    # --- 6. PDF 열기 ---
    def open_pdf(self):
        self.edge = Edge(self.pdf.parent, self.stop_event)
        with self.recorder.action("실행", f"Microsoft Edge: {self.pdf}"):
            self.edge.start(self.timeout, self.pdf.as_uri() + "#zoom=45")     # 첫 쪽 전체가 보이는 크기

        def loaded():
            names = [uia.name_of(e) for e in uia.elements(self.edge.handle, "Document", "Group")]
            return "PDF Document" in names

        if not self.wait(loaded, OPEN_TIMEOUT):
            raise StepFailed("PDF 열기 실패", f"Edge에 PDF가 표시되지 않음. 페이지: {self.edge.page_texts() or '내용 없음'}")
        time.sleep(1)
        wait_settled(5)
        self.recorder.guide(f"저장한 {PDF_NAME}를 열어 워터마크를 확인합니다.",
                            lambda: {"areas": [guide_shot.window_rect(self.edge.handle)]}, self.edge.handle)
        self.edge.close()
        return PASS, f"Edge에서 열림: {self.pdf}"

    # --- 7. 워터마크 ---
    def check_watermark(self):
        try:
            page = pdf_page.first_page(self.pdf.read_bytes())
        except (pdf_page.PdfError, OSError) as error:
            return WARNING, f"PDF를 그림으로 바꾸지 못해 자동으로 판정하지 못함. 캡처를 확인하세요: {error}", "추가 확인 필요"
        image, text = check_image(page), check_text(
            page, config.REQUESTER_ID, {self.printed_at.date(), (self.printed_at + timedelta(minutes=5)).date()})
        self.attach_page(page, [box for _, _, box in (image, text) if box])
        statuses, actual = {image[0], text[0]}, f"{image[1]} / {text[1]}"
        if FAIL in statuses:
            return FAIL, f"{actual}. 이 계정과 프린터에 프린트 워터마크 정책이 적용되어 있는지 확인하세요", "워터마크 없음"
        if WARNING in statuses:
            return WARNING, f"{actual}. 캡처를 확인하세요", "추가 확인 필요"
        return PASS, actual

    def attach_page(self, page, boxes) -> None:
        """PDF의 첫 쪽 전체에 찾은 자리를 표시해 증빙으로 남긴다."""
        from PIL import ImageDraw, ImageOps
        page = page.copy()
        for box in boxes if guide_shot.HIGHLIGHT else ():
            ImageDraw.Draw(page).rectangle(guide_shot.grow(box, 15), outline=guide_shot.RED, width=6)
        page.thumbnail((1200, 1200))
        source = self.recorder.folder / "pdf_page.png"
        ImageOps.expand(page, 1, "gray").save(source)
        self.recorder.attach(source, "인쇄한 PDF의 첫 쪽입니다. 가운데의 Cloudoc 이미지와 좌측 하단의 텍스트가 워터마크입니다.")
        source.unlink()

    # --- 정리 ---
    def close_leftover(self) -> None:
        if self.edge:
            self.edge.close()
        super().close_leftover()


def build_steps(stop_event, get_run) -> list[Step]:
    return WatermarkTest(stop_event, get_run).steps()
