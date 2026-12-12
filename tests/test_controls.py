"""Pause / resume / now playing / stop, with osascript faked (never touches the real Chrome)."""

import json
import subprocess

import pytest
from mcp import Client

from play_song_mcp.player import (
    CLOSE_TAB_SCRIPT, JS, RUN_JS_SCRIPT, ChromeController, NothingPlayingError, PlaybackState, PlayerError,
)
from play_song_mcp.server import build_server

STATE = {"paused": False, "position": 83.4, "duration": 245.0, "title": "Nammavemo Gaani", "ad": False}


class FakeOsa:
    def __init__(self, chrome_running=True, stdout=None, rc=0, stderr="", timeout=False):
        self.chrome_running = chrome_running
        self.stdout = stdout
        self.rc = rc
        self.stderr = stderr
        self.timeout = timeout
        self.scripts = []

    def __call__(self, cmd, **kwargs):
        if cmd[0] == "pgrep":
            return subprocess.CompletedProcess(cmd, 0 if self.chrome_running else 1, "", "")
        assert cmd[:2] == ["osascript", "-e"]
        assert kwargs.get("timeout")
        self.scripts.append(cmd[2:])
        if self.timeout:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        out = self.stdout
        if out is None:
            js = cmd[3] if len(cmd) > 3 else ""
            out = json.dumps(dict(STATE, paused=("v.pause()" in js) or (STATE["paused"] and "v.play()" not in js)))
        return subprocess.CompletedProcess(cmd, self.rc, out + "\n", self.stderr)


def ctl(**kw) -> ChromeController:
    return ChromeController(run=FakeOsa(**kw), platform="darwin")


def test_pause_runs_pause_js_in_the_youtube_tab():
    osa = FakeOsa()
    state = ChromeController(run=osa, platform="darwin").pause()
    assert osa.scripts == [[RUN_JS_SCRIPT, JS["pause"]]]
    assert state == PlaybackState("Nammavemo Gaani", True, 83.4, 245.0, False)


def test_resume_and_state():
    assert ctl().resume().paused is False
    assert ctl().state().title == "Nammavemo Gaani"
    assert "v.play()" in JS["resume"] and "v.pause()" in JS["pause"]
    assert "pause" not in JS["state"].replace("paused", "")


def test_stop_closes_the_tab_without_javascript():
    osa = FakeOsa(stdout="Nammavemo Gaani - YouTube")
    assert ChromeController(run=osa, platform="darwin").stop() == "Nammavemo Gaani"
    assert osa.scripts == [[CLOSE_TAB_SCRIPT]]


def test_js_setting_off_explains_how_to_turn_it_on():
    err = "execution error: Google Chrome got an error: Executing JavaScript through AppleScript is turned off. (12)"
    with pytest.raises(PlayerError, match="Allow JavaScript from Apple Events"):
        ctl(rc=1, stdout="", stderr=err).pause()


def test_automation_permission_denied():
    with pytest.raises(PlayerError, match="Automation"):
        ctl(rc=1, stdout="", stderr="Not authorized to send Apple events to Google Chrome. (-1743)").pause()


def test_permission_prompt_timeout():
    with pytest.raises(PlayerError, match="permission"):
        ctl(timeout=True).pause()


@pytest.mark.parametrize("kw,message", [
    ({"chrome_running": False}, "Chrome isn't open"),
    ({"stdout": "NO_TAB"}, "no YouTube video tab"),
    ({"stdout": json.dumps({"error": "novideo"})}, "no video loaded"),
])
def test_nothing_playing(kw, message):
    with pytest.raises(NothingPlayingError, match=message):
        ctl(**kw).pause()


def test_bad_numbers_become_none():
    out = json.dumps({"paused": True, "position": 3.0, "duration": None, "title": "", "ad": True})
    state = ctl(stdout=out).state()
    assert state.duration_seconds is None and state.title == "(unknown)" and state.ad_playing


def test_mac_only():
    with pytest.raises(PlayerError, match="macOS"):
        ChromeController(run=FakeOsa(), platform="linux").pause()


# --- through the MCP tools ---------------------------------------------------------------------

def connect(controller) -> Client:
    return Client(build_server(search=lambda q, n: [], open_url=lambda u: None, controller=controller))


async def test_pause_resume_now_playing_tools():
    async with connect(ctl()) as c:
        paused = await c.call_tool("pause_music", {})
        assert not paused.is_error, paused.content
        assert paused.structured_content == {
            "title": "Nammavemo Gaani", "paused": True, "position": "1:23 / 4:05", "ad_playing": False,
        }
        resumed = await c.call_tool("resume_music", {})
        assert resumed.structured_content["paused"] is False
        now = await c.call_tool("now_playing", {})
        assert now.structured_content["title"] == "Nammavemo Gaani"


async def test_stop_tool():
    async with connect(ctl(stdout="Nammavemo Gaani - YouTube")) as c:
        res = await c.call_tool("stop_music", {})
    assert res.structured_content == {"stopped": "Nammavemo Gaani"}


async def test_control_errors_reach_the_model():
    err = "Executing JavaScript through AppleScript is turned off."
    async with connect(ctl(rc=1, stdout="", stderr=err)) as c:
        res = await c.call_tool("pause_music", {})
    assert res.is_error and "View > Developer > Allow JavaScript from Apple Events" in res.content[0].text
    async with connect(ctl(chrome_running=False)) as c:
        res = await c.call_tool("stop_music", {})
    assert res.is_error and "Nothing is playing" in res.content[0].text


def test_clean_title_drops_notification_count_and_suffix():
    from play_song_mcp.player import clean_title
    assert clean_title("(117) The Beatles - Here Comes The Sun (2019 Mix) - YouTube") == \
        "The Beatles - Here Comes The Sun (2019 Mix)"
    assert clean_title("Plain title") == "Plain title"
    assert ctl(stdout="(9) Song - YouTube").stop() == "Song"
