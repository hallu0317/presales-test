"""팀 공통 기본값. GitHub로 팀원과 함께 쓰는 파일입니다.

서버 주소, 계정, 테스트 폴더, 링크 암호처럼 PC마다 다른 값은 여기에 적지 말고
config_local.py에 적으세요. (edit_config.bat으로 열기. GitHub에는 올라가지 않음)
config_local.py에 같은 이름이 있으면 그 값이 우선합니다.
"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --- 1. 테스트 환경 정보 (config_local.py에 입력) ---
CUSTOMER_NAME = ""          # 예: "OO고객사 POC"

# ClouDoc 서버 주소. 예: "https://cloudoc.example.com"
# 주의: 기록용 값입니다. 여기를 바꿔도 접속 서버는 바뀌지 않습니다.
#       실제 접속 서버는 ClouDoc 클라이언트에서 변경하고 다시 로그인하세요.
SERVER_URL = ""

REQUESTER_ID = ""     # 신청자 테스트 계정 ID (ClouDoc에 로그인한 계정)
APPROVER_ID = ""      # 승인권자 테스트 계정 ID

# --- 2. 테스트 파일과 폴더 ---
# 드라이브 문자(Y: 등)는 PC마다 다르므로, 탐색기에 보이는 문서함 이름으로 적습니다. 문자는 자동으로 찾습니다.
# ClouDoc 기능은 부서문서함(또는 전사문서함)과 개인문서함에서만 동작합니다.
# '부서문서함'이라고 적어도 이 PC에 '전사문서함'만 있으면 그것을 사용합니다. (반대도 같음)
# 경로 앞의 r은 지우지 마세요. 고객사 운영 데이터가 아닌 테스트 전용 파일만 지정하세요.
# 폴더와 테스트문서1~4는 없으면 자동으로 만들어지고, 이미 있으면 그대로 사용합니다.
TEST_FOLDER = r"부서문서함\자동화도구테스트"
TEST_FILE = r"부서문서함\자동화도구테스트\테스트문서1.xlsx"

# --- 3. 반출 신청 설정 ---
APPROVAL_METHOD = "후결재"          # "선결재" 또는 "후결재" (신청 창에 표시된 이름)
EXPORT_BOX = r"부서문서함\DOC_EXPORT"       # 반출이 끝나면 새 폴더가 생기는 반출함. TEST_FILE과 같은 문서함에 생깁니다.

# --- 4. 문서링크 설정 ---
LINK_RECIPIENT = "내부직원"         # 받는 사람 (문서링크 창에 표시된 이름)
# 테스트 링크에만 쓰는 암호입니다. 실제로 쓰는 비밀번호를 적지 마세요.
LINK_PASSWORD = ""
DOWNLOAD_FOLDER = r"부서문서함\자동화도구테스트\문서링크"   # 링크로 내려받은 파일을 저장할 폴더

# --- 5. 대외용 웹링크 설정 ---
# 승인권자와 결재방법은 위의 APPROVER_ID, APPROVAL_METHOD를 함께 사용합니다.
WEBLINK_RECIPIENT = "계열사직원"    # 받는 사람 (대외용 웹링크 창에 표시된 이름)
# 테스트 링크에만 쓰는 암호입니다. 실제로 쓰는 비밀번호를 적지 마세요.
WEBLINK_PASSWORD = ""
WEBLINK_FOLDER = r"부서문서함\자동화도구테스트\대외용웹링크"   # 링크로 내려받은 파일을 저장할 폴더

# --- 6. 폴더 공유 설정 ---
# 공유 대상은 신청자(REQUESTER_ID)와 승인권자(APPROVER_ID)입니다. 부서를 펼치지 않고 이름으로 검색해 추가합니다.
SHARE_FOLDER = r"부서문서함\자동화도구테스트\공유폴더"     # 공유할 폴더. 없으면 만들고 테스트문서 4개를 복사합니다.
SHARE_NAME = "공유폴더테스트"       # 공유 이름
# 사용자 선택 창에서 검색할 이름. 신청자, 승인권자 순서이며 ClouDoc에 등록된 사용자 이름과 같아야 합니다.
# 검색 결과의 계정 ID가 REQUESTER_ID, APPROVER_ID와 같은 사용자만 추가합니다.
SHARE_SEARCH_NAMES = ["신청자", "승인권자"]
# 공유한 폴더가 나타나는 위치. 전사문서함의 폴더를 공유하면 공유문서함\전사문서함에서 자동으로 찾습니다.
SHARE_BOX = r"공유문서함\부서문서함"

# --- 7. 문서보안등급, 버전관리 설정 ---
# 두 값은 비워 두면 TEST_FOLDER 안의 '문서보안등급', '버전관리' 폴더를 자동으로 사용합니다.
GRADE_FOLDER = ""       # 문서보안등급 예시 파일을 둘 폴더
VERSION_FILE = ""       # 버전관리에 사용할 xlsx 파일
VERSION_WAIT_MINUTES = 10       # [버전관리 (자동)] 버튼으로 하나만 실행할 때, 저장한 뒤 확인하기까지 기다릴 시간(분)
VERSION_RESUME_MINUTES = 15     # [테스트 선택실행]에서 저장한 뒤 다른 테스트를 먼저 진행할 시간(분)

# --- 8. 보안 정책 테스트 설정 ---
# 프리세일즈 도구가 만든 plan.json의 위치. 서버, 신청자, 시험 폴더, 적용한 정책이 들어 있습니다.
PLAN_FILE = BASE_DIR / "plan.json"

# --- 9. 아래는 보통 바꾸지 않습니다 ---
EVIDENCE_DIR = BASE_DIR / "evidence"    # 캡처와 실행 로그
CAPTURE_HIGHLIGHT = True                # 캡처에서 누를 곳을 빨간 테두리로 표시. False면 표시하지 않음

# False: 주 모니터만 캡처. True: 모든 모니터 캡처 (메신저 등 개인 화면 노출 주의)
CAPTURE_ALL_SCREENS = False

# ClouDoc 클라이언트의 프로세스 이름
CLOUDOC_PROCESS = "PlusDrive.exe"

# --- 10. 내 PC 설정 적용 (항상 파일 맨 끝에 두세요) ---
try:
    from config_local import *  # noqa: F401,F403
except ModuleNotFoundError as error:
    if error.name != "config_local":
        raise
