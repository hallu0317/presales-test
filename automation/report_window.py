"""보고서와 타임라인을 보여 주는 프로그램 안의 창.

로컬저장금지를 쓰면 브라우저는 문서함의 파일을 읽지 못할 수 있어, 저장을 허용받은 이 프로그램이 직접 보여 준다.
파일을 PC로 복사하지 않는다. 브라우저가 허용된 환경에서는 [브라우저로 열기]를 쓸 수 있다.
"""
import html
import os
import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout

IMAGES = (".png", ".jpg", ".jpeg", ".bmp")
REFRESH = re.compile(r'<meta http-equiv=refresh content="(\d+)">')     # 실행 중인 선택실행의 결과 모음
# QTextBrowser가 모르는 태그를 비슷하게 보이는 태그로 바꾼다.
TAGS = (("<figure>", "<p>"), ("</figure>", "</p>"), ("<figcaption>", "<b>"), ("</figcaption>", "</b><br>"))


class Page(QTextBrowser):
    """같은 폴더의 HTML, 그림, 링크를 따라가는 화면. 그림은 창의 너비에 맞춰 줄인다."""

    def __init__(self, parent):
        super().__init__(parent)
        self.seconds = 0        # 새로 읽을 간격. 0이면 새로 읽지 않는다.

    def loadResource(self, kind, url):
        path = Path(self.document().baseUrl().resolved(url).toLocalFile())
        if kind == QTextDocument.ResourceType.ImageResource.value or kind == QTextDocument.ResourceType.ImageResource:
            image, width = QImage(str(path)), self.viewport().width() - 60
            return image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation) if image.width() > width > 0 else image
        self.seconds = 0
        if path.suffix.lower() in IMAGES:
            return f'<p>{html.escape(path.name)}</p><img src="{html.escape(url.toString())}">'
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            return f"<h2>파일을 열지 못했습니다</h2><p>{html.escape(str(path))}</p><p>{html.escape(str(error))}</p>"
        again = REFRESH.search(text)
        self.seconds = int(again[1]) if again else 0
        for before, after in TAGS:
            text = text.replace(before, after)
        return text


class ReportWindow(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1080, 820)
        self.page = Page(self)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.reload)
        self.back, self.browser = QPushButton("뒤로"), QPushButton("브라우저로 열기")
        self.back.setEnabled(False)
        self.back.clicked.connect(self.page.backward)
        self.page.backwardAvailable.connect(self.back.setEnabled)
        self.page.sourceChanged.connect(self.shown)
        self.browser.setToolTip("로컬저장금지를 쓰면 브라우저가 문서함의 파일을 열지 못할 수 있습니다.")
        self.browser.clicked.connect(self.open_browser)
        close = QPushButton("닫기")
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        for button in (self.back, None, self.browser, close):
            if button is None:
                buttons.addStretch()
                continue
            button.setMinimumHeight(30)
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.page, 1)
        layout.addLayout(buttons)

    @property
    def file(self) -> Path:
        return Path(self.page.source().toLocalFile())

    def open(self, path: Path) -> None:
        self.show()         # 창의 너비가 정해진 뒤에 읽어야 그림의 크기가 맞는다.
        url = QUrl.fromLocalFile(str(path))
        self.page.setSource(url)
        self.page.clearHistory()
        self.page.reload()      # 같은 파일을 다시 열어도 새 내용을 읽는다.
        self.shown()
        self.raise_()
        self.activateWindow()

    def shown(self, *_) -> None:
        self.setWindowTitle(self.page.documentTitle() or self.file.name)
        self.timer.stop()
        if self.page.seconds:
            self.timer.start(self.page.seconds * 1000)

    def reload(self) -> None:
        """실행 중인 결과 모음을 새로 읽는다. 보던 위치는 그대로 둔다."""
        if not self.isVisible():
            return
        bar = self.page.verticalScrollBar()
        place = bar.value()
        self.page.reload()
        bar.setValue(place)
        self.shown()

    def open_browser(self) -> None:
        try:
            os.startfile(self.file)
        except OSError as error:
            QMessageBox.warning(self, "브라우저로 열기", f"열지 못했습니다.\n{error}")
