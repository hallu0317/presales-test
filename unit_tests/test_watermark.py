"""PDF 워터마크 판정 확인. 그림을 직접 만들어 보며, 화면을 조작하지 않는다."""
import unittest
from datetime import date
from unittest import mock

from PIL import Image, ImageDraw

from automation import pdf_page
from tests import watermark_test as w
from tests.base import FAIL, PASS, WARNING

DAY = date(2026, 12, 30)


class WatermarkTest(unittest.TestCase):
    def page(self, logo=0, text="", angle=-30):
        """logo: 로고의 너비. text: 좌측 하단에 비스듬히 적을 글자."""
        page = Image.new("RGB", (2400, 3394), "white")
        ImageDraw.Draw(page).text((210, 230), "본문 980317", fill="black", font_size=45)
        if logo:
            mask = Image.open(pdf_page.LOGO).convert("L")
            mask = mask.resize((logo, logo * mask.height // mask.width))
            page.paste((178, 178, 178), (1200 - logo // 2, 1700 - mask.height // 2), mask)
        if text:
            mask = Image.new("L", (1100, 60))
            ImageDraw.Draw(mask).text((5, 5), text, fill=255, font_size=42)
            mask = mask.rotate(angle, expand=True)
            page.paste((190, 190, 190), (140, 2780), mask)
        return page

    def test_logo_of_any_size(self):
        for width in (500, 1140, 1600):
            self.assertEqual(w.check_image(self.page(logo=width))[0], PASS, width)

    def test_no_logo(self):
        self.assertEqual(w.check_image(self.page(text="test01 2026-12-30"))[0], FAIL)

    def test_other_picture_is_not_logo(self):
        page = self.page()
        ImageDraw.Draw(page).rectangle((630, 1380, 1770, 2010), fill="gray")
        self.assertEqual(w.check_image(page)[0], WARNING)

    def test_no_text(self):
        self.assertEqual(w.check_text(self.page(logo=1140), "test01", {DAY})[0], FAIL)

    def test_reads_tilted_text(self):
        for angle in (-30, 0, 45):
            status, actual, _ = w.check_text(self.page(text="172.16.2.129 2026-12-30, 09:56:55 test01", angle=angle),
                                             "test01", {DAY})
            self.assertEqual(status, PASS, actual)

    def test_text_must_have_account_or_date(self):
        page = self.page(text="x")
        ImageDraw.Draw(page).rectangle((200, 2800, 900, 2900), fill="gray")
        for text, expected in (("테스트 팀 testOI", PASS), ("2026-12-30 09 56", PASS), ("일반 본문", WARNING), ("", WARNING)):
            with mock.patch.object(pdf_page, "text_in", return_value=text):
                self.assertEqual(w.check_text(page, "test01", {DAY})[0], expected, text)

    def test_empty_account_does_not_match(self):
        with mock.patch.object(pdf_page, "text_in", return_value="일반 본문"), \
                mock.patch.object(pdf_page, "marks_in", return_value=(0, 0, 9, 9)):
            self.assertEqual(w.check_text(None, "", {DAY})[0], WARNING)

    def test_unreadable_is_not_pass(self):
        with mock.patch.object(pdf_page, "read_text", side_effect=pdf_page.PdfError("OCR 없음")):
            self.assertEqual(w.check_text(self.page(text="test01 2026-12-30"), "test01", {DAY})[0], WARNING)


if __name__ == "__main__":
    unittest.main()
