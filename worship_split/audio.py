"""예배 전체 오디오를 1초 단위로 '음악 / 말 / 조용함'으로 나눈다.

판단 기준 (2026-03-15 실황으로 맞춤):
- 안정도(stab): 2초 동안 스펙트럼 중앙값 합 / 평균 합. 음악(반주·노래)은 같은 음이 이어져 0.55 이상,
  말(설교·광고)은 음절마다 끊겨 0.4 아래로 떨어진다.
- 조용함: 음량이 말소리 대표 음량보다 18dB 넘게 작으면 (예배 전 대기, 순서 사이).
- 9초 중앙값으로 다듬고, 짧은 조각은 이웃에 붙인다.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

import numpy as np

SR = 16000
HOP = 320            # 20ms
PER_SEC = SR // HOP  # 50


def load(path: str) -> np.ndarray:
    """영상·오디오 파일 → 16kHz 모노 float32."""
    from worship_edit.media import ffmpeg_exe
    raw = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", path, "-vn",
                          "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()


@dataclass
class Features:
    db: np.ndarray      # 초마다 음량(dB)
    stab: np.ndarray    # 초마다 스펙트럼 안정도
    lefr: np.ndarray    # 초마다 '조용한 20ms 조각' 비율 (말은 높다)

    def save(self, path: str):
        np.savez(path, db=self.db, stab=self.stab, lefr=self.lefr)

    @staticmethod
    def load(path: str) -> "Features":
        d = np.load(path)
        return Features(d["db"], d["stab"], d["lefr"])


def features(y: np.ndarray, progress=None) -> Features:
    n = len(y) // SR
    db = np.empty(n, np.float32)
    stab = np.empty(n, np.float32)
    lefr = np.empty(n, np.float32)
    # 20ms 에너지
    fr = y[: (len(y) // HOP) * HOP].reshape(-1, HOP)
    e = (fr.astype(np.float64) ** 2).mean(1)
    win = np.hanning(1024).astype(np.float32)
    chunk = 120                                   # 2분씩 STFT (메모리 아끼기)
    for c0 in range(0, n, chunk):
        a = max(0, c0 - 1) * SR
        b = min(len(y), (c0 + chunk + 2) * SR)
        seg = y[a:b]
        nfr = 1 + max(0, (len(seg) - 1024)) // HOP
        idx = np.arange(nfr)[:, None] * HOP + np.arange(1024)[None, :]
        S = np.abs(np.fft.rfft(seg[idx] * win, axis=1)).T          # (주파수, 프레임)
        base = a // HOP
        for i in range(c0, min(n, c0 + chunk)):
            f0 = i * PER_SEC - base
            w = S[:, max(0, f0 - 25):max(0, f0 - 25) + 100]
            if w.shape[1] < 10:
                stab[i] = 0.0
            else:
                stab[i] = np.median(w, 1).sum() / (w.mean(1).sum() + 1e-9)
        if progress:
            progress(min(1.0, (c0 + chunk) / max(1, n)))
    for i in range(n):
        s = y[i * SR:(i + 1) * SR]
        db[i] = 20 * np.log10(np.sqrt(np.mean(s.astype(np.float64) ** 2)) + 1e-6)
        w = e[max(0, i * PER_SEC - PER_SEC):i * PER_SEC + 2 * PER_SEC]
        lefr[i] = np.mean(w < 0.5 * w.mean()) if len(w) else 1.0
    return Features(db, stab, lefr)


MUSIC, SPEECH, SILENCE = "music", "speech", "silence"


def _median(x: np.ndarray, k: int) -> np.ndarray:
    pad = k // 2
    xp = np.pad(x, pad, mode="edge")
    idx = np.arange(len(x))[:, None] + np.arange(k)[None, :]
    return np.median(xp[idx], axis=1)


def classify(f: Features) -> np.ndarray:
    """초마다 MUSIC / SPEECH / SILENCE."""
    n = len(f.db)
    if n == 0:
        return np.array([], dtype=object)
    stab = _median(f.stab, 9)
    db = _median(f.db, 5)
    lab = np.where(stab >= 0.45, MUSIC, SPEECH).astype(object)
    speechy = db[lab == SPEECH]
    ref = np.median(speechy) if len(speechy) > 30 else np.median(db)
    lab[db < ref - 18] = SILENCE
    # 15초보다 짧은 조각은 앞뒤 중 긴 쪽에 붙인다 (말 사이 짧은 효과음, 노래 중 짧은 멘트)
    for min_len in (5, 15):
        runs = _runs(lab)
        for k, (a, b, v) in enumerate(runs):
            if b - a >= min_len:
                continue
            prev = runs[k - 1] if k > 0 else None
            nxt = runs[k + 1] if k + 1 < len(runs) else None
            cand = [r for r in (prev, nxt) if r is not None]
            if cand:
                lab[a:b] = max(cand, key=lambda r: r[1] - r[0])[2]
    return lab


def _runs(lab) -> list[tuple[int, int, str]]:
    out, s = [], 0
    for i in range(1, len(lab) + 1):
        if i == len(lab) or lab[i] != lab[s]:
            out.append((s, i, lab[s]))
            s = i
    return out


def regions(lab, kind: str, bridge: int = 0) -> list[tuple[int, int]]:
    """kind 구간 목록. bridge초 이하로 끊긴 것은 하나로."""
    out: list[list[int]] = []
    for a, b, v in _runs(lab):
        if v != kind:
            continue
        if out and a - out[-1][1] <= bridge:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def cached_features(media: str, work: str, progress=None) -> tuple[Features, float]:
    """작업 폴더에 features.npz가 있으면 다시 쓴다. (특징, 길이초)"""
    p = os.path.join(work, "features.npz")
    if os.path.exists(p):
        f = Features.load(p)
        return f, float(len(f.db))
    y = load(media)
    f = features(y, progress)
    f.save(p)
    return f, len(y) / SR
