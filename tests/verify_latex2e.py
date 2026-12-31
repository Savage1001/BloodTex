"""Run upstream LaTeX2e regression documents with BloodTex and a reference engine.

The upstream checkout is read-only. Each selected .lvt file is copied into an
isolated workspace with a small BloodTex compatibility shim for the l3build
regression-test macros. The shim is not the upstream regression-test.tex and
is identified as a BloodTex modification. Disabled, unused and broken test
directories, non-standalone files and legacy test2e inputs are reported as
skipped rather than counted as passes.

After successful compilation, compare PDF page counts and normalized text.
When the reference produces no PDF, compare the marked BloodTex log section
with the upstream expectation. The report always sets parity_claimed to false.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, latex_options


ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    "BROKEN",
    "testfiles-broken",
    "testfiles-disabled",
    "testfiles-unused",
}
LEGACY_TEST2E_INPUT = re.compile(
    r"\\input\s*(?:\{test2e(?:\.tex)?\}|test2e(?:\.tex)?)", re.IGNORECASE
)
COPY_SUFFIXES = {
    ".cfg", ".cls", ".def", ".fd", ".ltx", ".sty", ".tex",
    ".lua", ".txt", ".bib", ".png", ".jpg", ".jpeg", ".pdf",
}
SHIM = r"""% BloodTex custom compatibility shim; not upstream regression-test.tex.
% This file is a modified replacement used only in isolated test workspaces.
\def\REGRESSIONTESTFILEDATE{2026-12-01}
\def\START{\typeout{START-TEST-LOG}}
\def\END{\typeout{END-TEST-LOG}}
\def\OMIT{\typeout{OMIT-TEST-LOG}}
\def\TIMO{\typeout{TIMO-TEST-LOG}}
\def\SEPARATOR{}
\def\SHOWPDFTAGS{}
\long\def\TYPE#1{\typeout{#1}}
\def\TRUE{}
\def\FALSE{}
\def\YES{}
\def\NO{}
\def\NEWLINE{}
\long\def\BEGINTEST#1{\begingroup}
\long\def\ENDTEST{\endgroup}
\long\def\TEST#1#2{\BEGINTEST{#1}#2\ENDTEST}
\long\def\TESTEXP#1#2{\BEGINTEST{#1}#2\ENDTEST}
\long\def\BEGINBOXTEST#1{\begingroup}
\long\def\ENDBOXTEST{\endgroup}
\long\def\SHOWBOX#1{}
\long\def\SHOWFILE#1{}
\long\def\ASSERT#1#2{}
\long\def\ASSERTSTR#1#2{}
"""


def resolve_exe(value):
    if not value:
        return None
    found = shutil.which(value)
    if found:
        return Path(found).resolve()
    path = Path(value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"executable is not a file: {path}")
    return path


def safe_id(relative):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", relative.as_posix())


def module_name(relative):
    if relative.parts and relative.parts[0] == "base":
        return "base"
    if len(relative.parts) > 1 and relative.parts[0] == "required":
        return relative.parts[1]
    return "other"


def discover(upstream, include_disabled=False):
    upstream = upstream.resolve(strict=True)
    cases = []
    for path in sorted(upstream.rglob("*.lvt")):
        relative = path.relative_to(upstream)
        category = path.parent.name
        text = path.read_text(encoding="utf-8", errors="replace")
        skip_reason = ""
        if not include_disabled and category in SKIP_DIRS:
            skip_reason = "disabled_unused_or_broken_directory"
        elif not (
            "\\documentclass" in text and "\\begin{document}" in text
            and ("\\end{document}" in text or "\\END" in text)
        ):
            skip_reason = "not_standalone_document"
        elif LEGACY_TEST2E_INPUT.search(text):
            skip_reason = "legacy_test2e_support_requires_expl3"
        cases.append({
            "id": safe_id(relative),
            "path": path,
            "relative": relative.as_posix(),
            "category": category,
            "module": module_name(relative),
            "skipped": bool(skip_reason),
            "skip_reason": skip_reason,
            "sha256": sha256(path.read_bytes()).hexdigest(),
        })
    return cases


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_tree(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination, dirs_exist_ok=True)


def copy_module_files(module_dir, work):
    if not module_dir.is_dir():
        return
    for pattern in ("*.sty", "*.cls", "*.def", "*.cfg", "*.fd", "*.ltx", "*.tex"):
        for source in sorted(module_dir.glob(pattern)):
            copy_file(source, work / source.name)


def stage_workspace(upstream, case, work):
    work.mkdir(parents=True, exist_ok=True)
    source = case["path"]
    text = source.read_text(encoding="utf-8", errors="replace")
    transformed = False
    # The shim closes the log at \\END. Also end the document there for tests
    # that omit \\end{document}. Discard trailing log
    # commands so they are not accidentally typeset after the document ends.
    if "\\END" in text and "\\end{document}" not in text and "\\documentclass" in text:
        end_match = re.search(r"(?m)^[ \t]*\\END[ \t]*\r?$", text)
        if end_match:
            text = text[:end_match.end()] + "\n\\end{document}\n"
        else:
            text += "\n\\end{document}\n"
        transformed = True
    elif re.search(r"\\START\b", text) and not re.search(r"\\END\b", text):
        text, replacements = re.subn(
            r"(?m)^([ \t]*)(\\end\{document\})", r"\1\\END\n\1\2", text, count=1
        )
        transformed = bool(replacements)
    input_name = source.stem + ".tex"
    (work / input_name).write_text(text, encoding="utf-8", newline="\n")

    # Global support files are copied first; module and test-local files win
    # when names collide. Compatibility files are written last so a staged
    # support file cannot replace the custom shim.
    copy_tree(upstream / "support", work)
    copy_module_files(upstream / "base", work)
    module_dir = upstream / "required" / case["module"]
    copy_module_files(module_dir, work)
    copy_module_files(upstream / "required" / "firstaid", work)

    for source_file in sorted(source.parent.iterdir()):
        if not source_file.is_file() or source_file.suffix not in COPY_SUFFIXES:
            continue
        if source_file.suffix in {".lvt", ".tlg"}:
            continue
        copy_file(source_file, work / source_file.name)
    copy_tree(source.parent / "helpers", work / "helpers")
    copy_tree(source.parent / "support", work / "support")
    (work / "regression-test.tex").write_text(SHIM, encoding="utf-8", newline="\n")
    (work / "regression-test.cfg").write_text(
        "% BloodTex empty regression-test.cfg replacement\n", encoding="utf-8", newline="\n"
    )
    return {
        "work": work,
        "input": input_name,
        "pdf": work / (source.stem + ".pdf"),
        "source_transformed": transformed,
    }


def decode_output(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def process_group_options():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def terminate_process_tree(proc):
    if os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill:
            subprocess.run(
                [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=15, check=False,
            )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (AttributeError, OSError):
            pass
    if proc.poll() is None:
        proc.kill()


def wait_for_process(command, cwd, timeout, log_path):
    # File-backed output avoids the Windows subprocess.run timeout trap: after
    # killing a direct child, communicate() can wait forever for a pipe held by
    # a grandchild. Wait on the process itself and terminate the whole tree.
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, **process_group_options(),
        )
        timed_out = False
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_tree(proc)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            returncode = None
    return returncode, timed_out


def run_engine(engine, staged, reference, passes, timeout):
    records = []
    resolved = resolve_exe(str(engine))
    options = latex_options(str(resolved)) if reference else []
    for index in range(passes):
        if reference:
            command = [str(resolved), *options,
                       f"-output-directory={staged['work']}", staged["input"]]
        else:
            command = [str(resolved), staged["input"], "-o", str(staged["pdf"])]
        log = staged["work"] / f"pass{index + 1}.txt"
        returncode, timed_out = wait_for_process(
            command, staged["work"], timeout, log
        )
        records.append({
            "pass": index + 1,
            "command": command,
            "exit_code": returncode,
            "timed_out": timed_out,
            "log": str(log),
        })
        if timed_out or returncode != 0:
            break
    ok = len(records) == passes and all(
        not item["timed_out"] and item["exit_code"] == 0 for item in records
    )
    return {"ok": ok, "passes": records}


def inspect_pdf(path):
    result = {
        "path": str(path), "exists": path.is_file(), "valid": False,
        "page_count": None, "text": "", "error": "",
    }
    if not path.is_file():
        result["error"] = "PDF was not produced"
        return result
    try:
        with pdf.open(path) as document:
            result["valid"] = True
            result["page_count"] = len(document)
            result["text"] = "\n".join(page.get_text() for page in document)
    except Exception as error:
        result["error"] = str(error)
    return result


def normalize_text(text):
    text = text.replace("\ufb00", "ff").replace("\ufb01", "fi")
    text = text.replace("\ufb02", "fl").replace("\ufb03", "ffi")
    text = text.replace("\ufb04", "ffl").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def compare_pdfs(reference, bloodtex):
    if not reference["valid"] or not bloodtex["valid"]:
        return False, "PDF readability mismatch"
    if reference["page_count"] != bloodtex["page_count"]:
        return False, "page count mismatch"
    reference_text = normalize_text(reference["text"])
    bloodtex_text = normalize_text(bloodtex["text"])
    if not reference_text and not bloodtex_text:
        return None, "empty or log-only PDF text"
    if reference_text == bloodtex_text:
        return True, "normalized text and page count match"
    return False, "normalized text mismatch"


def compare_upstream_log(expected_path, actual_path):
    if not expected_path.is_file() or not actual_path.is_file():
        return None, "upstream expectation or BloodTex log missing"
    expected = expected_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(expected) < 3 or "l3build validation system" not in expected[0]:
        return None, "unrecognized upstream log header"
    actual = actual_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if actual.count("START-TEST-LOG") != 1 or actual.count("END-TEST-LOG") != 1:
        return None, "BloodTex log lacks a unique regression section"
    start, end = actual.index("START-TEST-LOG"), actual.index("END-TEST-LOG")
    if end <= start:
        return None, "BloodTex regression markers out of order"
    lines = []
    omitting = False
    for line in actual[start + 1:end]:
        if line == "OMIT-TEST-LOG" and not omitting:
            omitting = True
        elif line == "TIMO-TEST-LOG" and omitting:
            omitting = False
        elif line in {"OMIT-TEST-LOG", "TIMO-TEST-LOG"}:
            return None, "BloodTex log has unbalanced omission markers"
        elif not omitting:
            lines.append(line)
    if omitting:
        return None, "BloodTex log has an unterminated omission section"
    matches = lines == expected[2:]
    return matches, "upstream regression log matches" if matches else "upstream regression log differs"


def automatic_passes(case):
    category = case["category"]
    module = case["module"]
    if module == "base":
        return {
            "testfiles-1run": 1,
            "testfiles-ltcmd": 1,
            "testfiles-lthooks": 1,
            "testfiles-ltmarks": 1,
            "testfiles-lttemplates": 1,
        }.get(category, 2)
    if module == "latex-lab":
        return {
            "testfiles-OR": 2,
            "testfiles-math": 2,
            "testfiles-math-luatex": 2,
            "testfiles-OR-luatex": 2,
            "testfiles-graphic": 2,
            "testfiles-table-pdftex": 2,
            "testfiles-table-luatex": 2,
            "testfiles-footnote": 2,
            "testfiles-title": 2,
            "testfiles-block": 3,
            "testfiles-sec": 3,
            "testfiles-toc": 3,
            "testfiles-minipage": 3,
            "testfiles-float": 3,
            "testfiles-LM": 3,
            "testfiles-bib": 4,
            "testfiles-firstaid": 4,
        }.get(category, 4)
    if module == "tools":
        return 3
    return 2


def run_case(upstream, case, output_root, reference, bloodtex, passes, timeout):
    result = {
        "id": case["id"], "relative": case["relative"],
        "category": case["category"], "module": case["module"],
        "skipped": case["skipped"], "status": "skipped" if case["skipped"] else "failed",
        "skip_reason": case["skip_reason"], "errors": [], "warnings": [],
        "reference": None, "bloodtex": None, "comparison": None,
    }
    if case["skipped"]:
        return result
    case_dir = output_root / case["id"]
    if case_dir.exists():
        shutil.rmtree(case_dir)
    try:
        reference_staged = stage_workspace(upstream, case, case_dir / "reference" / "work")
        bloodtex_staged = stage_workspace(upstream, case, case_dir / "bloodtex" / "work")
        result["source_transformed"] = reference_staged["source_transformed"]
        reference_run = run_engine(reference, reference_staged, True, passes, timeout)
        bloodtex_run = run_engine(bloodtex, bloodtex_staged, False, passes, timeout)
        reference_pdf = inspect_pdf(reference_staged["pdf"])
        bloodtex_pdf = inspect_pdf(bloodtex_staged["pdf"])
        reference_ok = reference_run["ok"] and (
            reference_pdf["valid"] or not reference_pdf["exists"]
        )
        bloodtex_ok = bloodtex_run["ok"] and (
            bloodtex_pdf["valid"] or not bloodtex_pdf["exists"]
        )
        match, comparison_note = compare_pdfs(reference_pdf, bloodtex_pdf)
        if reference_ok and not reference_pdf["exists"]:
            match, comparison_note = compare_upstream_log(
                case["path"].with_suffix(".tlg"), bloodtex_staged["pdf"].with_suffix(".log")
            )
        if not reference_ok:
            result["status"] = "reference_failed"
        elif not bloodtex_ok:
            result["status"] = "failed"
        elif match is True:
            result["status"] = "passed"
        elif match is None:
            result["status"] = "not_comparable"
        else:
            result["status"] = "failed"
        result["reference"] = {
            "run": reference_run, "pdf": reference_pdf, "compile_ok": reference_ok,
        }
        result["bloodtex"] = {
            "run": bloodtex_run, "pdf": bloodtex_pdf, "compile_ok": bloodtex_ok,
        }
        result["comparison"] = {"match": match, "note": comparison_note}
        if reference_pdf["error"] and not reference_ok:
            result["errors"].append("reference: " + reference_pdf["error"])
        if bloodtex_pdf["error"] and (not bloodtex_ok or reference_pdf["valid"]):
            result["errors"].append("bloodtex: " + bloodtex_pdf["error"])
        if match is False:
            result["errors"].append(comparison_note)
    except Exception as error:
        result["errors"].append(str(error))
        result["status"] = "failed"
    return result


def selected_cases(cases, case_ids, categories, include_disabled, limit):
    selected = []
    for case in cases:
        # Keep disabled cases in the report as skipped; only execution is
        # suppressed unless --include-disabled was requested.
        if case_ids and case["id"] not in case_ids:
            continue
        if categories and case["category"] not in categories:
            continue
        selected.append(case)
    if limit is not None:
        selected = selected[:limit]
    return selected


def make_report(cases, results, upstream, reference, bloodtex, output_root,
                include_disabled, parity_claimed=False):
    counts = Counter(item["status"] for item in results)
    skip_reasons = Counter(
        item["skip_reason"] for item in results if item["skipped"]
    )
    executed = sum(1 for item in results if not item["skipped"])
    reference_ok = sum(
        1 for item in results if item["reference"] and item["reference"]["compile_ok"]
    )
    bloodtex_ok = sum(
        1 for item in results if item["bloodtex"] and item["bloodtex"]["compile_ok"]
    )
    both_ok = sum(
        1 for item in results
        if item["reference"] and item["bloodtex"]
        and item["reference"]["compile_ok"] and item["bloodtex"]["compile_ok"]
    )
    comparable = sum(
        1 for item in results
        if item["reference"] and item["bloodtex"]
        and all(
            item[engine]["compile_ok"] and item[engine]["pdf"]["valid"]
            and normalize_text(item[engine]["pdf"]["text"])
            for engine in ("reference", "bloodtex")
        )
    )
    return {
        "schema_version": 1,
        "parity_claimed": parity_claimed,
        "corpus_verified": False,
        "upstream": str(upstream),
        "upstream_license": "LPPL-1.3c; complete checkout required for redistribution",
        "reference_engine": str(reference) if reference else "",
        "bloodtex_engine": str(bloodtex) if bloodtex else "",
        "output_root": str(output_root),
        "include_disabled": include_disabled,
        "summary": {
            "discovered": len(cases), "selected": len(results), "executed": executed,
            "passed": counts["passed"], "failed": counts["failed"],
            "reference_failed": counts["reference_failed"],
            "not_comparable": counts["not_comparable"],
            "skipped": counts["skipped"],
            "skip_reasons": dict(sorted(skip_reasons.items())),
            "reference_compile_passed": reference_ok,
            "bloodtex_compile_passed": bloodtex_ok,
            "both_compile_passed": both_ok,
            "comparable_cases": comparable,
            "bloodtex_compile_rate": (bloodtex_ok / executed if executed else 0.0),
            "full_parity_rate": (counts["passed"] / executed if executed else 0.0),
            "comparable_parity_rate": (
                sum(item["status"] == "passed" and item["reference"]["pdf"]["valid"]
                    for item in results) / comparable if comparable else 0.0
            ),
        },
        "cases": results,
    }


def markdown_report(report):
    summary = report["summary"]
    lines = [
        "# BloodTex LaTeX2e upstream-test report", "",
        f"- Parity claimed: {str(report['parity_claimed']).lower()}",
        f"- Discovered: {summary['discovered']} | selected: {summary['selected']} | executed: {summary['executed']}",
        f"- Skipped: {summary['skipped']} | reasons: {json.dumps(summary['skip_reasons'], sort_keys=True)}",
        f"- Full parity passed: {summary['passed']} | failed: {summary['failed']} | reference failed: {summary['reference_failed']} | not comparable: {summary['not_comparable']}",
        f"- BloodTex compile passed: {summary['bloodtex_compile_passed']} | reference compile passed: {summary['reference_compile_passed']} | both: {summary['both_compile_passed']}",
        f"- BloodTex compile rate: {summary['bloodtex_compile_rate']:.2%} | full parity rate: {summary['full_parity_rate']:.2%}",
        f"- Comparable cases: {summary['comparable_cases']} | comparable parity rate: {summary['comparable_parity_rate']:.2%}", "",
        "| ID | Category | Status | Reference | BloodTex | Comparison | Details |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in report["cases"]:
        reference = case["reference"]
        bloodtex = case["bloodtex"]
        ref_state = "skipped" if case["skipped"] else ("ok" if reference and reference["compile_ok"] else "failed")
        blood_state = "skipped" if case["skipped"] else ("ok" if bloodtex and bloodtex["compile_ok"] else "failed")
        comparison = case["comparison"]["note"] if case["comparison"] else "-"
        details = "; ".join(case["errors"]).replace("|", "\\|").replace("\n", " ")
        if not details and case["skipped"]:
            details = case["skip_reason"]
        lines.append(
            f"| {case['id']} | {case['category']} | {case['status']} | {ref_state} | "
            f"{blood_state} | {comparison} | {details} |"
        )
    return "\n".join(lines) + "\n"


def self_test():
    with tempfile.TemporaryDirectory() as temp:
        expected = Path(temp) / "sample.tlg"
        actual = Path(temp) / "sample.log"
        expected.write_text(
            "This is a generated file for the l3build validation system.\n"
            "Don't change this file in any respect.\nHello\n", encoding="utf-8"
        )
        actual.write_text("START-TEST-LOG\nHello\nEND-TEST-LOG\n", encoding="utf-8")
        assert compare_upstream_log(expected, actual)[0] is True
        actual.write_text(
            "START-TEST-LOG\nOMIT-TEST-LOG\nIgnored\nTIMO-TEST-LOG\nHello\nEND-TEST-LOG\n",
            encoding="utf-8",
        )
        assert compare_upstream_log(expected, actual)[0] is True
        actual.write_text("START-TEST-LOG\nOMIT-TEST-LOG\nHello\nEND-TEST-LOG\n", encoding="utf-8")
        assert compare_upstream_log(expected, actual)[0] is None
        actual.write_text("START-TEST-LOG\nDifferent\nEND-TEST-LOG\n", encoding="utf-8")
        assert compare_upstream_log(expected, actual)[0] is False
        actual.write_text("Hello\n", encoding="utf-8")
        assert compare_upstream_log(expected, actual)[0] is None
    with tempfile.TemporaryDirectory(prefix="bloodtex latex2e selftest ") as temporary:
        root = Path(temporary)
        (root / "base" / "testfiles").mkdir(parents=True)
        (root / "base" / "testfiles-disabled").mkdir(parents=True)
        (root / "support").mkdir(parents=True)
        (root / "base" / "testfiles" / "ok.lvt").write_text(
            "\\documentclass{minimal}\n\\input{regression-test}\n"
            "\\begin{document}\n\\START Text\n\\END\n\\show\\ignored\n", encoding="utf-8"
        )
        (root / "base" / "testfiles-disabled" / "off.lvt").write_text("off", encoding="utf-8")
        (root / "support" / "regression-test.tex").write_text(
            "UPSTREAM_ONLY_SENTINEL", encoding="utf-8"
        )
        cases = discover(root)
        assert len(cases) == 2 and cases[0]["skipped"] is False and cases[1]["skipped"] is True
        selected = selected_cases(cases, [], [], False, None)
        assert len(selected) == 2 and selected[1]["skipped"] is True
        staged = stage_workspace(root, selected[0], root / "work")
        staged_text = (staged["work"] / "ok.tex").read_text(encoding="utf-8")
        assert staged["source_transformed"] is True
        assert "\\end{document}" in staged_text and "\\show" not in staged_text
        shim = (staged["work"] / "regression-test.tex").read_text(encoding="utf-8")
        assert "BloodTex custom compatibility shim" in shim
        assert "UPSTREAM_ONLY_SENTINEL" not in shim
        assert normalize_text("A \ufb01 B\u00a0C") == "A fi B C"
        match, _ = compare_pdfs(
            {"valid": True, "page_count": 1, "text": "A fi B C"},
            {"valid": True, "page_count": 1, "text": "A fi B C"},
        )
        assert match is True
        assert automatic_passes({"category": "testfiles-1run", "module": "base"}) == 1
        assert automatic_passes({"category": "testfiles-ltmarks", "module": "base"}) == 1
        assert automatic_passes({"category": "testfiles", "module": "base"}) == 2
        assert automatic_passes({"category": "testfiles", "module": "tools"}) == 3
        assert automatic_passes({"category": "testfiles-math-luatex", "module": "latex-lab"}) == 2
        assert automatic_passes({"category": "testfiles-block", "module": "latex-lab"}) == 3
        assert automatic_passes({"category": "testfiles-OR-local", "module": "latex-lab"}) == 4
        returncode, timed_out = wait_for_process(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            root, 0.1, root / "timeout.log",
        )
        assert returncode is None and timed_out and (root / "timeout.log").is_file()
    print("SELFTEST_OK: discovery, filtering, staging, shim replacement, PDF normalization, pass counts and process timeout")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, help="complete latex3/latex2e checkout")
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--reference", default="pdflatex")
    parser.add_argument("--output", type=Path, default=ROOT / "out" / "latex2e")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--markdown-report", type=Path)
    parser.add_argument("--case", action="append", default=[], help="exact case ID; repeatable")
    parser.add_argument("--category", action="append", default=[], help="test directory; repeatable")
    parser.add_argument("--include-disabled", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--passes", type=int, default=0, help="0 selects upstream-like automatic pass counts")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.upstream:
        parser.error("--upstream is required unless --self-test is used")
    if args.timeout < 1 or args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("timeout, jobs and limit must be positive")
    if args.passes < 0:
        parser.error("--passes must be zero (automatic) or positive")
    upstream = args.upstream.resolve(strict=True)
    cases = discover(upstream, args.include_disabled)
    selected = selected_cases(cases, args.case, args.category, args.include_disabled, args.limit)
    if not selected:
        parser.error("no cases matched the filters")
    if args.list:
        for case in selected:
            state = "skipped" if case["skipped"] else "selected"
            print(f"{state}: {case['id']} ({case['relative']})")
        print(f"LIST_OK: selected={len(selected)} discovered={len(cases)}")
        return
    output_root = args.output.resolve()
    report_path = args.report or output_root / "results.json"
    markdown_path = args.markdown_report or output_root / "results.md"
    if args.dry_run:
        bloodtex = resolve_exe(str(args.bloodtex)) if args.bloodtex else None
        reference = resolve_exe(args.reference) if args.reference else None
        for case in selected:
            if case["skipped"]:
                print(f"SKIPPED: {case['id']} reason={case['skip_reason']}")
            else:
                print(f"DRY-RUN: {case['id']} passes={automatic_passes(case) if not args.passes else args.passes}")
        print(f"DRY_RUN_OK: selected={len(selected)} executed=0 parity_claimed=false")
        return
    bloodtex = resolve_exe(str(args.bloodtex))
    reference = resolve_exe(args.reference)
    passes = args.passes or None
    results = []
    lock = threading.Lock()
    if args.jobs == 1:
        for case in selected:
            item = run_case(upstream, case, output_root, reference, bloodtex,
                            passes or automatic_passes(case), args.timeout)
            results.append(item)
            with lock:
                print(f"[{item['status'].upper()}] {item['id']}")
    else:
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            futures = []
            for case in selected:
                future = executor.submit(
                    run_case, upstream, case, output_root, reference, bloodtex,
                    passes or automatic_passes(case), args.timeout,
                )
                futures.append(future)
            for future in futures:
                item = future.result()
                results.append(item)
                with lock:
                    print(f"[{item['status'].upper()}] {item['id']}")
    report = make_report(cases, results, upstream, reference, bloodtex, output_root,
                         args.include_disabled)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.write_text(markdown_report(report), encoding="utf-8")
    summary = report["summary"]
    print(
        f"SUMMARY: selected={summary['selected']} executed={summary['executed']} "
        f"passed={summary['passed']} failed={summary['failed']} "
        f"reference_failed={summary['reference_failed']} "
        f"not_comparable={summary['not_comparable']} skipped={summary['skipped']}"
    )
    print(
        f"RATES: bloodtex_compile={summary['bloodtex_compile_rate']:.2%} "
        f"full_parity={summary['full_parity_rate']:.2%} "
        f"comparable_parity={summary['comparable_parity_rate']:.2%}"
    )
    print(f"REPORTS: {report_path} | {markdown_path}")
    print("NOTE: parity_claimed=false; no full LaTeX2e/TeX Live parity claim")
    if summary["failed"] or summary["reference_failed"] or summary["not_comparable"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
