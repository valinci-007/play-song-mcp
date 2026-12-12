"""Open a YouTube video in Google Chrome on macOS."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

CHROME = "Google Chrome"

# Points an existing YouTube video tab at the new song, so the old song stops instead of
# playing on underneath. Needs the one-time macOS Automation permission to control Chrome.
REUSE_TAB_SCRIPT = """
on run argv
    set theURL to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            set i to 0
            repeat with t in tabs of w
                set i to i + 1
                if URL of t contains "youtube.com/watch" then
                    set URL of t to theURL
                    set active tab index of w to i
                    set index of w to 1
                    activate
                    return "reused"
                end if
            end repeat
        end repeat
    end tell
    return "none"
end run
"""

# How long to wait for AppleScript. If macOS is showing the "allow control of Chrome?" prompt,
# osascript blocks until someone answers, so give up and open a new tab instead.
APPLESCRIPT_TIMEOUT = 8.0

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class OpenResult:
    how: str  # "reused-tab" or "new-tab"
    note: str | None = None


class PlayerError(RuntimeError):
    pass


def chrome_is_running(run: Runner = subprocess.run) -> bool:
    result = run(["pgrep", "-x", CHROME], capture_output=True, text=True)
    return result.returncode == 0


def open_in_chrome(url: str, run: Runner = subprocess.run, platform: str = sys.platform) -> OpenResult:
    if platform != "darwin":
        raise PlayerError("Playing songs only works on macOS (it opens Google Chrome).")
    if not url.startswith("https://www.youtube.com/watch?v="):
        raise PlayerError(f"Refusing to open a non-YouTube URL: {url}")

    note = None
    if chrome_is_running(run):
        try:
            result = run(
                ["osascript", "-e", REUSE_TAB_SCRIPT, url],
                capture_output=True, text=True, timeout=APPLESCRIPT_TIMEOUT,
            )
            if result.returncode == 0 and result.stdout.strip() == "reused":
                return OpenResult("reused-tab")
            if result.returncode != 0:
                note = (
                    "Couldn't reuse the YouTube tab, so a previous song may still be playing in "
                    "another tab. To fix this, allow control of Google Chrome in System Settings → "
                    "Privacy & Security → Automation."
                )
        except subprocess.TimeoutExpired:
            note = (
                "macOS may be asking for permission to control Google Chrome: answer that prompt "
                "so future songs replace the current one instead of opening new tabs."
            )

    result = run(["open", "-a", CHROME, url], capture_output=True, text=True)
    if result.returncode != 0:
        raise PlayerError(f"Couldn't open Google Chrome: {(result.stderr or '').strip() or 'unknown error'}")
    return OpenResult("new-tab", note)


# --- Playback controls -------------------------------------------------------------------------

# Runs JavaScript (argv item 1) in the first YouTube video tab. Needs Chrome's
# View > Developer > Allow JavaScript from Apple Events.
RUN_JS_SCRIPT = """
on run argv
    set js to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if URL of t contains "youtube.com/watch" then
                    return execute t javascript js
                end if
            end repeat
        end repeat
    end tell
    return "NO_TAB"
end run
"""

# Closes the first YouTube video tab. Plain AppleScript: works without the JavaScript setting.
CLOSE_TAB_SCRIPT = """
on run argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if URL of t contains "youtube.com/watch" then
                    set theTitle to title of t
                    close t
                    return theTitle
                end if
            end repeat
        end repeat
    end tell
    return "NO_TAB"
end run
"""

_STATE_JS = (
    "const v=document.querySelector('video');"
    "if(!v)return JSON.stringify({error:'novideo'});"
    "{ACTION}"
    "return JSON.stringify({paused:v.paused,position:v.currentTime,duration:v.duration,"
    "title:document.title.replace(/^\\(\\d+\\)\\s*/,'').replace(/ - YouTube$/,''),ad:!!document.querySelector('.ad-showing')});"
)
JS = {
    "state": "(()=>{" + _STATE_JS.replace("{ACTION}", "") + "})()",
    "pause": "(()=>{" + _STATE_JS.replace("{ACTION}", "v.pause();") + "})()",
    "resume": "(()=>{" + _STATE_JS.replace("{ACTION}", "v.play();") + "})()",
}

JS_DISABLED_HELP = (
    "Pause, resume and now-playing need one Chrome setting: in Chrome's menu bar choose "
    "View > Developer > Allow JavaScript from Apple Events (it stays on). Until then, "
    "stop_music still works (it closes the YouTube tab)."
)


@dataclass
class PlaybackState:
    title: str
    paused: bool
    position_seconds: float | None
    duration_seconds: float | None
    ad_playing: bool = False


def clean_title(title: str) -> str:
    """'(117) Song - YouTube' -> 'Song' (YouTube puts the unread-notification count in front)."""
    return re.sub(r"^\(\d+\)\s*", "", title).removesuffix(" - YouTube").strip()


class NothingPlayingError(PlayerError):
    pass


class ChromeController:
    """Pause, resume, inspect and stop the YouTube tab in Google Chrome."""

    def __init__(self, run: Runner = subprocess.run, platform: str = sys.platform) -> None:
        self.run = run
        self.platform = platform

    def _osascript(self, script: str, *args: str) -> str:
        if self.platform != "darwin":
            raise PlayerError("Playback controls only work on macOS (Google Chrome).")
        if not chrome_is_running(self.run):
            raise NothingPlayingError("Nothing is playing: Google Chrome isn't open.")
        try:
            result = self.run(["osascript", "-e", script, *args],
                              capture_output=True, text=True, timeout=APPLESCRIPT_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise PlayerError(
                "Chrome didn't answer. macOS may be asking for permission to control Google "
                "Chrome: answer that prompt, then try again."
            ) from exc
        if result.returncode != 0:
            err = (result.stderr or "").strip()
            if "JavaScript through AppleScript is turned off" in err:
                raise PlayerError(JS_DISABLED_HELP)
            if "-1743" in err or "Not authorized" in err:
                raise PlayerError(
                    "Not allowed to control Google Chrome. Allow it in System Settings > "
                    "Privacy & Security > Automation."
                )
            raise PlayerError(f"Controlling Chrome failed: {err or 'unknown error'}")
        out = result.stdout.strip()
        if out == "NO_TAB":
            raise NothingPlayingError("Nothing is playing: there's no YouTube video tab open in Chrome.")
        return out

    def _js(self, action: str) -> PlaybackState:
        import json

        raw = self._osascript(RUN_JS_SCRIPT, JS[action])
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise PlayerError(f"Unexpected answer from the YouTube tab: {raw[:200]}") from exc
        if data.get("error") == "novideo":
            raise NothingPlayingError("The YouTube tab has no video loaded yet; try again in a moment.")

        def num(x):
            return round(float(x), 1) if isinstance(x, (int, float)) and x == x and x != float("inf") else None

        return PlaybackState(
            title=data.get("title") or "(unknown)",
            paused=bool(data.get("paused")),
            position_seconds=num(data.get("position")),
            duration_seconds=num(data.get("duration")),
            ad_playing=bool(data.get("ad")),
        )

    def state(self) -> PlaybackState:
        return self._js("state")

    def pause(self) -> PlaybackState:
        return self._js("pause")

    def resume(self) -> PlaybackState:
        return self._js("resume")

    def stop(self) -> str:
        """Close the YouTube tab. Returns its title."""
        return clean_title(self._osascript(CLOSE_TAB_SCRIPT))
