"""내 PC 전용 설정. GitHub에는 올라가지 않습니다.

따옴표("") 안의 내용만 수정하고 저장한 뒤, 프로그램을 다시 시작하세요.
config.py에 있는 다른 값(결재방법, 받는 사람 등)도 바꾸려면 같은 이름으로 여기에 적으면 됩니다.
ClouDoc 로그인 비밀번호는 절대 이 파일에 적지 마세요.
"""

# --- 1. 테스트 환경 ---
CUSTOMER_NAME = ""          # 예: "OO고객사 POC"
# 주의: 기록용 값입니다. 실제 접속 서버는 ClouDoc 클라이언트에서 변경하세요.
SERVER_URL = ""             # 예: "https://cloudoc.example.com"
REQUESTER_ID = ""           # 신청자 테스트 계정 ID (이 PC의 ClouDoc에 로그인한 계정)
APPROVER_ID = ""            # 승인권자 테스트 계정 ID

# --- 2. 테스트 폴더 ---
# 드라이브 문자(Y: 등) 대신 탐색기에 보이는 문서함 이름으로 적습니다. 문자는 PC마다 달라도 자동으로 찾습니다.
# 부서문서함(또는 전사문서함)은 팀원이 함께 쓰는 공간입니다. 같은 서버에서 여러 명이 테스트하면
# 서로의 파일이 섞이지 않도록 폴더 이름을 사람마다 다르게 하세요. 예: r"부서문서함\자동화도구테스트_홍길동"
TEST_FOLDER = r"부서문서함\자동화도구테스트"
# 아래 네 줄은 TEST_FOLDER를 따라가므로 보통 바꾸지 않습니다.
# (문서보안등급과 버전관리의 폴더도 TEST_FOLDER 안에 자동으로 만들어집니다)
TEST_FILE = TEST_FOLDER + r"\테스트문서1.xlsx"
DOWNLOAD_FOLDER = TEST_FOLDER + r"\문서링크"
WEBLINK_FOLDER = TEST_FOLDER + r"\대외용웹링크"
SHARE_FOLDER = TEST_FOLDER + r"\공유폴더"

# --- 3. 테스트 링크 암호 (테스트 링크에만 쓰는 값. 실제로 쓰는 비밀번호 금지) ---
LINK_PASSWORD = ""
WEBLINK_PASSWORD = ""

# --- 4. 폴더 공유 ---
SHARE_NAME = "공유폴더테스트"       # 공유 이름. 이것도 사람마다 다르게 하세요.
# 사용자 선택 창에서 검색할 이름. 신청자, 승인권자 순서이며 ClouDoc에 등록된 사용자 이름과 같아야 합니다.
# 검색 결과의 계정 ID가 REQUESTER_ID, APPROVER_ID와 같은 사용자만 추가합니다.
SHARE_SEARCH_NAMES = ["신청자", "승인권자"]

# --- 5. 필요할 때만 바꾸는 값 ---
# 바꾸려면 줄 맨 앞의 '# '를 지우고 값을 고치세요. 지우지 않으면 config.py의 팀 공통값을 사용합니다.
# 전체 목록과 설명은 config.py에 있습니다.
# APPROVAL_METHOD = "후결재"        # 문서반출과 대외용 웹링크의 결재방법. "선결재" 또는 "후결재"
# LINK_RECIPIENT = "내부직원"       # 문서링크의 받는 사람
# WEBLINK_RECIPIENT = "계열사직원"  # 대외용 웹링크의 받는 사람
# VERSION_WAIT_MINUTES = 10         # 버전관리 (자동)만 실행할 때 기다릴 시간(분)
# VERSION_RESUME_MINUTES = 15       # 테스트 선택실행에서 버전관리 (자동)을 이어서 확인할 때까지의 시간(분)
# CAPTURE_HIGHLIGHT = False         # 캡처의 빨간 테두리를 없앰
