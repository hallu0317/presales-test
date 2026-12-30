"""프로그램 안의 보고서 창 확인. 화면에 창을 띄우지 않는다."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QUrl
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication

from automation.report_window import ReportWindow


class ReportWindowTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = ReportWindow(None)
        self.addCleanup(self.window.close)

    def page(self, name, text):
        path = self.folder / name
        path.write_text(f"<!DOCTYPE html><html lang=ko><meta charset=utf-8>{text}</html>", encoding="utf-8")
        return path

    def follow(self, link):
        self.window.page.setSource(self.window.page.source().resolved(QUrl(link)))

    def test_links_and_pictures(self):
        (self.folder / "캡처").mkdir()
        Image.new("RGB", (3000, 100)).save(self.folder / "캡처" / "01_메뉴.png")
        self.page("timeline.html", '<title>타임라인</title><img src="캡처/01_메뉴.png">')
        self.window.open(self.page("보고서.html", "<title>보고서</title><h1>처음</h1>"))
        self.assertEqual((self.window.windowTitle(), self.window.back.isEnabled()), ("보고서", False))
        self.follow("timeline.html")
        self.assertEqual((self.window.windowTitle(), self.window.back.isEnabled()), ("타임라인", True))
        picture = self.window.page.loadResource(QTextDocument.ResourceType.ImageResource, QUrl("캡처/01_메뉴.png"))
        self.assertTrue(0 < picture.width() < self.window.width())      # 창보다 넓은 그림은 줄인다.
        self.follow("캡처/01_메뉴.png")
        self.assertIn("01_메뉴.png", self.window.page.toPlainText())
        self.assertTrue(self.window.file.is_file())

    def test_running_report_is_read_again(self):
        path = self.page("timeline.html", '<meta http-equiv=refresh content="5"><p>실행 중</p>')
        self.window.open(path)
        self.assertTrue(self.window.timer.isActive())
        self.page("timeline.html", "<p>모두 끝남</p>")
        self.window.reload()
        self.assertIn("모두 끝남", self.window.page.toPlainText())
        self.assertFalse(self.window.timer.isActive())

    def test_unreadable_file_is_explained(self):
        self.window.open(self.folder / "없는파일.html")
        self.assertIn("파일을 열지 못했습니다", self.window.page.toPlainText())


if __name__ == "__main__":
    unittest.main()
