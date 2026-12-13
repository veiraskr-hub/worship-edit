"""구간을 MP3로 저장."""
from __future__ import annotations

import os
import re
import subprocess

from worship_edit.media import ffmpeg_exe

from .identify import Segment


def safe_name(s: str) -> str:
    """파일 이름 한 칸에 쓸 수 있는 글자만 (한글·영문·숫자·공백·. -). '_'는 칸 나눔에 쓰므로 공백으로."""
    s = re.sub(r"[&+/_]", " ", s or "")
    s = re.sub(r"[^0-9A-Za-z가-힣ㄱ-ㅎㅏ-ㅣ .\-]", "", s)
    return re.sub(r"\s+", " ", s).strip(" .")


def scripture_name(s: str) -> str:
    """본문 표기 → 파일 이름용. 맥 파일 이름에 ':'를 못 쓰므로 '요한복음 3:16-18' → '요한복음 3장 16-18절'."""
    s = re.sub(r"(\d+)\s*[:：]\s*(\d+(?:\s*[-~]\s*\d+)?)", lambda m: f"{m.group(1)}장 {m.group(2).replace(' ', '')}절", s or "")
    return safe_name(s.replace("~", "-"))


def name_date(d: str | None) -> str:
    """'2026-12-13' → '2026.12.13' (교회 라디오 스튜디오 올리기 페이지가 읽는 모양)."""
    if not d:
        return ""
    m = re.match(r"(20\d\d)\D?(\d{1,2})\D?(\d{1,2})", d.strip())
    return f"{m.group(1)}.{int(m.group(2)):02d}.{int(m.group(3)):02d}" if m else safe_name(d)


def file_names(segs: list[Segment], date: str = "", sermon_title: str = "", scripture: str = "") -> list[str]:
    """찬양: '[찬양]_제목_날짜.mp3'   설교: '[설교]_제목_본문_날짜.mp3' (빈 칸은 뺀다).
    같은 이름이 또 나오면 (결단 찬양으로 다시 부른 곡) 제목 뒤에 ' 2'."""
    d = name_date(date)
    out, seen = [], {}
    for s in segs:
        if s.kind == "sermon":
            parts = ["[설교]", safe_name(sermon_title) or "설교", scripture_name(scripture), d]
        else:
            parts = ["[찬양]", safe_name(s.title) or "찬양", d]
        name = "_".join(p for p in parts if p)
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            parts[1] = f"{parts[1]} {seen[name]}"
            name = "_".join(p for p in parts if p)
        out.append(name + ".mp3")
    return out


def export(media: str, segs: list[Segment], out_dir: str, album: str = "", bitrate: str = "192k",
           progress=None, date: str = "", sermon_title: str = "", scripture: str = "") -> list[str]:
    """음량을 고르게(-16 LUFS) 맞추고 앞뒤 0.5초 페이드."""
    os.makedirs(out_dir, exist_ok=True)
    todo = [s for s in segs if s.export and s.length > 1]
    names = file_names(todo, date, sermon_title, scripture)
    done = []
    for k, (s, name) in enumerate(zip(todo, names)):
        out = os.path.join(out_dir, name)
        d = s.length
        fade = min(0.5, d / 4)
        tail = (f"loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:d={fade:.2f},"
                f"afade=t=out:st={max(0, d - fade):.2f}:d={fade:.2f}")
        rs = s.ranges()
        inputs: list[str] = []
        for a, b in rs:                                  # 조각마다 같은 파일을 그 위치에서 연다 (빠른 찾기)
            inputs += ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", media]
        if len(rs) == 1:
            filt = ["-af", tail]
        else:                                            # 잘라 낸 곳 없이 이어 붙이기 
            chain = "".join(f"[{k}:a:0]" for k in range(len(rs)))
            filt = ["-filter_complex", f"{chain}concat=n={len(rs)}:v=0:a=1,asetpts=N/SR/TB[c];[c]{tail},aresample=44100,asetpts=N/SR/TB[o]", "-map", "[o]"]
        cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *inputs, "-vn",
               *filt, "-ar", "44100", "-ac", "2" if s.kind == "song" else "1",
               "-c:a", "libmp3lame", "-b:a", bitrate if s.kind == "song" else "128k",
               "-metadata", f"title={sermon_title or s.title if s.kind == 'sermon' else s.title}", "-metadata", f"album={album}",
               "-metadata", f"track={k + 1}", out]
        subprocess.run(cmd, check=True)
        done.append(out)
        if progress:
            progress((k + 1) / len(todo), name)
    write_table(segs, os.path.join(out_dir, "시간표.txt"), album)
    return done


def tc(x: float) -> str:
    x = int(round(x))
    h, r = divmod(x, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_tc(s: str) -> float:
    """'1:02:03', '62:03', '3723' → 초."""
    s = s.strip().replace("：", ":")
    parts = [float(p) for p in s.split(":") if p != ""]
    v = 0.0
    for p in parts:
        v = v * 60 + p
    return v


def write_table(segs: list[Segment], path: str, title: str = ""):
    lines = [title, ""] if title else []
    for s in segs:
        if s.length <= 0:
            lines.append(f"(못 찾음)        {s.title}")
            continue
        lines.append(f"{tc(s.start):>8} ~ {tc(s.end):>8}  {s.title}" + (f"   [{s.note}]" if s.note else ""))
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
