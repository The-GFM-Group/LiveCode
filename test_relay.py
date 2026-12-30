import http.client
import json
import queue
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import relay
from partial_json import extract_string


def tool_delta(index, ident, name, arguments):
    function = {"arguments": arguments}
    if name is not None:
        function["name"] = name
    return {"tool_calls": [{"index": index, "id": ident, "function": function}]}


def sse(delta):
    payload = json.dumps({"choices": [{"delta": delta}]}, separators=(",", ":"))
    return ("data: " + payload + "\n\n").encode()


def upstream_chunks(mode):
    if mode == "write":
        parts = [
            tool_delta(0, "w", "write", '{"filePath":"C:\\\\a.py","content":"def f():'),
            tool_delta(0, "w", None, "\\"),
            tool_delta(0, "w", None, "n    re"),
            tool_delta(0, "w", None, "\\u0041"),
            tool_delta(0, "w", None, '"}'),
        ]
    else:
        parts = [
            tool_delta(1, "e", "edit", '{"filePath":"C:\\\\a.py","oldString":"old","newString":"ne'),
            tool_delta(1, "e", None, "w"),
            tool_delta(1, "e", None, '"}'),
        ]
    raw = b"".join(sse(part) for part in parts)
    return [raw[i:i + 11] for i in range(0, len(raw), 11)]


class UpstreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        request = self.rfile.read(length)
        try:
            mode = json.loads(request).get("mode", "write")
        except Exception:
            mode = "bad"
        if mode == "bad":
            body = b"bad request"
            self.send_response(400)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Upstream", "yes")
            self.send_header("X-Seen", self.headers.get("X-Test", ""))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        for chunk in upstream_chunks(mode):
            self.wfile.write(chunk)
            self.wfile.flush()
            time.sleep(0.002)


class PartialJsonTests(unittest.TestCase):
    def test_decodes_escapes_and_partial_value(self):
        buf = r'{"content":"a\"b\\c\/d\b\f\n\r\t\u0041'
        self.assertEqual(extract_string(buf, "content"), 'a"b\\c/d\b\f\n\r\tA')
        self.assertEqual(extract_string('{"content":"abc', "content"), "abc")
        self.assertIsNone(extract_string('{"content":', "content"))

    def test_incomplete_escapes_are_ignored(self):
        self.assertEqual(extract_string('{"content":"abc\\', "content"), "abc")
        self.assertEqual(extract_string(r'{"content":"abc\u12', "content"), "abc")

    def test_surrogate_pairs_wait_for_both_halves(self):
        self.assertEqual(extract_string(r'{"content":"A\uD83D', "content"), "A")
        self.assertEqual(extract_string(r'{"content":"A\uD83D\uDE', "content"), "A")
        self.assertEqual(extract_string(r'{"content":"A\uD83D\uDE00', "content"), "A😀")

    def test_field_inside_another_string_is_ignored(self):
        prefix = json.dumps({"other": '"content":"bad"'})[:-1]
        self.assertEqual(extract_string(prefix + ', "content":"good"', "content"), "good")

    def test_nested_values_are_skipped(self):
        buf = '{"other":{"content":"bad"},"content":"yes"'
        self.assertEqual(extract_string(buf, "content"), "yes")


class RelayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
        cls.upstream_thread = threading.Thread(target=lambda: cls.upstream.serve_forever(poll_interval=0.01), daemon=True)
        cls.upstream_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.upstream_thread.join()

    def setUp(self):
        self.events = queue.Queue()
        self.server = relay.create_server(
            port=0,
            upstream=f"http://127.0.0.1:{self.upstream.server_port}",
            events=self.events,
        )
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, mode):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request(
            "POST",
            "/v1/chat/completions",
            body=json.dumps({"mode": mode}),
            headers={"Content-Type": "application/json", "X-Test": "forwarded"},
        )
        response = connection.getresponse()
        body = response.read()
        headers = {name.lower(): value for name, value in response.getheaders()}
        status = response.status
        connection.close()
        return status, headers, body

    def collect_events(self):
        result = []
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=0.1)
            except queue.Empty:
                if any(item[0] == "end" for item in result):
                    break
                continue
            result.append(event)
        return result

    def test_write_stream_bytes_and_events(self):
        status, headers, body = self.request("write")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"".join(upstream_chunks("write")))
        self.assertEqual(headers.get("content-type"), "text/event-stream")
        events = self.collect_events()
        starts = [event for event in events if event[0] == "start"]
        self.assertEqual(len(starts), 1)
        key = starts[0][1]
        updates = [event for event in events if event[0] == "update" and event[1] == key]
        self.assertEqual(updates[-1][2], "C:\\a.py")
        self.assertEqual(updates[-1][4], "def f():\n    reA")
        self.assertIn(("end", key), events)

    def test_edit_stream_bytes_and_events(self):
        status, _, body = self.request("edit")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"".join(upstream_chunks("edit")))
        events = self.collect_events()
        starts = [event for event in events if event[0] == "start"]
        self.assertEqual(len(starts), 1)
        key = starts[0][1]
        updates = [event for event in events if event[0] == "update" and event[1] == key]
        self.assertEqual(updates[-1][2:5], ("C:\\a.py", "old", "new"))
        self.assertIn(("end", key), events)

    def test_error_response_and_headers_pass_through(self):
        status, headers, body = self.request("bad")
        self.assertEqual(status, 400)
        self.assertEqual(body, b"bad request")
        self.assertEqual(headers.get("x-upstream"), "yes")
        self.assertEqual(headers.get("x-seen"), "forwarded")


class StartOnDemandTests(unittest.TestCase):
    def test_starts_only_when_off(self):
        import relay
        calls = []
        real = relay.healthy
        state = {"up": False}
        relay.healthy = lambda upstream: state["up"]
        try:
            def starter():
                calls.append(1)
                state["up"] = True
            relay.ensure_upstream("http://127.0.0.1:1", starter)
            relay.ensure_upstream("http://127.0.0.1:1", starter)
        finally:
            relay.healthy = real
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
