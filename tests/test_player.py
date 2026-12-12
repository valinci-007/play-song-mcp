import subprocess

import pytest

from play_song_mcp.player import PlayerError, open_in_chrome

URL = "https://www.youtube.com/watch?v=fJ9rUzIMcZQ"


class FakeRun:
    """Records commands instead of running them. Never touches the real Chrome."""

    def __init__(self, chrome_running=True, osascript_out="reused", osascript_rc=0,
                 osascript_timeout=False, open_rc=0):
        self.calls = []
        self.chrome_running = chrome_running
        self.osascript_out = osascript_out
        self.osascript_rc = osascript_rc
        self.osascript_timeout = osascript_timeout
        self.open_rc = open_rc

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd[0])
        if cmd[0] == "pgrep":
            return subprocess.CompletedProcess(cmd, 0 if self.chrome_running else 1, "", "")
        if cmd[0] == "osascript":
            assert cmd[-1] == URL  # passed as an argument, never pasted into the script
            assert kwargs.get("timeout")
            if self.osascript_timeout:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            return subprocess.CompletedProcess(cmd, self.osascript_rc, self.osascript_out + "\n", "")
        if cmd[0] == "open":
            assert cmd == ["open", "-a", "Google Chrome", URL]
            return subprocess.CompletedProcess(cmd, self.open_rc, "", "boom" if self.open_rc else "")
        raise AssertionError(f"unexpected command {cmd}")


def test_reuses_existing_youtube_tab():
    run = FakeRun()
    result = open_in_chrome(URL, run=run, platform="darwin")
    assert result.how == "reused-tab" and result.note is None
    assert run.calls == ["pgrep", "osascript"]


def test_opens_new_tab_when_no_youtube_tab():
    run = FakeRun(osascript_out="none")
    result = open_in_chrome(URL, run=run, platform="darwin")
    assert result.how == "new-tab" and result.note is None
    assert run.calls == ["pgrep", "osascript", "open"]


def test_opens_chrome_directly_when_not_running():
    run = FakeRun(chrome_running=False)
    result = open_in_chrome(URL, run=run, platform="darwin")
    assert result.how == "new-tab"
    assert run.calls == ["pgrep", "open"]


def test_permission_denied_falls_back_with_a_note():
    run = FakeRun(osascript_rc=1, osascript_out="")
    result = open_in_chrome(URL, run=run, platform="darwin")
    assert result.how == "new-tab"
    assert "Automation" in result.note


def test_pending_permission_prompt_does_not_hang():
    run = FakeRun(osascript_timeout=True)
    result = open_in_chrome(URL, run=run, platform="darwin")
    assert result.how == "new-tab"
    assert "permission" in result.note


def test_open_failure_is_an_error():
    with pytest.raises(PlayerError, match="boom"):
        open_in_chrome(URL, run=FakeRun(chrome_running=False, open_rc=1), platform="darwin")


def test_only_youtube_urls():
    with pytest.raises(PlayerError, match="non-YouTube"):
        open_in_chrome("file:///etc/passwd", run=FakeRun(), platform="darwin")


def test_mac_only():
    with pytest.raises(PlayerError, match="macOS"):
        open_in_chrome(URL, run=FakeRun(), platform="linux")
