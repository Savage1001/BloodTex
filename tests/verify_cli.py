"""Exercise the built CLI in a clean job directory, including output safety."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE


def verify(exe, root):
    main = root / "main.tex"
    include = root / "part.tex"
    output = root / "build output"
    output.mkdir()
    title = r"\documentclass{article}\begin{document}Job \jobname.\input{part}\end{document}"
    main.write_text(title, encoding="utf-8")
    include.write_text("Body text.", encoding="utf-8")
    count = 0

    def run(*args, fail=False):
        nonlocal count
        proc = subprocess.run([str(exe), *map(str, args)], cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=15)
        output_text = proc.stdout.decode("utf-8", errors="replace")
        if fail == (proc.returncode == 0):
            raise RuntimeError(f"{args} exited {proc.returncode}\n{output_text}")
        if main.read_text(encoding="utf-8") != title or include.read_text(encoding="utf-8") != "Body text.":
            raise RuntimeError("Source was modified")
        count += 1
        return output_text

    assert "BloodTex" in run("--version")
    assert "-jobname" in run("-help")
    args = ["-file-line-error", "-interaction=nonstopmode", "-halt-on-error",
            "-no-shell-escape", "-output-directory=build output", "-jobname=chapter", "-recorder"]
    run(*args, "main")
    for suffix in [".pdf", ".log", ".aux", ".fls"]:
        assert (output / ("chapter" + suffix)).is_file(), suffix
    with mu.open(output / "chapter.pdf") as doc:
        text = " ".join(doc[0].get_text().split())
        assert "Job chapter." in text and "Body text." in text, text
    record = (output / "chapter.fls").read_text(encoding="utf-8").replace("\\", "/")
    for entry in ["INPUT main.tex", "INPUT part.tex", "OUTPUT build output/chapter.pdf"]:
        assert entry in record, record
    old_pdf = (output / "chapter.pdf").read_bytes()
    run(*args, "-draftmode", "main.tex")
    assert old_pdf == (output / "chapter.pdf").read_bytes()
    assert "OUTPUT build output/chapter.pdf" not in (output / "chapter.fls").read_text(encoding="utf-8")
    run("--draftmode", "--jobname", "draft", "main.tex")
    assert (root / "draft.aux").exists() and not (root / "draft.pdf").exists()
    assert run("--output-directory", str(output), "--interaction", "batchmode", "main.tex") == ""
    run("-o", "main.tex", "main.tex", fail=True)
    run("-o", "./main.tex", "main.tex", fail=True)
    run("-o", str(include), str(main), fail=True)
    run("-o", "paper.pdf", "-jobname=x", "main.tex", fail=True)
    run("-output-directory=missing", "main.tex", fail=True)
    run("-jobname=../outside", "main.tex", fail=True)
    run("-interaction=invalid", "main.tex", fail=True)
    run("-shell-escape", "main.tex", fail=True)
    run("-enable-write18", "main.tex", fail=True)
    try:
        os.link(main, root / "alias.pdf")
    except OSError:
        print("Hard links unavailable on this filesystem")
    else:
        run("-o", "alias.pdf", "main.tex", fail=True)
        # A source can alias a later output even when the main PDF and
        # several other sidecars already exist. Validate before any write.
        for suffix in ("aux", "log", "toc", "lof", "lot", "fls", "synctex", "synctex.gz"):
            stem = f"guard-{suffix}-check"
            alias = root / f"{stem}.{suffix}"
            sentinel = root / f"{stem}.pdf"
            sentinel.write_bytes(b"prior preview")
            os.link(include, alias)
            mode = "-1" if suffix == "synctex" else "1"
            error = run("-recorder", "-synctex=" + mode, "-jobname=" + stem, "main.tex", fail=True)
            assert "refusing to overwrite input" in error, error
            assert sentinel.read_bytes() == b"prior preview"

    # An unchanged auxiliary file must not retrigger editor file watchers.
    source = root / "headings.tex"
    text = (r"\documentclass{article}\begin{document}\tableofcontents"
            r"\section{Heading}\label{first}Notes.\end{document}")
    source.write_text(text, encoding="utf-8")
    run("-recorder", "-synctex=1", source.name)
    stable = []
    for suffix in (".aux", ".toc", ".fls", ".synctex.gz"):
        file = source.with_suffix(suffix)
        assert file.exists(), suffix
        stable.append(file)
    # The recorder first adds its read of the previous aux on the second pass.
    run("-recorder", "-synctex=1", source.name)
    for path in stable:
        os.utime(path, (1_600_000_000, 1_600_000_000))
    times = [(path, path.stat().st_mtime_ns) for path in stable]
    run("-recorder", "-synctex=1", source.name)
    for path, previous in times:
        assert path.stat().st_mtime_ns == previous, path
    # Same-length changes must still appear, even if nothing moved.
    source.write_text(text.replace("Heading", "Updated"), encoding="utf-8")
    run("-recorder", "-synctex=1", source.name)
    assert b"Updated" in source.with_suffix(".toc").read_bytes()
    assert b"Updated" in source.with_suffix(".aux").read_bytes()
    assert b"Heading" not in source.with_suffix(".toc").read_bytes()
    print(f"CLI passed={count} failed=0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex-cli-") as tmp:
        verify(args.bloodtex.resolve(strict=True), Path(tmp))

