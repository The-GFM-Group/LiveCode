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

import json


def _space(buf, i):
    while i < len(buf) and buf[i] in " \t\r\n":
        i += 1
    return i


def _key_string(buf, start):
    i = start + 1
    while i < len(buf):
        if buf[i] == '"':
            try:
                return json.loads(buf[start:i + 1]), i + 1
            except (ValueError, TypeError):
                return None
        if buf[i] == "\\":
            i += 2
        else:
            i += 1
    return None


def _skip_value(buf, i):
    depth = 0
    string = False
    while i < len(buf):
        c = buf[i]
        if string:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                string = False
        elif c == '"':
            string = True
        elif c in "{[":
            depth += 1
        elif c in "}]":
            if depth == 0:
                return i
            depth -= 1
        elif c == "," and depth == 0:
            return i
        i += 1
    return len(buf)


def _partial_string(buf, i):
    out = []
    escapes = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
    while i < len(buf):
        c = buf[i]
        if c == '"':
            break
        if c != "\\":
            out.append(c)
            i += 1
            continue
        if i + 1 >= len(buf):
            break
        kind = buf[i + 1]
        if kind in escapes:
            out.append(escapes[kind])
            i += 2
            continue
        if kind != "u" or i + 6 > len(buf):
            break
        digits = buf[i + 2:i + 6]
        try:
            value = int(digits, 16)
        except ValueError:
            break
        i += 6
        if 0xD800 <= value <= 0xDBFF:
            if i >= len(buf) or buf[i] != "\\":
                continue
            if i + 1 >= len(buf):
                break
            if buf[i + 1] != "u":
                continue
            if i + 6 > len(buf):
                break
            try:
                low = int(buf[i + 2:i + 6], 16)
            except ValueError:
                break
            if 0xDC00 <= low <= 0xDFFF:
                out.append(chr(0x10000 + ((value - 0xD800) << 10) + low - 0xDC00))
                i += 6
            continue
        if not 0xDC00 <= value <= 0xDFFF:
            out.append(chr(value))
    return "".join(out)


def extract_string(buf: str, key: str) -> str | None:
    i = _space(buf, 0)
    if i >= len(buf) or buf[i] != "{":
        return None
    i += 1
    while True:
        i = _space(buf, i)
        while i < len(buf) and buf[i] == ",":
            i = _space(buf, i + 1)
        if i >= len(buf) or buf[i] == "}":
            return None
        if buf[i] != '"':
            return None
        parsed = _key_string(buf, i)
        if parsed is None:
            return None
        name, i = parsed
        i = _space(buf, i)
        if i >= len(buf) or buf[i] != ":":
            return None
        i = _space(buf, i + 1)
        if i >= len(buf):
            return None
        if name == key:
            if buf[i] != '"':
                return None
            return _partial_string(buf, i + 1)
        i = _skip_value(buf, i)
        if i >= len(buf) or buf[i] != ",":
            return None
        i += 1
