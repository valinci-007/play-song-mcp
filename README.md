# play-song-mcp

**Say "play Here Comes the Sun" to your AI assistant, and it plays on your Mac.**
An [MCP](https://modelcontextprotocol.io) connector that gives Claude, Cursor or any MCP client
seven music tools: it finds songs on YouTube, plays them in Google Chrome, and can pause, resume,
stop and report what's playing. It needs no API key and no account.

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-111827)
![macOS](https://img.shields.io/badge/platform-macOS-000000?logo=apple&logoColor=white)
![tests](https://img.shields.io/badge/tests-49-16A34A)

```text
You:     play Nammavemo from Parugu
Claude:  → play_song("Nammavemo Parugu")
         Playing "Nammavemo Full Video Song | Parugu" (Aditya Music, 5:00) in Chrome.
You:     what's playing?
Claude:  → now_playing()
         "Nammavemo", paused at 1:57 / 4:59.
You:     resume it
Claude:  → resume_music()
         Playing again from 1:57.
```

## Architecture

![Architecture: the MCP client calls the play-song server over stdio; youtube.py finds the song with yt-dlp, player.py opens and controls it in Chrome through AppleScript](docs/architecture.svg)

The server is a thin MCP layer over two small modules:

- **`youtube.py`** searches YouTube with [yt-dlp](https://github.com/yt-dlp/yt-dlp). It reads only titles and ids, downloads nothing, and takes about a second. `pick_best()` then chooses the result that looks like a single song.
- **`player.py`** opens the video with macOS `open`, then controls the Chrome tab through AppleScript. To pause, resume or check the playback position, it runs JavaScript on the page's `<video>` element.

![Sequence: you ask to play a song, Claude calls play_song, the server searches with yt-dlp, picks the best match, opens it in Chrome, and later pauses it with pause_music](docs/sequence.svg)

## Tools

| Tool | What it does |
|---|---|
| `play_song(query)` | Searches YouTube and plays the best match |
| `search_songs(query, limit=5)` | Lists versions without playing (live, acoustic, lyrics...) |
| `play_video(video_id, title?)` | Plays the version you picked |
| `pause_music()` / `resume_music()` | Pause and resume where it stopped ¹ |
| `now_playing()` | Title, paused or not, position (`1:57 / 4:59`), whether an ad is showing ¹ |
| `stop_music()` | Closes the YouTube tab |

¹ Needs the Chrome setting described in [Setup](#setup).

## Design decisions and trade-offs

| Decision | Why | Trade-off and how it's handled |
|---|---|---|
| **yt-dlp** instead of the YouTube Data API | No API key, no quota, nothing to sign up for: install and talk. | yt-dlp is unofficial and can break when YouTube changes its pages. The fix is `pip install -U yt-dlp`, which the README documents. Search failures come back as readable tool errors. |
| **Pick the best result**, not just the first | Users mean "the song", not a 2-hour compilation or a 15-second Short. | `pick_best()` skips live streams, videos under 30 s and over 20 min. If nothing fits, it falls back to the top result. Unit tests cover the heuristic. |
| **Plain `open -a "Google Chrome"`** to start playback | Needs no macOS permission, so the first song always works. | Each song would open another tab while the old one kept playing. So when a YouTube tab exists, AppleScript points it at the new song instead. |
| **8-second timeout on AppleScript** | While testing, an AppleScript call hung for over a minute, waiting on an unanswered macOS permission prompt. | After 8 s it falls back to a new tab and tells the model why, so the user can answer the prompt. |
| **Pause by running JavaScript in the tab**, not with media keys | It pauses exactly the YouTube tab, doesn't steal focus, and can read the state (paused, position, ad). | It needs Chrome's "Allow JavaScript from Apple Events", which lowers browser security a little. The connector **never turns it on itself**: until the user does, the tools explain how. The alternatives (simulated keys or media keys) need macOS Accessibility permission, which is broader. `stop_music` works without the setting. |
| **Defensive inputs** | A model's tool arguments shouldn't be able to open arbitrary URLs or inject script. | Only `youtube.com/watch` URLs are opened, video ids are checked against a pattern, and URLs and JavaScript are passed to `osascript` as arguments, never pasted into the script. |
| **Testable by design** | Tests must never open a browser or play sound. | Search, opening and control are injected. A fake subprocess runner covers every macOS path: permission denied, prompt timeout, Chrome not running, no YouTube tab. |

## Tested for real, on a Mac

Beyond the 49 automated tests, I drove the server through a real MCP client over stdio:

| Check | Result |
|---|---|
| **Play** "Here Comes the Sun" | ✅ Found the official Beatles video and started playing in Chrome within 4.7 s, including server start-up. macOS power assertions showed Chrome "Playing audio", so this was checked without having to listen. |
| **Play** a Telugu film song ("Nammavemo", from *Parugu*) | ✅ The official Aditya Music video was the top result, and it played. |
| **`stop_music`** | ✅ Closed the YouTube tab. |
| **`now_playing`** → **`resume_music`** | ✅ It reported "paused at 1:57 / 4:59", resumed, and showed 2:01 four seconds later. |
| **`pause_music`** with the Chrome setting off | ✅ It returned the how-to-enable message, and the song kept playing. |
| **Bug found** | YouTube adds the unread-notification count to tab titles, e.g. "(117) Song - YouTube". It's now stripped, and a test covers it. |

## Setup

Requires macOS, Google Chrome, Python 3.10+ and [uv](https://docs.astral.sh/uv/) (or `pip`).

```bash
git clone https://github.com/valinci-007/play-song-mcp.git
cd play-song-mcp
uv venv .venv
uv pip install -e ".[dev]"
# try it from the terminal
.venv/bin/play-song-mcp --play "Here Comes the Sun Beatles"
```

**Connect Claude Code** (`--scope user` makes it available in every project):

```bash
claude mcp add --scope user play-song -- \
  /path/to/play-song-mcp/.venv/bin/play-song-mcp
```

**Claude Desktop or Cursor:** add this to `claude_desktop_config.json` (Settings → Developer →
Edit Config) or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "play-song": {
      "command": "/path/to/play-song-mcp/.venv/bin/play-song-mcp"
    }
  }
}
```

Replace `/path/to/play-song-mcp` with the absolute path to your clone. The server runs locally, so it
works from apps on the same Mac, not from Claude on your phone or in a web browser.

**Permissions**
- **Controlling Chrome:** the first time, macOS asks whether the app running the server may control
  Google Chrome. Allow it so new songs replace the current tab. If you don't, songs still play, each
  in a new tab.
- **Pause, resume and now-playing:** in Chrome's menu bar choose **View → Developer → Allow JavaScript
  from Apple Events**. While it's on, apps you've allowed to control Chrome can run JavaScript in your
  tabs, so only allow apps you trust (System Settings → Privacy & Security → Automation).

## Tests

```bash
.venv/bin/pytest                    # 49 tests; one runs a real YouTube search
.venv/bin/pytest -m "not network"   # fully offline
```

| File | Covers |
|---|---|
| `test_youtube.py` | Result parsing, the `pick_best` heuristic, query limits, and a real search (`network`) |
| `test_player.py` | Opening: reuse the tab, new tab, Chrome not running, permission denied, prompt timeout, non-YouTube URLs refused |
| `test_controls.py` | Pause, resume, now-playing and stop; the Chrome setting off; no tab; title clean-up |
| `test_server.py` | All tools through a real MCP client, with typed results and errors returned to the model |

## Project layout

```
src/play_song_mcp/
  youtube.py   yt-dlp search + pick_best
  player.py    Chrome via AppleScript: open, reuse tab, pause/resume/state/stop
  server.py    MCP tools + CLI (--play)
tests/
docs/          architecture and sequence diagrams
```

## Limits and next steps

- **Limits:**
  - YouTube may play an ad first.
  - YouTube's autoplay may start another video after the song ends.
  - With several YouTube tabs open, the controls act on the first one.
- **Next steps:**
  - a queue and "next song";
  - volume control;
  - Spotify and Apple Music backends behind the same tools;
  - a remote mode, so phone assistants can trigger playback on the Mac.

## Author

Built by **Rajesh Tippana** ([@valinci-007](https://github.com/valinci-007)). Designed, built and
tested with [Claude Code](https://claude.com/claude-code) as an AI pair-programmer.
