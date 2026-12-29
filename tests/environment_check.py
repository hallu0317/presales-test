"""환경 점검: 자동화 테스트를 시작할 수 있는 PC인지 확인한다.

테스트 폴더와 문서 4개가 없으면 만든다. 그 밖에는 읽기만 하며, ClouDoc 기능은 실행하지 않는다.
"""
import sys
from pathlib import Path

import psutil
from PIL import ImageGrab

import config
from automation import test_data
from automation.explorer import on_cloudoc_drive
from automation.screenshot import is_blank
from tests.base import FAIL, PASS, WARNING, Step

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


def check_config():
    fields = {"고객사명": config.CUSTOMER_NAME, "서버 주소": config.SERVER_URL,
              "신청자 계정": config.REQUESTER_ID, "승인권자 계정": config.APPROVER_ID,
              "문서링크 암호": config.LINK_PASSWORD, "웹링크 암호": config.WEBLINK_PASSWORD}
    empty = [name for name, value in fields.items() if not value.strip()]
    if empty:
        return WARNING, f"config_local.py에 입력 필요: {', '.join(empty)}"
    return PASS, "필수 설정이 모두 입력됨"


def check_test_paths():
    # Path("")는 현재 폴더를 뜻하므로 빈 값을 반드시 먼저 걸러낸다.
    empty = [name for name, value in (("테스트 파일", config.TEST_FILE),
                                      ("테스트 폴더", config.TEST_FOLDER)) if not value.strip()]
    if empty:
        return WARNING, f"config_local.py에 입력 필요: {', '.join(empty)}"
    wrong = [p for p in (config.TEST_FILE, config.TEST_FOLDER) if not on_cloudoc_drive(p)]
    if wrong:
        return FAIL, f"ClouDoc 기능은 Y: 또는 Z: 드라이브에서만 가능함: {', '.join(wrong)}"
    if not Path(config.TEST_FILE).is_file():
        return FAIL, f"테스트 파일이 없음. TEST_FILE이 TEST_FOLDER 안의 테스트문서1~4 중 하나인지 확인하세요: {config.TEST_FILE}"
    if not Path(config.TEST_FOLDER).is_dir():
        return FAIL, f"테스트 폴더가 없음: {config.TEST_FOLDER}"
    return PASS, "테스트 파일과 폴더가 존재함"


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
        Step("설정값", "config_local.py 필수 항목이 입력됨", check_config),
        *test_data.build_steps(),       # 없는 폴더와 문서만 만들고, 이미 있으면 그대로 둔다.
        Step("테스트 파일과 폴더", "Y: 또는 Z:에 지정한 파일과 폴더가 존재함", check_test_paths),
        Step("화면 캡처", "화면이 정상적으로 캡처됨", check_capture),
        Step("UI 자동화", "UI Automation으로 창 요소를 읽을 수 있음", check_uia),
    ]
