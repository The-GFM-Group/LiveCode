# Copyright 2027 Melior Industries
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import ctypes
import http.client
import json
import os
import queue
import select
import socket
import subprocess
import threading
import time
import uuid
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from partial_json import extract_string

# The viewer shows one window per coding-agent process, so every request needs
# the process behind its socket.  Windows publishes that mapping for TCP endpoints.
AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TCP_REFRESH_SECONDS = 0.25
# Handled once at import: a truncated HANDLE return value would break lookups.
if os.name == "nt":
    _IPHLPAPI = ctypes.windll.iphlpapi
    _KERNEL32 = ctypes.windll.kernel32
    _IPHLPAPI.GetExtendedTcpTable.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    _IPHLPAPI.GetExtendedTcpTable.restype = wintypes.DWORD
    _KERNEL32.OpenProcess.argtypes = [
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    _KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL


class MibTcpRowOwnerPid(ctypes.Structure):
    _fields_ = [
        ("state", wintypes.DWORD),
        ("local_addr", wintypes.DWORD),
        ("local_port", wintypes.DWORD),
        ("remote_addr", wintypes.DWORD),
        ("remote_port", wintypes.DWORD),
        ("owning_pid", wintypes.DWORD),
    ]


_tcp_rows = {}
_tcp_refreshed = 0.0
_tcp_lock = threading.Lock()
_process_names = {}


def tcp_owner_ports(refresh=False):
    """Map local IPv4 ports to owning pids; the table is cached briefly."""
    global _tcp_rows, _tcp_refreshed
    if os.name != "nt":
        return {}
    now = time.monotonic()
    with _tcp_lock:
        if _tcp_rows and not refresh and now - _tcp_refreshed < TCP_REFRESH_SECONDS:
            return _tcp_rows
        rows = {}
        size = wintypes.ULONG(0)
        _IPHLPAPI.GetExtendedTcpTable(
            None, ctypes.byref(size), False, AF_INET,
            TCP_TABLE_OWNER_PID_ALL, 0)
        if size.value:
            buffer = ctypes.create_string_buffer(size.value)
            code = _IPHLPAPI.GetExtendedTcpTable(
                buffer, ctypes.byref(size), False, AF_INET,
                TCP_TABLE_OWNER_PID_ALL, 0)
            if code == 0:
                raw = buffer.raw
                row = MibTcpRowOwnerPid()
                stride = ctypes.sizeof(row)
                for index in range(int.from_bytes(raw[:4], "little")):
                    start = 4 + index * stride
                    ctypes.memmove(
                        ctypes.byref(row), raw[start:start + stride], stride)
                    rows[socket.ntohs(row.local_port & 0xFFFF)] = row.owning_pid
        if rows:
            _tcp_rows = rows
            _tcp_refreshed = now
        return _tcp_rows


def process_name(pid):
    """Executable name of a process, cached; "" when it cannot be opened."""
    if os.name != "nt" or not isinstance(pid, int) or pid <= 0:
        return ""
    cached = _process_names.get(pid)
    if cached is not None:
        return cached
    name = ""
    handle = _KERNEL32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if handle:
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if _KERNEL32.QueryFullProcessImageNameW(
                    handle, 0, buffer, ctypes.byref(size)):
                name = os.path.basename(buffer.value)
        except (OSError, ValueError):
            name = ""
        finally:
            _KERNEL32.CloseHandle(handle)
    _process_names[pid] = name
    return name


def client_process(client_address):
    """Return (pid, executable) for the agent that opened this connection."""
    if os.name != "nt" or not client_address:
        return None, ""
    port = client_address[1]
    for refresh in (False, True):
        pid = tcp_owner_ports(refresh=refresh).get(port)
        if pid:
            return pid, process_name(pid)
    return None, ""


def extract_path(args):
    path = extract_string(args, "path")
    return extract_string(args, "filePath") if path is None else path

CODING_TOOLS = {"write", "edit", "apply_patch"}


def is_coding_tool(name):
    # "execute" is OpenCode's script tool; Blender's code tools also take "code"
    return name in CODING_TOOLS or name == "execute" or name.endswith(("execute_blender_code", "execute_blender_code_for_cli"))


def usage_token_count(payload):
    """Return the request's total token count when the API provides it."""
    if not isinstance(payload, dict) or not isinstance(payload.get("usage"), dict):
        return None
    usage = payload["usage"]
    total = usage.get("total_tokens")
    if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
        return total
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    values = (prompt, completion)
    if all(isinstance(value, int) and not isinstance(value, bool) and value >= 0
           for value in values):
        return prompt + completion
    return None


def estimate_tokens(text):
    """Return a small, dependency-free estimate for live streaming display.

    Providers do not all expose usage until the final SSE event.  Counting from
    the cumulative text gives the window a useful count while it is streaming;
    the UI marks these values with ``~`` until exact usage arrives.
    """
    if not isinstance(text, str) or not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def prompt_text_from_request(body):
    """Extract chat message text for an estimate without changing the body."""
    if not body:
        return ""
    if isinstance(body, bytes):
        text = body.decode("utf-8", errors="replace")
    elif isinstance(body, str):
        text = body
    else:
        return ""
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        return ""
    parts = []
    for message in payload["messages"]:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
    return "\n".join(parts)


DEFAULT_UPSTREAM = "http://127.0.0.1:8080"
# the hidden Gufo launcher; it keeps a single copy of itself running
GUFO_START = os.environ.get("LIVECODE_GUFO_START",
                            os.path.expanduser(r"~\gufo\Gufo (hidden).vbs"))
start_lock = threading.Lock()


def healthy(upstream):
    parts = urlsplit(upstream)
    connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=3)
    try:
        connection.request("GET", "/health")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def start_gufo():
    if os.path.exists(GUFO_START):
        subprocess.Popen(["wscript.exe", GUFO_START])


def ensure_upstream(upstream, starter, timeout=240):
    """Start the model server if it is off, and wait until it can answer."""
    with start_lock:
        if healthy(upstream):
            return
        starter()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not healthy(upstream):
            time.sleep(2)


event_queue = queue.Queue()
events = event_queue
EVENT_QUEUE = event_queue


class SSEParser:
    def __init__(self, events, request_id, prompt_text="", pid=None,
                 process=""):
        self.events = events
        self.request_id = request_id
        self.calls = {}
        self.data = []
        self.chunks = queue.Queue()
        self.lock = threading.Lock()
        self.finished = False
        self.completion_parts = []
        self.prompt_tokens = estimate_tokens(prompt_text)
        self.exact_tokens = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        # Which coding-agent process this session belongs to: the viewer keeps a
        # separate window per process and routes every later event with it.  A
        # connection whose process is unknown needs no event - those requests
        # already share the viewer's one unidentified window.
        if pid:
            self.events.put(("source", request_id, pid, process))
        # A chat completion request is one prompt/session for the viewer.
        self.events.put(("prompt_start", request_id))
        if self.prompt_tokens:
            self.events.put((
                "token_estimate", request_id, self.prompt_tokens))
        self.thread.start()

    def set_prompt_text(self, text):
        """Add a prompt estimate without delaying the session lifecycle."""
        self.prompt_tokens = estimate_tokens(text)
        if (self.prompt_tokens and not self.completion_parts
                and self.exact_tokens is None and not self.finished):
            self.events.put((
                "token_estimate", self.request_id, self.prompt_tokens))

    def feed(self, data):
        if data:
            self.chunks.put(data)

    def close(self):
        self.chunks.put(None)

    def _run(self):
        buf = b""
        try:
            while True:
                chunk = self.chunks.get()
                if chunk is None:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._line(line.rstrip(b"\r"))
                if self.chunks.empty():
                    self._flush()
                    time.sleep(0.05)
            if buf:
                self._line(buf.rstrip(b"\r"))
            self._dispatch()
            self._flush()
        except Exception:
            pass
        finally:
            self.finish()

    def _flush(self):
        for state in self.calls.values():
            if state.pop("dirty", False):
                self._update(state)

    def _line(self, line):
        if not line:
            self._dispatch()
        elif line.startswith(b"data:"):
            value = line[5:]
            self.data.append(value[1:] if value.startswith(b" ") else value)

    def _dispatch(self):
        if not self.data:
            return
        raw = b"\n".join(self.data)
        self.data = []
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            return
        if not isinstance(payload, dict):
            return
        total_tokens = usage_token_count(payload)
        if total_tokens is not None:
            # Exact usage replaces the live estimate, including when it arrives
            # in a final chunk with no choices.
            self.exact_tokens = total_tokens
            self.events.put(("tokens", self.request_id, total_tokens))
        if not isinstance(payload.get("choices"), list):
            return
        before = len(self.completion_parts)
        for choice in payload["choices"]:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                continue
            content = delta.get("content")
            if isinstance(content, str) and content:
                self.completion_parts.append(content)
            calls = delta.get("tool_calls")
            if not isinstance(calls, list):
                continue
            for call in calls:
                if isinstance(call, dict):
                    self._call(call)
        if len(self.completion_parts) != before and self.exact_tokens is None:
            completion = estimate_tokens("".join(self.completion_parts))
            self.events.put((
                "token_estimate", self.request_id,
                self.prompt_tokens + completion))

    def _call(self, call):
        index = call.get("index", 0)
        try:
            hash(index)
        except TypeError:
            return
        state = self.calls.get(index)
        if state is None:
            state = {"name": "", "args": "", "key": f"{self.request_id}:{index}", "started": False, "ended": False}
            self.calls[index] = state
        function = call.get("function") or {}
        if not isinstance(function, dict):
            return
        name = function.get("name")
        arguments = function.get("arguments")
        if isinstance(name, str) and name:
            self.completion_parts.append(name)
        if isinstance(arguments, str) and arguments:
            self.completion_parts.append(arguments)
        if isinstance(name, str):
            current = state["name"]
            if not current:
                state["name"] = name
            elif name.startswith(current):
                state["name"] = name
            elif not current.endswith(name):
                state["name"] = current + name
        if isinstance(arguments, str):
            state["args"] += arguments
        if not state["started"] and is_coding_tool(state["name"]):
            state["started"] = True
            self.events.put(("start", state["key"], state["name"]))
        if state["started"]:
            state["dirty"] = True

    def _update(self, state):
        try:
            args = state["args"]
            key = state["key"]
            if state["name"] == "write":
                path = extract_path(args)
                text = extract_string(args, "content")
                if path is not None or text is not None:
                    self.events.put(("update", key, path or "", "", text or ""))
            elif state["name"] == "edit":
                path = extract_path(args)
                old = extract_string(args, "oldString")
                new = extract_string(args, "newString")
                if path is not None or old is not None or new is not None:
                    self.events.put(("update", key, path or "", old or "", new or ""))
            elif state["name"] == "apply_patch":
                path = extract_path(args)
                text = extract_string(args, "patchText")
                if path is not None or text is not None:
                    self.events.put(("update", key, path or "", "", text or ""))
            else:
                code = extract_string(args, "code")
                if code is not None:
                    self.events.put(("update", key, state["name"], "", code))
        except Exception:
            return

    def finish(self):
        with self.lock:
            if self.finished:
                return
            self.finished = True
            for state in self.calls.values():
                if state["started"] and not state["ended"]:
                    state["ended"] = True
                    self.events.put(("end", state["key"]))
            # Keep the completed diff available until the next prompt starts.
            self.events.put(("prompt_end", self.request_id))


class RelayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def __getattr__(self, name):
        if name.startswith("do_") and len(name) > 3:
            return self._proxy
        raise AttributeError(name)

    def do_GET(self):
        self._proxy()

    def do_POST(self):
        self._proxy()

    def do_PUT(self):
        self._proxy()

    def do_DELETE(self):
        self._proxy()

    def do_PATCH(self):
        self._proxy()

    def do_HEAD(self):
        self._proxy()

    def do_OPTIONS(self):
        self._proxy()

    def _request_body(self):
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            raw = bytearray()
            while True:
                line = self.rfile.readline(65536)
                raw.extend(line)
                if not line:
                    break
                size = int(line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    while True:
                        trailer = self.rfile.readline(65536)
                        raw.extend(trailer)
                        if trailer in (b"", b"\n", b"\r\n"):
                            break
                    break
                raw.extend(self.rfile.read(size))
                raw.extend(self.rfile.read(2))
            return bytes(raw)
        length = self.headers.get("Content-Length")
        return self.rfile.read(int(length)) if length is not None else None

    def _upstream_connection(self):
        value = self.server.upstream
        parts = urlsplit(value if "://" in value else "http://" + value)
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        return cls(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), timeout=3600)

    def _send_response(self, response):
        chunked = bool(getattr(response, "chunked", False))
        self.send_response_only(response.status, response.reason)
        for name, value in response.getheaders():
            lower = name.lower()
            if lower in ("connection", "keep-alive", "transfer-encoding"):
                continue
            if chunked and lower == "content-length":
                continue
            self.send_header(name, value)
        if chunked or (response.length is None and self.command != "HEAD" and response.status not in (204, 304)):
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()

    def _watch_disconnect(self, connection, stop):
        while not stop.is_set():
            try:
                readable, _, _ = select.select([self.connection], [], [], 0.1)
                if readable:
                    if not self.connection.recv(1, socket.MSG_PEEK):
                        connection.close()
                        return
                    stop.wait(0.05)
            except (OSError, ValueError):
                connection.close()
                return

    def _proxy(self):
        with self.server.active_lock:
            self.server.active += 1
        try:
            self._forward()
        finally:
            with self.server.active_lock:
                self.server.active -= 1

    def _forward(self):
        connection = None
        response = None
        parser = None
        stop_watch = None
        watcher = None
        response_started = False
        is_chat = (
            self.command == "POST"
            and urlsplit(self.path).path == "/v1/chat/completions"
        )
        try:
            if is_chat:
                # Start the session before reading the body or contacting the
                # upstream so every exit path has a matching prompt_end event.
                pid, process = client_process(self.client_address)
                parser = SSEParser(self.server.event_queue, uuid.uuid4().hex,
                                   pid=pid, process=process)
            body = self._request_body()
            if parser is not None:
                # Inspect a copy for the estimate; the original bytes are still
                # forwarded to the upstream unchanged below.
                parser.set_prompt_text(prompt_text_from_request(body))
            if (self.server.starter is not None and self.command == "POST"
                    and urlsplit(self.path).path.startswith("/v1/")):
                ensure_upstream(self.server.upstream, self.server.starter)
            connection = self._upstream_connection()
            connection.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
            names = {name.lower() for name, _ in self.headers.items()}
            for name, value in self.headers.items():
                connection.putheader(name, value)
            if body is not None and "content-length" not in names and "transfer-encoding" not in names:
                connection.putheader("Content-Length", str(len(body)))
            if "host" not in names:
                parts = urlsplit(self.server.upstream)
                connection.putheader("Host", parts.netloc)
            connection.endheaders(body)
            stop_watch = threading.Event()
            watcher = threading.Thread(target=self._watch_disconnect, args=(connection, stop_watch), daemon=True)
            watcher.start()
            response = connection.getresponse()
            self._send_response(response)
            response_started = True
            read = getattr(response, "read1", response.read)
            while True:
                chunk = read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                if parser is not None:
                    try:
                        parser.feed(chunk)
                    except Exception:
                        pass
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except OSError:
            self.close_connection = True
            if not response_started:
                try:
                    self.send_error(502)
                except Exception:
                    pass
        except Exception:
            if not response_started:
                try:
                    self.send_error(502)
                except Exception:
                    pass
        finally:
            if stop_watch is not None:
                stop_watch.set()
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            if connection is not None:
                connection.close()
            if watcher is not None:
                watcher.join(timeout=0.2)
            if parser is not None:
                try:
                    parser.close()
                except Exception:
                    try:
                        parser.finish()
                    except Exception:
                        pass


class RelayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, upstream, events, starter=None):
        self.starter = starter
        self.upstream = upstream
        self.event_queue = events
        self.active = 0  # requests being handled right now
        self.active_lock = threading.Lock()
        super().__init__(address, RelayHandler)


def create_server(port=None, upstream=None, events=None, starter=None):
    if port is None:
        port = int(os.environ.get("LIVECODE_PORT", "8081"))
    if upstream is None:
        upstream = os.environ.get("LIVECODE_UPSTREAM", DEFAULT_UPSTREAM)
    if starter is None and upstream == DEFAULT_UPSTREAM:
        starter = start_gufo
    if events is None:
        events = event_queue
    return RelayServer(("127.0.0.1", port), upstream, events, starter)


def main():
    try:
        server = create_server()
    except OSError:
        return
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
