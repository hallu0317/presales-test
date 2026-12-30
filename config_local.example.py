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
# CLEAR_SCREEN = False              # 테스트할 때 열려 있는 다른 창과 알림을 치우지 않음
# OPEN_REPORT = False               # 테스트가 완료되어도 보고서를 자동으로 열지 않음
# REPORT_FILE_NAME = "결과보고서.html"      # 테스트 완료 보고서의 파일 이름

# --- 6. 기능별 테스트 경로와 파일 이름 (바꿀 때만) ---
# 바꾸려면 줄 맨 앞의 '# '를 지우고 값을 고치세요. {TEST_FOLDER}, {TEST_FILE}은 위에 적은 값으로 바뀝니다.
# TEST_FILE_NAMES = ["테스트문서1.xlsx", "테스트문서2.pptx", "테스트문서3.docx", "테스트문서4.txt"]   # TEST_FOLDER에 만들 문서
# RESULT_FOLDER = r"{TEST_FOLDER}\테스트결과"       # 보고서, 캡처, 로그를 저장할 폴더
# EXPORT_FILE = r"{TEST_FILE}"                      # 문서반출: 신청할 파일
# EXPORT_BOX = r"부서문서함\DOC_EXPORT"             # 문서반출: 반출함
# LINK_FILE = r"{TEST_FILE}"                        # 문서링크: 링크를 만들 파일
# WEBLINK_FILE = r"{TEST_FILE}"                     # 대외용 웹링크: 링크를 만들 파일
# SHARE_BOX = r"공유문서함\부서문서함"              # 폴더 공유: 공유한 폴더가 나타나는 위치
# GRADE_FOLDER = r"{TEST_FOLDER}\문서보안등급"      # 문서보안등급: 예시 파일을 둘 폴더
# GRADE_FILES = {"1등급": "1등급문서.xlsx", "2등급": "2등급문서.pptx"}      # 문서보안등급: 지정할 등급과 파일 이름
# GRADE_PLAIN_NAME = "일반문서.docx"                # 문서보안등급: 등급을 지정하지 않는 파일 이름
# VERSION_FILE = r"{TEST_FOLDER}\버전관리\버전관리_테스트파일.xlsx"        # 버전관리: 수정할 xlsx 파일
# WATERMARK_SOURCE_FILE = r"{TEST_FILE}"            # 프린트 워터마크: 인쇄할 xlsx 파일
# WATERMARK_FILE = r"{TEST_FOLDER}\프린트워터마크\워터마크테스트문서.pdf"      # 프린트 워터마크: 저장할 PDF
# PRINT_BLOCK_FILE = r"{TEST_FILE}"                 # 인쇄 제어: 인쇄를 시도할 xlsx 파일
# COPY_BLOCK_ITEMS = ["테스트문서1.xlsx", "테스트결과"]      # 탐색기 복사/이동 통제: TEST_FOLDER에서 복사할 파일과 폴더의 이름
# COPY_BLOCK_TARGET_FOLDER = "바탕화면"             # 탐색기 복사/이동 통제: 붙여 넣을 곳. "바탕화면" 또는 폴더의 전체 경로
# CAPTURE_BLOCK_FOLDER = r"{TEST_FOLDER}\화면캡처금지"      # 화면캡처 금지: 캡처를 시도할 문서를 둘 폴더
# CAPTURE_BLOCK_FILES = ["캡처테스트문서.docx"]      # 화면캡처 금지: 문서 이름
