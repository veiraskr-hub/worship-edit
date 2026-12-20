"""파이널 컷 언어가 한국어면 기본 스토리라인 gap 이름이 '갭'으로 나온다."""
from worship_edit import fcpxml


def test_gap_any_language():
    for name in ("Gap", "갭"):
        s = f'<spine><gap name="{name}" offset="0s" start="107999892/30000s" duration="35183148/30000s">'
        g = fcpxml._GAP.search(s)
        assert g and g.group(1) == "107999892/30000s" and g.group(2) == "35183148/30000s"


def test_mc_clip_directly_on_spine(tmp_path):
    """멀티캠 클립을 타임라인에 바로 놓고 내보낸 경우(gap 없음)도 읽는다."""
    x = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14"><resources>
<media id="r2" name="m"><multicam format="r1">
<mc-angle name="CAM" angleID="A1"><asset-clip ref="a" offset="0s" name="CAM" duration="100s"/></mc-angle>
</multicam></media></resources>
<library><event name="e"><project name="p"><sequence format="r1" duration="90s">
                    <spine>
                        <mc-clip ref="r2" offset="0s" name="m" start="5s" duration="90s">
                            <mc-source angleID="A1" srcEnable="all"/>
                        </mc-clip>
                    </spine>
</sequence></project></event></library></fcpxml>
'''
    f = tmp_path / "Info.fcpxml"
    f.write_text(x, encoding="utf-8")
    p = fcpxml.load(str(f))
    assert p.gap_start == 108000000 and p.gap_duration == 90 * 30000
    assert p.clip_lane == ' lane="1"' and float(p.clip_start) == 5.0
    assert "<gap " in p.text and p.text.count("<mc-clip") == 1
