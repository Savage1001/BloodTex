"""Exercise BloodTex through Refract's single-file compiler and retained PDF preview.

The host source is read-only. Tests run out of a temporary directory and
use Cargo's existing offline cache. The host revision must include the
BloodTex engine and its native/src/tex/bloodtex.rs adapter.
"""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from tex_oracle import DEFAULT_EXE


HERE = Path(__file__).resolve().parent
HOST_TEST = Path("native/src/tex/tests.rs")
ADAPTER = Path("native/src/tex/bloodtex.rs")


def stage(source, binary, dest):
    """Make a minimal copy of the host build inputs, including local edits."""
    if not (source / ADAPTER).is_file():
        raise ValueError(f"Missing {ADAPTER} in the selected Refract revision")
    files = subprocess.check_output(
        ["git", "--no-optional-locks", "-C", str(source), "ls-files", "-z"]
    ).decode("utf-8").strip("\0").split("\0")
    for name in sorted(set(files + [ADAPTER.as_posix()])):
        if not name.startswith(("native/", ".cargo/", "resources/")) and name not in (
                "rust-toolchain.toml", "VERSION", "LICENSE", "README.md"):
            continue
        resource, target = source / name, dest / name
        if not resource.resolve().is_relative_to(source) or not target.resolve().is_relative_to(dest):
            raise ValueError(f"Unexpected path outside snapshot: {name}")
        if not resource.is_file() or resource.suffix.lower() == ".exe":
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(resource, target)
    (dest / "resources").mkdir(exist_ok=True)
    shutil.copyfile(binary, dest / "resources/bloodtex.exe")
    with (dest / HOST_TEST).open("ab") as file:
        file.write(b"\n" + (HERE / "refract_native.rs").read_bytes())
    # Enable the existing WinRT binding without building the desktop UI.
    manifest = dest / "native/Cargo.toml"
    contents = manifest.read_bytes()
    if b"[features]" not in contents:
        raise ValueError("Expected a native Cargo package with feature declarations")
    manifest.write_bytes(contents.replace(
        b"[features]", b'[features]\nbloodtex-test = ["dep:windows"]', 1))


def verify(args):
    source = args.refract_source.resolve(strict=True)
    binary = args.bloodtex.resolve(strict=True)
    if not binary.is_file():
        raise ValueError("Expected path to the BloodTex executable")
    print(f"Staging {binary.name} SHA-256 {sha256(binary.read_bytes()).hexdigest()}", flush=True)
    scratch = Path(tempfile.gettempdir()).resolve()
    if scratch.is_relative_to(source):
        raise ValueError("Select a temporary directory outside the host checkout")
    with tempfile.TemporaryDirectory(prefix="bloodtex host ", dir=scratch) as tmp:
        root = Path(tmp).resolve()
        dest = root / "refract"
        stage(source, binary, dest)
        env = os.environ.copy()
        if args.editor:
            env["BLOODTEX_TEST_EDITOR"] = "1"
        else:
            env.pop("BLOODTEX_TEST_EDITOR", None)
        temp = root / "temp with spaces"
        temp.mkdir()
        for key in ("TMP", "TEMP", "TMPDIR"):
            env[key] = str(temp)
        target = (args.target_dir or root / "target").resolve()
        if target.is_relative_to(source):
            raise ValueError("Cargo target directory must be outside the host checkout")
        env["CARGO_TARGET_DIR"] = str(target)
        env["CARGO_PROFILE_DEV_DEBUG"] = "0"
        env["CARGO_TERM_COLOR"] = "never"
        command = ["cargo", "test", "--no-default-features", "--features",
                   "portable-pdf,pdf-text,pdf-links,bloodtex-test", "--locked",
                   "--offline", "--lib", "bloodtex_", "--", "--nocapture"]
        if args.project:
            sample = args.project.resolve(strict=True)
            if (not sample.is_file() or sample.suffix.lower() != ".tex"
                    or root.is_relative_to(sample.parent)):
                raise ValueError("Choose a .tex root in a separate sample project directory")
            env["BLOODTEX_TEST_ROOT"] = str(sample)
            env["BLOODTEX_TEST_PAGES"] = str(args.pages)
            command.append("--include-ignored")
        subprocess.run(command, cwd=dest / "native", env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--refract-source", type=Path, required=True)
    parser.add_argument("--target-dir", type=Path, help="optional persistent Cargo build cache outside Refract")
    parser.add_argument("--project", type=Path, help="copy an additional sample project beside this .tex file")
    parser.add_argument("--pages", type=int, help="expected page count for the additional project")
    parser.add_argument("--editor", action="store_true",
                        help="exercise native SyncTeX navigation with an editor bundle")
    options = parser.parse_args()
    if (options.project is None) != (options.pages is None) or (
            options.pages is not None and options.pages < 1):
        parser.error("provide both --project and a positive --pages count")
    verify(options)

