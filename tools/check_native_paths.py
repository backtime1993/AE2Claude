"""Fail a release build if its native binaries record a Windows user profile."""
import argparse
from pathlib import Path
import zipfile


def check(name, data, private_roots):
    lower = data.lower()
    for encoding in ("utf-8", "utf-16le"):
        sep = chr(92).encode(encoding)
        normalized = lower.replace("/".encode(encoding), sep).replace(sep + sep, sep)
        if sep + "users".encode(encoding) + sep in normalized:
            raise ValueError(f"User profile directory in {name}")
        for root in private_roots:
            prefix = str(root).replace("/", chr(92)).rstrip(chr(92)).lower()
            if prefix.encode(encoding) in normalized:
                raise ValueError(f"Private build directory in {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--private-root", action="append", type=Path, default=[],
                        help="Additional local build directory to exclude (repeatable)")
    args = parser.parse_args()
    for path in args.inputs:
        if path.suffix.lower() in {".whl", ".zip"}:
            with zipfile.ZipFile(path) as archive:
                names = [name for name in archive.namelist() if name.endswith(".pyd")
                         or name.endswith("/AE2Claude.aex")]
                if not names:
                    raise ValueError(f"No native release binaries in {path.name}")
                for name in names:
                    check(name, archive.read(name), args.private_root)
        else:
            check(path.name, path.read_bytes(), args.private_root)


if __name__ == "__main__":
    main()
