"""찬양 곡 구간과 설교 구간 찾기.

1) 실황 하단 가사 슬라이드(OCR) 중 음악이 나오는 동안 뜬 것만 쓴다 (설교 중 성경 구절 자막은 빠짐).
2) 가사 보관함에 가사가 있는 곡은 슬라이드 글자로 곡 이름을 붙인다.
3) 슬라이드를 곡 묶음으로 나눈다: 20초 넘게 비고 앞 곡 가사가 다시 나오지 않으면 새 곡.
4) setlist 순서에 맞춰 묶음을 곡에 배정한다 (가사 일치 > 순서). 남는 큰 묶음은 '목록에 없는 찬양'.
5) 곡 앞뒤는 음악이 이어지는 데까지 넓힌다 (앞 45초, 뒤 30초까지).
6) 설교 = 곡이 아닌 곳에서 가장 길게 이어지는 말 구간 (8분 이상).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from worship_edit.slides import Slide, similar

from .audio import MUSIC, SPEECH, regions

GAP = 20.0           # 이보다 오래 슬라이드가 비면 새 곡 후보
LEAD_MAX = 45        # 첫 슬라이드 앞으로 음악을 따라 넓힐 최대 초 (전주)
TAIL_MAX = 30        # 마지막 슬라이드 뒤로 넓힐 최대 초 (후주)
MIN_SERMON = 8 * 60


@dataclass
class SetItem:
    title: str
    lines: list[str] = field(default_factory=list)     # 가사 보관함 가사 (없으면 빈 목록)


@dataclass
class Segment:
    kind: str            # "song" | "sermon"
    title: str
    start: float
    end: float
    note: str = ""
    export: bool = True
    first_line: str = ""

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self):
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d):
        return Segment(**d)


# ── 슬라이드 정리 ────────────────────────────────────────────────
def music_slides(slides: list[Slide], lab) -> list[Slide]:
    """음악이 나오는 동안(앞뒤 10초 여유) 뜬 슬라이드만."""
    n = len(lab)
    mus = np.array([v == MUSIC for v in lab], bool)
    near = mus.copy()
    for k in range(1, 11):
        near[:-k] |= mus[k:]
        near[k:] |= mus[:-k]
    out = []
    for s in slides:
        a, b = int(s.start), min(n, int(np.ceil(s.end)))
        if b - a < 1 or not s.lines:
            continue
        if near[a:b].mean() >= 0.5:
            out.append(s)
    return out


def label_slides(slides: list[Slide], items: list[SetItem], thr: float = 0.6) -> list[int | None]:
    """슬라이드마다 가장 닮은 setlist 곡 번호 (가사가 있는 곡만, 확실할 때만)."""
    out = []
    for s in slides:
        best, best_i, second = 0.0, None, 0.0
        for i, it in enumerate(items):
            if not it.lines:
                continue
            sc = max((max((similar(l, x) for x in it.lines), default=0) for l in s.lines), default=0)
            if sc > best:
                second, best, best_i = best, sc, i
            elif sc > second:
                second = sc
        out.append(best_i if best >= thr and best - second >= 0.08 else None)
    return out


@dataclass
class Group:
    slides: list[Slide]
    labels: list[int | None]
    music_only: bool = False      # 슬라이드 없이 음악만 있는 구간

    @property
    def start(self):
        return self.slides[0].start

    @property
    def end(self):
        return self.slides[-1].end

    @property
    def dur(self):
        return self.end - self.start

    def label(self) -> int | None:
        ls = [l for l in self.labels if l is not None]
        if len(ls) < 2 or len(ls) < 0.2 * len(self.labels):
            return None
        from collections import Counter
        v, c = Counter(ls).most_common(1)[0]
        return v if c >= 0.6 * len(ls) else None

    def texts(self):
        return [" ".join(s.lines) for s in self.slides]


def _repeats(s: Slide, g: Group, thr: float = 0.8) -> bool:
    t = " ".join(s.lines)
    return any(similar(t, x) >= thr for x in g.texts())


def group_slides(slides: list[Slide], labels, lab) -> list[Group]:
    groups: list[Group] = []
    for s, l in zip(slides, labels):
        if groups:
            g = groups[-1]
            gap = s.start - g.end
            between = [v for v in lab[int(g.end):int(s.start)]]
            quiet = sum(1 for v in between if v != MUSIC)
            gl = g.label()
            new = False
            if l is not None and gl is not None and l != gl:
                new = True                                   # 가사가 다른 곡
            elif gap > GAP and not _repeats(s, g):
                new = True                                   # 오래 비었고 앞 곡 가사가 아님
            elif quiet >= 12 and not _repeats(s, g):
                new = True                                   # 사이에 멘트·기도
            if not new:
                g.slides.append(s); g.labels.append(l)
                continue
        groups.append(Group([s], [l]))
    # 짧은 묶음(30초 미만)이 바로 앞 묶음 가사를 되풀이하면 합친다
    out: list[Group] = []
    for g in groups:
        if out and g.dur < 30 and any(_repeats(s, out[-1]) for s in g.slides):
            out[-1].slides += g.slides; out[-1].labels += g.labels
        else:
            out.append(g)
    return out


def music_only_groups(lab, groups: list[Group], min_len: int = 60) -> list[Group]:
    """슬라이드가 하나도 없는 긴 음악 구간 (자막을 안 띄운 곡 후보)."""
    covered = np.zeros(len(lab), bool)
    for g in groups:
        covered[max(0, int(g.start) - 30):int(g.end) + 30] = True
    out = []
    for a, b in regions(lab, MUSIC, bridge=5):
        free = ~covered[a:b]
        if free.sum() >= min_len and free.mean() > 0.8:
            out.append(Group([Slide(float(a), float(b), [])], [None], music_only=True))
    return out


# ── setlist 배정 (순서 유지 DP) ───────────────────────────────────
def assign(items: list[SetItem], groups: list[Group], ids: list[int] | None = None) -> list[tuple[int, int] | None]:
    """곡 i → 묶음 [j0, j1) (순서대로, 묶음은 건너뛸 수 있음). 못 찾으면 None.
    ids: items가 setlist에서 몇 번째 곡인지 (묶음 라벨은 setlist 번호)."""
    N, G = len(items), len(groups)
    ids = ids if ids is not None else list(range(N))
    labs = [g.label() for g in groups]

    def take(i, j0, j1):
        sc = 1.0
        for j in range(j0, j1):
            if labs[j] == ids[i]:
                sc += 3
            elif labs[j] is not None:
                sc -= 4
            if groups[j].music_only:
                sc -= 0.6
        for j in range(j0 + 1, j1):                # 여러 묶음을 한 곡으로 합치면 감점 (가사 일치면 상쇄)
            sc -= 3.0
            if groups[j].start - groups[j - 1].end > 90:
                return -1e6                        # 설교·순서를 사이에 둔 묶음은 한 곡이 아님
        return sc

    def skip(j):
        g = groups[j]
        if labs[j] is not None:
            return -3.0
        return -0.2 if g.music_only else -0.5 - min(2.0, g.dur / 150)

    NEG = -1e9
    best = np.full((N + 1, G + 1), NEG)
    back: dict = {}
    best[0][0] = 0
    for j in range(1, G + 1):
        best[0][j] = best[0][j - 1] + skip(j - 1); back[(0, j)] = ("skip",)
    for i in range(1, N + 1):
        best[i][0] = best[i - 1][0] - 2.0; back[(i, 0)] = ("none",)
        for j in range(1, G + 1):
            cands = [(best[i][j - 1] + skip(j - 1), ("skip",)), (best[i - 1][j] - 2.0, ("none",))]
            for j0 in range(max(0, j - 4), j):
                cands.append((best[i - 1][j0] + take(i - 1, j0, j), ("take", j0)))
            best[i][j], back[(i, j)] = max(cands, key=lambda c: c[0])
    res: list = [None] * N
    i, j = N, G
    while i > 0 or j > 0:
        b = back[(i, j)]
        if b[0] == "skip":
            j -= 1
        elif b[0] == "none":
            i -= 1
        else:
            res[i - 1] = (b[1], j); i, j = i - 1, b[1]
    return res


def label_order(items: list[SetItem], groups: list[Group]) -> list[int]:
    """가사로 확실히 찾은 곡은 실제로 부른 순서로, 나머지는 setlist에서 바로 앞 곡 뒤에 둔다."""
    first = {}
    for j, g in enumerate(groups):
        lb = g.label()
        if lb is not None and lb not in first:
            first[lb] = j
    anchored = sorted(first, key=lambda i: first[i])
    # 고정 안 된 곡은, setlist에서 그 곡보다 앞에 있는 고정 곡 중 실제로 가장 늦게 부른 곡 바로 뒤에
    after: dict = {}
    for i in range(len(items)):
        if i in first:
            continue
        before = [k for k in range(i) if k in first]
        key = max(before, key=lambda k: first[k]) if before else None
        after.setdefault(key, []).append(i)
    order: list[int] = list(after.get(None, []))
    for i in anchored:
        order.append(i)
        order += after.get(i, [])
    return order


# ── 경계 다듬기 ──────────────────────────────────────────────────
def _expand(lab, a: float, b: float, lo: float, hi: float) -> tuple[float, float]:
    n = len(lab)
    s = int(a)
    k = 0
    while s - 1 >= max(lo, 0) and k < LEAD_MAX and lab[s - 1] == MUSIC:
        s -= 1; k += 1
    e = int(np.ceil(b))
    k = 0
    while e < min(hi, n) and k < TAIL_MAX and lab[e] == MUSIC:
        e += 1; k += 1
    return float(s), float(e)


def _quietest(db, a: float, b: float) -> float:
    a, b = int(a), int(b)
    if b - a < 2:
        return float((a + b) / 2)
    w = np.convolve(db[a:b], np.ones(3) / 3, "same")
    return float(a + int(np.argmin(w)))


def find_segments(lab, db, slides: list[Slide], items: list[SetItem]) -> list[Segment]:
    sl = music_slides(slides, lab)
    labels = label_slides(sl, items) if items else [None] * len(sl)
    groups = group_slides(sl, labels, lab)
    groups = sorted(groups + music_only_groups(lab, groups), key=lambda g: g.start)

    songs: list[tuple[str, list[Group], str]] = []          # (제목, 묶음들, 메모)
    used = set()
    if items:
        order = label_order(items, groups)
        res_o = assign([items[i] for i in order], groups, order)
        res = [None] * len(items)
        for k, i in enumerate(order):
            res[i] = res_o[k]
        for i, (it, r) in enumerate(zip(items, res)):
            if r is None:
                songs.append((it.title, [], "찾지 못함 — 시간을 직접 넣어 주세요"))
                continue
            gs = groups[r[0]:r[1]]
            used.update(range(r[0], r[1]))
            note = ""
            if all(g.music_only for g in gs):
                note = "자막 없이 음악으로만 찾음 — 확인 필요"
            elif it.lines and not any(g.label() == i for g in gs):
                note = "가사가 맞지 않음 — 확인 필요"
            songs.append((it.title, gs, note))
    for j, g in enumerate(groups):                            # 목록에 없는 큰 찬양 묶음
        if j in used or g.music_only or g.dur < 75 or len(g.slides) < 4:
            continue
        lb = g.label()
        if lb is not None:                                    # 앞에서 부른 곡을 다시 부름 (결단·파송 찬양)
            songs.append((f"{items[lb].title} (다시)", [g], "setlist에 한 번만 있는 곡을 다시 부름"))
        else:
            songs.append(("", [g], "setlist에 없는 찬양"))

    # 시간순으로 놓고 앞뒤 넓히기
    found = sorted([s for s in songs if s[1]], key=lambda s: s[1][0].start)
    segs: list[Segment] = []
    for k, (title, gs, note) in enumerate(found):
        a, b = gs[0].start, gs[-1].end
        lo = found[k - 1][1][-1].end if k > 0 else 0
        hi = found[k + 1][1][0].start if k + 1 < len(found) else len(lab)
        s, e = _expand(lab, a, b, lo, hi)
        first = next((g.slides[0].lines[0] for g in gs if g.slides[0].lines), "")
        segs.append(Segment("song", title or (first[:20] if first else "찬양"), s, e, note,
                            export=True, first_line=first))
    # 이웃 곡이 맞닿으면 사이에서 가장 조용한 곳에서 자른다
    for k in range(1, len(segs)):
        p, q = segs[k - 1], segs[k]
        if q.start <= p.end:
            last_p = found[k - 1][1][-1].end
            first_q = found[k][1][0].start
            cut = _quietest(db, min(last_p, first_q), max(last_p, first_q))
            p.end, q.start = cut, cut
    # 1초 여유 (페이드용)
    n = float(len(lab))
    for k, s in enumerate(segs):
        lo = segs[k - 1].end if k else 0.0
        hi = segs[k + 1].start if k + 1 < len(segs) else n
        s.start = max(lo, s.start - 1.0)
        s.end = min(hi, s.end + 1.0)

    missing = [Segment("song", t, 0.0, 0.0, note, export=False) for t, gs, note in songs if not gs]
    sermon = find_sermon(lab, segs)
    out = segs + ([sermon] if sermon else [])
    out.sort(key=lambda s: s.start)
    # setlist 순서 번호: 못 찾은 곡은 setlist 자리에 끼워 넣는다
    if missing and items:
        order = [it.title for it in items]
        for m in missing:
            i = order.index(m.title)
            after = [s for s in out if s.kind == "song" and s.title in order[:i]]
            pos = out.index(after[-1]) + 1 if after else 0
            out.insert(pos, m)
    return out


def find_sermon(lab, songs: list[Segment]) -> Segment | None:
    n = len(lab)
    sp = np.array([v == SPEECH for v in lab], bool)
    for s in songs:
        sp[int(s.start):int(np.ceil(s.end))] = False
    # 말 구간을 25초 이하 끊김(조용함·짧은 음악)은 이어서 본다
    runs, a = [], None
    gap = 0
    for i in range(n + 1):
        on = i < n and sp[i]
        if on:
            if a is None:
                a = i
            gap = 0
            last = i
        elif a is not None:
            gap += 1
            if gap > 25 or i == n:
                runs.append((a, last + 1)); a = None; gap = 0
    if a is not None:
        runs.append((a, last + 1))
    if not runs:
        return None
    a, b = max(runs, key=lambda r: r[1] - r[0])
    if b - a < MIN_SERMON:
        return None
    return Segment("sermon", "설교", float(a), float(b))
