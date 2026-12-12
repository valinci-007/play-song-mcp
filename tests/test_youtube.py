import pytest

from play_song_mcp import youtube
from play_song_mcp.youtube import Video, is_video_id, pick_best


def v(id_="abcdefghijk", duration=200, live=False, title="t"):
    return Video(id=id_, title=title, channel="c", duration_seconds=duration, is_live=live)


def test_video_url_and_dict():
    d = v(duration=360).to_dict()
    assert d["url"] == "https://www.youtube.com/watch?v=abcdefghijk"
    assert d["duration"] == "6:00"


@pytest.mark.parametrize("value,ok", [("fJ9rUzIMcZQ", True), ("a-b_c123456", True), ("short", False),
                                      ("fJ9rUzIMcZQx", False), ("bad id here", False), ("", False)])
def test_is_video_id(value, ok):
    assert is_video_id(value) is ok


def test_pick_best_skips_live_too_long_and_too_short():
    videos = [
        v("livelivelive"[:11], live=True),
        v("albumalbum1", duration=3600),
        v("shortshort1", duration=12),
        v("thesongxxxx", duration=240),
    ]
    assert pick_best(videos).id == "thesongxxxx"


def test_pick_best_accepts_unknown_duration():
    assert pick_best([v("unknownxxxx", duration=None)]).id == "unknownxxxx"


def test_pick_best_falls_back_to_first_result():
    videos = [v("albumalbum1", duration=3600), v("albumalbum2", duration=4000)]
    assert pick_best(videos).id == "albumalbum1"
    assert pick_best([]) is None


class FakeYDL:
    entries = []
    last_query = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, query, download):
        FakeYDL.last_query = query
        assert download is False
        return {"entries": FakeYDL.entries}


def test_search_maps_entries_and_drops_non_videos(monkeypatch):
    import yt_dlp

    FakeYDL.entries = [
        {"id": "fJ9rUzIMcZQ", "title": "Bohemian Rhapsody", "duration": 360.0, "channel": "Queen Official"},
        {"id": "UCchannelid-not-a-video", "title": "A channel"},
        None,
        {"id": "vbvyNnw8Qjg", "title": "Live Aid", "duration": None, "uploader": "Someone",
         "live_status": "is_live"},
    ]
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    found = youtube.search("  bohemian rhapsody  ", limit=3)
    assert FakeYDL.last_query == "ytsearch3:bohemian rhapsody"
    assert [x.id for x in found] == ["fJ9rUzIMcZQ", "vbvyNnw8Qjg"]
    assert found[0].duration_seconds == 360 and found[0].channel == "Queen Official"
    assert found[1].channel == "Someone" and found[1].is_live


def test_search_limit_is_clamped(monkeypatch):
    import yt_dlp

    FakeYDL.entries = []
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    youtube.search("x", limit=99)
    assert FakeYDL.last_query == "ytsearch10:x"


@pytest.mark.parametrize("query", ["", "   ", None])
def test_search_needs_a_query(query):
    with pytest.raises(ValueError):
        youtube.search(query)


@pytest.mark.network
def test_real_youtube_search_finds_the_official_video():
    best = pick_best(youtube.search("Bohemian Rhapsody Queen official", 5))
    assert best is not None
    assert "bohemian rhapsody" in best.title.lower()
    assert is_video_id(best.id)
