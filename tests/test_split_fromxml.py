"""WorshipSplit: 파이널 컷에서 나눈 XML → 구간 (클립 이름 / 마커 / 연결된 클립)."""
from worship_split import fromxml as X

N = "2026-03-15 10-50-00"


def F(s):
    return f"{int(round(s * 30000 / 1001)) * 1001}/30000s"


def doc(body, asset_start=0, dur=4632):
    return (f'<?xml version="1.0" encoding="UTF-8"?><fcpxml version="1.11"><resources>'
            f'<format id="r1" frameDuration="1001/30000s"/>'
            f'<asset id="r2" name="{N}" start="{F(asset_start)}" duration="{F(dur)}" hasAudio="1" format="r1">'
            f'<media-rep kind="original-media" src="file:///Movies/{N}.mp4"/></asset></resources>'
            f'<library><event name="e"><project name="p"><sequence format="r1"><spine>{body}</spine>'
            f'</sequence></project></event></library></fcpxml>')


def ac(off, src, dur, name=N, inner="", AS=0, lane=""):
    return (f'<asset-clip ref="r2"{lane} offset="{F(off)}" name="{name}" start="{F(src + AS)}" '
            f'duration="{F(dur)}" format="r1">{inner}</asset-clip>')


def mk(t, v, AS=0):
    return f'<marker start="{F(t + AS)}" duration="1001/30000s" value="{v}"/>'


def rng(seg):
    return [(round(a), round(b)) for a, b in seg.ranges()]


def test_clip_names(tmp_path):
    cuts = [(0, 366, None), (366, 600, "곡1"), (620, 780, "곡1"), (780, 805, None), (805, 1047, "곡2"),
            (1765, 4231, "설교"), (4231, 4300, None)]
    body, off = "", 0
    for a, b, n in cuts:
        body += ac(off, a, b - a, n or N); off += b - a
    p = tmp_path / "a.fcpxml"; p.write_text(doc(body), encoding="utf-8")
    segs = X.read(str(p)).segments
    assert [(s.kind, s.title) for s in segs] == [("song", "곡1"), ("song", "곡2"), ("sermon", "설교")]
    assert rng(segs[0]) == [(366, 600), (620, 780)]
    assert rng(segs[2]) == [(1765, 4231)]


def test_markers_with_timecode_start(tmp_path):
    AS = 3600
    m = "".join(mk(t, v, AS) for t, v in [(366, "곡1"), (780, "끝"), (805, "곡2"), (1047, "곡3"), (1359, "끝"),
                                          (1765, "설교 시작"), (4231, "설교 끝"), (4231, "곡1"), (4452, "끝")])
    p = tmp_path / "b.fcpxml"; p.write_text(doc(ac(0, 0, 4632, N, m, AS), AS), encoding="utf-8")
    segs = X.read(str(p)).segments
    assert [(s.title, rng(s)) for s in segs] == [
        ("곡1", [(366, 780)]), ("곡2", [(805, 1047)]), ("곡3", [(1047, 1359)]),
        ("설교", [(1765, 4231)]), ("곡1", [(4231, 4452)])]


def test_connected_clips_sermon_across_cut(tmp_path):
    g = (f'<gap name="갭" offset="0s" start="3600s" duration="{F(3000)}">'
         + ac(3600, 1765, 1000, inner=mk(1765, "설교 시작"), lane=' lane="1"')
         + ac(4600, 2865, 1366, inner=mk(4231, "설교 끝"), lane=' lane="1"') + '</gap>')
    p = tmp_path / "c.fcpxml"; p.write_text(doc(g), encoding="utf-8")
    segs = X.read(str(p)).segments
    assert len(segs) == 1 and segs[0].kind == "sermon"
    assert rng(segs[0]) == [(1765, 2765), (2865, 4231)]


def title(off, text):
    return (f'<title ref="r3" lane="1" offset="{F(off)}" name="{text} - 사용자 설정" start="3600s" duration="28s">'
            f'<text><text-style ref="ts">{text}</text-style></text></title>')


def test_title_clips_on_blade_cuts(tmp_path):
    """사용자 실제 방식(12/13): 블레이드 컷 + 조각 위 타이틀. 기본 마커('1 마커')는 무시."""
    cuts = [(0, 339, None, '<marker start="339s" duration="1001/30000s" value="1 마커"/>'),
            (339, 595, "곡1", ""), (595, 868, "곡2", ""), (868, 938, None, ""), (938, 1210, "곡3", ""),
            (1210, 2195, None, ""), (2195, 4245, "설교시작", ""), (4245, 4522, "설교끝", "")]
    body = ""
    for a, b, name, extra in cuts:
        inner = extra + (title(a + (1.5 if name == "설교시작" else 0), name) if name else "")
        body += ac(a, a, b - a, N, inner)
    p = tmp_path / "t.fcpxml"
    p.write_text(doc(body.replace("<resources>", "<resources>"), dur=4522).replace(
        "</resources>", '<effect id="r3" name="사용자 설정"/></resources>'), encoding="utf-8")
    segs = X.read(str(p)).segments
    assert [(s.title, rng(s)) for s in segs] == [
        ("곡1", [(339, 595)]), ("곡2", [(595, 868)]), ("곡3", [(938, 1210)]), ("설교", [(2195, 4245)])]
