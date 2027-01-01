# LiveCode

LiveCode is a free and open-source tool available to all with the sole purpose of being
able to view your code be edited in real-time. Any agent you run will automatically be
picked up by LiveCode, and when edits are being made to the code you'll be able to see
it all live. This tool was created by Melior Industries in an effort to solve the exact
issue this targets when using LM Studio Bionic or OpenCode.
https://meliorindustries.com

LiveCode is a small Windows 11 desktop app for streamed coding-tool activity. It shows
an orange, Cline-style old/new diff without taking keyboard focus from the coding app.
It does not stay on top: click another application to bring that app to the front.
The app opens when launched and stays open after a prompt; a new prompt starts a new
diff session. Every coding agent running at the same time gets its own window, showing
only that agent's edits. Closing the last window exits the app normally.

## Requirements

- Windows 11
- Python 3.13 with `tkinter` (included with the standard Windows Python installer)
- Git, only if you want to publish or update the repository

The application uses only the Python standard library.

## First run and setup

Double-click **start-livecode.bat** in this folder to open LiveCode. You can also run:

```bat
py -3.13 launcher.py --start
```

To open the control/setup window, run `py -3.13 launcher.py --gui`. On the first run,
the setup window opens automatically. You can also open it later with **Setup...** or:

```bat
py -3.13 launcher.py --setup
```

Setup lets you choose:

- **Automatic**: start the viewer when a selected app is running and stop the process
  when none of the selected apps remain.
- **Manual**: use the **Start viewer** and **Stop viewer** buttons yourself.
- **Disabled**: keep the viewer off, including Startup and Start Menu launches.
- Which of **OpenCode**, **Claude Code / Claude**, and **LM Studio** to watch.
- The Python executable to use. **Open LiveCode when Windows starts** and the Start
  Menu app shortcut launch the persistent viewer directly through the launcher.

Automatic detection watches process names and explicit app commands. It does not
change any of those applications' settings. If Windows cannot provide process
information, the supervisor leaves the current viewer state unchanged rather than
making a potentially unsafe automatic change.

## Command-line controls

```bat
start-livecode.bat               # double-click to open the app
py -3.13 launcher.py --gui       # open the control window
py -3.13 launcher.py --hidden    # run the app-based supervisor without a window
py -3.13 launcher.py --start     # open the viewer (also used by shortcuts)
py -3.13 launcher.py --stop      # stop the viewer
py -3.13 launcher.py --setup     # setup only
```

The viewer listens on `127.0.0.1:8081` by default. `LIVECODE_PORT` and
`LIVECODE_UPSTREAM` can override the relay settings; see `SPEC.md`. Project token
history is saved in `%LOCALAPPDATA%\Melior Industries\LiveCode\tokens.json`;
`LIVECODE_TOKEN_STORE` can override that file location.

The window uses a Windows 11 title bar with minimize, maximize/restore, and close
buttons. Drag its title bar to move it; double-click the title bar to maximize or
restore it. The window title is always `LiveCode`; the header shows the actual
project folder followed by the filename, such as `ProjectName/.../folder/main.js` (`...` only when folders are left out). With two or
more windows open, each header starts with the name of the agent it belongs to, such
as `opencode · ProjectName/src/main.js`. Empty tool
path updates keep the last filename visible. Mouse-wheel scrolling stays
synchronized between Original and Modified, and Shift+wheel scrolls long lines
horizontally without scrollbars. Both panes are shown at the same time and each gutter
numbers lines from the real file: an edit on line 17 appears as line 17 in Original and
Modified, and patch hunks use the offsets written in their `@@` headers. Edits show the
file region around the change, like Cline: the Original side stays visible from the
first streamed characters while the Modified side types the new text into the file.
Nothing is drawn until the file's own path has fully arrived, so throwaway scripts in
the system Temp folder are never shown and the gutters never display a guessed line
number. Token totals
are kept separately for each project,
using the edited file paths, and are saved across viewer restarts. A request without
a file path stays unassigned until a path arrives. Estimates are prefixed with `~`;
exact API usage replaces the estimate for that request.

## Multiple agents at once

Each project a coding agent edits gets its own window, with its own diff, header,
and token line, and two agents working in the same project each get their own
window too. The first window for an agent appears when that agent sends its first
prompt, and it is named for the first project it edits; a second project, or a
second agent, appears cascaded up and left from the usual corner position, so all
of them stay visible. Windows never mix: an edit only appears in the window of its
own project and agent, so one agent working in two projects shows two windows.

Closing a window closes it for that project. That project does not reopen a
window; other projects and agents keep their windows and keep working. Closing
the last window quits LiveCode. Restarting LiveCode starts fresh: every project
that sends edits then gets a window again.

Token totals are shared per project, not per window: two agents editing the same
repository show the same combined total, and each window shows the total of the
project its own last edit belonged to.

## Agent compatibility

Process detection controls the viewer's lifetime; it does **not** make every AI
agent automatically compatible with the diff stream. The relay currently understands
OpenAI-style streamed tool calls for `write`, `edit`, and `apply_patch` passing through
`127.0.0.1:8081`. Each project an agent sends such requests for gets its own window
(see "Multiple agents at once" above).

To use another agent, configure it to send compatible events through that relay, or
add an adapter for its API. Agents that edit files directly need a separate file-watch
or integration approach. The viewer will not invent diffs for unsupported traffic.

## Files

- `launcher.py` — setup, process supervision, and manual controls.
- `viewer.py` — persistent Tkinter window and aligned diff renderer.
- `relay.py` — streaming proxy, prompt lifecycle, and tool-call event parser.
- `partial_json.py` — incomplete JSON string extraction.
- `reload.py` — optional development reload helper; enable it with `LIVECODE_RELOAD=1`.
- `melior_logo.svg`, `melior_logo.png`, and `melior_logo.ico` — the Melior Industries logo
  from [meliorindustries.com](https://meliorindustries.com/), used for the app icon.
- `test_launcher.py`, `test_relay.py`, `test_reload.py`, `test_release.py`, and
  `test_viewer.py` — standard-library unit tests.
- `start-livecode.bat` / `start-livecode.vbs` — easy app launchers.
- `release.py` and `.github/workflows/release.yml` — tagged GitHub releases.
- `LICENSE` — the Apache License, Version 2.0, also included in the release ZIP.

Local settings, PID files, reload logs, and `dist/` are intentionally excluded from Git.

## Tests

```bat
py -3.13 -m unittest -v
```

The tests use fake processes for launcher supervision and do not start a viewer.

## GitHub, updates, and releases

To publish this folder to a new GitHub repository, create an empty repository on
GitHub and run:

```bat
git remote add origin https://github.com/YOUR_USER/YOUR_REPO.git
git push -u origin main
```

For later updates on another copy of the repository:

```bat
git pull --ff-only
```

If you have local changes, commit or stash them before pulling. Do not commit
`.livecode_config.json` or `.livecode_viewer.pid`; they contain machine-specific
setup and process information.

### Create a release

The included workflow builds a clean ZIP and creates a GitHub release whenever a
`v*` tag is pushed. From the repository folder, run:

```bat
git add .
git commit -m "Update LiveCode"
git push origin main
git tag v1.0.0
git push origin v1.0.0
```

Replace `v1.0.0` with the next version. GitHub Actions will package the app as
`dist/LiveCode.zip` and attach it to the release. You can also build the ZIP locally
with `py -3.13 release.py`; use `gh release create v1.0.0 dist/LiveCode.zip` after
`gh auth login` if you prefer to create the release manually.

## License

LiveCode is licensed under the Apache License, Version 2.0. See
[LICENSE](LICENSE) for the full text; it is also included in every release ZIP.

    Copyright 2027 Melior Industries

    Licensed under the Apache License, Version 2.0 (the "License");
    you may not use this file except in compliance with the License.
    You may obtain a copy of the License at

        http://www.apache.org/licenses/LICENSE-2.0

    Unless required by applicable law or agreed to in writing, software
    distributed under the License is distributed on an "AS IS" BASIS,
    WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
    See the License for the specific language governing permissions and
    limitations under the License.
