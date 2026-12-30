"""Build a clean LiveCode ZIP for a GitHub release."""
import argparse
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parent
RELEASE_FILES = (
    "launcher.py",
    "viewer.py",
    "relay.py",
    "partial_json.py",
    "reload.py",
    "melior_logo.png",
    "melior_logo.ico",
    "melior_logo.svg",
    "start-livecode.bat",
    "start-livecode.vbs",
    "README.md",
    "SPEC.md",
)


def build_release(output):
    output = Path(output)
    missing = [name for name in RELEASE_FILES if not (ROOT / name).is_file()]
    if missing:
        raise FileNotFoundError("Missing release files: " + ", ".join(missing))
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in RELEASE_FILES:
            archive.write(ROOT / name, arcname=f"LiveCode/{name}")
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", default=str(ROOT / "dist" / "LiveCode.zip"),
        help="ZIP path (default: dist/LiveCode.zip)",
    )
    args = parser.parse_args(argv)
    print(build_release(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
