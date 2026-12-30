"""Exercise the built CLI in a clean job directory, including output safety."""

import argparse
import gzip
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

    # REFRACT_PDF_STDOUT=1 streams raw PDF bytes to stdout while preserving
    # stderr diagnostics, auxiliary files, and SyncTeX output.
    def run_split(*args, env_override=None, fail=False):
        nonlocal count
        env = os.environ.copy()
        if env_override is not None:
            env.update(env_override)
        else:
            env.pop("REFRACT_PDF_STDOUT", None)
        proc = subprocess.run([str(exe), *map(str, args)], cwd=root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, timeout=15)
        if fail == (proc.returncode == 0):
            raise RuntimeError(
                f"{args} exited {proc.returncode}\n"
                f"stdout={proc.stdout[:200]!r}\nstderr={proc.stderr.decode('utf-8', errors='replace')}"
            )
        count += 1
        return proc.stdout, proc.stderr

    stream_dir = root / "stream-out"
    stream_dir.mkdir()
    stream_src = root / "stream.tex"
    stream_src.write_text(
        r"\documentclass{article}\begin{document}\section{Stream}"
        r"Binary stdout check.\ref{missing:stream}\end{document}",
        encoding="utf-8",
    )
    # Non-"1" values keep normal CLI behavior (file written, summary on stdout).
    for value in ("0", ""):
        out_name = f"normal-{value or 'empty'}"
        out_bytes, err_bytes = run_split(
            "-synctex=1", "-output-directory", str(stream_dir),
            "-jobname", out_name, stream_src.name,
            env_override={"REFRACT_PDF_STDOUT": value},
        )
        assert (stream_dir / f"{out_name}.pdf").is_file(), value
        assert out_bytes.startswith(b"wrote "), out_bytes
        assert b"missing:stream" in err_bytes, err_bytes

    file_pdf = (stream_dir / "normal-0.pdf").read_bytes()
    stream_pdf_path = stream_dir / "streamed-gz.pdf"
    stream_stdout, stream_stderr = run_split(
        "-synctex=1", "-recorder", "-o", str(stream_pdf_path), stream_src.name,
        env_override={"REFRACT_PDF_STDOUT": "1"},
    )
    assert not stream_pdf_path.exists(), "REFRACT_PDF_STDOUT=1 must not write target PDF"
    assert stream_stdout.startswith(b"%PDF-1.4\n"), stream_stdout[:32]
    assert stream_stdout.endswith(b"%%EOF\n"), stream_stdout[-32:]
    assert stream_stdout == file_pdf, (len(stream_stdout), len(file_pdf))
    assert b"wrote " not in stream_stdout and b"missing:stream" not in stream_stdout
    assert b"missing:stream" in stream_stderr, stream_stderr
    with mu.open(stream=stream_stdout, filetype="pdf") as doc:
        streamed_text = " ".join(doc[0].get_text().split())
        assert "Stream" in streamed_text and "Binary stdout check." in streamed_text, streamed_text
    for suffix in (".aux", ".log", ".fls", ".synctex.gz"):
        assert (stream_dir / f"streamed-gz{suffix}").is_file(), suffix
    fls_text = (stream_dir / "streamed-gz.fls").read_text(encoding="utf-8")
    assert f"OUTPUT {stream_pdf_path}" not in fls_text, fls_text
    assert "OUTPUT " not in fls_text or "streamed-gz.pdf" not in fls_text, fls_text
    synctex_gz = gzip.decompress((stream_dir / "streamed-gz.synctex.gz").read_bytes()).decode("utf-8", errors="replace")
    assert "SyncTeX Version" in synctex_gz, synctex_gz[:120]

    # Plain SyncTeX (-synctex=-1) also stays on disk while PDF streams to stdout.
    plain_pdf_path = stream_dir / "streamed-plain.pdf"
    plain_stdout, plain_stderr = run_split(
        "-synctex=-1", "-o", str(plain_pdf_path), stream_src.name,
        env_override={"REFRACT_PDF_STDOUT": "1"},
    )
    assert not plain_pdf_path.exists()
    assert plain_stdout == file_pdf
    assert b"missing:stream" in plain_stderr
    assert "SyncTeX Version" in (stream_dir / "streamed-plain.synctex").read_text(encoding="utf-8", errors="replace")

    # Draft mode with REFRACT_PDF_STDOUT=1 suppresses stdout summary and writes sidecars.
    draft_pdf_path = stream_dir / "streamed-draft.pdf"
    draft_stdout, draft_stderr = run_split(
        "-draftmode", "-o", str(draft_pdf_path), stream_src.name,
        env_override={"REFRACT_PDF_STDOUT": "1"},
    )
    assert draft_stdout == b"", draft_stdout
    assert b"missing:stream" in draft_stderr
    assert not draft_pdf_path.exists()
    assert (stream_dir / "streamed-draft.aux").is_file()

    # Errors keep stdout empty and report diagnostics on stderr.
    bad_src = root / "bad-stream.tex"
    bad_src.write_text(r"\documentclass{article}\begin{document}\unclosed{oops", encoding="utf-8")
    err_stdout, err_stderr = run_split(
        "-o", str(stream_dir / "bad.pdf"), bad_src.name,
        env_override={"REFRACT_PDF_STDOUT": "1"},
        fail=True,
    )
    assert err_stdout == b"", err_stdout
    assert b"error:" in err_stderr, err_stderr

    print(f"CLI passed={count} failed=0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex-cli-") as tmp:
        verify(args.bloodtex.resolve(strict=True), Path(tmp))

