"""팀 공통 기본값. GitHub로 팀원과 함께 쓰는 파일입니다.

서버 주소, 계정, 테스트 폴더, 링크 암호처럼 PC마다 다른 값은 여기에 적지 말고
config_local.py에 적으세요. (edit_config.bat으로 열기. GitHub에는 올라가지 않음)
config_local.py에 같은 이름이 있으면 그 값이 우선합니다.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# 설정, plan.json을 두는 폴더. 고객사용 패키지는 프로그램과 나누어 두려고 packaging/start.py가 알려 준다.
DATA_DIR = Path(os.environ.get("CLOUDOC_AUTOTEST_DATA") or BASE_DIR)

# --- 1. 테스트 환경 정보 (config_local.py에 입력) ---
CUSTOMER_NAME = ""          # 예: "OO고객사 POC"

# ClouDoc 서버 주소. 예: "https://cloudoc.example.com"
# 주의: 기록용 값입니다. 여기를 바꿔도 접속 서버는 바뀌지 않습니다.
#       실제 접속 서버는 ClouDoc 클라이언트에서 변경하고 다시 로그인하세요.
SERVER_URL = ""

REQUESTER_ID = ""     # 신청자 테스트 계정 ID (ClouDoc에 로그인한 계정)
APPROVER_ID = ""      # 승인권자 테스트 계정 ID

# --- 2. 기능별 테스트 경로와 파일 이름 ---
# 아래 값은 여기(팀 전체) 또는 config_local.py(내 PC만)에서 바꿀 수 있습니다. 같은 이름이면 config_local.py가 우선합니다.
#
# 적는 법
# - 드라이브 문자(Y: 등)는 PC마다 다르므로, 탐색기에 보이는 문서함 이름으로 적습니다. 문자는 자동으로 찾습니다.
# - {TEST_FOLDER}, {TEST_FILE}은 그 설정의 값으로 바뀝니다. TEST_FOLDER만 바꿔도 나머지가 따라갑니다.
# - 경로 앞의 r은 지우지 마세요. 고객사 운영 데이터가 아닌 테스트 전용 파일만 지정하세요.
# - ClouDoc 기능은 부서문서함(또는 전사문서함)과 개인문서함에서만 동작합니다.
#   '부서문서함'이라고 적어도 이 PC에 '전사문서함'만 있으면 그것을 사용합니다. (반대도 같음)

# 공통. 폴더와 문서는 없으면 자동으로 만들어지고, 이미 있으면 그대로 사용합니다.
TEST_FOLDER = r"부서문서함\자동화도구테스트"
TEST_FILE_NAMES = ["테스트문서1.xlsx", "테스트문서2.pptx", "테스트문서3.docx", "테스트문서4.txt"]     # TEST_FOLDER에 만들 문서
TEST_FILE = r"{TEST_FOLDER}\테스트문서1.xlsx"      # 기본 테스트 파일. TEST_FILE_NAMES 중 하나

# 테스트 결과(보고서, 타임라인, 캡처, 로그, 기능 모니터링 기록)를 저장할 폴더. 이 안에 날짜\시각_테스트이름 폴더가 생깁니다.
# 로컬저장금지를 쓰면 문서함에 저장할 수 있도록 ClouDocAutoTest.exe를 정책에 허용해야 합니다. (README의 '로컬저장금지를 적용하고 테스트할 때')
RESULT_FOLDER = r"{TEST_FOLDER}\테스트결과"

# 문서반출
EXPORT_FILE = r"{TEST_FILE}"                        # 반출을 신청할 파일
EXPORT_BOX = r"부서문서함\DOC_EXPORT"               # 반출이 끝나면 새 폴더가 생기는 반출함. EXPORT_FILE과 같은 문서함에 생깁니다.

# 문서링크
LINK_FILE = r"{TEST_FILE}"                          # 링크를 만들 파일
DOWNLOAD_FOLDER = r"{TEST_FOLDER}\문서링크"         # 링크로 내려받은 파일을 저장할 폴더

# 대외용 웹링크
WEBLINK_FILE = r"{TEST_FILE}"                       # 링크를 만들 파일
WEBLINK_FOLDER = r"{TEST_FOLDER}\대외용웹링크"      # 링크로 내려받은 파일을 저장할 폴더

# 폴더 공유
SHARE_FOLDER = r"{TEST_FOLDER}\공유폴더"            # 공유할 폴더. 없으면 만들고 TEST_FILE_NAMES의 문서를 복사합니다.
# 공유한 폴더가 나타나는 위치. 전사문서함의 폴더를 공유하면 공유문서함\전사문서함에서 자동으로 찾습니다.
SHARE_BOX = r"공유문서함\부서문서함"

# 문서보안등급
GRADE_FOLDER = r"{TEST_FOLDER}\문서보안등급"        # 예시 파일을 둘 폴더
GRADE_FILES = {"1등급": "1등급문서.xlsx", "2등급": "2등급문서.pptx"}      # 지정할 등급: 파일 이름. 등급은 서버에 있는 이름
GRADE_PLAIN_NAME = "일반문서.docx"                  # 등급을 지정하지 않는 파일 이름

# 버전관리 (자동), 현재 버전 저장
VERSION_FILE = r"{TEST_FOLDER}\버전관리\버전관리_테스트파일.xlsx"        # 수정할 xlsx 파일. 다른 기능과 다른 파일이어야 합니다.

# 프린트 워터마크
WATERMARK_SOURCE_FILE = r"{TEST_FILE}"              # 인쇄할 xlsx 파일
WATERMARK_FILE = r"{TEST_FOLDER}\프린트워터마크\워터마크테스트문서.pdf"      # 인쇄한 결과를 저장할 PDF

# 인쇄 제어
PRINT_BLOCK_FILE = r"{TEST_FILE}"                   # 인쇄를 시도할 xlsx 파일

# 탐색기 복사/이동 통제
COPY_BLOCK_ITEMS = []       # TEST_FOLDER에서 복사할 파일과 폴더의 이름. 비워 두면 TEST_FILE_NAMES의 문서와 테스트결과 폴더
COPY_BLOCK_TARGET_FOLDER = "바탕화면"      # 붙여 넣을 곳. "바탕화면" 또는 이미 있는 폴더의 전체 경로 (USB, 네트워크 폴더도 가능)

# 화면캡처 금지. 폴더와 문서는 없으면 자동으로 만들어집니다.
CAPTURE_BLOCK_FOLDER = r"{TEST_FOLDER}\화면캡처금지"      # 캡처를 시도할 문서를 둘 폴더
CAPTURE_BLOCK_FILES = ["캡처테스트문서.docx"]      # xlsx, pptx, docx, txt만 가능

# --- 3. 반출 신청 설정 ---
APPROVAL_METHOD = "후결재"          # "선결재" 또는 "후결재" (신청 창에 표시된 이름)

# --- 4. 문서링크 설정 ---
LINK_RECIPIENT = "내부직원"         # 받는 사람 (문서링크 창에 표시된 이름)
# 테스트 링크에만 쓰는 암호입니다. 실제로 쓰는 비밀번호를 적지 마세요.
LINK_PASSWORD = ""

# --- 5. 대외용 웹링크 설정 ---
# 승인권자와 결재방법은 위의 APPROVER_ID, APPROVAL_METHOD를 함께 사용합니다.
WEBLINK_RECIPIENT = "계열사직원"    # 받는 사람 (대외용 웹링크 창에 표시된 이름)
# 테스트 링크에만 쓰는 암호입니다. 실제로 쓰는 비밀번호를 적지 마세요.
WEBLINK_PASSWORD = ""

# --- 6. 폴더 공유 설정 ---
# 공유 대상은 신청자(REQUESTER_ID)와 승인권자(APPROVER_ID)입니다. 부서를 펼치지 않고 이름으로 검색해 추가합니다.
SHARE_NAME = "공유폴더테스트"       # 공유 이름
# 사용자 선택 창에서 검색할 이름. 신청자, 승인권자 순서이며 ClouDoc에 등록된 사용자 이름과 같아야 합니다.
# 검색 결과의 계정 ID가 REQUESTER_ID, APPROVER_ID와 같은 사용자만 추가합니다.
SHARE_SEARCH_NAMES = ["신청자", "승인권자"]

# --- 7. 버전관리 설정 ---
VERSION_WAIT_MINUTES = 10       # [버전관리 (자동)] 버튼으로 하나만 실행할 때, 저장한 뒤 확인하기까지 기다릴 시간(분)
VERSION_RESUME_MINUTES = 15     # [테스트 선택실행]에서 저장한 뒤 다른 테스트를 먼저 진행할 시간(분)

# --- 8. 보안 정책 테스트 설정 ---
# 프리세일즈 도구가 만든 plan.json의 위치. 서버, 신청자, 시험 폴더, 적용한 정책이 들어 있습니다.
PLAN_FILE = DATA_DIR / "plan.json"

# --- 9. 테스트 완료 보고서 ---
OPEN_REPORT = True                      # 테스트가 완료되면 보고서를 자동으로 열기. False면 만들기만 하고 열지 않음
REPORT_FILE_NAME = "결과보고서.html"    # 보고서 파일 이름. 테스트의 결과 폴더(RESULT_FOLDER\날짜\시각_테스트이름)에 저장됩니다.

# --- 10. 아래는 보통 바꾸지 않습니다 ---
CAPTURE_HIGHLIGHT = True                # 캡처에서 누를 곳을 빨간 테두리로 표시. False면 표시하지 않음

# 테스트를 시작할 때 탐색기 창을 닫고 다른 창을 최소화하며, 캡처할 때 Windows 알림을 알림 센터로 보냄. False면 창을 건드리지 않음
CLEAR_SCREEN = True

# False: 주 모니터만 캡처. True: 모든 모니터 캡처 (메신저 등 개인 화면 노출 주의)
CAPTURE_ALL_SCREENS = False

# ClouDoc 클라이언트의 프로세스 이름
CLOUDOC_PROCESS = "PlusDrive.exe"

# --- 11. 내 PC 설정 적용 (항상 파일 맨 끝에 두세요) ---
_PATHS = [name for name, value in globals().items() if isinstance(value, str) and name.endswith(("_FOLDER", "_FILE", "_BOX"))]
_DEFAULTS = {name: globals()[name] for name in _PATHS if name not in ("TEST_FOLDER", "TEST_FILE")}
try:
    from config_local import *  # noqa: F401,F403
except ModuleNotFoundError as error:
    if error.name != "config_local":
        raise

if not (isinstance(TEST_FILE_NAMES, (list, tuple)) and TEST_FILE_NAMES and all(isinstance(n, str) for n in TEST_FILE_NAMES)):
    raise SystemExit('설정 오류: TEST_FILE_NAMES는 ["문서1.xlsx", "문서2.docx"]처럼 적어야 합니다.')
if not (isinstance(GRADE_FILES, dict) and GRADE_FILES and all(isinstance(n, str) for n in GRADE_FILES.values())):
    raise SystemExit('설정 오류: GRADE_FILES는 {"1등급": "파일이름.xlsx"}처럼 적어야 합니다.')
if not (isinstance(CAPTURE_BLOCK_FILES, (list, tuple)) and CAPTURE_BLOCK_FILES
        and all(isinstance(n, str) and n.lower().endswith((".xlsx", ".pptx", ".docx", ".txt")) for n in CAPTURE_BLOCK_FILES)):
    raise SystemExit('설정 오류: CAPTURE_BLOCK_FILES는 ["문서1.xlsx", "문서2.txt"]처럼 xlsx, pptx, docx, txt 파일 이름만 적어야 합니다.')
if not (isinstance(COPY_BLOCK_ITEMS, (list, tuple)) and all(isinstance(n, str) and n.strip() and not set(n) & set('\\/:*?"<>|') for n in COPY_BLOCK_ITEMS)):
    raise SystemExit('설정 오류: COPY_BLOCK_ITEMS는 ["문서1.xlsx", "폴더1"]처럼 TEST_FOLDER에 있는 이름만 적어야 합니다.')
if not (isinstance(REPORT_FILE_NAME, str) and REPORT_FILE_NAME.lower().endswith(".html") and REPORT_FILE_NAME.lower() != "timeline.html"
        and not set(REPORT_FILE_NAME) & set('\\/:*?"<>|')):
    raise SystemExit('설정 오류: REPORT_FILE_NAME은 "결과보고서.html"처럼 .html로 끝나는 파일 이름만 적어야 합니다. (timeline.html은 사용 중)')
if "EVIDENCE_DIR" in globals():        # 이전 config_local.py에서 결과 폴더를 직접 정한 경우
    RESULT_FOLDER = str(globals()["EVIDENCE_DIR"])
for _name in _PATHS:    # TEST_FOLDER, TEST_FILE이 위에 있어 먼저 정해진다.
    if _name in _DEFAULTS and not str(globals()[_name]).strip():      # 비워 두면 기본값을 쓴다.
        globals()[_name] = _DEFAULTS[_name]
    globals()[_name] = str(globals()[_name]).replace("{TEST_FOLDER}", TEST_FOLDER).replace("{TEST_FILE}", TEST_FILE)
