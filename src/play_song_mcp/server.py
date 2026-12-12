"""MCP server: say "play <song>" and it plays in Chrome."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from typing import Annotated, Any

import anyio
from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, youtube
from .player import ChromeController, OpenResult, PlaybackState, PlayerError, open_in_chrome
from .youtube import Video

INSTRUCTIONS = """\
Plays music on the user's Mac. When the user asks to play a song, artist or kind of music, call
play_song with what they said (song title plus artist works best); it finds the song on YouTube
and starts it in Google Chrome. Use search_songs first only if the user wants to choose between
versions (live, acoustic, lyrics), then play_video with the chosen id.
For "pause", "resume"/"continue", "stop" or "what's playing", use pause_music, resume_music,
stop_music or now_playing.
"""


class VideoOut(BaseModel):
    id: str
    title: str
    channel: str | None
    duration: str | None = None
    url: str


class PlayResult(BaseModel):
    playing: VideoOut
    opened_in: str = Field(description="'reused-tab' (replaced the previous song) or 'new-tab'")
    note: str | None = None


class PlaybackOut(BaseModel):
    title: str
    paused: bool
    position: str | None = Field(default=None, description="Where the video is, e.g. '1:23 / 4:05'")
    ad_playing: bool = Field(default=False, description="True while a YouTube ad is showing")


class StopResult(BaseModel):
    stopped: str = Field(description="Title of the YouTube tab that was closed")


def _clock(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def _playback(p: PlaybackState) -> PlaybackOut:
    pos = _clock(p.position_seconds)
    if pos and p.duration_seconds:
        pos = f"{pos} / {_clock(p.duration_seconds)}"
    return PlaybackOut(title=p.title, paused=p.paused, position=pos, ad_playing=p.ad_playing)


class SearchResult(BaseModel):
    query: str
    results: list[VideoOut]


def _out(v: Video) -> VideoOut:
    d = v.to_dict()
    return VideoOut(id=d["id"], title=d["title"], channel=d["channel"], duration=d.get("duration"), url=d["url"])


def build_server(
    search: Callable[[str, int], list[Video]] = youtube.search,
    open_url: Callable[[str], OpenResult] = open_in_chrome,
    controller: ChromeController | None = None,
) -> MCPServer:
    control = controller or ChromeController()

    async def blocking(fn: Callable[[], Any]) -> Any:
        def call() -> Any:
            try:
                return fn()
            except (ValueError, RuntimeError, PlayerError) as exc:
                raise ToolError(str(exc)) from exc

        return await anyio.to_thread.run_sync(call)

    def play(video: Video) -> PlayResult:
        opened = open_url(video.url)
        return PlayResult(playing=_out(video), opened_in=opened.how, note=opened.note)

    mcp = MCPServer(name="play-song", title="Play Song", version=__version__, instructions=INSTRUCTIONS)

    @mcp.tool(annotations=ToolAnnotations(title="Play song", read_only_hint=False, open_world_hint=True))
    async def play_song(
        query: Annotated[str, Field(description="What to play, e.g. 'Bohemian Rhapsody Queen' or 'lofi beats'.")],
    ) -> PlayResult:
        """Find a song on YouTube and play it in Google Chrome on this Mac."""

        def run() -> PlayResult:
            best = youtube.pick_best(search(query, 5))
            if best is None:
                raise ToolError(f"No YouTube results for {query!r}.")
            return play(best)

        return await blocking(run)

    @mcp.tool(annotations=ToolAnnotations(title="Search songs", read_only_hint=True, open_world_hint=True))
    async def search_songs(
        query: Annotated[str, Field(description="Song, artist or kind of music to look for.")],
        limit: Annotated[int, Field(description="How many results (1-10).", ge=1, le=10)] = 5,
    ) -> SearchResult:
        """Search YouTube for songs without playing anything, so the user can pick a version."""
        videos = await blocking(lambda: search(query, limit))
        return SearchResult(query=query, results=[_out(v) for v in videos])

    @mcp.tool(annotations=ToolAnnotations(title="Play video", read_only_hint=False, open_world_hint=True))
    async def play_video(
        video_id: Annotated[str, Field(description="An 11-character YouTube video id from search_songs.")],
        title: Annotated[str | None, Field(description="The video's title, if known (for the reply).")] = None,
    ) -> PlayResult:
        """Play one specific YouTube video, e.g. a version the user picked from search_songs."""
        video_id = (video_id or "").strip()
        if not youtube.is_video_id(video_id):
            raise ToolError(f"{video_id!r} is not a YouTube video id (11 letters, digits, - or _).")
        video = Video(id=video_id, title=title or video_id, channel=None, duration_seconds=None)
        return await blocking(lambda: play(video))

    @mcp.tool(annotations=ToolAnnotations(title="Pause music", read_only_hint=False, idempotent_hint=True))
    async def pause_music() -> PlaybackOut:
        """Pause the song playing in the YouTube tab in Chrome."""
        return _playback(await blocking(control.pause))

    @mcp.tool(annotations=ToolAnnotations(title="Resume music", read_only_hint=False, idempotent_hint=True))
    async def resume_music() -> PlaybackOut:
        """Resume the paused song in the YouTube tab in Chrome, from where it stopped."""
        return _playback(await blocking(control.resume))

    @mcp.tool(annotations=ToolAnnotations(title="Stop music", read_only_hint=False, destructive_hint=False))
    async def stop_music() -> StopResult:
        """Stop the music by closing the YouTube tab in Chrome."""
        return StopResult(stopped=await blocking(control.stop))

    @mcp.tool(annotations=ToolAnnotations(title="Now playing", read_only_hint=True))
    async def now_playing() -> PlaybackOut:
        """Say what's in the YouTube tab: the title, whether it's paused, and how far in it is."""
        return _playback(await blocking(control.state))

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="play-song-mcp", description="MCP server that plays songs in Chrome.")
    parser.add_argument("--play", metavar="SONG", help="Play a song right now from the terminal, then exit")
    args = parser.parse_args(argv)
    # stdout is the MCP channel in stdio mode: log to stderr only.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")

    if args.play:
        best = youtube.pick_best(youtube.search(args.play, 5))
        if best is None:
            sys.exit(f"No YouTube results for {args.play!r}")
        opened = open_in_chrome(best.url)
        print(f"Playing: {best.title} ({best.channel}) {best.url} [{opened.how}]")
        if opened.note:
            print(f"Note: {opened.note}")
        return

    anyio.run(build_server().run_stdio_async)


if __name__ == "__main__":
    main()
