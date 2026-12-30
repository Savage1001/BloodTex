"""Attach the AMS Type 1 fonts and their license to a local BloodTex build.

Pass an unmodified CTAN amsfonts.zip. No download, install, or source changes
are performed. The ordinary ZIP stored at the end of the executable can be
read with a ZIP utility. Only fonts used by a document enter its PDF.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil
import tempfile
from zipfile import ZIP_STORED, ZipFile, ZipInfo, is_zipfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://mirrors.ctan.org/fonts/amsfonts.zip"
AMS_SHA256 = "aaab3930b952128b7ed65260144493eb3d88cb063b50da1f90272e23c7e08ba2"


def font_files():
    names = set()
    for file in ("metrics.blood", "mathmetrics.blood"):
        names.update(re.findall(r'([a-z0-9]+\.pfb)"', (ROOT / file).read_text(encoding="utf-8")))
    if not names or len(names) > 255:
        raise ValueError("Unexpected number of Computer Modern faces")
    return sorted(names)


def package(binary, fonts, destination, *, editor=False):
    binary = binary.resolve(strict=True)
    fonts = fonts.resolve(strict=True)
    destination = destination.resolve()
    if destination in (binary, fonts) or destination.exists():
        raise ValueError("Choose an unused output path separate from the input files")
    if is_zipfile(binary):
        raise ValueError("Expected a plain blood build executable")
    if sha256(fonts.read_bytes()).hexdigest() != AMS_SHA256:
        raise ValueError(f"Expected CTAN amsfonts.zip with SHA-256 {AMS_SHA256}")
    members = font_files()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        artifact = Path(temp) / binary.name
        shutil.copy(binary, artifact)
        with ZipFile(fonts) as source, ZipFile(artifact, "a", allowZip64=False) as bundle:
            entries = [("OFL.txt", "amsfonts/doc/OFL.txt")]
            entries.extend((name, f"amsfonts/pfb/{name}") for name in members)
            for key, path in entries:
                data = source.read(path)
                if key.endswith(".pfb") and (not data.startswith(b"\x80\x01") or
                                             b"Open Font License" not in data[:1024]):
                    raise ValueError(f"Unexpected AMS font program {key}")
                info = ZipInfo(key, (2009, 7, 13, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, data, compress_type=ZIP_STORED)
            if editor:
                settings = ZipInfo("SyncTeX", (2009, 7, 13, 0, 0, 0))
                settings.create_system = 3
                settings.external_attr = 0o100644 << 16
                bundle.writestr(settings, b"1", compress_type=ZIP_STORED)
        expected = ["OFL.txt", *members]
        if editor:
            expected.append("SyncTeX")
        with ZipFile(artifact) as check:
            if check.testzip() is not None or check.namelist() != expected:
                raise ValueError("Invalid font bundle")
        with artifact.open("rb") as src, destination.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        shutil.copymode(artifact, destination)
    digest = sha256(destination.read_bytes()).hexdigest()
    print(f"{destination} ({destination.stat().st_size:,} bytes, {len(members)} faces, OFL 1.1)")
    print(f"SHA-256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, required=True, help="unpacked blood build output")
    parser.add_argument("--amsfonts", type=Path, required=True, help=f"source archive from {SOURCE}")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor", action="store_true",
                        help="enable compressed SyncTeX by default for editor integrations")
    args = parser.parse_args()
    package(args.bloodtex, args.amsfonts, args.output, editor=args.editor)

