"""환경 점검: 자동화 테스트를 시작할 수 있는 PC인지 확인한다.

테스트 폴더와 문서가 없으면 만든다. 그 밖에는 읽기만 하며, ClouDoc 기능은 실행하지 않는다.
"""
import sys
import winreg

import psutil
from PIL import Image, ImageGrab

import config
from automation import capture_tools, drives, edge, pdf_page, test_data
from automation.screenshot import is_blank
from tests.base import FAIL, PASS, WARNING, Step, StepFailed, require_box
from tests.excel_print import PRINTER

TEST_NAME = "환경 점검"


def check_windows():
    build = sys.getwindowsversion().build
    if build < 10240:
        return FAIL, f"지원하지 않는 Windows (빌드 {build})"
    name = "Windows 11" if build >= 22000 else "Windows 10"
    return PASS, f"{name} (빌드 {build})"


def check_client():
    wanted = config.CLOUDOC_PROCESS.lower()
    for process in psutil.process_iter(["name", "pid"]):
        if (process.info["name"] or "").lower() == wanted:
            return PASS, f"{config.CLOUDOC_PROCESS} 실행 중 (PID {process.info['pid']}). 로그인 여부는 확인하지 않음"
    return FAIL, f"{config.CLOUDOC_PROCESS} 프로세스가 없음"


def has_office(name: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{name}.Application\CLSID"))
        return True
    except OSError:
        return False


def has_edge() -> bool:
    try:
        return bool(edge.edge_path())
    except StepFailed:
        return False


def has_pdf_printer() -> bool:
    import win32print
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return PRINTER in [printer[2] for printer in win32print.EnumPrinters(flags)]


def has_ocr() -> bool:
    try:
        pdf_page.read_text(Image.new("RGB", (200, 80), "white"))
        return True
    except pdf_page.PdfError:
        return False


# (이름, 있는지 확인하는 함수, 없으면 할 수 없거나 직접 확인해야 하는 테스트)
PROGRAMS = [
    ("Excel", lambda: has_office("Excel"), "버전관리, 현재 버전 저장, 문서보안등급, 프린트 워터마크, 인쇄 제어"),
    ("Word", lambda: has_office("Word"), "화면캡처 금지, 문서보안등급, 보안 정책 테스트"),
    ("PowerPoint", lambda: has_office("PowerPoint"), "문서보안등급"),
    ("Edge", has_edge, "문서링크, 대외용 웹링크, 프린트 워터마크, 클립보드 복사 제어"),
    (PRINTER, has_pdf_printer, "프린트 워터마크, 인쇄 제어"),
    ("Windows 글자 인식", has_ocr, "프린트 워터마크와 스크린 워터마크의 자동 판정"),
    ("캡처 도구", lambda: bool(capture_tools.snipping_tool()), "화면캡처 금지의 캡처 도구 항목"),
]


def check_programs():
    """테스트에 쓰는 프로그램이 이 PC에 있는지 확인한다. 설치하거나 바꾸지 않는다."""
    missing = [f"{name} (영향: {tests})" for name, exists, tests in PROGRAMS if not exists()]
    if missing:
        return WARNING, f"없거나 쓸 수 없음: {' / '.join(missing)}", "필요한 프로그램 없음"
    return PASS, ", ".join(name for name, *_ in PROGRAMS)


def check_config():
    fields = {"고객사명": config.CUSTOMER_NAME, "서버 주소": config.SERVER_URL,
              "신청자 계정": config.REQUESTER_ID, "승인권자 계정": config.APPROVER_ID,
              "문서링크 암호": config.LINK_PASSWORD, "웹링크 암호": config.WEBLINK_PASSWORD}
    empty = [name for name, value in fields.items() if not value.strip()]
    if empty:
        return WARNING, f"config_local.py에 입력 필요: {', '.join(empty)}"
    return PASS, "필수 설정이 모두 입력됨"


def check_boxes():
    """테스트에 쓰는 문서함이 이름으로 찾아지는지 확인한다. 드라이브 문자는 PC마다 달라도 된다."""
    missing, found = [], []
    for names in (drives.DEPARTMENT, drives.PERSONAL, drives.SHARED):
        letter = drives.find(names[0])
        if letter:
            found.append(f"{drives.box_of(letter)}({letter})")
        else:
            missing.append(" 또는 ".join(names))
    if missing:     # 쓰지 않는 문서함일 수 있으므로 알리기만 한다. 필요한 문서함은 각 테스트가 다시 확인한다.
        return WARNING, f"찾지 못함: {', '.join(missing)}. 연결된 드라이브: {drives.describe()}", "드라이브 없음"
    return PASS, ", ".join(found)


def check_test_paths():
    empty = [name for name, value in (("테스트 파일", config.TEST_FILE),
                                      ("테스트 폴더", config.TEST_FOLDER)) if not value.strip()]
    if empty:
        return WARNING, f"config_local.py에 입력 필요: {', '.join(empty)}"
    file, folder = require_box(config.TEST_FILE, "TEST_FILE"), require_box(config.TEST_FOLDER, "TEST_FOLDER")
    if not file.is_file():
        return FAIL, f"테스트 파일이 없음. TEST_FILE이 TEST_FOLDER 안에 있고 TEST_FILE_NAMES 중 하나인지 확인하세요: {config.TEST_FILE}"
    if not folder.is_dir():
        return FAIL, f"테스트 폴더가 없음: {config.TEST_FOLDER}"
    return PASS, f"테스트 파일과 폴더가 존재함: {folder}"


def check_capture():
    image = ImageGrab.grab(all_screens=config.CAPTURE_ALL_SCREENS)
    if is_blank(image):
        return FAIL, "캡처 화면이 단색임. 화면 잠금 또는 캡처 차단 보안 프로그램 확인 필요"
    return PASS, f"캡처 가능 ({image.width}x{image.height})"


def check_uia():
    # pywinauto는 불러올 때 스레드 설정을 바꿔 GUI와 충돌할 수 있어 여기서 불러온다.
    from pywinauto import Desktop
    taskbar = Desktop(backend="uia").window(class_name="Shell_TrayWnd")
    if not taskbar.exists(timeout=5):
        return FAIL, "UI Automation으로 작업 표시줄을 찾지 못함"
    return PASS, f"UI Automation 사용 가능 (작업 표시줄 하위 요소 {len(taskbar.children())}개 확인)"


def build_steps() -> list[Step]:
    return [
        Step("Windows 버전", "Windows 10 또는 11", check_windows),
        Step("ClouDoc 클라이언트", "클라이언트 프로세스가 실행 중", check_client),
        Step("필요한 프로그램", "Office, Edge, PDF 프린터, 글자 인식, 캡처 도구를 쓸 수 있음", check_programs),
        Step("설정값", "config_local.py 필수 항목이 입력됨", check_config),
        Step("문서함", "부서문서함(또는 전사문서함), 개인문서함, 공유문서함이 이름으로 찾아짐", check_boxes),
        *test_data.build_steps(),       # 없는 폴더와 문서만 만들고, 이미 있으면 그대로 둔다.
        Step("테스트 파일과 폴더", "문서함에 지정한 파일과 폴더가 존재함", check_test_paths),
        Step("화면 캡처", "화면이 정상적으로 캡처됨", check_capture),
        Step("UI 자동화", "UI Automation으로 창 요소를 읽을 수 있음", check_uia),
    ]
