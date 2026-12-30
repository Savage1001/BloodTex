"""Assemble public GitHub Release artifacts from two portable BloodTex builds.

Takes an already-built regular portable executable and an already-built
--editor portable executable (produced by tests/package_portable.py) and
writes only public release assets into an unused output directory:

  bloodtex.exe                        Standalone portable CLI binary
  bloodtex-refract.exe                Editor-integration binary (SyncTeX default)
  BloodTex-<version>-windows-x64.zip  ZIP containing bloodtex.exe, refract/bloodtex.exe and notes
  OFL.txt                             SIL OFL 1.1 extracted from the binary overlay
  README.txt                          Short public usage and verification notes
  SHA256SUMS.txt                      SHA-256 digests for the public files above

No local paths, credentials, PDFs, source samples, or private data are included.
"""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo, is_zipfile


from package_portable import font_files


ROOT = Path(__file__).resolve().parents[1]
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
DRIVE_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\")
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
README_TEMPLATE = """BloodTex {version} (Windows x64, experimental)
Built with Blood {toolchain}.

BloodTex is a native experimental Windows x64 LaTeX subset compiler with
bundled AMS Computer Modern Type 1 fonts (SIL OFL 1.1), graphicx image/PDF
overlays, TikZ drawing primitives, and SyncTeX support. It does not claim
full LaTeX2e / TeX Live parity.

Files in this release
---------------------
  bloodtex.exe              Standalone portable CLI executable
  bloodtex-refract.exe      Editor bundle (compressed SyncTeX enabled by default)
  {archive_name}
                            ZIP containing bloodtex.exe, refract/bloodtex.exe and notes
  OFL.txt                   SIL Open Font License 1.1 for the bundled fonts
  README.txt                These usage notes
  SHA256SUMS.txt            SHA-256 checksums for the other GitHub assets

Usage
-----
  bloodtex.exe --version
  bloodtex.exe --font-license
  bloodtex.exe --help
  bloodtex.exe paper.tex
  bloodtex.exe -o build\\paper.pdf paper.tex

Useful options
  -o, --output <path>       Write PDF to the given path
  -jobname=<name>           Set the output file stem
  -output-directory=<dir>   Write outputs to an existing directory
  -draftmode                Run layout and write sidecars without a PDF
  -synctex=<1|-1|0>         Write gzip, plain, or no source map
  -recorder                 Record TeX inputs and outputs in .fls
  -interaction=batchmode    Suppress terminal output
  -no-shell-escape          Disable shell execution (always active)

Notes
-----
- Keep the executable intact. Tools that strip executable overlays remove
  the bundled fonts and license.
- No proprietary Windows fonts are bundled. Use system/project TrueType fonts
  or BLOODTEX_FONTS_DIR when using fontspec.
- Shell escape is always disabled.
- Use SHA256SUMS.txt to verify the original GitHub downloads.
    Get-FileHash -Algorithm SHA256 bloodtex.exe
    sha256sum -c SHA256SUMS.txt
"""


def read_toolchain_version():
    text = (ROOT / "package.blood").read_text(encoding="utf-8")
    match = re.search(r'toolchain:\s*"([^"]+)"', text)
    if not match:
        raise ValueError("Could not determine Blood toolchain version from package.blood")
    return match.group(1)


def normalize_version(value):
    version = value.strip()
    if version.startswith("v"):
        version = version[1:]
    if not SEMVER_RE.fullmatch(version):
        raise ValueError(f"Expected semantic version like 0.0.1, got: {value!r}")
    return version


def sha256_file(path):
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_portable_overlay(path, *, expect_editor):
    if not is_zipfile(path):
        raise ValueError(f"Expected a portable ZIP-appended executable: {path.name}")
    with ZipFile(path, "r") as bundle:
        bad = bundle.testzip()
        if bad is not None:
            raise ValueError(f"Corrupt ZIP entry {bad!r} in {path.name}")
        if bundle.comment:
            raise ValueError(f"Unexpected ZIP comment in {path.name}")
        names = bundle.namelist()
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate ZIP entries in {path.name}")
        for info in bundle.infolist():
            if info.compress_type != ZIP_STORED:
                raise ValueError(f"Entry {info.filename!r} in {path.name} is not ZIP_STORED")
            if info.flag_bits != 0 or info.extra or info.comment:
                raise ValueError(f"Unexpected ZIP flags/metadata on {info.filename!r} in {path.name}")
        allowed = {n for n in names if n == "OFL.txt" or n == "SyncTeX" or n.endswith(".pfb")}
        unexpected = sorted(set(names) - allowed)
        if unexpected:
            raise ValueError(f"Unexpected non-public entries in {path.name}: {unexpected}")
        if "OFL.txt" not in names:
            raise ValueError(f"Missing OFL.txt in {path.name}")
        pfb_names = sorted(n for n in names if n.endswith(".pfb"))
        if pfb_names != sorted(font_files()):
            raise ValueError(f"Expected the exact set of AMS font programs in {path.name}")
        has_synctex = "SyncTeX" in names
        if expect_editor and not has_synctex:
            raise ValueError(f"Editor executable {path.name} is missing SyncTeX flag entry")
        if not expect_editor and has_synctex:
            raise ValueError(f"Standalone executable {path.name} must not include SyncTeX flag entry")
        if expect_editor and bundle.read("SyncTeX") != b"1":
            raise ValueError(f"Editor executable {path.name} has unexpected SyncTeX entry content")
        ofl = bundle.read("OFL.txt")
        if not ofl or b"SIL OPEN FONT LICENSE" not in ofl.upper():
            raise ValueError(f"OFL.txt in {path.name} does not contain SIL Open Font License text")
        entry_hashes = {n: sha256(bundle.read(n)).hexdigest() for n in names if n != "SyncTeX"}
        return ofl, entry_hashes


def run_isolated(exe, flag, cwd):
    empty_path = cwd / "empty-path"
    empty_path.mkdir(exist_ok=True)
    env = {"PATH": str(empty_path)}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    proc = subprocess.run(
        [str(exe), flag],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=15,
    )
    if proc.returncode != 0:
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{exe.name} {flag} exited {proc.returncode}: {out}")
    return proc.stdout


def verify_binary_cli(exe, expected_version, expected_ofl, cwd):
    reported = run_isolated(exe, "--version", cwd).decode("utf-8", errors="replace").strip()
    if reported != expected_version:
        raise ValueError(
            f"{exe.name} --version returned {reported!r}, expected {expected_version!r}"
        )
    license_out = run_isolated(exe, "--font-license", cwd)
    if license_out.replace(b"\r\n", b"\n") != expected_ofl.replace(b"\r\n", b"\n"):
        raise ValueError(f"{exe.name} --font-license output does not match embedded OFL.txt")


def validate_public_text(name, text):
    if DRIVE_PATH_RE.search(text) or "/Users/" in text or "Users\\" in text:
        raise ValueError(f"Local filesystem path detected in public file {name}")


def write_release_zip(zip_path, standalone_path, editor_path, ofl_path, readme_path):
    entries = [
        ("bloodtex.exe", standalone_path),
        ("refract/bloodtex.exe", editor_path),
        ("OFL.txt", ofl_path),
        ("README.txt", readme_path),
    ]
    with ZipFile(zip_path, "w", allowZip64=False) as archive:
        for arcname, src in entries:
            info = ZipInfo(arcname, FIXED_ZIP_TIME)
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, src.read_bytes(), compress_type=ZIP_DEFLATED)
    with ZipFile(zip_path, "r") as check:
        if check.testzip() is not None:
            raise ValueError(f"Corrupt release archive: {zip_path.name}")
        if check.namelist() != [name for name, _ in entries]:
            raise ValueError(f"Unexpected ZIP members in {zip_path.name}: {check.namelist()}")


def package_release(standalone, editor, output_dir, version, toolchain=None, archive_name=None):
    version = normalize_version(version)
    toolchain = (toolchain or read_toolchain_version()).strip()
    if not SEMVER_RE.fullmatch(toolchain):
        raise ValueError(f"Invalid toolchain version: {toolchain!r}")
    archive_name = archive_name or f"BloodTex-{version}-windows-x64.zip"
    if not archive_name.endswith(".zip") or Path(archive_name).name != archive_name:
        raise ValueError(f"Archive name must be a plain .zip filename: {archive_name!r}")

    standalone = standalone.resolve(strict=True)
    editor = editor.resolve(strict=True)
    output_dir = output_dir.resolve()
    if not standalone.is_file() or not editor.is_file():
        raise ValueError("Both --standalone and --editor must be existing files")
    if standalone == editor:
        raise ValueError("Standalone and editor executables must be distinct builds")
    if output_dir.exists():
        if not output_dir.is_dir() or any(output_dir.iterdir()):
            raise ValueError("Output directory must not already exist or must be empty")
    for inp in (standalone, editor):
        if inp.is_relative_to(output_dir):
            raise ValueError("Output directory must not contain input executables")

    ofl_standalone, hashes_standalone = inspect_portable_overlay(standalone, expect_editor=False)
    ofl_editor, hashes_editor = inspect_portable_overlay(editor, expect_editor=True)
    if ofl_standalone != ofl_editor or hashes_standalone != hashes_editor:
        raise ValueError("Standalone and editor font overlays must match (aside from SyncTeX)")

    expected_cli_version = f"BloodTex {version} (Blood {toolchain})"
    readme_text = README_TEMPLATE.format(
        version=version,
        toolchain=toolchain,
        archive_name=archive_name,
    )
    validate_public_text("README.txt", readme_text)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bloodtex-release-", dir=output_dir.parent) as tmp:
        stage = Path(tmp) / "stage"
        probe = Path(tmp) / "probe"
        stage.mkdir()
        probe.mkdir()

        verify_binary_cli(standalone, expected_cli_version, ofl_standalone, probe)
        verify_binary_cli(editor, expected_cli_version, ofl_editor, probe)

        out_standalone = stage / "bloodtex.exe"
        # GitHub Release assets have a flat namespace. Keep the folder inside the ZIP.
        out_editor = stage / "bloodtex-refract.exe"
        out_zip = stage / archive_name
        out_ofl = stage / "OFL.txt"
        out_readme = stage / "README.txt"
        out_sums = stage / "SHA256SUMS.txt"

        shutil.copy2(standalone, out_standalone)
        shutil.copy2(editor, out_editor)
        out_ofl.write_bytes(ofl_standalone)
        out_readme.write_text(readme_text, encoding="utf-8", newline="\n")

        write_release_zip(out_zip, out_standalone, out_editor, out_ofl, out_readme)

        public_files = sorted([
            "OFL.txt",
            "README.txt",
            archive_name,
            "bloodtex.exe",
            "bloodtex-refract.exe",
        ])
        checksum_lines = [f"{sha256_file(stage / rel)}  {rel}" for rel in public_files]
        out_sums.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8", newline="\n")

        expected_all = set(public_files) | {"SHA256SUMS.txt"}
        actual_all = {
            p.relative_to(stage).as_posix()
            for p in stage.rglob("*")
            if p.is_file()
        }
        if actual_all != expected_all:
            raise ValueError(f"Unexpected staged files: {sorted(actual_all ^ expected_all)}")

        if output_dir.exists():
            output_dir.rmdir()
        stage.rename(output_dir)

    print(f"Packaged BloodTex {version} (Blood {toolchain}) public release assets:")
    for rel in sorted(expected_all):
        target = output_dir / rel
        print(f"  {rel} ({target.stat().st_size:,} bytes)  {sha256_file(target)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="BloodTex release version (e.g. 0.0.1)")
    parser.add_argument("--standalone", type=Path, required=True,
                        help="already-built regular portable bloodtex.exe")
    parser.add_argument("--editor", type=Path, required=True,
                        help="already-built --editor portable bloodtex.exe")
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="unused or empty directory for public release files")
    parser.add_argument("--toolchain", default=None,
                        help="expected Blood toolchain version (defaults to package.blood)")
    parser.add_argument("--archive-name", default=None,
                        help="release ZIP filename (default: BloodTex-<version>-windows-x64.zip)")
    args = parser.parse_args()
    package_release(
        args.standalone,
        args.editor,
        args.output_dir,
        args.version,
        toolchain=args.toolchain,
        archive_name=args.archive_name,
    )


if __name__ == "__main__":
    main()
