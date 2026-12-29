"""문서링크 테스트: 링크 복사부터 Edge 접속, 암호 인증, 다운로드 확인까지.

주의: 실제 문서링크가 서버에 생성된다. 테스트 파일과 테스트 계정으로만 실행한다.

화면 요소의 이름(NextBtn 등)은 ClouDoc 클라이언트의 npUIExtLib.dll 화면 정의에서 확인했다.
"""
import re
import time
from pathlib import Path

import config
from automation import clipboard, explorer, guide_shot, test_data, uia
from automation.edge import Edge
from automation.link_url import UrlError, extract_url, find_url_like, format_checks
from automation.window_control import wait_until
from tests.base import PASS, WARNING, Step, StepFailed
from tests.common import FileMenuTest

TEST_NAME = "문서링크"
MENU_PARENT, MENU_ITEM = "링크 공유", "문서링크 복사"
LOGIN_LABEL, PASSWORD_LABEL = "에이전트 로그인", "패스워드 인증"

# ClouDoc 문서링크 화면의 AutomationId
ID_NEXT, ID_FILES = "NextBtn", "DocFileInfoList"
ID_LOGIN, ID_PASSWORD, ID_PASSWORD_BOX = "CertCloudocLoginCb", "CertPassword", "passwordCertCtl"

COPIED = re.compile(r"복사.{0,8}(완료|하였습니다|했습니다|되었습니다)")   # "복사 완료!"
COPY_ERROR = re.compile(r"오류|실패|할수없습니다|금지|없습니다")
DOWNLOAD_NAME = re.compile(r"다운로드|내려받기|download", re.I)

COPY_TIMEOUT = 60       # 링크 생성을 기다리는 최대 시간(초)
POPUP_TIMEOUT = 20      # 인증 팝업을 기다리는 최대 시간(초)
DOWNLOAD_TIMEOUT = 120  # 다운로드 완료를 기다리는 최대 시간(초)
AUTO_DOWNLOAD_WAIT = 4  # 자동으로 시작되는 다운로드를 먼저 기다리는 시간(초)


def is_password(element) -> bool:
    try:
        return bool(element.element_info.element.CurrentIsPassword)
    except Exception:
        return False


class LinkTest(FileMenuTest):
    # 대외용 웹링크 테스트(web_link_test.py)가 이 클래스를 이어받아 다른 값으로 바꾼다.
    link_name = TEST_NAME
    menu_item = MENU_ITEM
    folder_setting = "DOWNLOAD_FOLDER"          # 다운로드 폴더를 적는 config.py의 이름
    auth_items = ((ID_LOGIN, LOGIN_LABEL), (ID_PASSWORD, PASSWORD_LABEL))   # 체크할 인증 방식
    url_checks = staticmethod(format_checks)    # URL 형식 검사
    url_sample = "http://서버/link/doc_down.jsp?downkey=16진수 64자리"
    auto_download_wait = AUTO_DOWNLOAD_WAIT
    download_caption = "인증이 끝나면 파일을 내려받습니다."

    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.recipient_name = config.LINK_RECIPIENT
        self.password = config.LINK_PASSWORD
        self.window = 0             # 문서링크 창
        self.before = set()         # 문서링크 창을 열기 전에 있던 창
        self.copied_text = ""       # 클립보드에 복사된 원문
        self.url = ""
        self.edge = None
        self.download_folder = config.DOWNLOAD_FOLDER
        self.folder = Path(self.download_folder)
        self.old_files = {}         # 다운로드 전 폴더 내용
        self.downloaded = None
        self.auth_button_id = None  # 암호 화면의 확인 버튼 (팝업의 확인과 구분)

    def steps(self) -> list[Step]:
        return [
            Step("테스트데이터", "테스트 폴더와 문서 4개가 준비됨", test_data.prepare),
            Step("파일선택", "탐색기에서 테스트 파일만 선택됨", self.select_file),
            Step("링크공유메뉴", f"'{MENU_PARENT}' 아래에 '{self.menu_item}'가 있음", self.open_menu),
            Step("문서링크화면", f"받는 사람 선택 화면에 '{self.recipient_name}'이 있음", self.open_window),
            Step("받는사람", f"'{self.recipient_name}'이 선택되고 파일 화면으로 넘어감", self.choose_recipient),
            Step("파일확인", "목록에 테스트 파일만 있고 인증 화면으로 넘어감", self.check_files),
            Step("인증설정", "에이전트 로그인과 패스워드 인증이 체크되고 암호가 입력됨", self.set_auth),
            Step("링크복사", "복사 완료가 표시되고 클립보드가 바뀜", self.copy_link),
            Step("URL추출", "복사된 글자에서 문서링크 URL 하나를 꺼냄", self.extract),
            Step("Edge접속", "주소창에 URL만 넣어 이동하고 암호 화면이 표시됨", self.open_edge),
            Step("암호인증", "암호를 입력하면 인증 성공 팝업이 표시됨", self.authenticate),
            Step("다운로드", "문서가 지정한 폴더에 내려받아짐", self.download),
            Step("파일검증", "내려받은 파일이 있고 0바이트보다 큼", self.verify_file),
        ]

    # --- 1~3. 메뉴 ---
    def open_menu(self):
        return PASS, self.open_submenu(MENU_PARENT, self.menu_item)

    # --- 4. 문서링크 창 ---
    def open_window(self):
        self.before = self.window_keys()
        self.click_menu(self.menu_item)

        def link_window():
            for w in self.new_windows(self.before):
                if uia.by_id(w["handle"], ID_NEXT):
                    return w["handle"]
            return None

        self.window = self.wait(link_window) or 0
        if not self.window:
            raise StepFailed(f"{self.link_name} 화면 미표시", f"{self.link_name} 창이 열리지 않음. 새 창의 글자: {self.screen_text()}")
        if not self.wait(self.recipient):
            raise StepFailed("화면 구성 다름", f"'{self.recipient_name}' 선택 항목이 없음. 화면: {self.screen_text()}")
        return PASS, f"'{self.recipient_name}' 항목 확인"

    def recipient(self):
        return uia.option(self.window, "RadioButton", self.recipient_name)

    def screen_text(self) -> str:
        """문서링크 창과 새로 뜬 창의 글자. 실패 원인을 적을 때 쓴다."""
        handles = [w["handle"] for w in self.new_windows(self.before)]
        if self.window:  # 문서링크 창의 글자를 맨 앞에 적는다.
            handles = [self.window] + [h for h in handles if h != self.window]
        return " / ".join(" ".join(uia.texts(h)) for h in handles)[:500] or "없음"

    def next_button(self):
        found = uia.by_id(self.window, ID_NEXT)
        return found if found and found.is_enabled() else None

    def go_next(self, page_name: str, is_ready) -> None:
        """[다음]을 누르고 다음 화면이 준비될 때까지 기다린다."""
        target = self.wait(self.next_button, 5)
        if not target:
            raise StepFailed("다음 버튼 비활성", f"[다음]을 누를 수 없음. 화면: {self.screen_text()}")
        with self.recorder.action("클릭", "다음"):
            uia.press(target)
        if not self.wait(is_ready):
            raise StepFailed("화면 전환 실패", f"{page_name} 화면이 표시되지 않음. 화면: {self.screen_text()}")

    # --- 5. 받는 사람 ---
    def choose_recipient(self):
        choice = self.recipient()
        if not choice:
            raise StepFailed("화면 구성 다름", f"'{self.recipient_name}' 선택 항목이 없음")
        with self.recorder.action("선택", self.recipient_name):
            uia.select(choice)
        if not self.wait(lambda: uia.is_selected(self.recipient()), 5):
            raise StepFailed("선택 실패", f"'{self.recipient_name}'이 선택되지 않음")
        self.shoot_window(f"받는 사람에서 [{self.recipient_name}] 항목을 선택하고 [다음] 버튼을 누릅니다.",
                          self.window, self.recipient(), self.next_button())
        self.go_next("파일 확인", lambda: uia.by_id(self.window, ID_FILES)
                     or self.file.name in uia.texts(self.window))
        return PASS, f"'{self.recipient_name}' 선택 후 파일 화면으로 이동"

    # --- 6. 파일 확인 ---
    def check_files(self):
        self.wait(lambda: self.file.name in uia.texts(self.window), 5)  # 목록이 채워질 때까지
        file_list = uia.by_id(self.window, ID_FILES)
        count = len(uia.elements(file_list, "ListItem")) if file_list else 1
        if count != 1 or self.file.name not in uia.texts(self.window):
            raise StepFailed("대상 파일 다름", f"목록에 테스트 파일만 있지 않음 ({count}개): {self.screen_text()}")
        self.shoot_window("전달할 파일을 확인하고 [다음] 버튼을 누릅니다.", self.window, file_list, self.next_button())
        self.go_next("인증 설정", lambda: self.checkbox(ID_PASSWORD, PASSWORD_LABEL))
        return PASS, f"{self.file.name} 확인 후 인증 화면으로 이동"

    # --- 7. 인증 설정 ---
    def checkbox(self, automation_id: str, label: str):
        found = uia.by_id(self.window, automation_id)
        if found and found.element_info.control_type == "CheckBox":
            return found
        return uia.option(self.window, "CheckBox", label)

    def set_auth(self):
        for automation_id, label in self.auth_items:
            box = self.checkbox(automation_id, label)
            if not box:
                raise StepFailed("인증 항목 없음", f"'{label}' 체크박스가 없음. 서버의 {self.link_name} 정책을 확인하세요")
            with self.recorder.action("체크", label):
                uia.set_checked(box)
            if not self.wait(lambda b=box: uia.is_checked(b), 5):
                raise StepFailed("인증 항목 체크 실패", f"'{label}'을 체크하지 못함")
        edit = self.wait(self.password_box, 5)
        if not edit:
            raise StepFailed("암호 입력란 없음", "사용할 수 있는 패스워드 입력란을 찾지 못함")
        with self.recorder.action("입력", "패스워드 입력란 (값은 기록 안 함)"):
            uia.set_value(edit, self.password)
        labels = ", ".join(f"[{label}]" for _, label in self.auth_items)
        submit = self.wait(lambda: self.copy_button() or self.next_button(), 5)
        self.shoot_window(f"{labels} 항목을 체크하고 패스워드를 입력한 뒤 [{self.label_of(submit)}] 버튼을 누릅니다.", self.window,
                          *(self.checkbox(i, label) for i, label in self.auth_items), edit, submit)
        return PASS, f"{', '.join(label for _, label in self.auth_items)} 체크 및 암호 입력됨"

    @staticmethod
    def label_of(element) -> str:
        """버튼 이름에서 단축키 표시를 뺀다. 예: 다음(N) → 다음"""
        return re.sub(r"\(_?\w\)$", "", uia.name_of(element)) if element else "다음"

    def password_box(self):
        """암호 입력란. 이메일 입력란과 섞이지 않게 비밀번호 칸만 찾는다."""
        area = uia.by_id(self.window, ID_PASSWORD_BOX)
        edits = [e for e in uia.elements(area or self.window, "Edit") if e.is_enabled() and is_password(e)]
        return edits[0] if len(edits) == 1 else None

    # --- 8. 복사 ---
    def copy_button(self):
        return uia.button(self.window, "복사")

    def copy_link(self):
        copy = self.wait(self.copy_button, 5)
        if not copy:
            raise StepFailed("복사 버튼 없음", f"누를 수 있는 [복사] 버튼이 없음. 화면: {self.screen_text()}")
        number = clipboard.change_number()
        # 인증 화면의 안내 문구를 오류로 착각하지 않도록, 누르기 전의 글자를 기억해 둔다.
        old_texts = {uia.normalize(t) for t in uia.texts(self.window)}
        with self.recorder.action("클릭", uia.name_of(copy)):
            uia.press(copy)

        def finished():
            """(완료 여부, 문구, 창). 아직 처리 중이면 None."""
            for handle in [self.window] + [w["handle"] for w in self.new_windows(self.before)]:
                for text in uia.texts(handle):
                    short = uia.normalize(text)
                    if COPIED.search(short):
                        return True, text, handle
                    if "결재신청완료" in short:
                        raise StepFailed("승인 필요", "결재 신청으로 처리됨. 승인 없이 복사할 수 있는 정책이 필요함")
                    if short not in old_texts and COPY_ERROR.search(short):
                        return False, text, handle
            return None

        result = self.wait(finished, COPY_TIMEOUT)
        if not result or not result[0]:
            reason = f"오류 표시: {result[1]}" if result else f"{COPY_TIMEOUT}초 안에 복사 완료가 표시되지 않음"
            raise StepFailed("복사 실패", f"{reason}. 화면: {self.screen_text()}")
        if not self.wait(lambda: clipboard.change_number() != number, 5):
            raise StepFailed("복사 실패", "복사 완료가 표시됐지만 클립보드가 바뀌지 않음")
        self.copied_text = clipboard.read_text()
        confirm = self.wait(lambda: uia.button(result[2], "확인"), 5)
        if not confirm:
            raise StepFailed("확인 버튼 없음", f"복사 완료 화면에 [확인] 버튼이 없음: {self.screen_text()}")
        self.shoot_done(result[2], result[1], confirm)
        with self.recorder.action("클릭", "복사 완료 확인"):
            uia.press(confirm)
        return PASS, f"'{result[1]}' 표시, 클립보드에 {len(self.copied_text)}자 복사됨"

    def shoot_done(self, handle: int, message: str, confirm) -> None:
        """복사 완료 화면. 가운데의 그림, 문구, 버튼만 남긴다."""
        def view():
            parts = [uia.by_id(handle, i) for i in ("MainImage", "ServerReqStatusTitleTb", "ServerReqStatusTitleDescTb")]
            return {**guide_shot.content_view(handle, *parts, confirm), "marks": [guide_shot.rect_of(confirm)]}

        self.recorder.guide(f"'{message}' 문구가 표시되면 [확인] 버튼을 누릅니다. 링크가 클립보드에 복사되었습니다.", view, handle)

    # --- 9. URL 추출 ---
    def extract(self):
        path = self.recorder.folder / "link_url.txt"
        try:
            self.url = extract_url(self.copied_text, self.file.name, self.url_checks)
        except UrlError as error:
            path.write_text(f"[복사된 원문]\n{self.copied_text}\n", encoding="utf-8")
            log = self.get_run().log  # 실패했을 때만 샘플 형식과 항목별로 비교해 남긴다.
            log(f"URL 형식 검증 (기준: {self.url_sample})")
            for name, ok in self.url_checks(find_url_like(self.copied_text)):
                log(f"  {'일치' if ok else '불일치'}: {name}")
            raise StepFailed("URL 파싱 오류", f"{error}. 원문은 link_url.txt에 저장함") from error
        path.write_text(f"[복사된 원문]\n{self.copied_text}\n\n[정리된 URL]\n{self.url}\n", encoding="utf-8")
        return PASS, self.url

    # --- 10. Edge 접속 ---
    def prepare_folder(self):
        """다운로드 폴더를 만든다. 이미 있으면 그대로 둔다."""
        if not self.download_folder.strip() or not explorer.on_cloudoc_drive(self.folder):
            raise StepFailed("다운로드 경로 미지정", f"{self.folder_setting}는 Y: 또는 Z: 경로여야 함: "
                                             f"{self.download_folder or '(비어 있음)'}")
        self.folder.mkdir(parents=True, exist_ok=True)

    def open_edge(self):
        self.prepare_folder()
        self.edge = Edge(self.folder, self.stop_event)
        with self.recorder.action("실행", "Microsoft Edge (InPrivate, 테스트 전용 프로필)"):
            self.edge.start(self.timeout)
        with self.recorder.action("주소창 붙여넣기 후 이동", self.url):
            self.edge.go(self.url, self.timeout)
        if not self.wait(self.web_password):
            raise StepFailed("암호 화면 미표시", f"패스워드 입력란이 없음. 페이지: {self.edge.page_texts() or '내용 없음'}")
        return PASS, f"암호 화면 표시됨: {self.edge.page_texts()[:100]}"

    def shoot_edge(self, caption: str, *targets) -> None:
        """Edge 화면을 캡처한다. 다운로드 표시줄 같은 Edge의 작은 창도 함께 담는다."""
        def view():
            marks = [guide_shot.rect_of(t) for t in targets if t]
            popups = [guide_shot.window_rect(w["handle"]) for w in self.edge.windows() if w["handle"] != self.edge.handle]
            return {**guide_shot.edge_view(self.edge.handle, self.edge.page(), [*marks, *popups]), "marks": marks}

        self.recorder.guide(caption, view, self.edge.handle)

    def web_password(self):
        page = self.edge.page()
        found = [e for e in uia.elements(page, "Edit") if is_password(e)] if page else []
        return found[0] if len(found) == 1 else None

    # --- 11. 암호 인증 ---
    def authenticate(self):
        self.old_files = self.folder_files()

        def ready():
            """(패스워드 입력란, 확인 버튼). 둘 다 보일 때까지 None."""
            edit, page = self.web_password(), self.edge.page()
            confirm = uia.button(page, "확인", "Button", "Hyperlink", "Image") if edit and page else None
            return (edit, confirm) if confirm else None

        edit, confirm = self.wait(ready, 5) or (None, None)
        if not edit:
            raise StepFailed("암호 화면 미표시", "패스워드 입력란이나 [확인] 버튼을 찾지 못함")
        with self.recorder.action("입력", "웹 패스워드 입력란 (값은 기록 안 함)"):
            uia.set_value(edit, self.password)
        self.auth_button_id = confirm.element_info.runtime_id
        self.shoot_edge("Edge에서 링크를 열고 패스워드를 입력한 뒤 [확인] 버튼을 누릅니다.", edit, confirm)
        with self.recorder.action("클릭", "암호 확인"):
            self.edge.click(confirm)

        def reaction():
            """팝업이 뜨면 팝업, 팝업 없이 다운로드가 시작되면 'started'."""
            return self.edge.popup(self.auth_button_id) or ("started" if self.changed_files() else None)

        result = self.wait(reaction, POPUP_TIMEOUT)
        if result == "started":
            return WARNING, "인증 성공 팝업 없이 다운로드가 시작됨", "인증 팝업 미노출"
        if not result:
            if self.web_password():
                raise StepFailed("인증 팝업 미노출",
                                 f"{POPUP_TIMEOUT}초 안에 팝업이 없고 암호 화면에 머물러 있음: {self.edge.page_texts()}")
            return WARNING, f"팝업 없이 다음 화면으로 넘어감: {self.edge.page_texts()}", "인증 팝업 미노출"
        message, popup_confirm = result
        self.shoot_edge(f"'{message}' 팝업에서 [확인] 버튼을 누릅니다.", popup_confirm)
        with self.recorder.action("클릭", f"팝업 확인: {message}"):
            self.edge.click(popup_confirm)
        if "성공" not in message:
            raise StepFailed("인증 실패", f"인증 성공이 아닌 팝업이 표시됨: {message}")
        return PASS, f"팝업 확인: {message}"

    # --- 12. 다운로드 ---
    def folder_files(self) -> dict:
        """{파일 이름: (수정 시각, 크기)}"""
        result = {}
        for path in self.folder.iterdir():
            try:
                if path.is_file():
                    info = path.stat()
                    result[path.name] = (info.st_mtime_ns, info.st_size)
            except FileNotFoundError:  # 임시 파일이 완성된 이름으로 바뀌는 순간
                continue
        return result

    def changed_files(self) -> dict:
        return {n: v for n, v in self.folder_files().items() if self.old_files.get(n) != v}

    def download(self):
        started, pressed, saved, last = time.monotonic(), False, False, None

        def finished():
            nonlocal pressed, saved, last
            if self.edge.save_dialog_open():
                raise StepFailed("다운로드 경로 미지정", "Edge가 저장 위치를 묻고 있음. "
                                 "회사 정책(PromptForDownloadLocation)으로 자동 저장이 막혔는지 확인하세요")
            save = None if saved else self.edge.save_button()
            if save:
                saved = True
                with self.recorder.action("클릭", "Edge 다운로드 표시줄의 저장"):
                    self.edge.click(save)
            files = self.changed_files()
            working = [n for n in files if n.lower().endswith((".crdownload", ".tmp"))]
            done = {n: v for n, v in files.items() if n not in working}
            if done and not working and done == last:  # 두 번 연속 크기가 같으면 완료
                return max(done, key=lambda n: done[n][0])
            last = done
            # 자동으로 시작되지 않는 화면이면 페이지의 다운로드 버튼을 한 번만 누른다.
            if not files and not pressed and time.monotonic() - started > self.auto_download_wait:
                target = self.download_button()
                if target:
                    pressed = True
                    with self.recorder.action("클릭", f"다운로드: {uia.name_of(target)}"):
                        self.edge.click(target)
            return None

        name = wait_until(finished, DOWNLOAD_TIMEOUT, self.stop_event, 0.5)
        if not name:
            self.explain_missing_download(pressed)
        self.downloaded = self.folder / name
        self.shoot_edge(self.download_caption, self.download_button())
        return PASS, f"다운로드됨: {self.downloaded}"

    def download_button(self):
        """페이지 안의 다운로드 버튼. 어느 것인지 확실하지 않으면 None."""
        page = self.edge.page()
        items = uia.elements(page, "Button", "Hyperlink", "Image") if page else []
        items = [i for i in items if i.is_enabled()]
        for matches in (lambda n: DOWNLOAD_NAME.fullmatch(uia.normalize(n)),
                        lambda n: DOWNLOAD_NAME.search(n), lambda n: self.file.name in n):
            found = [i for i in items if matches(uia.name_of(i))]
            if len(found) == 1:
                return found[0]
        return None

    def explain_missing_download(self, pressed: bool):
        """다운로드된 파일이 없을 때 원인을 나눠 오류를 낸다."""
        if any(n.lower().endswith(".crdownload") for n in self.changed_files()):
            raise StepFailed("다운로드 미완료", f"{DOWNLOAD_TIMEOUT}초 안에 끝나지 않음. 경고로 차단됐는지 캡처를 확인하세요")
        default = Path.home() / "Downloads"
        since = time.time() - DOWNLOAD_TIMEOUT - 60
        wrong = [p.name for p in default.glob(f"{self.file.stem}*") if p.stat().st_mtime > since] \
            if default.is_dir() else []
        if wrong:
            raise StepFailed("다운로드 경로 미지정", f"지정한 폴더가 아니라 {default}에 저장됨: {', '.join(wrong)}")
        names = [uia.name_of(e) for w in self.edge.windows() for e in uia.elements(w["handle"])]
        blocked = [n for n in names if re.search(r"차단|안전하게 다운로드할 수 없|다운로드하지 못", n)]
        if blocked:
            raise StepFailed("다운로드 차단", f"Edge 표시: {blocked[0][:200]}")
        action = "다운로드 버튼을 눌렀지만" if pressed else "자동 다운로드도, 누를 다운로드 버튼도 확인되지 않아"
        raise StepFailed("다운로드 시작 안 됨", f"{action} 파일이 생기지 않음. 페이지: {self.edge.page_texts()}")

    # --- 13. 파일 검증 ---
    def verify_file(self):
        if not self.downloaded.is_file():
            raise StepFailed("다운로드 파일 없음", f"파일이 없음: {self.downloaded}")
        size = self.downloaded.stat().st_size
        if size == 0:
            raise StepFailed("0바이트 파일", f"파일이 비어 있음: {self.downloaded}")
        shown = self.show_in_explorer(self.downloaded, "지정한 폴더에 저장된 파일을 확인합니다.")
        self.edge.close()
        message = f"{self.downloaded} ({size:,}바이트, 원본 {self.file.stat().st_size:,}바이트)"
        if not self.downloaded.name.startswith(self.file.stem):
            return WARNING, f"파일 이름이 원본과 다름: {message}", "파일 이름 다름"
        if not shown:
            return WARNING, f"파일은 있지만 탐색기에서 표시하지 못함: {message}", "증빙 화면 없음"
        return PASS, f"파일 확인: {message}"


def build_steps(stop_event, get_run) -> list[Step]:
    return LinkTest(stop_event, get_run).steps()
