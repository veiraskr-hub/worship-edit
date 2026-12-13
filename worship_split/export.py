"""구간을 MP3로 저장."""
from __future__ import annotations

import os
import re
import subprocess

from worship_edit.media import ffmpeg_exe

from .identify import Segment


def safe_name(s: str) -> str:
    """파일 이름에 쓸 수 있는 글자만 (한글·영문·숫자·공백·. _ -)."""
    s = re.sub(r"[&+/]", " ", s)
    s = re.sub(r"[^0-9A-Za-z가-힣ㄱ-ㅎㅏ-ㅣ .\-_]", "", s)
    return re.sub(r"\s+", " ", s).strip(" .") or "구간"


def file_names(segs: list[Segment]) -> list[str]:
    """찬양은 '01 곡명.mp3' (예배 순서 번호), 설교는 '설교.mp3'."""
    out, k = [], 0
    for s in segs:
        if s.kind == "sermon":
            out.append("설교.mp3")
        else:
            k += 1
            out.append(f"{k:02d} {safe_name(s.title)}.mp3")
    return out


def export(media: str, segs: list[Segment], out_dir: str, album: str = "", bitrate: str = "192k",
           progress=None) -> list[str]:
    """음량을 고르게(-16 LUFS) 맞추고 앞뒤 0.5초 페이드."""
    os.makedirs(out_dir, exist_ok=True)
    todo = [s for s in segs if s.export and s.length > 1]
    names = file_names(todo)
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
               "-metadata", f"title={s.title}", "-metadata", f"album={album}",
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
