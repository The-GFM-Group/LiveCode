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

import tempfile
import unittest
from pathlib import Path
import zipfile

import release


class ReleaseTests(unittest.TestCase):
    def test_release_contains_only_the_app_and_docs(self):
        with tempfile.TemporaryDirectory() as name:
            output = Path(name) / "LiveCode.zip"
            release.build_release(output)
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
            self.assertIn("LiveCode/viewer.py", names)
            self.assertIn("LiveCode/start-livecode.bat", names)
            self.assertIn("LiveCode/README.md", names)
            self.assertIn("LiveCode/LICENSE", names)
            self.assertIn("LiveCode/melior_logo.png", names)
            self.assertIn("LiveCode/melior_logo.ico", names)
            self.assertFalse(any(".livecode_config" in item for item in names))
            self.assertFalse(any(item.endswith(".pid") for item in names))


if __name__ == "__main__":
    unittest.main()
