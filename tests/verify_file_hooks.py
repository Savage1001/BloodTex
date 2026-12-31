"""Verify LaTeX2e file and include hook registration, ordering, and boundaries."""

import argparse
from pathlib import Path
import subprocess
import tempfile

from tex_oracle import DEFAULT_EXE


def run_bloodtex(exe, root, source_name, *extra_args, fail=False):
    proc = subprocess.run(
        [str(exe), "-interaction=nonstopmode", *map(str, extra_args), source_name],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        timeout=15,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    if fail == (proc.returncode == 0):
        raise RuntimeError(f"{source_name} exited {proc.returncode}\n{output}")
    return output


def read_log(root, stem):
    return (root / f"{stem}.log").read_text(encoding="utf-8", errors="replace")


def verify(exe, root):
    passed = 0

    def check(name, cond, detail=""):
        nonlocal passed
        if not cond:
            raise AssertionError(f"{name} failed\n{detail}")
        passed += 1

    # 1. File hooks match real filename with extension (not bare stem) and repeat on every \input.
    (root / "empty.tex").write_text("", encoding="utf-8")
    (root / "rep.tex").write_text(r"\typeout{body}", encoding="utf-8")
    src = root / "file-basic.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\AddToHook{file/before}[A]{\typeout{A}}" "\n"
        r"\AddToHook{file/empty/before}[B]{\typeout{B}}" "\n"
        r"\AddToHook{file/empty.tex/before}[C]{\typeout{C}}" "\n"
        r"\AddToHook{file/after}[A]{\typeout{A}}" "\n"
        r"\AddToHook{file/empty/after}[B]{\typeout{B}}" "\n"
        r"\AddToHook{file/empty.tex/after}[C]{\typeout{C}}" "\n"
        r"\AddToHook{file/rep.tex/before}{\typeout{rep-before}}" "\n"
        r"\AddToHook{file/rep.tex/after}{\typeout{rep-after}}" "\n"
        r"\begin{document}" "\n"
        r"\input{empty.tex}" "\n"
        r"\typeout{again}" "\n"
        r"\input{empty}" "\n"
        r"\input{rep}" "\n"
        r"\input{rep}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "file-basic")
    expected_empty = "A\nC\n(empty.tex)\nC\nA"
    check("filehook-004 empty with ext", expected_empty in log, log)
    check("filehook-004 repeated without ext", log.count(expected_empty) == 2, log)
    expected_rep = "A\nrep-before\n(rep.tex\nbody\n)\nrep-after\nA"
    check("filehook repeated input", log.count(expected_rep) == 2, log)

    # 2. Subdirectory files match basename in file/... hooks; extensionless files match bare name.
    sub = root / "sub"
    sub.mkdir()
    (sub / "deep.tex").write_text(r"\typeout{in-deep}", encoding="utf-8")
    (root / "noext").write_text(r"\typeout{in-noext}", encoding="utf-8")
    src = root / "file-paths.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\AddToHook{file/deep.tex/before}{\typeout{deep-before}}" "\n"
        r"\AddToHook{file/deep.tex/after}{\typeout{deep-after}}" "\n"
        r"\AddToHook{file/noext/before}{\typeout{noext-before}}" "\n"
        r"\AddToHook{file/noext/after}{\typeout{noext-after}}" "\n"
        r"\AddToHook{file/noext.tex/before}{\typeout{wrong-ext-before}}" "\n"
        r"\begin{document}" "\n"
        r"\input{sub/deep}" "\n"
        r"\input{noext}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "file-paths")
    check("filehook-005 basename", "deep-before\n(sub/deep.tex\nin-deep\n)\ndeep-after" in log, log)
    check("filehook-005 extensionless", "noext-before\n(noext\nin-noext\n)\nnoext-after" in log, log)
    check("filehook-005 extensionless no false .tex", "wrong-ext-before" not in log, log)

    # 3. Labeled include hooks are retained for LogHook, DeclareHookRule, and reversal.
    (root / "chap.tex").write_text(r"\typeout{chap-body}", encoding="utf-8")
    src = root / "include-labels.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\AddToHook{include/before}[A]{\typeout{inc-b-A}}" "\n"
        r"\AddToHook{include/before}[B]{\typeout{inc-b-B}}" "\n"
        r"\DeclareHookRule{include/before}{B}{before}{A}" "\n"
        r"\AddToHook{include/end}[A]{\typeout{inc-e-A}}" "\n"
        r"\AddToHook{include/end}[B]{\typeout{inc-e-B}}" "\n"
        r"\AddToHook{include/after}[A]{\typeout{inc-a-A}}" "\n"
        r"\AddToHook{include/after}[B]{\typeout{inc-a-B}}" "\n"
        r"\AddToHook{include/chap/before}{\typeout{chap-inc-before}}" "\n"
        r"\AddToHook{include/chap/end}{\typeout{chap-inc-end}}" "\n"
        r"\AddToHook{include/chap/after}{\typeout{chap-inc-after}}" "\n"
        r"\AddToHook{file/before}{\typeout{file-b}}" "\n"
        r"\AddToHook{file/chap.tex/before}{\typeout{chap-file-b}}" "\n"
        r"\AddToHook{file/chap.tex/after}{\typeout{chap-file-a}}" "\n"
        r"\AddToHook{file/after}{\typeout{file-a}}" "\n"
        r"\begin{document}" "\n"
        r"\LogHook{include/before}" "\n"
        r"\include{chap}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "include-labels")
    check("filehook-003 log order", "-> The hook 'include/before':" in log and
          "> Execution order (after applying rules):\n>     B, A." in log, log)
    expected_inc = (
        "inc-b-B\ninc-b-A\nchap-inc-before\nfile-b\nchap-file-b\n"
        "(chap.tex\nchap-body\n)\n"
        "chap-file-a\nfile-a\nchap-inc-end\ninc-e-B\ninc-e-A\n"
        "chap-inc-after\ninc-a-B\ninc-a-A"
    )
    check("filehook-001 include full sequence", expected_inc in log, log)

    # 4. Excluded vs missing includes (filehook-013) and spaces in include name.
    (root / "inc-a.tex").write_text(r"\typeout{In include A}", encoding="utf-8")
    (root / "inc-b.tex").write_text(r"\typeout{In include B}", encoding="utf-8")
    (root / "with space.tex").write_text(r"\typeout{In spaced}", encoding="utf-8")
    src = root / "include-only.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\includeonly{inc-a,inc-d,with space}" "\n"
        r"\AddToHook{include/before}{\typeout{before include}}" "\n"
        r"\AddToHook{include/after}{\typeout{after include}}" "\n"
        r"\AddToHook{include/excluded}{\typeout{excluded file}}" "\n"
        r"\AddToHook{include/inc-b/excluded}{\typeout{excluded inc-b file}}" "\n"
        r"\AddToHook{include/inc-d/excluded}{\typeout{excluded inc-d file}}" "\n"
        r"\AddToHook{file/before}{\typeout{file before}}" "\n"
        r"\AddToHook{file/with space.tex/before}{\typeout{spaced file before}}" "\n"
        r"\begin{document}" "\n"
        r"\include{inc-a}" "\n"
        r"\include{inc-b}" "\n"
        r"\include{inc-d}" "\n"
        r"\include{ with space }" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "include-only")
    expected_only = (
        "before include\nfile before\n(inc-a.tex\nIn include A\n)\nafter include\n"
        "excluded file\nexcluded inc-b file\n"
        "before include\nNo file inc-d.tex.\nafter include\n"
        "before include\nfile before\nspaced file before\n(with space.tex\nIn spaced\n)\nafter include"
    )
    check("filehook-013 includeonly and spaces", expected_only in log, log)
    check("filehook-013 missing not excluded", "excluded inc-d file" not in log, log)

    # 5. InputIfFileExists executes true branch before file hooks; false branch triggers no hooks.
    src = root / "input-if.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\AddToHook{file/before}{\typeout{fb}}" "\n"
        r"\AddToHook{file/after}{\typeout{fa}}" "\n"
        r"\begin{document}" "\n"
        r"\InputIfFileExists{rep.tex}{\typeout{T}}{\typeout{F}}" "\n"
        r"\InputIfFileExists{absent.tex}{\typeout{T}}{\typeout{F}}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "input-if")
    check("InputIfFileExists true order", "T\nfb\n(rep.tex\nbody\n)\nfa\nF" in log, log)

    # 6. Inactive/raw AddToHook registrations are ignored and hook bodies are not expanded early.
    (root / "plain.tex").write_text("Plain.", encoding="utf-8")
    (root / "late.tex").write_text(r"\typeout{late-run}", encoding="utf-8")
    src = root / "inactive-hooks.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"%\AddToHook{file/before}{\typeout{from-comment}}" "\n"
        r"\begin{document}" "\n"
        r"\verb|\AddToHook{file/before}{\typeout{from-verb}}|" "\n"
        r"\begin{verbatim}" "\n"
        r"\AddToHook{file/before}{\typeout{from-verbatim}}" "\n"
        r"\end{verbatim}" "\n"
        r"\begin{comment}" "\n"
        r"\AddToHook{file/before}{\typeout{from-comment-env}}" "\n"
        r"\end{comment}" "\n"
        r"\input{plain}" "\n"
        r"\AddToHook{file/plain.tex/before}{\input{late}}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name)
    log = read_log(root, "inactive-hooks")
    for marker in ("from-comment", "from-verb", "from-verbatim", "from-comment-env", "late-run"):
        check(f"inactive hook ignored: {marker}", marker not in log, log)

    # 7. \jobname in hook names matches \jobname in \input, and self-registered file/after fires.
    (root / "myjob-part.tex").write_text(r"\typeout{job-part}", encoding="utf-8")
    (root / "self.tex").write_text(
        r"\AddToHook{file/after}{\typeout{self-after}}\typeout{self-body}",
        encoding="utf-8",
    )
    src = root / "job-and-self.tex"
    src.write_text(
        r"\documentclass{article}" "\n"
        r"\AddToHook{file/\jobname-part.tex/before}{\typeout{job-before}}" "\n"
        r"\AddToHook{file/\jobname-part.tex/after}{\typeout{job-after}}" "\n"
        r"\begin{document}" "\n"
        r"\input{\jobname-part}" "\n"
        r"\input{self}" "\n"
        r"\end{document}" "\n",
        encoding="utf-8",
    )
    run_bloodtex(exe, root, src.name, "-jobname=myjob")
    log = read_log(root, "myjob")
    check("jobname file hook", "job-before\n(myjob-part.tex\njob-part\n)\njob-after" in log, log)
    check("self file/after hook", "(self.tex\nself-body\n)\nself-after" in log, log)

    print(f"File hooks passed={passed} failed=0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex-file-hooks-") as tmp:
        verify(args.bloodtex.resolve(strict=True), Path(tmp))
