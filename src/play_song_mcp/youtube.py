"""Find songs on YouTube with yt-dlp (no API key, no download)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

# A song is normally 1-15 minutes. Longer results tend to be full albums, compilations or films;
# much shorter ones are Shorts or clips. They are only used when nothing else matches.
MIN_SONG_SECONDS = 30
MAX_SONG_SECONDS = 20 * 60


@dataclass
class Video:
    id: str
    title: str
    channel: str | None
    duration_seconds: int | None
    is_live: bool = False

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["url"] = self.url
        if self.duration_seconds:
            m, s = divmod(int(self.duration_seconds), 60)
            data["duration"] = f"{m}:{s:02d}"
        return data


def is_video_id(value: str) -> bool:
    return bool(VIDEO_ID.match(value or ""))


def _to_video(entry: dict) -> Video | None:
    vid = entry.get("id")
    if not vid or not is_video_id(vid):
        return None  # channels, playlists and other non-video results
    duration = entry.get("duration")
    return Video(
        id=vid,
        title=entry.get("title") or "(untitled)",
        channel=entry.get("channel") or entry.get("uploader"),
        duration_seconds=int(duration) if duration else None,
        is_live=entry.get("live_status") in ("is_live", "is_upcoming"),
    )


def search(query: str, limit: int = 5) -> list[Video]:
    """Search YouTube and return up to `limit` videos, in YouTube's order."""
    query = (query or "").strip()
    if not query:
        raise ValueError("Say which song to search for.")
    limit = max(1, min(int(limit), 10))

    import yt_dlp

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",  # titles and ids only: about a second instead of many
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise RuntimeError(f"YouTube search failed: {exc}") from exc

    videos = [v for v in (_to_video(e) for e in (info or {}).get("entries") or [] if e) if v]
    return videos[:limit]


def pick_best(videos: list[Video]) -> Video | None:
    """The first result that looks like a single song; failing that, the first result."""
    for v in videos:
        if v.is_live:
            continue
        if v.duration_seconds is None or MIN_SONG_SECONDS <= v.duration_seconds <= MAX_SONG_SECONDS:
            return v
    return videos[0] if videos else None
