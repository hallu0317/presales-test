"""PDF 첫 쪽을 그림으로 바꿔 인쇄 워터마크를 찾는다. Windows에 들어 있는 PDF와 글자 인식(OCR) 기능을 쓴다.

ClouDoc의 텍스트 워터마크는 글자가 아니라 기울어진 그림으로 찍히므로, 바로 세운 뒤 글자 인식으로 읽는다.
PowerShell이 문서함을 읽지 못할 수 있어, 파일 경로 대신 내용을 표준 입력으로 넘긴다.
"""
import base64
import io
import subprocess
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

LOGO = Path(__file__).with_name("cloudoc_logo.png")     # ClouDoc 로고의 모양 (검은 배경에 흰 로고)
WIDTH = 2400            # 옅고 작은 글자까지 읽히도록 크게 그린다. A4 기준 약 290dpi
INK = 235               # 이 값보다 어두운 점을 찍힌 것으로 본다. (흰 종이는 255)
MIN_INK = 0.0005        # 찍힌 점이 이 비율보다 적으면 없는 것으로 본다.
LOGO_MATCH = 0.75       # 로고와 겹치는 비율이 이보다 크면 ClouDoc 로고로 본다.
# 워터마크를 찾는 자리 (왼쪽, 위, 오른쪽, 아래). 쪽 크기에 대한 비율이다.
CENTER = (0.1, 0.25, 0.9, 0.7)
LOWER_LEFT = (0, 0.7, 0.6, 1)

_COMMON = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$tasks=[System.WindowsRuntimeSystemExtensions].GetMethods() | ? {$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1}
$op=($tasks | ? {$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
$act=($tasks | ? {$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'})[0]
function Wait-Result($o,$type){$op.MakeGenericMethod($type).Invoke($null,@($o)).Result}
$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd())
$in=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$w=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForWrite($in); $w.Write($bytes,0,$bytes.Length); $w.Flush()
$in.Seek(0)
"""
_RENDER = _COMMON + r"""
$doc=Wait-Result ([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync($in)) ([Windows.Data.Pdf.PdfDocument])
$option=New-Object Windows.Data.Pdf.PdfPageRenderOptions
$option.DestinationWidth=[uint32]%d
$out=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$act.Invoke($null,@($doc.GetPage(0).RenderToStreamAsync($out,$option))).Wait()
$out.Seek(0); $mem=New-Object System.IO.MemoryStream
[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($out).CopyTo($mem)
[Console]::Out.Write([Convert]::ToBase64String($mem.ToArray()))
""" % WIDTH
_READ = _COMMON + r"""
$decoder=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($in)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if(-not $engine){throw 'no OCR language'}
$found=Wait-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::Out.Write('OK' + (($found.Lines | % {$_.Text}) -join ' '))
"""


class PdfError(Exception):
    """PDF를 그리지 못했거나 글자 인식을 쓸 수 없음. 워터마크가 없다는 뜻이 아니다."""


def _powershell(script: str, data: bytes) -> bytes:
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                              input=base64.b64encode(data), capture_output=True, timeout=60,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PdfError(f"PowerShell을 실행하지 못함 ({type(error).__name__})") from error
    if done.returncode or not done.stdout:
        raise PdfError(done.stderr.decode("mbcs", "replace").strip()[:300] or "PowerShell의 결과가 없음")
    return done.stdout


def first_page(data: bytes) -> Image.Image:
    """PDF 파일의 내용을 받아 첫 쪽의 그림을 돌려준다."""
    return Image.open(io.BytesIO(base64.b64decode(_powershell(_RENDER, data)))).convert("RGB")


def read_text(image: Image.Image) -> str:
    """그림에서 글자를 읽는다. 없으면 빈 글자."""
    file = io.BytesIO()
    image.save(file, "PNG")
    return " ".join(_powershell(_READ, file.getvalue()).decode("utf-8").removeprefix("OK").split())


# --- 워터마크 찾기 ---
def marks_in(page: Image.Image, part) -> tuple | None:
    """page의 part 자리에 찍힌 것을 둘러싼 영역 (page 안의 좌표). 없으면 None."""
    left, top, right, bottom = (round(size * ratio) for size, ratio in zip(page.size * 2, part))
    ink = page.convert("L").crop((left, top, right, bottom)).point(lambda v: 255 * (v < INK))
    if ink.histogram()[255] < MIN_INK * ink.width * ink.height:
        return None
    box = ink.getbbox()
    return box[0] + left, box[1] + top, box[2] + left, box[3] + top


def logo_match(page: Image.Image, box) -> float:
    """box 안의 모양이 ClouDoc 로고와 겹치는 비율 (0~1). 크기는 달라도 되지만 가로세로 비율은 비슷해야 한다."""
    logo = Image.open(LOGO).convert("L")
    width, height = box[2] - box[0], box[3] - box[1]
    if not height or not 0.85 < (width / height) / (logo.width / logo.height) < 1.18:
        return 0.0
    ink = page.convert("L").crop(box).point(lambda v: 255 * (v < INK)).resize(logo.size, Image.Resampling.BOX)
    ink, logo = (i.point(lambda v: 255 * (v > 127)) for i in (ink, logo))
    return ImageChops.darker(ink, logo).histogram()[255] / ImageChops.lighter(ink, logo).histogram()[255]


def straighten(ink: Image.Image) -> Image.Image:
    """기울어진 글자(검은 배경에 흰 글자)를 가로로 바로 세운다. 글자가 가장 적은 줄에 모이는 각도를 찾는다."""
    small = ink.copy()
    small.thumbnail((500, 500))

    def gathered(angle):
        turned = small.rotate(angle, expand=True)
        rows = turned.resize((1, turned.height), Image.Resampling.BOX).tobytes()
        return sum((value * turned.width) ** 2 for value in rows)

    best = max(range(-90, 91, 5), key=gathered)
    best = max(range(best - 4, best + 5), key=gathered)
    return ink.rotate(best, expand=True, resample=Image.Resampling.BICUBIC)


def text_in(page: Image.Image, box) -> str:
    """box 안의 글자. 기울어져 있어도 읽는다."""
    ink = page.convert("L").crop(box).point(lambda v: 255 * (v < INK))
    ink = straighten(ink)
    return read_text(ImageOps.expand(ImageOps.invert(ink.crop(ink.getbbox())), 40, 255))
