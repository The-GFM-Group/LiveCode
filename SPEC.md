# LiveCode specification

LiveCode is a Windows 11 desktop app for streamed coding-tool activity. OpenCode's
chat is not changed: the viewer is a separate persistent window that opens when
launched and remains open between prompts.

## Architecture

```text
coding app -> relay on 127.0.0.1:8081 -> model server on 127.0.0.1:8080
```

The model server streams tool-call arguments in small pieces (SSE, OpenAI format).
The relay passes every byte through unchanged and, on the side, reads those pieces
and sends events to the window. Python 3.13 and the standard library are required;
`tkinter` provides the windows.

## Launcher

`launcher.py` provides setup and supervision without changing OpenCode, Claude, LM
Studio, Gufo, or other applications' settings.

- **Automatic** starts `viewer.py` when at least one selected supported app process is
  detected, and stops it when no selected app remains.
- **Manual** leaves lifecycle decisions to the Start/Stop buttons and CLI controls.
- **Disabled** keeps the viewer stopped and rejects manual starts until the mode is
  changed.
- Supported process groups are OpenCode, Claude Code / Claude, and LM Studio.
- Process detection uses Windows CIM data, with `tasklist` as a fallback. If process
  information is unavailable, automatic mode does not stop or start the viewer.
- Setup can select the Python executable, Windows Startup, and a Start Menu shortcut.
  Those shortcuts use `--start` to open the persistent app directly; `--hidden` remains
  available for app-based supervision.
- `launcher.py --hidden` runs the supervisor without a window. `--gui`, `--setup`,
  `--start`, and `--stop` provide the other entry points. `start-livecode.bat` and
  `start-livecode.vbs` are easy double-click launchers.

Process detection only controls the viewer lifecycle. It does not add support for an
agent's API or tool-call format.

## partial_json.py

`extract_string(buf: str, key: str) -> str | None`

`buf` is an INCOMPLETE JSON object, such as
`{"filePath":"C:\\a.py","content":"def f():\n    re`.
Return the decoded value of the top-level string field `key` as far as it has arrived,
or None if the field's value has not started. Handle all JSON escapes, and do not fail
or emit junk when `buf` ends in the middle of an escape (`\`, `\u12`) or between the
two halves of a surrogate pair. A `"content":` inside another string value must not be
mistaken for the field.

## relay.py

- `ThreadingHTTPServer` on 127.0.0.1:8081. Upstream is http://127.0.0.1:8080 by
  default. Both can be changed with `LIVECODE_PORT` and `LIVECODE_UPSTREAM`.
- Forward every method, path, header and body. Return the upstream status, headers and
  body, including error statuses.
- Forward streaming chunks as they arrive and flush. Never wait for the whole response;
  bytes sent to the client are identical to the upstream bytes.
- Do not use a read timeout shorter than 30 minutes.
- If the client disconnects, close the upstream connection so the model stops.
- For POST `/v1/chat/completions` with a streamed reply, parse a COPY of the SSE lines.
  `choices[].delta.tool_calls[]` contains `index`, `id`, `function.name`, and a
  `function.arguments` fragment. Collect fragments per index.
- Coding tools are `write` (`filePath`, `content`), `edit` (`filePath`, `oldString`,
  `newString`), and `apply_patch` (`patchText`). Other tools are ignored for diff
  events, while their traffic is still proxied.
- Send events through a `queue.Queue`: `prompt_start(request_id)`,
  `prompt_end(request_id)`, `start(call_key, tool)`,
  `update(call_key, file_path, old_text, new_text)`, and `end(call_key)`. Call keys
  must be unique across requests. A chat completion request is one prompt/session;
  always send `prompt_end` and tool `end` events, including after errors or disconnects.
- Before `prompt_start`, send `source(request_id, pid, process)` naming the agent
  behind the connection: the peer port maps to an owning pid through
  `GetExtendedTcpTable` (a briefly cached IPv4 table) and to an executable name through
  `QueryFullProcessImageNameW`.  Connections with no identifiable owner send no source
  event; their traffic shares one window.
- While a response streams, send `token_estimate(request_id, count)` using a small
  dependency-free estimate. Send `tokens(request_id, count)` when the API provides
  exact usage (`usage.total_tokens`, falling back to `prompt_tokens +
  completion_tokens`); exact usage replaces the estimate for that request. The
  viewer assigns each request to the project of its edited file path and sums the
  requests separately for each project. Totals survive new prompts and viewer
  restarts. If any request for the displayed project is still estimated, its total
  is prefixed with `~`. A request without a file path remains unassigned until a
  path arrives. Request bytes remain unchanged.
- A parsing or window failure must never break or delay forwarding.

## viewer.py

- Entry point: starts the relay server in a background thread and runs Tkinter on the
  main thread.  `LiveCodeApp` owns the queue poll and one `LiveCodeViewer` window per
  project each agent process edits.  Development reload is opt-in with `LIVECODE_RELOAD=1`; normal
  launches never restart the viewer automatically.
- The first window an agent process gets (the startup window, if it claims it) is
  named for the first project that process edits; each further project of that
  process opens a new window cascaded up-left from the bottom-right corner
  (`CASCADE_STEP` per window), and requests whose project is not yet known follow
  the process's first window.  A window closes only its own project - events for
  a closed project are dropped and a fully-dismissed process gets no new window -
  other windows keep working, and the app quits when the last window closes.
  Token records live on the app, so totals
  stay per project across windows; a window shows the total of its own last project.
- The window opens in the lower right without taking keyboard focus from the coding
  app. It uses normal Windows z-order rather than always-on-top, so clicking another
  application brings that application to the front. Placement and maximize bounds use
  the current monitor's work area, excluding the taskbar.
- A rounded Windows 11-style title bar provides drag, minimize, maximize/restore, and
  close controls. The Melior Industries logo is used in the title bar and as the
  Windows application icon. The window title is always `LiveCode`; the header shows
  the actual project folder followed by the filename, such as `ProjectName/.../folder/main.js` (`...` only when folders are left out).
  With two or more windows open, each header starts with its agent's process name,
  such as `opencode · ProjectName/src/app.py`.
  Empty path updates retain the last filename instead of clearing it. The window has
  a taskbar button and can be restored by later activity.
- Dark orange-accented theme, Consolas monospace text, aligned Original/Modified panes,
  line numbers, `+`/`-` gutters, red removed rows, green added rows, syntax highlighting,
  scrollbar-free synchronized wheel scrolling (Shift+wheel for horizontal movement),
  filename, added/removed counts, persistent per-project token counts, and the footer
  `© 2027 Melior Industries`. Both panes are visible at the same time and each numbers
  its own side from the real source file. Token history is stored in the per-user LiveCode
  application-data directory (override with `LIVECODE_TOKEN_STORE`). Estimates are
  prefixed with `~`; exact usage replaces the estimate for that request without
  resetting totals from earlier requests or mixing projects.
- Text grows as it arrives and follows the newest line. The diff is rebuilt from the
  current partial old/new text when an update arrives. Scrolling follows the last
  changed line rather than the bottom of the text.
- For `edit`, both panes show the target file region around the change - the edited
  lines plus three lines of file context - from the first streamed characters: the
  Original stays put while the Modified pane types the new text into the file, Cline
  style, whatever order the tool's arguments arrive in. A deletion lands when the
  tool ends; while streaming, an edit without its new side is only located. Removed
  text keeps its old pane, new text its new pane. Patches are rendered from their
  hunks for the same aligned view.
- Line numbers come from the file, not the snippet. For `edit` the viewer reads the
  target file once per tool call and locates `oldString` there; if the file already
  contains `newString` (late event, or the edit was applied first) it locates that
  instead, so a change on line 17 is numbered 17 on both panes and its region is
  anchored there. A cached snapshot that no longer matches is refreshed once after
  the tool ends. Patch hunks keep their `@@ -old,+new @@` offsets, and each hunk
  continues numbering from its own position. Snippets that cannot be located, or are
  shorter than three characters, and writes of whole files, start at line 1 and
  render as plain snippets.
- A prompt/session lasts from `prompt_start` until the next `prompt_start`. Tool-call
  completion does not hide or clear the window; `prompt_end` only marks it complete.
  The completed diff remains visible until the next prompt begins.
- Closing a window with X closes only that process's window; the app and its relay
  shut down cleanly when the last window closes.
- If port 8081 is already in use, exit quietly so another copy can remain running.
- Work with `pythonw.exe` (no console): never depend on stdout being available.

## Tests

`test_relay.py` and `test_launcher.py` use `unittest`. Relay tests start a fake
upstream and check streamed bytes, events, errors, token usage, and partial JSON
handling, including the `source` event and resolving the owning process of a real
loopback connection. Launcher tests use fake processes and do not start a viewer.
Viewer tests check project/file headers, filename retention, project-separated token
totals, and persistence without creating a window; multi-window tests drive a
`LiveCodeApp` with fake windows to cover one window per project and process, the cascade slots,
closed processes staying closed, and the app quitting with its last window.

Run:

```bat
py -3.13 -m unittest -v
```

## Repository rules

- Work inside this folder; do not change other applications' settings.
- Do not start `viewer.py` and leave it running during tests.
- Keep `.livecode_config.json` and `.livecode_viewer.pid` out of Git.
- Use the launcher rather than maintaining a second viewer restart loop.

Files written to the system Temp folder are not shown, and nothing from any file is
shown until that file's own path has fully arrived in the stream, so a half-streamed
path can never show scratch content or fake line numbers.
