"""안내 캡처 확인: 폴더 이름과 경로가 가려지지 않는지, 관련 없는 창과 알림만 치우는지 본다. 화면을 조작하지 않는다."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image

import config
import main
from automation import desktop, drives, explorer, guide_shot, uia
from automation.recorder import Recorder

# VM(2026-12-30)에서 읽은 자리. 메뉴가 폴더 이름 위에서 열려 이름과 경로를 가렸던 화면이다.
FRAME, CRUMBS, LIST = (48, 31, 1032, 702), (244, 189, 468, 210), (298, 218, 1032, 679)
ROW, NAME = (312, 249, 910, 271), (312, 249, 397, 271)
FOLDER = Path(r"Y:\자동화도구테스트\공유폴더")


class Element:
    def __init__(self, box, kind="", name="", class_name="", automation_id="", children=()):
        self.box, self.parts = box, list(children)
        self.element_info = SimpleNamespace(control_type=kind, name=name, class_name=class_name, automation_id=automation_id)

    def rectangle(self):
        return SimpleNamespace(left=self.box[0], top=self.box[1], right=self.box[2], bottom=self.box[3])

    def children(self):
        return self.parts


class MenuPlaceTest(unittest.TestCase):
    def test_menu_opens_beside_name_and_path(self):
        x = guide_shot.menu_x(CRUMBS, NAME, ROW)
        self.assertGreater(x, max(CRUMBS[2], NAME[2]))
        self.assertLess(x, ROW[2])

    def test_no_room(self):
        self.assertIsNone(guide_shot.menu_x((244, 189, 905, 210), NAME, ROW))
        self.assertIsNotNone(guide_shot.menu_x(None, NAME, ROW))        # 주소를 읽지 못해도 이름은 피한다.

    def right_click(self, selected_after):
        clicks = []
        item = Element(ROW, "ListItem", "공유폴더", children=[Element(NAME, automation_id="System.ItemNameDisplay")])
        states = [True, selected_after]
        item.is_selected = lambda: states.pop(0) if states else True
        item.click_input = lambda **k: clicks.append(("줄", k["coords"]))
        item.select = lambda: clicks.append("다시 선택")
        item.parts[0].click_input = lambda **k: clicks.append(("이름", k["coords"]))
        NameBox = SimpleNamespace(left=312, top=249, right=397, bottom=271, width=lambda: 85, height=lambda: 22)
        item.parts[0].rectangle = lambda: NameBox
        window = SimpleNamespace(set_focus=lambda: None, descendants=lambda **_: [item])
        with mock.patch("pywinauto.Desktop") as fake, mock.patch.object(explorer, "close_menu", lambda: clicks.append("메뉴 닫기")), \
                mock.patch.object(guide_shot, "menu_x_of", return_value=482), \
                mock.patch.object(uia, "select", lambda i: i.select()):
            fake.return_value.window.return_value.wrapper_object.return_value = window
            self.assertTrue(explorer.right_click_selected(1, FOLDER, 1, mock.Mock(wait=lambda _: False)))
        return clicks

    def test_clicks_beside_the_name(self):
        self.assertEqual(self.right_click(True), [("줄", (482 - ROW[0], 11))])

    def test_returns_to_the_name_when_selection_is_lost(self):
        """빈 곳으로 처리되는 환경에서는 폴더의 메뉴가 아니므로 이름을 다시 누른다."""
        clicks = self.right_click(False)
        self.assertEqual(clicks[1:3], ["메뉴 닫기", "다시 선택"])
        self.assertEqual(clicks[3][0], "이름")


class ExplorerViewTest(unittest.TestCase):
    def test_last_folder_of_the_address_is_included(self):
        """마지막 폴더는 SplitButton이 아니라 MenuItem으로 읽힐 때가 있다. (VM에서 2026-12-30 확인)"""
        for kind in ("SplitButton", "MenuItem"):
            parts = [Element((190, 189, 244, 210), "SplitButton", "내 PC"), Element((244, 189, 349, 210), "SplitButton", "부서문서함 (Y:)"),
                     Element((349, 189, 453, 210), kind, "\u200e자동화도구테스트")]
            bar = Element((155, 189, 765, 211), "ToolBar", "주소: Y:\\자동화도구테스트", automation_id="1001")
            with mock.patch.object(uia, "elements", lambda _, *kinds: [p for p in parts if p.element_info.control_type in kinds]):
                self.assertEqual(guide_shot.address_crumbs([bar], "Y:"), (244, 189, 453, 210), kind)

    def view(self, files=()):
        items = [Element(LIST, "List", class_name="UIItemsView"),
                 Element(ROW, "ListItem", "공유폴더", "UIItem", children=[Element(NAME, automation_id="System.ItemNameDisplay")])]
        with mock.patch.object(guide_shot, "window_rect", return_value=FRAME), mock.patch.object(uia, "elements", return_value=items), \
                mock.patch.object(guide_shot, "address_crumbs", return_value=CRUMBS), \
                mock.patch.object(drives, "box_of", return_value="부서문서함"), mock.patch.object(Path, "is_dir", return_value=not files):
            return guide_shot.explorer_view(1, files[0] if files else FOLDER, files=files)

    def test_title_tells_place_and_name(self):
        self.assertEqual(self.view()["title"], [("위치", "부서문서함 (Y:) > 자동화도구테스트"), ("폴더", "공유폴더")])
        files = [FOLDER / "a.txt", FOLDER / "b.txt"]
        self.assertEqual(self.view(files)["title"], [("위치", "부서문서함 (Y:) > 자동화도구테스트 > 공유폴더"), ("파일", "a.txt, b.txt")])

    def test_left_folder_tree_is_left_out(self):
        shown = self.view()
        tree = (CRUMBS[0], 400)
        self.assertFalse(any(a[0] <= tree[0] < a[2] and a[1] <= tree[1] < a[3] for a in shown["areas"]))
        for box in (CRUMBS, NAME):
            self.assertTrue(any(guide_shot.overlap(a, box) == box for a in shown["areas"]))

    def test_title_does_not_cover_the_capture(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(guide_shot.ImageGrab, "grab",
                                                                        return_value=Image.new("RGB", (1920, 1080), (10, 20, 30))):
            plain, titled = Path(folder, "a.png"), Path(folder, "b.png")
            guide_shot.save(plain, [FRAME])
            guide_shot.save(titled, [FRAME], title=[("위치", "부서문서함 (Y:)"), ("폴더", "공유폴더")])
            with Image.open(plain) as a, Image.open(titled) as b:
                self.assertGreater(b.height, a.height)
                self.assertEqual(b.crop((0, b.height - a.height + 20, *b.size)).tobytes(), a.crop((0, 20, *a.size)).tobytes())


def window(handle=1, title="창", kind="Notepad", exe=r"C:\Windows\notepad.exe", rect=(0, 0, 500, 500), **more):
    return {"handle": handle, "title": title, "class": kind, "exe": exe, "pid": 1, "rect": rect, "cloaked": False, "overlay": False,
            "minimizable": True, "minimized": False, "owner": 0, **more}


class DesktopTest(unittest.TestCase):
    def test_what_to_do(self):
        toast = {"kind": "Windows.UI.Core.CoreWindow", "exe": r"C:\Windows\SystemApps\ShellExperienceHost.exe"}
        for w, wanted in ((window(), desktop.MINIMIZE), (window(minimizable=False), desktop.LOWER),
                          (window(title="시작", **toast), desktop.KEEP),
                          (window(kind="Shell_TrayWnd", title=""), desktop.KEEP), (window(kind="Progman"), desktop.KEEP),
                          (window(exe=r"C:\Program Files\NetID\x\npSesMon.exe"), desktop.KEEP),     # ClouDoc의 팝업은 테스트 대상이다.
                          (window(cloaked=True), desktop.KEEP), (window(overlay=True), desktop.KEEP),
                          (window(minimized=True), desktop.KEEP), (window(rect=(5, 5, 5, 5)), desktop.KEEP)):
            self.assertEqual(desktop.what_to_do(w), wanted, w)

    def test_tidy_and_restore_call_windows(self):
        """실제 Windows 함수로 최소화하고 되돌린다. 이 테스트가 만든 보이지 않는 창만 쓴다."""
        import win32con
        import win32gui
        handle = win32gui.CreateWindowEx(0, "Static", "t", win32con.WS_OVERLAPPEDWINDOW, 0, 0, 200, 200, 0, 0, 0, None)
        self.addCleanup(win32gui.DestroyWindow, handle)
        with mock.patch.object(desktop, "close_explorers", return_value=0), mock.patch.object(desktop, "dismiss_notices", return_value=0), \
                mock.patch.object(desktop, "windows", return_value=[window(handle, pid=os.getpid())]):
            self.assertIn("1개 최소화", desktop.tidy())
            win32gui.PumpWaitingMessages()
            self.assertTrue(win32gui.IsIconic(handle))
            desktop.restore()
            win32gui.PumpWaitingMessages()
        self.assertFalse(win32gui.IsIconic(handle))
        self.assertEqual(desktop.minimized, [])

    def test_open_menu_is_kept(self):
        """알림을 누르면 우클릭 메뉴가 닫혀, 메뉴 없는 그림이 찍혔다."""
        for menus, wanted in (([(0, 0, 9, 9)], 0), ([], 1)):
            with mock.patch.object(guide_shot, "menu_rects", return_value=menus), mock.patch.object(desktop, "notices", return_value=[]), \
                    mock.patch.object(desktop, "windows", return_value=[]), mock.patch.object(desktop, "dismiss_notices", return_value=0) as dismiss:
                desktop.clear([FRAME])
            self.assertEqual(dismiss.call_count, wanted)

    def test_only_windows_over_the_capture(self):
        front = window(3, pid=7, rect=(100, 100, 600, 600))
        windows = [window(1, "메신저", rect=(400, 400, 700, 700)), window(2, "딴 곳", rect=(900, 0, 990, 90)),
                   window(4, "", pid=7, rect=(200, 200, 300, 300)), front, window(5, "뒤쪽 창")]
        found = desktop.over(windows, [front["rect"]], front)
        self.assertEqual([w["handle"] for w in found], [1])

    def test_captured_popup_is_not_moved(self):
        """다른 프로그램의 창이라도 캡처할 영역으로 정한 창은 그대로 둔다."""
        front, popup = window(3, pid=7, rect=(100, 100, 600, 600)), window(1, rect=(200, 200, 400, 300))
        self.assertEqual(desktop.over([popup, front], [front["rect"], popup["rect"]], front), [])

    def test_monitoring_never_touches_windows(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(guide_shot, "save"), mock.patch.object(desktop, "clear", return_value=[]) as clear, \
                mock.patch("automation.recorder.wait_settled"):
            recorder = Recorder(Path(folder), "t", lambda _: None)
            recorder.start_step("1")
            recorder.guide("설명", lambda: {"areas": [FRAME]})
            clear.assert_not_called()
            recorder.clean = True
            recorder.guide("설명", lambda: {"areas": [FRAME]})
            clear.assert_called_once_with([FRAME])

    def run_worker(self, job):
        with mock.patch.object(desktop, "tidy", return_value="정리") as tidy, mock.patch.object(desktop, "restore") as restore:
            main.Worker(None, lambda **_: job).run()
        return tidy.call_count, restore.call_count

    def test_worker_tidies_and_restores(self):
        def fail():
            raise RuntimeError
        self.assertEqual(self.run_worker(mock.Mock(watch="screen")), (1, 1))
        self.assertEqual(self.run_worker(mock.Mock(watch="", execute=fail)), (1, 1))
        self.assertEqual(self.run_worker(mock.Mock(watch="tree"))[0], 0)       # 기능 모니터링
        with mock.patch.object(config, "CLEAR_SCREEN", False):
            self.assertEqual(self.run_worker(mock.Mock(watch="screen"))[0], 0)


if __name__ == "__main__":
    unittest.main()
