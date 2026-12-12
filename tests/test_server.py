"""The tools through a real MCP client, with search and Chrome faked."""

import pytest
from mcp import Client

from play_song_mcp.player import OpenResult, PlayerError
from play_song_mcp.server import build_server
from play_song_mcp.youtube import Video

SONG = Video(id="fJ9rUzIMcZQ", title="Queen – Bohemian Rhapsody", channel="Queen Official", duration_seconds=360)
ALBUM = Video(id="albumalbum1", title="Queen full album", channel="x", duration_seconds=4000)


class Fakes:
    def __init__(self, results=(ALBUM, SONG), open_result=OpenResult("new-tab")):
        self.results = list(results)
        self.open_result = open_result
        self.searched = []
        self.opened = []

    def search(self, query, limit):
        if not query.strip():
            raise ValueError("Say which song to search for.")
        self.searched.append((query, limit))
        return self.results[:limit]

    def open(self, url):
        if isinstance(self.open_result, Exception):
            raise self.open_result
        self.opened.append(url)
        return self.open_result


def connect(fakes: Fakes) -> Client:
    return Client(build_server(search=fakes.search, open_url=fakes.open))


async def test_lists_all_tools():
    async with connect(Fakes()) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {"play_song", "search_songs", "play_video",
                          "pause_music", "resume_music", "stop_music", "now_playing"}
    assert tools["now_playing"].annotations.read_only_hint is True
    assert tools["search_songs"].annotations.read_only_hint is True
    assert tools["play_song"].input_schema["required"] == ["query"]


async def test_play_song_plays_the_best_match():
    f = Fakes()
    async with connect(f) as c:
        res = await c.call_tool("play_song", {"query": "bohemian rhapsody"})
    assert not res.is_error, res.content
    body = res.structured_content
    assert body["playing"]["title"] == "Queen – Bohemian Rhapsody"  # skipped the hour-long album
    assert body["playing"]["duration"] == "6:00"
    assert body["opened_in"] == "new-tab"
    assert f.opened == ["https://www.youtube.com/watch?v=fJ9rUzIMcZQ"]


async def test_play_song_passes_on_the_permission_note():
    f = Fakes(open_result=OpenResult("new-tab", "answer the Automation prompt"))
    async with connect(f) as c:
        res = await c.call_tool("play_song", {"query": "x"})
    assert res.structured_content["note"] == "answer the Automation prompt"


async def test_no_results_is_a_tool_error():
    f = Fakes(results=[])
    async with connect(f) as c:
        res = await c.call_tool("play_song", {"query": "zzzz nothing"})
    assert res.is_error and "No YouTube results" in res.content[0].text
    assert f.opened == []


async def test_search_songs_does_not_play():
    f = Fakes()
    async with connect(f) as c:
        res = await c.call_tool("search_songs", {"query": "queen", "limit": 2})
    assert [r["id"] for r in res.structured_content["results"]] == ["albumalbum1", "fJ9rUzIMcZQ"]
    assert f.searched == [("queen", 2)] and f.opened == []


async def test_play_video_plays_a_chosen_id():
    f = Fakes(open_result=OpenResult("reused-tab"))
    async with connect(f) as c:
        res = await c.call_tool("play_video", {"video_id": "vbvyNnw8Qjg", "title": "Live Aid"})
    assert res.structured_content["playing"]["title"] == "Live Aid"
    assert res.structured_content["opened_in"] == "reused-tab"
    assert f.opened == ["https://www.youtube.com/watch?v=vbvyNnw8Qjg"]


@pytest.mark.parametrize(
    "tool,args,fakes,message",
    [
        ("play_video", {"video_id": "not a video id"}, Fakes(), "not a YouTube video id"),
        ("play_song", {"query": "  "}, Fakes(), "Say which song"),
        ("search_songs", {"query": "x", "limit": 50}, Fakes(), "limit"),
        ("play_song", {"query": "x"}, Fakes(open_result=PlayerError("only works on macOS")), "macOS"),
    ],
)
async def test_errors_reach_the_model(tool, args, fakes, message):
    async with connect(fakes) as c:
        res = await c.call_tool(tool, args)
    assert res.is_error and message in res.content[0].text
    assert fakes.opened == []
