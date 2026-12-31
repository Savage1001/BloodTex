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

    # Job names are expanded while resolving file names, including nested
    # inputs and the include-only list, before the document is typeset.
    (root / "job-input.tex").write_text(
        r"\documentclass{article}\includeonly{\jobname-selected}"
        r"\begin{document}\input{\jobname-parent}"
        r"\include{\jobname-selected}\include{\jobname-excluded}"
        r"\IfFileExists{\jobname-present.tex}{Found.}{Missing.}"
        r"\end{document}", encoding="utf-8")
    (root / "chapter-parent.tex").write_text(
        r"Parent. \input{\jobname-child}", encoding="utf-8")
    (root / "chapter-child.tex").write_text("Nested.", encoding="utf-8")
    (root / "chapter-selected.tex").write_text("Selected.", encoding="utf-8")
    (root / "chapter-excluded.tex").write_text("Excluded.", encoding="utf-8")
    (root / "chapter-present.tex").write_text("Present.", encoding="utf-8")
    run("-jobname=chapter", "-recorder", "job-input.tex")
    with mu.open(root / "chapter.pdf") as doc:
        job_text = " ".join(" ".join(page.get_text().split()) for page in doc)
    assert all(value in job_text for value in ("Parent.", "Nested.", "Selected.", "Found.")), job_text
    assert "Excluded." not in job_text and "Missing." not in job_text, job_text
    job_record = (root / "chapter.fls").read_text(encoding="utf-8").replace("\\", "/")
    assert "INPUT chapter-child.tex" in job_record, job_record
    assert "INPUT chapter-excluded.tex" not in job_record, job_record

    log_source = root / "typeout.tex"
    log_source.write_text(
        r"\documentclass{article}\begin{document}"
        r"\def\messagevalue{expanded}\typeout{Regression: \messagevalue}"
        r"Visible text.\end{document}", encoding="utf-8"
    )
    run(log_source.name)
    assert "Regression: expanded" in log_source.with_suffix(".log").read_text(encoding="utf-8")
    with mu.open(log_source.with_suffix(".pdf")) as doc:
        assert "Regression:" not in doc[0].get_text()

    log_only = root / "log-only.tex"
    log_only.write_text(
        r"\documentclass{article}\begin{document}\typeout{progress}\end{document}",
        encoding="utf-8",
    )
    run("-recorder", log_only.name)
    assert not log_only.with_suffix(".pdf").exists()
    assert "No pages of output." in log_only.with_suffix(".log").read_text(encoding="utf-8")
    assert "log-only.pdf" not in log_only.with_suffix(".fls").read_text(encoding="utf-8")

    early_end = root / "early-end.tex"
    early_end.write_text(
        r"\documentclass{article}\makeatletter\let\FinishJob\@@end\makeatother"
        r"\AtEndDocument{\typeout{End hook ran}}\begin{document}"
        r"Shipped\clearpage Unshipped\FinishJob\typeout{Late output}\end{document}",
        encoding="utf-8",
    )
    run(early_end.name)
    early_log = early_end.with_suffix(".log").read_text(encoding="utf-8")
    assert "End hook ran" not in early_log and "Late output" not in early_log, early_log
    assert "[1\n]" in early_log, early_log
    with mu.open(early_end.with_suffix(".pdf")) as doc:
        assert len(doc) == 1 and "Shipped" in doc[0].get_text() and "Unshipped" not in doc[0].get_text()

    live_cmd = root / "cmd-hook.tex"
    live_cmd.write_text(
        r"\documentclass{article}\newcommand{\greet}[1]{\typeout{Greet #1}}"
        r"\AddToHook{cmd/greet/before}{\typeout{Before greeting}}"
        r"\begin{document}\AddToHookNext{cmd/greet/after}{\typeout{First only}}"
        r"\greet{one}\greet{two}\end{document}", encoding="utf-8",
    )
    run(live_cmd.name)
    live_log = live_cmd.with_suffix(".log").read_text(encoding="utf-8")
    assert "Before greeting\nGreet one\nFirst only\nBefore greeting\nGreet two\n" in live_log, live_log
    assert live_log.count("First only") == 1

    loop = root / "loop.tex"
    loop.write_text(
        r"\documentclass{article}\begin{document}\ExplSyntaxOn"
        r"\int_new:N \l_loop_int"
        r"\int_while_do:nNnn \l_loop_int < {100} {"
        r"\int_incr:N \l_loop_int \exp_args:Ne \hook_new:n { item\int_use:N \l_loop_int }"
        r"\exp_args:Nee \hook_gput_code:nnn {item\int_use:N \l_loop_int} {x\int_use:N \l_loop_int}"
        r"{\typeout{Current:~\int_use:N \l_loop_int}}}"
        r"\hook_use:n {item100}\debug_on:n{log-functions}\__kernel_debug_log:e{log~\int_use:N\l_loop_int}"
        r"\debug_off:n{log-functions}\__kernel_debug_log:e{disabled~log}"
        r"\ExplSyntaxOff\end{document}", encoding="utf-8",
    )
    loop_console = run(loop.name)
    loop_log = loop.with_suffix(".log").read_text(encoding="utf-8")
    assert "Current: 100" in loop_log and "log 100" in loop_log, loop_log
    assert "disabled log" not in loop_log and "log 100" not in loop_console

    properties = root / "properties.tex"
    properties.write_text(
        r"\documentclass{article}\begin{document}First\newpage Second"
        r"\RecordProperties{where}{page,abspage,pagenum}"
        r"\typeout{Seen: \RefProperty{where}{page}}\end{document}", encoding="utf-8",
    )
    run(properties.name)
    aux = properties.with_suffix(".aux").read_text(encoding="utf-8")
    assert r"\new@label@record{where}{{page}{2}{abspage}{2}{pagenum}{2}}" in aux, aux
    run(properties.name)
    property_log = properties.with_suffix(".log").read_text(encoding="utf-8")
    assert "Seen: 2" in property_log, property_log
    with mu.open(properties.with_suffix(".pdf")) as doc:
        assert len(doc) == 2 and "Second" in doc[1].get_text() and "where" not in doc[1].get_text()

    generated_source = root / "generated-input.tex"
    generated_source.write_text(
        r"\documentclass{article}" "\n"
        r"\begin{filecontents*}{\jobname-part.tex}" "\n"
        "Generated text.\n"
        r"\end{filecontents*}" "\n"
        r"\begin{document}\input{\jobname-part}\end{document}",
        encoding="utf-8",
    )
    run("-jobname=generated", generated_source.name)
    part = root / "generated-part.tex"
    assert part.read_text(encoding="utf-8") == "Generated text.\n"
    with mu.open(root / "generated.pdf") as doc:
        assert "Generated text." in doc[0].get_text()
    part.write_text("Keep this file.\n", encoding="utf-8")
    run("-jobname=generated", generated_source.name)
    assert part.read_text(encoding="utf-8") == "Keep this file.\n"

    hook_source = root / "include-hooks.tex"
    hook_source.write_text(
        r"\documentclass{article}\includeonly{hook-present,hook-missing}"
        r"\AddToHook{include/before}{\typeout{before include}}"
        r"\AddToHook{include/after}{\typeout{after include}}"
        r"\AddToHook{include/hook-excluded/excluded}{\typeout{excluded include}}"
        r"\begin{document}\include{hook-present}\include{hook-excluded}"
        r"\include{hook-missing}\end{document}", encoding="utf-8"
    )
    (root / "hook-present.tex").write_text(r"\typeout{inside include}Body.", encoding="utf-8")
    run(hook_source.name)
    hook_log = hook_source.with_suffix(".log").read_text(encoding="utf-8")
    # The include's final clearpage ships the included text before include/after.
    expected = ("before include\n(hook-present.tex\ninside include\n) [1\n]\nafter include\nexcluded include\n"
                "before include\nNo file hook-missing.tex.\nafter include")
    assert expected in hook_log, hook_log

    shipped = root / "shipout.tex"
    shipped.write_text(r"""\documentclass{article}
\newbox\extra
\DebugShipoutsOn
\typeout{Prior preamble: \PreviousTotalPages}
\begin{document}
\typeout{Prior body: \PreviousTotalPages}
First\newpage
\typeout{Shipped: \the\ReadonlyShipoutCounter}
\savebox\extra{Inserted}
\RawShipout\box\extra
\ifvoid\extra\typeout{Emptied}\fi
\DiscardShipoutBox
Removed\newpage
Last
\end{document}
""", encoding="utf-8")
    run(shipped.name)
    run(shipped.name)
    shipped_log = shipped.with_suffix(".log").read_text(encoding="utf-8")
    for entry in ("Prior preamble: 0", "Prior body: 3", "Shipped: 1", "Emptied",
                  "Absolute page = 2 (target: 3)\nDoing raw shipout ...\n[2]",
                  "LaTeX Info: Completed page discarded.", "Absolute page = 3 (target: 3)"):
        assert entry in shipped_log, shipped_log
    with mu.open(shipped.with_suffix(".pdf")) as doc:
        assert [p.get_text().split() for p in doc] == [["First", "1"], ["Inserted"], ["Last", "3"]]

    error_job = root / "bad-hook.tex"
    error_job.write_text(r"""\documentclass{article}
\AtBeginDocument{\DeclareHookRule{begindocument}{later}{after}{early}}
\begin{document}
\typeout{After the error}
Body
\end{document}
""", encoding="utf-8")
    run("-interaction=nonstopmode", "-halt-on-error", error_job.name, fail=True)
    assert not error_job.with_suffix(".pdf").exists()
    run("-interaction=nonstopmode", error_job.name, fail=True)
    error_log = error_job.with_suffix(".log").read_text(encoding="utf-8")
    assert "! LaTeX hooks Error: Sorting rule for 'begindocument' hook applied too late." in error_log
    assert "After the error" in error_log and error_job.with_suffix(".pdf").is_file()

    expl_source = root / "expl-syntax.tex"
    expl_source.write_text(
        r"\documentclass{article}" "\n"
        r"\ExplSyntaxOn\cs_set:Npn \sample_message:n #1 {Hello~#1}" "\n"
        r"\ExplSyntaxOff\begin{document}Ordinary text." "\n"
        r"\ExplSyntaxOn\typeout{\sample_message:n {world}}\ExplSyntaxOff" "\n"
        r"\end{document}", encoding="utf-8",
    )
    run(expl_source.name)
    expl_log = expl_source.with_suffix(".log").read_text(encoding="utf-8")
    assert "Hello world" in expl_log, expl_log
    with mu.open(expl_source.with_suffix(".pdf")) as doc:
        assert "Ordinary text." in doc[0].get_text()

    debug_source = root / "expl-debug.tex"
    debug_source.write_text(
        r"\documentclass{article}\begin{document}\ExplSyntaxOn"
        r"\__kernel_deprecation_code:nn{\typeout{deprecation~on}}{\typeout{deprecation~off}}"
        r"\debug_on:n{deprecation,check-declarations}"
        r"\cs_set:Npn\sample_defined:{}\__kernel_chk_cs_exist:N\sample_defined:"
        r"\debug_off:n{deprecation,check-declarations}"
        r"\__kernel_chk_cs_exist:N\sample_missing:"
        r"\ExplSyntaxOff Text.\end{document}", encoding="utf-8",
    )
    run(debug_source.name)
    debug_log = debug_source.with_suffix(".log").read_text(encoding="utf-8")
    assert "deprecation on\ndeprecation off" in debug_log, debug_log
    debug_source.write_text(
        r"\documentclass{article}\begin{document}\ExplSyntaxOn"
        r"\debug_on:n{check-declarations}\__kernel_chk_cs_exist:N\sample_missing:"
        r"\ExplSyntaxOff\end{document}", encoding="utf-8",
    )
    assert "has not been declared" in run(debug_source.name, fail=True)

    named_hooks = root / "named-hooks.tex"
    named_hooks.write_text(
        r"\documentclass{article}\NewHook{demo}\AddToHook{demo}{\typeout{used hook}}"
        r"\AtBeginDocument{\typeout{document begin}}\AtEndDocument{\typeout{document end}}"
        r"\AddToHook{env/itemize/begin}{\typeout{list begin}}"
        r"\AddToHook{env/itemize/end}{\typeout{list end}}"
        r"\begin{document}\begin{itemize}\item List text.\UseHook{demo}"
        r"\end{itemize}\end{document}", encoding="utf-8",
    )
    run(named_hooks.name)
    hook_log = named_hooks.with_suffix(".log").read_text(encoding="utf-8")
    assert "document begin\nlist begin\nused hook\nlist end\ndocument end" in hook_log, hook_log
    named_hooks.write_text(
        r"\documentclass{article}\NewHook{demo}"
        r"\AddToHook{demo}[second]{\typeout{second}}"
        r"\AddToHook{demo}[first]{\typeout{first}}"
        r"\AddToHook{demo}[second]{\typeout{second again}}"
        r"\DeclareHookRule{demo}{first}{before}{second}"
        r"\begin{document}\LogHook{demo}\UseHook{demo}Text.\end{document}",
        encoding="utf-8",
    )
    console = run(named_hooks.name)
    hook_log = named_hooks.with_suffix(".log").read_text(encoding="utf-8")
    assert "-> The hook 'demo':" in hook_log and "Code chunks:" not in console
    assert r">     second -> \typeout {second}\typeout {second again}" in hook_log
    assert ">     second|first with relation >" in hook_log
    assert ("> Execution order (after applying rules):\n"
            ">     first, second.\nfirst\nsecond\nsecond again") in hook_log, hook_log
    assert hook_log.splitlines().count("second") == 1
    named_hooks.write_text(
        r"\documentclass{article}\NewHook{demo}"
        r"\AddToHook{demo}[a]{A}\AddToHook{demo}[b]{B}\AddToHook{demo}[c]{C}"
        r"\DeclareHookRule{demo}{a}{before}{b}\DeclareHookRule{demo}{b}{before}{c}"
        r"\DeclareHookRule{demo}{c}{before}{a}"
        r"\begin{document}\UseHook{demo}\end{document}", encoding="utf-8",
    )
    assert "Cyclic ordering rules" in run(named_hooks.name, fail=True)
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

