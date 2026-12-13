"""파이널 컷에서 직접 나눈 XML(.fcpxmld / .fcpxml) → 찬양·설교 구간.

자동 찾기 대신, 사용자가 파이널 컷 타임라인에 표시한 그대로 나눈다. 타임라인이 정답이다.

표시 방법 (섞어 써도 됨)
T) 타이틀 (사용자가 실제로 쓰는 방법, 2026-12-13): 블레이드로 자른 조각 위에 곡 제목 글자의 타이틀을 올린다.
   그 조각 = 그 곡. '설교시작' 타이틀이 있는 조각부터 '설교끝' 타이틀이 있는 조각 앞까지 = 설교.
   제목이 없는 조각(멘트·광고·기도)은 저장하지 않는다. 조각 시작 3초 안에 놓인 타이틀은 컷 자리로 맞춘다.
A) 클립 이름: 실황 클립을 블레이드(⌘B)로 자르고, 곡 구간 클립 이름을 곡 제목으로, 설교 클립 이름을 '설교'로 바꾼다.
   이름을 바꾸지 않은 클립(파일 이름 그대로)은 저장하지 않는다. 이어진 클립 이름이 같으면 한 파일로 붙인다
   (곡 중간 멘트를 잘라 낸 경우).
B) 마커(M): 곡 시작 자리에 곡 제목 마커 → 다음 마커나 클립 끝(컷)까지.
   '설교 시작' 마커 ~ '설교 끝' 마커 → 그 사이 타임라인 전부 (중간에 잘라 낸 곳은 빼고 이어 붙임).
   '끝' 마커 → 앞 구간을 거기서 끝냄.

시간은 실황 원본 파일 안의 시간으로 바꾼다: 클립의 start(원본 안 위치) - asset의 start.
"""
from __future__ import annotations

import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

from worship_edit.fcpxml import _t, info_path

from .identify import Segment

CLIP_TAGS = {"asset-clip", "clip", "sync-clip"}
MARKER_TAGS = {"marker", "chapter-marker"}
SNAP = Fraction(3)        # 조각 시작 3초 안에 놓인 제목·마커는 그 컷 자리로 본다


@dataclass
class Piece:
    """타임라인 위 실황 클립 한 조각."""
    tl0: Fraction           # 타임라인 시작
    tl1: Fraction
    src0: Fraction          # 원본 파일 안 시작 (초)
    asset: str
    name: str               # 타임라인의 클립 이름
    asset_name: str
    markers: list[tuple[Fraction, str]] = field(default_factory=list)   # (타임라인 시간, 이름)

    def src(self, tl: Fraction) -> float:
        return float(self.src0 + (tl - self.tl0))

    @property
    def renamed(self) -> bool:
        n = _plain(self.name)
        return bool(n) and n not in (_plain(self.asset_name), _plain(os.path.splitext(self.asset_name)[0]))


def _plain(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def is_default_marker(v: str) -> bool:
    """파이널 컷이 붙이는 기본 마커 이름('마커 1', '1 마커', 'Marker 1')은 표시가 아님."""
    return bool(re.fullmatch(r"\s*\d*\s*(마커|marker|Marker|챕터|chapter|Chapter)\s*\d*\s*", v or ""))


def title_text(el) -> str:
    """타이틀 글자. 없으면 이름에서 ' - 사용자 설정' 같은 효과 이름을 뗀 것."""
    t = " ".join("".join(x.itertext()).strip() for x in el.iter("text")).strip()
    if not t:
        t = re.sub(r"\s+-\s+[^-]+$", "", el.get("name", "")).strip()
    return re.sub(r"\s+", " ", t)


def is_sermon_start(v: str) -> bool:
    p = _plain(v)
    return "설교" in p and any(k in p for k in ("시작", "start", "Start", "IN", "in")) or p == "설교"


def is_sermon_end(v: str) -> bool:
    p = _plain(v)
    return "설교" in p and any(k in p for k in ("끝", "종료", "end", "End", "OUT", "out"))


def is_end(v: str) -> bool:
    return _plain(v) in ("끝", "end", "End", "END", "종료", "컷", "OUT", "out")


@dataclass
class Assets:
    names: dict[str, str]     # id → 이름
    paths: dict[str, str]     # id → 원본 파일 경로
    starts: dict[str, Fraction]


def _assets(root) -> Assets:
    names, paths, starts = {}, {}, {}
    for a in root.iter("asset"):
        i = a.get("id")
        names[i] = a.get("name", "")
        starts[i] = _t(a.get("start", "0s"))
        src = a.get("src")
        mr = a.find("media-rep")
        if mr is not None and mr.get("src"):
            src = mr.get("src")
        if src:
            p = urllib.parse.unquote(urllib.parse.urlparse(src).path)
            paths[i] = p
    return Assets(names, paths, starts)


def _media_ref(el) -> tuple[str | None, Fraction, Fraction]:
    """클립 요소 → (asset id, 안쪽 offset, 안쪽 start). clip/sync-clip은 안에 든 video/audio/asset-clip을 따라간다."""
    if el.tag == "asset-clip":
        return el.get("ref"), _t(el.get("start", "0s")), _t(el.get("start", "0s"))
    for ch in el:
        if ch.tag in ("video", "audio", "asset-clip") and ch.get("ref"):
            return ch.get("ref"), _t(ch.get("offset", "0s")), _t(ch.get("start", "0s"))
        if ch.tag == "spine":
            for c2 in ch:
                if c2.tag in ("video", "audio", "asset-clip") and c2.get("ref"):
                    return c2.get("ref"), _t(c2.get("offset", "0s")), _t(c2.get("start", "0s"))
    return None, Fraction(0), Fraction(0)


def _walk(container, parent_tl: Fraction, parent_start: Fraction, assets: Assets, out: list[Piece]):
    """container 안의 클립들 (기본 스토리라인 + 연결된 클립)."""
    for el in container:
        if el.tag not in CLIP_TAGS | {"gap", "spine", "ref-clip", "mc-clip"}:
            continue
        off = _t(el.get("offset", "0s"))
        start = _t(el.get("start", "0s"))
        dur = _t(el.get("duration", "0s"))
        tl0 = parent_tl + (off - parent_start)
        if el.tag == "spine":                     # 보조 스토리라인
            _walk(el, tl0, start, assets, out)
            continue
        if el.tag == "mc-clip":
            raise ValueError("멀티캠 클립이 들어 있어요. 실황 녹화본 파일 자체를 타임라인에 올려서 나눈 XML을 넣어 주세요.")
        if el.tag in CLIP_TAGS:
            ref, ioff, istart = _media_ref(el)
            if ref and ref in assets.names:
                # 이 클립의 시간 t(클립 안 시간)는 원본의 istart + (t - ioff)
                src0 = istart + (start - ioff) if el.tag != "asset-clip" else start
                src0 -= assets.starts.get(ref, Fraction(0))
                p = Piece(tl0, tl0 + dur, src0, ref, el.get("name", ""), assets.names[ref])
                for m in el.iter():
                    if m.tag in MARKER_TAGS and m.get("value") is not None and not is_default_marker(m.get("value", "")):
                        mt = tl0 + (_t(m.get("start", "0s")) - start)
                        if tl0 - Fraction(1, 100) <= mt <= tl0 + dur:
                            p.markers.append((mt, m.get("value", "").strip()))
                # 클립 위에 연결한 타이틀(곡 제목·'설교시작'·'설교끝' 글자)도 표시로 본다
                for ch in el:
                    if ch.tag == "title":
                        v = title_text(ch)
                        if v:
                            mt = tl0 + (_t(ch.get("offset", "0s")) - start)
                            p.markers.append((max(tl0, min(tl0 + dur, mt)), v))
                out.append(p)
        # 이 요소에 연결된 클립 (lane), gap 위 마커도 포함
        _walk(el, tl0, start, assets, out)
        if el.tag == "gap":
            for m in el:
                if m.tag in MARKER_TAGS:
                    mt = tl0 + (_t(m.get("start", "0s")) - start)
                    out.append(Piece(mt, mt, Fraction(0), "", "", "", [(mt, m.get("value", "").strip())]))


@dataclass
class Plan:
    segments: list[Segment]
    media: str | None            # XML이 가리키는 실황 원본 경로 (있으면)
    media_name: str
    project: str


def read(path: str, media_hint: str | None = None) -> Plan:
    p = info_path(path)
    root = ET.parse(p).getroot()
    assets = _assets(root)
    seq = root.find(".//sequence")
    if seq is None:
        raise ValueError("XML에 프로젝트(sequence)가 없어요. 파이널 컷에서 프로젝트를 고른 뒤 파일 → XML 내보내기로 내보내 주세요.")
    proj = root.find(".//project")
    pname = proj.get("name", "") if proj is not None else ""
    spine = seq.find("spine")
    pieces: list[Piece] = []
    _walk(spine, Fraction(0), Fraction(0), assets, pieces)
    loose_markers = [m for pc in pieces if not pc.asset for m in pc.markers]
    pieces = [pc for pc in pieces if pc.asset]
    if not pieces:
        raise ValueError("타임라인에서 실황 클립을 찾지 못했어요.")

    # 실황 원본: 넣어 준 파일과 이름이 같은 asset, 아니면 타임라인에서 가장 길게 쓰인 asset
    main = None
    if media_hint:
        base = os.path.splitext(os.path.basename(media_hint))[0]
        for a, n in assets.names.items():
            if _plain(os.path.splitext(n)[0]) == _plain(base) or \
                    _plain(os.path.splitext(os.path.basename(assets.paths.get(a, "")))[0]) == _plain(base):
                main = a
    if main is None:
        tot: dict[str, Fraction] = {}
        for pc in pieces:
            tot[pc.asset] = tot.get(pc.asset, Fraction(0)) + (pc.tl1 - pc.tl0)
        main = max(tot, key=tot.get)
    pieces = sorted([pc for pc in pieces if pc.asset == main], key=lambda x: x.tl0)
    for m in loose_markers:                   # gap에 찍힌 마커는 그 시간에 걸친 조각에
        for pc in pieces:
            if pc.tl0 <= m[0] < pc.tl1:
                pc.markers.append(m)
    segs = plan_segments(pieces)
    return Plan(segs, assets.paths.get(main), assets.names.get(main, ""), pname)


def _add(segs: list[Segment], title: str, kind: str, a: float, b: float, merge: bool = True):
    if b - a < 0.05:
        return
    last = segs[-1] if segs else None
    if merge and last and last.title == title and last.kind == kind:
        # 같은 이름이 이어짐 → 한 파일 (사이를 잘라 냈으면 조각으로)
        if abs(last.parts[-1][1] - a) < 0.05:
            last.parts[-1] = (last.parts[-1][0], b)
        else:
            last.parts.append((a, b))
        last.end = b
        return
    segs.append(Segment(kind, title, a, b, parts=[(a, b)]))


def plan_segments(pieces: list[Piece]) -> list[Segment]:
    """타임라인 순서대로 훑으며 구간을 만든다."""
    segs: list[Segment] = []
    sermon = False                # '설교 시작' 마커 뒤 ~ '설교 끝' 마커 전
    for pc in pieces:
        cur = None                # 이 조각 안 현재 구간 이름
        if pc.renamed:
            cur = pc.name.strip()
        # 같은 자리에 마커가 둘이면 '끝' 종류를 먼저 (설교 끝 → 결단 찬양 시작)
        pc.markers = [(pc.tl0 if mt - pc.tl0 <= SNAP else mt, v) for mt, v in pc.markers]
        events = sorted(pc.markers, key=lambda m: (m[0], 0 if (is_sermon_end(m[1]) or is_end(m[1])) else 1))
        t = pc.tl0
        for mt, v in events:
            mt = max(pc.tl0, min(pc.tl1, mt))
            if sermon:
                title, kind = "설교", "sermon"
            elif cur:
                title, kind = cur, ("sermon" if "설교" in cur else "song")
            else:
                title = None
            if title:
                _add(segs, title, kind, pc.src(t), pc.src(mt))
            t = mt
            if is_sermon_start(v):
                sermon = True; cur = None
            elif is_sermon_end(v):
                sermon = False; cur = None
            elif is_end(v):
                cur = None
            else:
                cur = v                   # 같은 제목이 바로 이어지면 _add가 한 파일로 붙인다
        if sermon:
            _add(segs, "설교", "sermon", pc.src(t), pc.src(pc.tl1))
        elif cur:
            _add(segs, cur, "sermon" if "설교" in cur else "song", pc.src(t), pc.src(pc.tl1))
        # 조각이 끝나면(컷) 마커로 시작한 이름은 끝난다 — 설교 시작~끝 사이만 컷을 넘어 이어짐
    for s in segs:
        s.export = True
        if s.kind == "sermon":
            s.title = "설교"
        if len(s.parts) > 1:
            s.note = f"{len(s.parts)}조각을 이어 붙임"
    return segs
