"""클립보드에 복사된 문서링크나 대외용 웹링크에서 URL만 꺼낸다.

복사된 글자에는 파일명과 용량이 붙어 있을 수 있다.
    http://서버/link/doc_down.jsp?downkey=e8a0...e16a1.xlsx(7.8KB)
파일명 앞부분(위 예의 '1')이 downkey처럼 보일 수 있으므로, 파일명을 먼저 떼어낸다.
"""
import re
from urllib.parse import parse_qs, quote, urlsplit

KEY_LENGTH = 64     # 2026-12-29에 받은 샘플 URL의 downkey 길이 (16진수)
SIZE = r"\(\s*[\d.,]+\s*(?:[KMGT]?B|bytes?|바이트)\s*\)"


class UrlError(ValueError):
    """URL을 찾지 못했거나 문서링크 형식이 아님."""


def extract_url(text: str, file_name: str, checks=None) -> str:
    """정리된 URL 하나를 돌려준다. 확실하지 않으면 UrlError.

    checks는 URL 형식을 검사하는 함수. 정하지 않으면 문서링크 형식으로 검사한다.
    """
    # 1) 알고 있는 파일명과 용량을 뗀다. 'name=파일명'처럼 URL의 일부인 경우는 남긴다.
    for name in (file_name, quote(file_name)):
        text = re.sub(rf"(?<!=){re.escape(name)}\s*(?:{SIZE})?(?=\s|$)", " ", text, flags=re.I)
    # 2) 공백, 따옴표, 꺾쇠 앞까지를 URL로 본다.
    urls = []
    for raw in re.findall(r"https?://[^\s<>\"']+", text, flags=re.I):
        # 3) 파일명을 몰라도 downkey 64자리 뒤에 붙은 글자는 URL이 아니다.
        raw = re.sub(rf"(downkey=[0-9a-f]{{{KEY_LENGTH}}})[^&#]+", r"\1", raw, flags=re.I)
        raw = re.sub(rf"{SIZE}$", "", raw, flags=re.I)
        if raw not in urls:
            urls.append(raw)
    if not urls:
        raise UrlError("http:// 또는 https:// 로 시작하는 URL이 없음")
    if len(urls) > 1:
        raise UrlError(f"서로 다른 URL이 {len(urls)}개 있음")
    failed = [name for name, ok in (checks or format_checks)(urls[0]) if not ok and name != "downkey 64자리"]
    if failed:
        raise UrlError(f"링크 형식이 아님: {', '.join(failed)}")
    return urls[0]


def format_checks(url: str) -> list[tuple[str, bool]]:
    """샘플 URL 형식과 항목별로 비교한다. (항목, 일치 여부)"""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return [("URL 구조", False)]
    key = parse_qs(parts.query).get("downkey", [""])[0]
    return [("http 또는 https", parts.scheme.lower() in ("http", "https")),
            ("서버 주소", bool(host)),
            ("downkey 값(16진수)", bool(re.fullmatch(r"[0-9a-fA-F]+", key))),
            ("downkey 64자리", len(key) == KEY_LENGTH)]


def web_link_checks(url: str) -> list[tuple[str, bool]]:
    """대외용 웹링크 검사. 정확한 주소 형식을 아직 모르므로 최소한의 조건만 본다."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return [("URL 구조", False)]
    return [("http 또는 https", parts.scheme.lower() in ("http", "https")),
            ("서버 주소", bool(host)),
            ("서버 주소 뒤의 링크 경로", bool(parts.path.strip("/") or parts.query))]


def find_url_like(text: str) -> str:
    """추출에 실패했을 때 형식 검증 로그에 쓸, 가장 URL에 가까운 부분."""
    found = re.search(r"https?://\S+", text, flags=re.I)
    return found.group() if found else ""
