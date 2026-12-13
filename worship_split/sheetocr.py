"""BBC Score 악보(이미지·PDF)에서 가사 글자 읽기.

악보 가사는 음표 아래에 음절마다 띄어 쓰여 있다('주 의 자 비 가'). 띄어쓰기·기호를 지우고 한글만 이어 붙여
곡마다 '가사 글자 묶음'을 만든다. 슬라이드 줄과는 두 글자 조각(바이그램)이 얼마나 겹치는지로 비교한다
— 악보의 줄 나눔이 자막 줄 나눔과 달라도, OCR이 몇 글자 틀려도 맞출 수 있다.

- 맥: Apple Vision (WorshipEdit 자막 읽기와 같은 엔진), 개발: tesseract(kor)
- PDF는 pypdfium2로 쪽마다 그림으로 그린 뒤 읽는다.
- 읽은 결과는 악보 파일 옆 .txt로 남겨서 같은 악보(같은 버전)는 다시 읽지 않는다.
"""
from __future__ import annotations

import os
import re

import numpy as np

from worship_edit.slides import OCR, clean_line, norm


def pages(path: str, dpi: int = 200) -> list[np.ndarray]:
    """악보 파일 → 쪽마다 RGB 배열."""
    with open(path, "rb") as f:
        head = f.read(5)
    if head == b"%PDF-":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(path)
        out = []
        for i in range(min(len(pdf), 8)):
            img = pdf[i].render(scale=dpi / 72).to_pil().convert("RGB")
            out.append(np.array(img))
        pdf.close()
        return out
    from PIL import Image
    im = Image.open(path)
    out = []
    for k in range(getattr(im, "n_frames", 1)):
        im.seek(k)
        out.append(np.array(im.convert("RGB")))
    return out


def _gray(a: np.ndarray, max_w: int = 2400) -> np.ndarray:
    g = (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.uint8)
    if g.shape[1] > max_w:
        from PIL import Image
        h = int(g.shape[0] * max_w / g.shape[1])
        g = np.array(Image.fromarray(g).resize((max_w, h)))
    return g


def read_lines(path: str, ocr: OCR | None = None) -> list[str]:
    """악보에서 한글 줄만 (코드·숫자·영문 표기는 빠짐). 결과는 path + '.txt'에 남긴다."""
    cache = path + ".txt"
    if os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(path):
        return [l for l in open(cache, encoding="utf-8").read().splitlines() if l.strip()]
    ocr = ocr or OCR()
    lines: list[str] = []
    for a in pages(path):
        g = _gray(a)
        if ocr.engine == "vision":
            got = ocr._vision(np.stack([g] * 3, -1))[0]
        else:
            got = _tesseract_page(g)
        for l in got:
            c = clean_line(l)
            if c:
                lines.append(c)
    with open(cache, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return lines


def _tesseract_page(g: np.ndarray) -> list[str]:
    import subprocess
    import tempfile
    from PIL import Image
    fd, p = tempfile.mkstemp(suffix=".png"); os.close(fd)
    try:
        Image.fromarray(g).save(p)
        out = subprocess.run(["tesseract", p, "-", "-l", "kor", "--psm", "4"], capture_output=True, text=True).stdout
    finally:
        os.remove(p)
    return [l.strip() for l in out.splitlines() if l.strip()]


# ── 비교 ─────────────────────────────────────────────────────────
def hangul(s: str) -> str:
    return re.sub(r"[^가-힣]", "", s)


def bigrams(s: str) -> set[str]:
    h = hangul(s)
    return {h[i:i + 2] for i in range(len(h) - 1)}


def sheet_bigrams(lines: list[str]) -> set[str]:
    """악보 줄들 → 바이그램 모음. 줄이 음절 단위로 끊겨 있어도 이어 붙여서 본다 (줄 사이 이음매 포함)."""
    return bigrams("".join(lines))


def coverage(line: str, bg: set[str]) -> float:
    """슬라이드 한 줄의 두 글자 조각 중 악보에 있는 비율 (4글자 미만 줄은 0)."""
    b = bigrams(line)
    if len(b) < 3 or not bg:
        return 0.0
    return len(b & bg) / len(b)


def slide_score(lines: list[str], bg: set[str]) -> float:
    """슬라이드(두 줄)와 악보: 긴 줄일수록 무겁게 평균."""
    tot = w = 0.0
    for l in lines:
        n = len(hangul(l))
        if n >= 4:
            tot += coverage(l, bg) * n
            w += n
    return tot / w if w else 0.0


def is_lyrics_text(lines: list[str]) -> bool:
    """악보에서 가사라고 볼 만큼 한글을 읽었나 (스캔이 흐리거나 코드 악보면 거의 없음)."""
    return len(hangul("".join(lines))) >= 30


__all__ = ["read_lines", "sheet_bigrams", "slide_score", "is_lyrics_text", "norm"]
