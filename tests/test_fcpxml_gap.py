"""파이널 컷 언어가 한국어면 기본 스토리라인 gap 이름이 '갭'으로 나온다."""
from worship_edit import fcpxml


def test_gap_any_language():
    for name in ("Gap", "갭"):
        s = f'<spine><gap name="{name}" offset="0s" start="107999892/30000s" duration="35183148/30000s">'
        g = fcpxml._GAP.search(s)
        assert g and g.group(1) == "107999892/30000s" and g.group(2) == "35183148/30000s"
