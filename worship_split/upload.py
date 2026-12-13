"""저장한 MP3를 교회 라디오 스튜디오(studio.bridgech.kr)의 '라이브 파일 올리기' 주소로 보내기.

올리기 페이지와 똑같이 보낸다: PUT <주소>/<파일 이름(URL 인코딩)>, 본문은 파일 그대로.
`curl -T "파일" https://studio.bridgech.kr/up/<키>/` 와 같다. 서버는 파일 이름에서 찬양/설교·날짜·제목을 읽어
{kind, date, title}로 돌려준다 → 앱이 그대로 보여 줘서 제대로 읽혔는지 확인할 수 있다.

주소(키 포함)는 비밀번호와 같으므로 저장소에 넣지 않는다. 앱 설정(QSettings)에만 저장.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

KINDS = {"worship": "찬양", "sermon": "설교"}


def parse_target(text: str) -> str | None:
    """붙여 넣은 글(주소 또는 curl 명령) → 'https://…/up/<키>/' 꼴. 못 찾으면 None."""
    m = re.search(r"https?://[^\s\"']+/up/[A-Za-z0-9_\-]+", text or "")
    return m.group(0).rstrip("/") + "/" if m else None


def masked(url: str) -> str:
    """화면에 보여 줄 때 키 가운데를 가린다."""
    m = re.match(r"(.*/up/)([^/]+)/?$", url or "")
    if not m:
        return url or ""
    k = m.group(2)
    return f"{m.group(1)}{k[:4]}…{k[-4:]}/" if len(k) > 10 else url


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


class _Reader:
    """올린 만큼 progress(보낸 바이트)를 부른다."""

    def __init__(self, path, progress):
        self.f = open(path, "rb")
        self.n = 0
        self.progress = progress

    def read(self, size=-1):
        b = self.f.read(1 << 20 if size is None or size < 0 else size)
        self.n += len(b)
        if self.progress:
            self.progress(self.n)
        return b

    def close(self):
        self.f.close()


def put(target: str, path: str, progress=None, timeout: int = 600) -> dict:
    """파일 하나 보내기. 성공하면 서버 응답(dict), 실패하면 RuntimeError(한국어 설명)."""
    name = os.path.basename(path)
    url = target.rstrip("/") + "/" + urllib.parse.quote(name, safe="")
    size = os.path.getsize(path)
    body = _Reader(path, progress)
    req = urllib.request.Request(url, data=body, method="PUT",
                                 headers={"Content-Length": str(size), "Content-Type": "audio/mpeg"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode("utf-8", "replace")).get("detail", "")
        except Exception:
            pass
        if e.code in (401, 403, 404):
            raise RuntimeError(f"보내기 주소가 맞지 않거나 만료됐어요 ({e.code}). 스튜디오에서 새 주소를 받아 ‘보내기 주소’에 넣어 주세요.")
        raise RuntimeError(f"서버가 받지 않았어요 ({e.code}) {detail}".strip())
    except urllib.error.URLError as e:
        raise RuntimeError(f"서버에 연결하지 못했어요: {e.reason}")
    finally:
        body.close()
    try:
        return json.loads(raw)
    except Exception:
        return {}


def describe(d: dict) -> str:
    """서버가 파일 이름에서 읽은 것: '설교 · 2026-12-13 · 낮은 곳에 오신 평화'."""
    return " · ".join([KINDS.get(d.get("kind"), "종류 모름"), d.get("date") or "날짜 모름", d.get("title") or "제목 없음"])
