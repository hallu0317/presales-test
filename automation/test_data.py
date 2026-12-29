"""테스트 데이터 준비: 테스트 폴더와 문서 4개를 만든다.

여러 번 실행해도 결과가 같다. 이미 있는 폴더와 파일은 열거나 바꾸지 않고 건너뛴다.
환경 점검과 각 테스트의 첫 단계에서 자동으로 실행된다.
"""
import tempfile
from pathlib import Path

import config
from automation.explorer import on_cloudoc_drive
from tests.base import PASS, WARNING, Step, StepFailed

FILE_NAMES = ("테스트문서1.xlsx", "테스트문서2.pptx", "테스트문서3.docx", "테스트문서4.txt")


def write_document(path: Path, text: str) -> None:
    """확장자에 맞는 실제 문서를 만들고 본문에 text를 넣는다."""
    # 문서 라이브러리는 필요할 때만 불러온다. (없어도 다른 기능은 실행되도록)
    if path.suffix == ".xlsx":
        from openpyxl import Workbook
        book = Workbook()
        book.active["A1"] = text
        book.save(path)
    elif path.suffix == ".pptx":
        from pptx import Presentation
        show = Presentation()
        slide = show.slides.add_slide(show.slide_layouts[5])  # 5 = 제목만 있는 슬라이드
        slide.shapes.title.text = text
        show.save(path)
    elif path.suffix == ".docx":
        from docx import Document
        document = Document()
        document.add_paragraph(text)
        document.save(path)
    else:
        path.write_text(text, encoding="utf-8")


def read_document(path: Path) -> str:
    """만든 문서를 다시 열어 본문을 읽는다. 열리지 않으면 오류가 난다."""
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook
        return str(load_workbook(path).active["A1"].value)
    if path.suffix == ".pptx":
        from pptx import Presentation
        return Presentation(path).slides[0].shapes.title.text
    if path.suffix == ".docx":
        from docx import Document
        return "\n".join(p.text for p in Document(path).paragraphs)
    return path.read_text(encoding="utf-8")


def create_file(path: Path) -> None:
    """내 PC의 임시 폴더에서 만들고 확인한 뒤, 완성된 파일만 ClouDoc 드라이브에 쓴다."""
    with tempfile.TemporaryDirectory() as temp:
        draft = Path(temp) / path.name
        write_document(draft, path.name)
        if path.name not in read_document(draft):
            raise StepFailed("테스트 데이터 생성 실패", f"만든 문서에서 내용을 읽지 못함: {path.name}")
        data = draft.read_bytes()
    try:
        with open(path, "xb") as file:  # x = 이미 있으면 덮어쓰지 않고 오류
            file.write(data)
    except FileExistsError:
        return
    except OSError as error:
        raise StepFailed("테스트 데이터 생성 실패", f"{path}에 쓰지 못함: {error}") from error
    if path.stat().st_size != len(data):
        raise StepFailed("테스트 데이터 생성 실패", f"저장된 크기가 다름: {path}")


def prepare():
    """폴더와 파일 4개를 준비하고 (판정, 설명)을 돌려준다. 테스트 단계로도 사용한다."""
    folder = Path(config.TEST_FOLDER)
    if not config.TEST_FOLDER.strip() or not on_cloudoc_drive(folder):
        raise StepFailed("테스트 경로 오류", f"TEST_FOLDER는 Y: 또는 Z: 경로여야 함: {config.TEST_FOLDER}")
    if not Path(folder.anchor).exists():
        raise StepFailed("드라이브 없음", f"{folder.drive} 드라이브가 보이지 않음. ClouDoc 로그인 상태를 확인하세요")
    created, skipped = [], []
    (skipped if folder.is_dir() else created).append("폴더")
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILE_NAMES:
        path = folder / name
        if path.exists():
            skipped.append(name)
        else:
            create_file(path)
            created.append(name)
    message = f"생성: {', '.join(created) or '없음'} / 이미 있어 건너뜀: {', '.join(skipped) or '없음'}"
    empty = [n for n in FILE_NAMES if (folder / n).stat().st_size == 0]
    if empty:
        return WARNING, f"{message}. 0바이트 파일이 있음: {', '.join(empty)}", "빈 테스트 파일"
    return PASS, message


def build_steps() -> list[Step]:
    return [Step("테스트데이터", "테스트 폴더와 문서 4개가 준비됨", prepare)]
