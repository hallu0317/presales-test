"""PDF 첫 쪽을 그림으로 바꿔 워터마크가 있는지 본다. Windows 에 들어 있는 PDF 기능을 써서 따로 설치할 것이 없다.

파일을 거치지 않고 표준 입출력으로 주고받는다 - PowerShell 은 문서함을 읽거나 PC 에 저장하지 못할 수 있다.
"""
from __future__ import annotations

import base64
import io
import subprocess
from typing import Any

TOP = 0.25          # 시험 문서의 글은 이 안에만 있다
MARKED = 0.0002     # 글이 없는 자리에서 흰색이 아닌 점의 비율이 이보다 크면 워터마크로 본다
_SCRIPT = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$all=[System.WindowsRuntimeSystemExtensions].GetMethods() | ? {$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1}
$op=($all | ? {$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
$act=($all | ? {$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'})[0]
$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd())
$in=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$w=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForWrite($in); $w.Write($bytes,0,$bytes.Length); $w.Flush()
$doc=$op.MakeGenericMethod([Windows.Data.Pdf.PdfDocument]).Invoke($null,@([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync($in))).Result
$out=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$act.Invoke($null,@($doc.GetPage(0).RenderToStreamAsync($out))).Wait()
$out.Seek(0); $mem=New-Object System.IO.MemoryStream
[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($out).CopyTo($mem)
[Console]::Out.Write([Convert]::ToBase64String($mem.ToArray()))
"""


def page_image(data: bytes) -> Any:
    from PIL import Image

    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT], input=base64.b64encode(data),
                           capture_output=True, timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return Image.open(io.BytesIO(base64.b64decode(r.stdout, validate=True))).convert("RGB")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"PDF를 그림으로 바꾸지 못함({type(exc).__name__})") from None


def _ink(gray: Any) -> float:
    return sum(gray.histogram()[:248]) / (gray.width * gray.height)


def watermark(img: Any) -> bool | None:
    """글이 없는 아래쪽에 무언가 찍혔는가. 위쪽의 시험 글도 안 보이면 알 수 없어 None."""
    g = img.convert("L")
    cut = int(g.height * TOP)
    if not _ink(g.crop((0, 0, g.width, cut))):
        return None
    return _ink(g.crop((0, cut, g.width, g.height))) > MARKED
