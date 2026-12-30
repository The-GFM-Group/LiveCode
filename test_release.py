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
            self.assertIn("LiveCode/melior_logo.png", names)
            self.assertIn("LiveCode/melior_logo.ico", names)
            self.assertFalse(any(".livecode_config" in item for item in names))
            self.assertFalse(any(item.endswith(".pid") for item in names))


if __name__ == "__main__":
    unittest.main()
