"""Small, isolated harness for comparing documents with a local LaTeX engine."""

from functools import lru_cache
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXE = ROOT / ("bloodtex.exe" if sys.platform == "win32" else "bloodtex")


@lru_cache(maxsize=None)
def latex_options(engine):
    version = subprocess.check_output(
        [str(engine), "--version"], timeout=15, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    options = ["-interaction=nonstopmode", "-halt-on-error"]
    if b"miktex" in version.lower():
        options.extend(["-disable-installer", "-disable-write18"])
    else:
        options.append("-no-shell-escape")
    return options


def compile_tex(engine, folder, tex, *, reference=False, passes=1, name="body", files=None,
                args=(), timeout=30):
    """Write a fresh job, disallow shell escape in reference engines and check its output."""
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / f"{name}.tex"
    for path, data in (files or {}).items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            target.write_bytes(data)
        else:
            target.write_text(data, encoding="utf-8", newline="\n")
    source.write_text(tex, encoding="utf-8", newline="\n")
    resolved = shutil.which(str(engine)) or Path(engine).resolve(strict=True)
    command = [str(resolved)]
    if reference:
        command += latex_options(resolved)
    command.extend(args)
    command.append(source.name)
    for i in range(passes):
        proc = subprocess.run(
            command, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, stdin=subprocess.DEVNULL, check=False,
        )
        log = proc.stdout.decode("utf-8", errors="replace")
        (folder / f"{name}-pass{i+1}.txt").write_text(log, encoding="utf-8")
        if proc.returncode:
            raise RuntimeError(f"{source.name} exited {proc.returncode}\n{log[-1400:]}")
    target = source.with_suffix(".pdf")
    if not target.is_file() or not target.stat().st_size:
        raise RuntimeError(f"{command[0]} produced no PDF")
    return target


def require_engines(parser, args):
    args.bloodtex = args.bloodtex.resolve()
    if not args.bloodtex.is_file() or not args.pdflatex or not shutil.which(args.pdflatex):
        parser.error("build BloodTex and install pdfLaTeX or pass --bloodtex and --pdflatex")

