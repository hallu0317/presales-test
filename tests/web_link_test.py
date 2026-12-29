"""대외용 웹링크 테스트: 결재(후결재) 후 복사한 링크를 Edge로 열어 파일을 내려받는다.

주의: 실제 결재 신청과 대외용 웹링크가 서버에 생성된다. 테스트 파일과 테스트 계정으로만 실행한다.

문서링크 테스트와 같은 동작은 link_test.py의 LinkTest를 그대로 쓰고, 다른 부분만 여기에 적는다.
화면 요소의 이름은 VM의 UI 진단 결과(2026-12-29 10:46)에서 확인했다.
복사된 링크의 원문과 웹 암호 화면은 그 기록에 없어서, 이름을 하나로 정해 두지 않고 찾는다.
"""
import re
from pathlib import Path

import config
from automation import explorer, test_data, uia
from automation.link_url import web_link_checks
from automation.screenshot import wait_settled
from automation.window_control import wait_until
from tests.base import PASS, Step, StepFailed
from tests.link_test import (ID_PASSWORD, MENU_PARENT, PASSWORD_LABEL, POPUP_TIMEOUT, LinkTest)

TEST_NAME = "대외용 웹링크"

# config.py에 아래 이름이 없으면 오른쪽의 기본값을 쓴다. (이전 config.py도 그대로 사용할 수 있다)
RECIPIENT = getattr(config, "WEBLINK_RECIPIENT", "계열사직원")
PASSWORD = getattr(config, "WEBLINK_PASSWORD", config.LINK_PASSWORD)
FOLDER = getattr(config, "WEBLINK_FOLDER", r"Y:\자동화도구테스트\대외용웹링크")
APPROVAL_METHOD = getattr(config, "APPROVAL_METHOD", "후결재")

# 결재 화면의 AutomationId
ID_APPROVER, ID_SEND = "ApproverIDCb", "SendBtn"
# 웹 암호 화면에서 누를 버튼. 앞에 있는 이름부터 찾는다.
AUTH_BUTTONS = ("확인", "인증", "로그인", "접속", "다음")


class WebLinkTest(LinkTest):
    link_name = TEST_NAME
    menu_item = "대외용 웹링크 복사"
    folder_setting = "WEBLINK_FOLDER"
    auth_items = ((ID_PASSWORD, PASSWORD_LABEL),)
    url_checks = staticmethod(web_link_checks)
    url_sample = "http://서버/링크 경로"
    download_caption = "파일 이름을 누르면 다운로드가 시작됩니다."
    auto_download_wait = 0      # 파일 이름을 눌러야 내려받는 화면이므로 기다리지 않는다.

    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.recipient_name, self.password = RECIPIENT, PASSWORD
        self.download_folder, self.folder = FOLDER, Path(FOLDER)

    def steps(self) -> list[Step]:
        return [
            Step("테스트데이터", "테스트 폴더와 문서 4개가 준비됨", test_data.prepare),
            Step("저장폴더", f"다운로드할 폴더가 준비됨: {FOLDER}", self.check_settings),
            Step("파일선택", "탐색기에서 테스트 파일만 선택됨", self.select_file),
            Step("링크공유메뉴", f"'{MENU_PARENT}' 아래에 '{self.menu_item}'가 있음", self.open_menu),
            Step("웹링크화면", f"받는 사람 선택 화면에 '{RECIPIENT}'이 있음", self.open_window),
            Step("받는사람", f"'{RECIPIENT}'이 선택되고 파일 화면으로 넘어감", self.choose_recipient),
            Step("파일확인", "목록에 테스트 파일만 있고 인증 화면으로 넘어감", self.check_files),
            Step("인증설정", "패스워드 인증이 체크되고 암호 입력 후 결재 화면으로 넘어감", self.set_auth),
            Step("승인권자", f"승인권자 {config.APPROVER_ID}가 선택됨", self.choose_approver),
            Step("결재방법", f"{APPROVAL_METHOD}가 선택됨", self.choose_method),
            Step("결재신청", "신청 후 복사 완료가 표시되고 클립보드가 바뀜", self.request_approval),
            Step("URL추출", "복사된 글자에서 웹링크 URL 하나를 꺼냄", self.extract),
            Step("Edge접속", "주소창에 URL만 넣어 이동하고 암호 화면이 표시됨", self.open_edge),
            Step("암호인증", "암호를 입력하면 파일 목록에 테스트 파일이 표시됨", self.authenticate),
            Step("다운로드", "파일 이름을 누르면 지정한 폴더에 내려받아짐", self.download),
            Step("파일검증", "내려받은 파일이 있고 0바이트보다 큼", self.verify_file),
        ]

    # --- 2. 설정과 저장 폴더. 서버에 링크를 만들기 전에 먼저 확인한다. ---
    def check_settings(self):
        if not config.APPROVER_ID.strip():
            raise StepFailed("설정 누락", "config_local.py의 APPROVER_ID가 비어 있음")
        existed = self.folder.is_dir()
        try:
            self.prepare_folder()
        except OSError as error:
            raise StepFailed("저장 폴더 생성 실패", f"{self.folder}를 만들지 못함: {error}") from error
        return PASS, f"{'이미 있음' if existed else '생성함'}: {self.folder}"

    # --- 8. 인증 설정 ---
    def set_auth(self):
        _status, message = super().set_auth()
        self.go_next("결재", lambda: uia.by_id(self.window, ID_APPROVER))
        return PASS, f"{message}, 결재 화면으로 이동"

    # --- 9. 승인권자 ---
    def approver_items(self) -> list[tuple]:
        """[(목록 항목, 표시된 글자)]. 접힌 목록의 항목도 읽는다."""
        combo = uia.by_id(self.window, ID_APPROVER)
        result = []
        # 항목 이름은 프로그램 내부 이름이라, 안에 표시된 글자(예: test02(test02) - 테스트팀)로 구분한다.
        for item in combo.descendants(control_type="ListItem") if combo else []:
            text = " ".join(uia.name_of(t) for t in item.descendants(control_type="Text")).strip()
            if text:
                result.append((item, text))
        return result

    def choose_approver(self):
        combo = uia.by_id(self.window, ID_APPROVER)
        if not combo:
            raise StepFailed("승인권자 없음", f"승인권자 선택란이 없음. 화면: {self.screen_text()}")
        with self.recorder.action("펼치기", "승인권자 목록"):
            combo.iface_expand_collapse.Expand()
            items = self.wait(self.approver_items) or []
            wait_settled()
        # test02가 test020과 섞이지 않도록 앞뒤에 글자가 없는 경우만 인정한다.
        pattern = re.compile(rf"(?<!\w){re.escape(config.APPROVER_ID.strip())}(?!\w)")
        found = [(item, text) for item, text in items if pattern.search(text)]
        if len(found) != 1:
            combo.iface_expand_collapse.Collapse()
            names = ", ".join(text for _item, text in items) or "없음"
            raise StepFailed("승인권자 없음", f"{config.APPROVER_ID}와 일치하는 항목이 {len(found)}개. 목록: {names}")
        item, self.approver = found[0]
        with self.recorder.action("선택", f"승인권자 {self.approver}"):
            uia.select(item)
            combo.iface_expand_collapse.Collapse()
        if not self.wait(lambda: self.selected_approver() == self.approver, 5):
            raise StepFailed("승인권자 선택 실패", f"승인권자를 선택하지 못함: {self.approver}")
        return PASS, f"승인권자 {len(items)}명 중 {self.approver} 선택됨"

    def selected_approver(self) -> str:
        chosen = [text for item, text in self.approver_items() if uia.is_selected(item)]
        return chosen[0] if len(chosen) == 1 else ""

    # --- 10. 결재방법 ---
    def choose_method(self):
        def radio():
            return uia.option(self.window, "RadioButton", APPROVAL_METHOD)

        choice = radio()
        if not choice:
            raise StepFailed("결재방법 없음", f"'{APPROVAL_METHOD}' 항목이 없음. 화면: {self.screen_text()}")
        with self.recorder.action("선택", f"결재방법 {APPROVAL_METHOD}"):
            uia.select(choice)
        if not self.wait(lambda: uia.is_selected(radio()), 5):
            raise StepFailed("결재방법 선택 실패", f"{APPROVAL_METHOD}를 선택하지 못함")
        wait_settled()  # 결재방법에 따라 아래 버튼의 이름이 바뀐다.
        send = self.wait(self.copy_button, 5)
        self.shoot_window(f"승인권자와 [{APPROVAL_METHOD}] 항목을 선택하고 [{self.label_of(send)}] 버튼을 누릅니다.",
                          self.window, uia.by_id(self.window, ID_APPROVER), radio(), send)
        return PASS, f"{APPROVAL_METHOD} 선택됨"

    # --- 11. 결재 신청 ---
    def copy_button(self):
        """[결재 신청]. 후결재를 고르면 같은 버튼의 이름이 [복사]로 바뀐다."""
        found = uia.by_id(self.window, ID_SEND)
        names = (uia.label_pattern("결재 신청"), uia.label_pattern("복사"))
        name = uia.normalize(uia.name_of(found)) if found else ""
        return found if found and found.is_enabled() and any(n.fullmatch(name) for n in names) else None

    def request_approval(self):
        # 결재방법을 바꾸면서 승인권자가 달라지지 않았는지 신청 직전에 확인한다.
        current = self.selected_approver()
        if current != self.approver:
            raise StepFailed("승인권자 변경됨", f"신청하지 않음: {self.approver} → {current or '선택 없음'}")
        return self.copy_link()

    # --- 14. 암호 인증 ---
    def file_link(self):
        """파일 목록 화면의 파일 이름 링크. 예: 테스트문서1.xlsx (4.7KB)"""
        page = self.edge.page()
        name = re.compile(re.escape(uia.normalize(self.file.name)) + r"(\([\d.,]+[KMG]?B\))?", re.I)
        return uia.only([e for e in (uia.elements(page, "Hyperlink") if page else [])
                         if name.fullmatch(uia.normalize(uia.name_of(e)))])

    def auth_button(self):
        page = self.edge.page()
        for label in AUTH_BUTTONS if page else ():
            found = uia.button(page, label, "Button", "Hyperlink", "Image")
            if found:
                return found
        return None

    def authenticate(self):
        self.old_files = self.folder_files()
        edit = self.wait(self.web_password, 5)
        if not edit:
            raise StepFailed("암호 화면 미표시", "패스워드 입력란을 찾지 못함")
        with self.recorder.action("입력", "웹 패스워드 입력란 (값은 기록 안 함)"):
            uia.set_value(edit, self.password)
        confirm = wait_until(self.auth_button, 3, self.stop_event)
        self.shoot_edge("Edge에서 링크를 열고 패스워드를 입력한 뒤 "
                        + (f"[{uia.name_of(confirm)}] 버튼을 누릅니다." if confirm else "Enter 키를 누릅니다."), edit, confirm)
        if confirm:
            self.auth_button_id = confirm.element_info.runtime_id
            with self.recorder.action("클릭", f"암호 화면의 [{uia.name_of(confirm)}]"):
                self.edge.click(confirm)
        else:  # 버튼을 알아볼 수 없으면 암호 입력란에서 Enter를 누른다.
            with self.recorder.action("Enter 키", "웹 패스워드 입력란"):
                self.edge.press_enter(edit)

        message = ""
        # 실제 화면에서는 팝업 없이 파일 목록으로 넘어갔지만, 팝업이 뜨는 경우도 처리한다.
        result = self.wait(lambda: self.edge.popup(self.auth_button_id) or self.file_link(), POPUP_TIMEOUT)
        if isinstance(result, tuple):
            message, popup_confirm = result
            self.shoot_edge(f"'{message}' 팝업에서 [확인] 버튼을 누릅니다.", popup_confirm)
            with self.recorder.action("클릭", f"팝업 확인: {message}"):
                self.edge.click(popup_confirm)
            if "성공" not in message:
                raise StepFailed("인증 실패", f"인증 성공이 아닌 팝업이 표시됨: {message}")
            result = self.wait(self.file_link)
        if not result:
            cause = "인증 실패" if self.web_password() else "파일 목록 미표시"
            raise StepFailed(cause, f"파일 목록에 {self.file.name}이 표시되지 않음. 페이지: {self.edge.page_texts()}")
        wait_settled()
        return PASS, f"파일 목록에 {uia.name_of(result)} 표시됨" + (f" (팝업: {message})" if message else "")

    # --- 15. 다운로드 ---
    def download_button(self):
        return self.file_link()


def build_steps(stop_event, get_run) -> list[Step]:
    return WebLinkTest(stop_event, get_run).steps()
