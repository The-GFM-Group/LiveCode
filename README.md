# LiveCode

LiveCode is a small Windows 11 viewer for streamed coding-tool activity. It shows an
orange, Cline-style old/new split diff, stays out of the way of the coding app, and
hides itself after a call finishes.

## Requirements

- Windows 11
- Python 3.13 with `tkinter` (included with the standard Windows Python installer)
- Git, only if you want to publish or update the repository

The application uses only the Python standard library.

## First run and setup

From this folder, run:

```bat
py -3.13 launcher.py --gui
```

On the first run, the setup window opens automatically. You can also open it later
with **Setup...** or:

```bat
py -3.13 launcher.py --setup
```

Setup lets you choose:

- **Automatic**: start the viewer when a selected app is running and stop it when
  none of the selected apps remain.
- **Manual**: use the **Start viewer** and **Stop viewer** buttons yourself.
- **Disabled**: keep the viewer off.
- Which of **OpenCode**, **Claude Code / Claude**, and **LM Studio** to watch.
- The Python executable to use, Windows Startup behavior, and a Start Menu shortcut.

Automatic detection watches process names and explicit app commands. It does not
change any of those applications' settings. If Windows cannot provide process
information, the supervisor leaves the current viewer state unchanged rather than
making a potentially unsafe automatic change.

## Command-line controls

```bat
py -3.13 launcher.py --gui       # open the control window
py -3.13 launcher.py --hidden    # run the supervisor without a window
py -3.13 launcher.py --start     # manual start
py -3.13 launcher.py --stop      # manual stop
py -3.13 launcher.py --setup     # setup only
```

The viewer listens on `127.0.0.1:8081` by default. `LIVECODE_PORT` and
`LIVECODE_UPSTREAM` can override the relay settings; see `SPEC.md`.

## Agent compatibility

Process detection controls the viewer's lifetime; it does **not** make every AI
agent automatically compatible with the diff stream. The relay currently understands
OpenAI-style streamed tool calls for `write`, `edit`, and `apply_patch` passing through
`127.0.0.1:8081`.

To use another agent, configure it to send compatible events through that relay, or
add an adapter for its API. Agents that edit files directly need a separate file-watch
or integration approach. The viewer will not invent diffs for unsupported traffic.

## Files

- `launcher.py` — setup, process supervision, and manual controls.
- `viewer.py` — hidden Tkinter window and split-diff renderer.
- `relay.py` — streaming proxy and tool-call event parser.
- `partial_json.py` — incomplete JSON string extraction.
- `test_launcher.py`, `test_relay.py` — standard-library unit tests.
- `start-livecode.vbs` — optional hidden-launcher shortcut.

Local settings and PID files are intentionally excluded from Git.

## Tests

```bat
py -3.13 -m unittest -v
```

The tests use fake processes for launcher supervision and do not start a viewer.

## GitHub and updates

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
