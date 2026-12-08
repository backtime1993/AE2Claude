"""Build distributions with portable source paths in the Rust extensions."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    root = Path(__file__).resolve().parents[1]
    home = Path.home()
    # rustc gives the last matching mapping precedence.
    paths = [(home, "/build/home"), (Path(tempfile.gettempdir()), "/build/tmp"),
             (Path(os.getenv("CARGO_HOME") or home / ".cargo"), "/build/cargo"),
             (Path(os.getenv("RUSTUP_HOME") or home / ".rustup"), "/build/rustup"),
             (root, "/build/ae2claude")]
    env = os.environ.copy()
    flags = (env["CARGO_ENCODED_RUSTFLAGS"].split("\x1f") if env.get("CARGO_ENCODED_RUSTFLAGS")
             else env.get("RUSTFLAGS", "").split())
    for path, replacement in paths:
        for spelling in dict.fromkeys([str(path.absolute()), str(path.resolve())]):
            flags.append(f"--remap-path-prefix={spelling}={replacement}")
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    subprocess.run(["uv", "build", *sys.argv[1:]], cwd=root, env=env, check=True)


if __name__ == "__main__":
    main()
