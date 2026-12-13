"""라이브 영상 하나 → 찬양 곡별·설교 구간 (+ MP3)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from worship_edit import library as L
from worship_edit import slides as S
from worship_edit.media import ffmpeg_exe

from . import audio as A
from .identify import Segment, SetItem, find_segments

WORK_ROOT = os.path.expanduser("~/Library/Application Support/WorshipSplit/work")


def work_dir(video: str) -> str:
    st = os.stat(video)
    key = f"{os.path.splitext(os.path.basename(video))[0]}_{st.st_size}"
    p = os.path.join(WORK_ROOT, re.sub(r"[/:]", "_", key))
    os.makedirs(p, exist_ok=True)
    return p


def out_dir(video: str) -> str:
    stem = os.path.splitext(os.path.basename(video))[0]
    return os.path.join(os.path.dirname(video), f"{stem} 오디오")


def video_date(video: str) -> str | None:
    """파일 이름에서 날짜 (OBS '2026-03-15 10-58-00', '2026년 3월 15일', '260315') → 'YYYY-MM-DD'."""
    n = os.path.basename(video)
    for pat in (r"(20\d\d)[-._](\d\d)[-._](\d\d)", r"(20\d\d)년\s*(\d{1,2})월\s*(\d{1,2})일"):
        m = re.search(pat, n)
        if m:
            y, mo, d = m.groups()
            return f"{y}-{int(mo):02d}-{int(d):02d}"
    m = re.search(r"(?<!\d)(2\d)(\d\d)(\d\d)(?!\d)", n)
    if m:
        y, mo, d = m.groups()
        if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
            return f"20{y}-{mo}-{d}"
    return None


# ── setlist ↔ 가사 보관함 ─────────────────────────────────────────
def load_library():
    try:
        L.import_inbox()
    except Exception:
        pass
    return L.load_library()


def _key(t: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", t)


def lyrics_for(title: str, lib) -> list[str]:
    """곡 이름으로 가사 보관함에서 가사 줄. 메들리('A + B')는 두 곡 가사를 합친다."""
    out = []
    for part in re.split(r"\s*[&+]\s*|\s+/\s+", title):
        k = _key(part)
        if not k:
            continue
        song = next((s for kk, s in lib.items() if _key(kk) == k or _key(s.title) == k), None)
        if song is None:
            song = next((s for kk, s in lib.items() if len(k) >= 3 and (k in _key(kk) or _key(kk) in k)), None)
        if song:
            out += [l for _, _, l in song.lines]
    return out


def make_items(titles: list[str], lib=None, sheets: dict | None = None, progress=None) -> list[SetItem]:
    """setlist 곡마다 가사: 가사 보관함 + BBC Score 악보에서 읽은 글자(OCR)."""
    from . import sheetocr as O
    lib = lib if lib is not None else load_library()
    sheets = sheets or {}
    files = sum(len(sheets.get(t, [])) for t in titles)
    done = 0
    ocr = None
    items = []
    for t in titles:
        if not t.strip():
            continue
        lines = []
        for p in sheets.get(t, []):
            try:
                if ocr is None and not os.path.exists(p + ".txt"):
                    from worship_edit.slides import OCR
                    ocr = OCR()
                lines += O.read_lines(p, ocr)
            except Exception:
                pass
            done += 1
            if progress:
                progress(done / max(1, files))
        bg = O.sheet_bigrams(lines) if O.is_lyrics_text(lines) else set()
        items.append(SetItem(t, lyrics_for(t, lib), bg))
    return items


# ── 실행 ─────────────────────────────────────────────────────────
def read_slides_in_music(video: str, lab, work: str, progress=None, words=None) -> list[S.Slide]:
    p = os.path.join(work, "slides.json")
    if os.path.exists(p):
        return S.load_slides(p)
    regs = A.regions(lab, A.MUSIC, bridge=40)
    regs = [(max(0, a - 20), min(len(lab), b + 20)) for a, b in regs if b - a >= 30]
    total = sum(b - a for a, b in regs) or 1
    ocr = S.OCR(words)
    out, done = [], 0
    S.HWACCEL = True
    for a, b in regs:
        cb = (lambda f, a=a, b=b, d=done: progress((d + f * (b - a)) / total)) if progress else None
        for s in S.read_slides(video, a, b - a, progress=cb, ocr=ocr):
            out.append(S.Slide(s.start + a, s.end + a, s.lines))
        done += b - a
    S.write_slides(p, out)
    return out


def analyze(video: str, titles: list[str], progress=None, sheets: dict | None = None) -> list[Segment]:
    """progress(단계 이름, 0~1). sheets: {곡 이름: [BBC Score 악보 파일]}"""
    say = progress or (lambda *_: None)
    work = work_dir(video)
    say("오디오 분석", 0.0)
    f, _ = A.cached_features(video, work, lambda x: say("오디오 분석", x))
    lab = A.classify(f)
    lib = load_library()
    say("악보 가사 읽기", 0.0)
    items = make_items(titles, lib, sheets, lambda x: say("악보 가사 읽기", x))
    words = sorted({w for it in items for l in it.lines for w in l.split()})
    say("가사 자막 읽기", 0.0)
    slides = read_slides_in_music(video, lab, work, lambda x: say("가사 자막 읽기", x), words)
    say("곡 구분", 0.5)
    segs = find_segments(lab, f.db, slides, items)
    json.dump([s.to_dict() for s in segs], open(os.path.join(work, "segments.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    say("완료", 1.0)
    return segs


def transcribe_sermon(video: str, seg: Segment, out_txt: str, progress=None) -> str:
    """설교 구간 받아쓰기 → 텍스트 파일 (시간 표시 포함)."""
    from worship_edit import transcribe as T
    fd, wav = tempfile.mkstemp(suffix=".wav"); os.close(fd)
    try:
        subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{seg.start:.2f}",
                        "-t", f"{seg.length:.2f}", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        segs = T.transcribe(wav, progress=progress)
    finally:
        os.remove(wav)
    from .export import tc
    with open(out_txt, "w", encoding="utf-8") as fp:
        fp.write("설교 받아쓰기 (자동 — 틀린 글자가 있을 수 있어요)\n\n")
        para, t0 = [], None
        for s in segs:
            if t0 is None:
                t0 = s.start
            para.append(s.text)
            if len(" ".join(para)) > 300 or s.text.endswith(("다.", "요.", "까?", "다", "요")) and len(" ".join(para)) > 150:
                fp.write(f"[{tc(t0)}] " + " ".join(para) + "\n\n"); para, t0 = [], None
        if para:
            fp.write(f"[{tc(t0)}] " + " ".join(para) + "\n")
    return out_txt
