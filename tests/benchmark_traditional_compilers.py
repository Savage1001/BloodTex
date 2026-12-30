#!/usr/bin/env python3
"""Run the BloodTex parity corpus against BloodTex and traditional TeX engines.

This is a benchmark/oracle runner, not a parity claim. It stages fixtures in
isolated directories, uses bounded subprocesses, and records real output.
"""

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import tempfile
from pathlib import Path

try:
    import fitz  # PyMuPDF; optional, with pdfinfo as a fallback.
except ImportError:
    fitz = None

from tex_oracle import DEFAULT_EXE, latex_options

REPO = Path(__file__).resolve().parents[1]
TEMP_BASE = Path(tempfile.gettempdir()) / "bloodtex"
ENGINES = ("bloodtex", "pdflatex", "xelatex")


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def display_command(exe, args):
    return subprocess.list2cmdline([str(exe)] + [str(a) for a in args])


def run_process(exe, args, cwd, timeout):
    """Capture one bounded process; timeout kills the child and is recorded."""
    started = time.perf_counter()
    result = {
        "command": display_command(exe, args),
        "working_directory": str(cwd),
        "exit_code": -1,
        "timed_out": False,
        "launch_error": "",
        "duration_ms": 0,
        "stdout": "",
        "stderr": "",
    }
    try:
        completed = subprocess.run(
            [str(exe)] + [str(a) for a in args],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        result["exit_code"] = completed.returncode
        result["stdout"] = completed.stdout or ""
        result["stderr"] = completed.stderr or ""
    except subprocess.TimeoutExpired as exc:
        result["timed_out"] = True
        result["launch_error"] = "process timeout"
        output = exc.stdout or b""
        error = exc.stderr or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        if isinstance(error, bytes):
            error = error.decode("utf-8", errors="replace")
        result["stdout"] = output
        result["stderr"] = error
    except OSError as exc:
        result["launch_error"] = str(exc)
    result["duration_ms"] = max(0, int((time.perf_counter() - started) * 1000))
    return result


def save_process_log(directory, name, result):
    write_text(directory / (name + ".stdout.txt"), result["stdout"])
    write_text(directory / (name + ".stderr.txt"), result["stderr"])
    write_text(
        directory / (name + ".json.txt"),
        json.dumps(result, ensure_ascii=False, indent=2),
    )


def load_manifest(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_manifest(data, repo):
    errors = []
    cases = data.get("cases", [])
    if data.get("total_cases") != len(cases):
        errors.append("total_cases does not match cases length")
    ids = [case.get("id", "") for case in cases]
    if len(set(ids)) != len(ids):
        errors.append("case ids are not unique")
    for case in cases:
        ident = case.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", ident):
            errors.append("unsafe case id: " + ident)
        source = repo / case.get("file", "")
        if not source.is_file():
            errors.append("missing case file for " + ident + ": " + str(source))
        if case.get("expected_exit") not in ("zero", "nonzero"):
            errors.append("invalid expected_exit for " + ident)
        if not isinstance(case.get("passes_required"), int) or case["passes_required"] < 1:
            errors.append("invalid passes_required for " + ident)
        if not isinstance(case.get("assertions"), dict):
            errors.append("missing assertions for " + ident)
        for auxiliary in case.get("auxiliary_files", []):
            if not (repo / auxiliary).is_file():
                errors.append("missing auxiliary file for " + ident + ": " + auxiliary)
    for fixture in data.get("auxiliary_fixtures", []):
        if not (repo / fixture).is_file():
            errors.append("missing auxiliary fixture: " + fixture)
    return errors


def select_cases(data, case_ids, categories, milestones):
    selected = []
    for case in data["cases"]:
        if case_ids and case["id"] not in case_ids:
            continue
        if categories and case["category"] not in categories:
            continue
        if milestones and case["milestone"] not in milestones:
            continue
        selected.append(case)
    return selected


def resolve_tool(explicit, name):
    if explicit:
        path = Path(explicit)
        if path.is_file():
            return path.resolve()
        raise FileNotFoundError("explicit " + name + " executable not found: " + str(path))
    found = shutil.which(name)
    if found:
        return Path(found)
    raise FileNotFoundError(name + " executable not found; supply an explicit path")


def stage_case(repo, case, engine_dir):
    work = engine_dir / "work"
    out = engine_dir / "out"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    source = repo / case["file"]
    staged_tex = work / source.name
    shutil.copy2(source, staged_tex)
    for auxiliary in case.get("auxiliary_files", []):
        aux = repo / auxiliary
        shutil.copy2(aux, work / Path(aux).name)
    return work, out, staged_tex


def command_for_engine(engine, exe, tex, out, pdf):
    if engine == "bloodtex":
        return [exe, tex, "-o", pdf]
    return [
        exe,
        *latex_options(exe),
        "-output-directory=" + str(out),
        tex.name,
    ]


def combined_output(pass_records):
    return "\n".join((r.get("stdout", "") + "\n" + r.get("stderr", "")) for r in pass_records if not r.get("skipped"))


def missing_package_observed(text):
    patterns = (
        r"(?:File|Package).{0,80}not found",
        r"Missing .{0,80}(?:package|\.sty)",
        r"LaTeX Error: File .* not found",
        r"! .*\.sty.*not found",
    )
    return any(re.search(pattern, text, re.IGNORECASE | re.DOTALL) for pattern in patterns)


def diagnostic_check(assertions, output):
    required = assertions.get("required_diagnostics", [])
    missing = [token for token in required if token not in output]
    expected_line = assertions.get("expected_line")
    expected_column = assertions.get("expected_column")
    line_ok = True
    column_ok = True
    location_detail = ""
    if expected_line is not None:
        line = str(expected_line)
        line_patterns = [
            r"l\." + re.escape(line) + r"\b",
            r":" + re.escape(line) + r":",
            r"line\s+" + re.escape(line) + r"\b",
        ]
        line_ok = any(re.search(pattern, output) for pattern in line_patterns)
        if expected_column is not None:
            column = str(expected_column)
            column_patterns = [
                r":" + re.escape(line) + r":" + re.escape(column) + r":",
                r"line\s+" + re.escape(line) + r"\b[\s\S]{0,100}?col(?:umn)?\s*" + re.escape(column) + r"\b",
            ]
            column_ok = any(re.search(pattern, output) for pattern in column_patterns)
        if not line_ok:
            location_detail = "expected line not found"
        elif not column_ok:
            location_detail = "expected column not found; TeX line-only diagnostic"
    return {
        "required_diagnostics_missing": missing,
        "line_ok": line_ok,
        "column_ok": column_ok,
        # Keep the established reference policy: a TeX l.<line> diagnostic is
        # recorded, while column_ok exposes the semantic location difference.
        "location_ok": line_ok,
        "location_detail": location_detail,
    }


def text_checks(assertions, text):
    required = assertions.get("required_text", [])
    absent = assertions.get("absent_text", [])
    missing = [token for token in required if token not in text]
    present = [token for token in absent if token in text]
    normalized = re.sub(r"\s+", " ", text)
    normalized_missing = [
        token for token in required
        if token not in text and re.sub(r"\s+", " ", token) in normalized
    ]
    return {
        "required_text_missing": missing,
        "absent_text_present": present,
        "normalized_required_matches": normalized_missing,
        "ok": not missing and not present,
    }


def inspect_pdf(pdf, case_dir, tools, skip_render):
    result = {
        "pdf_exists": pdf.is_file(),
        "pdf_size": pdf.stat().st_size if pdf.is_file() else 0,
        "pdf_header_ok": False,
        "pdf_eof_ok": False,
        "page_count": None,
        "page_sizes_pt": [],
        "qpdf_exit": None,
        "pdfinfo_exit": None,
        "pdftotext_exit": None,
        "pdftoppm_exit": None,
        "extracted_text": "",
        "png_count": 0,
        "inspection_notes": [],
    }
    if not pdf.is_file():
        return result
    with pdf.open("rb") as handle:
        prefix = handle.read(5)
        handle.seek(max(0, pdf.stat().st_size - 16))
        suffix = handle.read(16)
    result["pdf_header_ok"] = prefix.startswith(b"%PDF-")
    result["pdf_eof_ok"] = b"%%EOF" in suffix
    if tools.get("qpdf"):
        qpdf_result = run_process(tools["qpdf"], ["--check", pdf], case_dir, 60)
        save_process_log(case_dir, "qpdf-check", qpdf_result)
        result["qpdf_exit"] = qpdf_result["exit_code"]
    if tools.get("pdfinfo"):
        info_result = run_process(tools["pdfinfo"], [pdf], case_dir, 60)
        save_process_log(case_dir, "pdfinfo", info_result)
        result["pdfinfo_exit"] = info_result["exit_code"]
        write_text(case_dir / "pdfinfo.txt", info_result["stdout"] + info_result["stderr"])
        match = re.search(r"^Pages:\s+(\d+)", info_result["stdout"], re.MULTILINE)
        if match:
            result["page_count"] = int(match.group(1))
        size_match = re.search(r"^Page size:\s+([0-9.]+) x ([0-9.]+) pts", info_result["stdout"], re.MULTILINE)
        if size_match:
            result["page_sizes_pt"] = [(float(size_match.group(1)), float(size_match.group(2)))]
    if tools.get("pdftotext"):
        text_result = run_process(tools["pdftotext"], ["-enc", "UTF-8", pdf, "-"], case_dir, 60)
        save_process_log(case_dir, "pdftotext", text_result)
        result["pdftotext_exit"] = text_result["exit_code"]
        result["extracted_text"] = text_result["stdout"]
        write_text(case_dir / "extracted_text.txt", text_result["stdout"])
    if fitz is not None:
        try:
            document = fitz.open(str(pdf))
            result["page_count"] = document.page_count
            result["page_sizes_pt"] = [(page.rect.width, page.rect.height) for page in document]
            document.close()
            result["inspection_notes"].append("PyMuPDF page inspection")
        except Exception as exc:
            result["inspection_notes"].append("PyMuPDF inspection failed: " + str(exc))
    if not skip_render and tools.get("pdftoppm"):
        prefix = case_dir / "pages" / "page"
        prefix.parent.mkdir(parents=True, exist_ok=True)
        render_result = run_process(tools["pdftoppm"], ["-png", "-r", "100", pdf, prefix], case_dir, 60)
        save_process_log(case_dir, "pdftoppm", render_result)
        result["pdftoppm_exit"] = render_result["exit_code"]
        result["png_count"] = len(list(prefix.parent.glob("page-*.png")))
    return result


def page_size_ok(expected, sizes):
    if expected == "letter":
        target = (612.0, 792.0)
    elif expected == "a4":
        target = (595.276, 841.89)
    else:
        return None
    return any(abs(width - target[0]) <= 2 and abs(height - target[1]) <= 2 for width, height in sizes)


def evaluate_case(case, pass_records, pdf_info, output_root):
    assertions = case.get("assertions", {})
    expected = case["expected_exit"]
    executed = [record for record in pass_records if not record.get("skipped")]
    exit_codes = [record["exit_code"] for record in executed]
    output = combined_output(pass_records)
    text_result = text_checks(assertions, pdf_info["extracted_text"])
    diagnostics = diagnostic_check(assertions, output)
    checks = {
        "expected_exit": expected,
        "exit_codes": exit_codes,
        "all_expected_exit": (
            all(code == 0 for code in exit_codes) if expected == "zero"
            else any(code != 0 for code in exit_codes)
        ),
        "pdf_exists": pdf_info["pdf_exists"],
        "pdf_header_ok": pdf_info["pdf_header_ok"],
        "pdf_eof_ok": pdf_info["pdf_eof_ok"],
        "qpdf_ok": pdf_info["qpdf_exit"] == 0 if pdf_info["qpdf_exit"] is not None else None,
        "min_pages_ok": (
            pdf_info["page_count"] is not None and pdf_info["page_count"] >= assertions["min_pages"]
            if "min_pages" in assertions else None
        ),
        "page_size_ok": page_size_ok(assertions.get("page_size"), pdf_info["page_sizes_pt"]),
        "text": text_result,
        "diagnostics": diagnostics,
        "missing_package_observed": missing_package_observed(output),
        "pdf_left_on_negative_case": expected == "nonzero" and pdf_info["pdf_exists"],
    }
    if expected == "zero":
        if any(record.get("timed_out") or record.get("launch_error") for record in executed):
            status = "compile_failed"
        elif not checks["all_expected_exit"]:
            status = "unexpected_exit" if checks["missing_package_observed"] else "compile_failed"
        elif not pdf_info["pdf_exists"]:
            status = "compile_failed"
        elif checks["qpdf_ok"] is False or not checks["pdf_header_ok"] or not checks["pdf_eof_ok"]:
            status = "pdf_check_failed"
        elif checks["min_pages_ok"] is False or checks["page_size_ok"] is False or not text_result["ok"]:
            status = "assertion_mismatch"
        elif checks["missing_package_observed"]:
            status = "missing_package"
        else:
            status = "passed"
    else:
        if not checks["all_expected_exit"]:
            status = "unexpected_exit"
        elif checks["pdf_left_on_negative_case"] or not text_result["ok"] or not diagnostics["location_ok"] or diagnostics["required_diagnostics_missing"]:
            status = "assertion_mismatch"
        else:
            status = "passed"
    return {
        "id": case["id"],
        "category": case["category"],
        "expected_exit": expected,
        "passes_required": case["passes_required"],
        "passes": pass_records,
        "pdf": pdf_info,
        "checks": checks,
        "status": status,
        "output_root": str(output_root),
    }


def benchmark_case(repo, case, engine, tools, output_root, timeout, skip_render):
    engine_dir = output_root / case["id"] / engine
    work, out, tex = stage_case(repo, case, engine_dir)
    pdf = out / (tex.stem + ".pdf")
    exe = tools[engine]
    pass_records = []
    for pass_number in range(1, case["passes_required"] + 1):
        if pass_records:
            previous = pass_records[-1]
            if previous.get("skipped") or previous.get("timed_out") or previous.get("launch_error") or previous["exit_code"] != 0:
                pass_records.append({"pass": pass_number, "skipped": True, "exit_code": -1, "duration_ms": 0})
                continue
        args = command_for_engine(engine, exe, tex, out, pdf)
        result = run_process(exe, args[1:], work, timeout)
        result["pass"] = pass_number
        save_process_log(engine_dir, "pass" + str(pass_number), result)
        pass_records.append(result)
    pdf_info = inspect_pdf(pdf, engine_dir, tools, skip_render)
    return evaluate_case(case, pass_records, pdf_info, engine_dir)


def version_probe(exe, argument="--version"):
    result = run_process(exe, [argument], REPO, 10)
    return {
        "path": str(exe),
        "exit_code": result["exit_code"],
        "timed_out": result["timed_out"],
        "version": (result["stdout"] + result["stderr"]).strip(),
        "duration_ms": result["duration_ms"],
    }


def record_exit_codes(record):
    return [p.get("exit_code", -1) for p in record["passes"] if not p.get("skipped")]


def record_duration_ms(record):
    return sum(p.get("duration_ms", 0) for p in record["passes"])


def compare_records(records, requested_engines):
    if "bloodtex" not in requested_engines:
        return []
    by_id = {}
    for record in records:
        by_id.setdefault(record["id"], {})[record["engine"]] = record
    comparisons = []
    for ident, engines in by_id.items():
        blood = engines.get("bloodtex")
        if blood is None:
            continue
        for engine in requested_engines:
            if engine == "bloodtex":
                continue
            reference = engines.get(engine)
            if reference is None:
                continue
            differences = []
            exit_match = record_exit_codes(blood) == record_exit_codes(reference)
            pdf_match = blood["pdf"]["pdf_exists"] == reference["pdf"]["pdf_exists"]
            pages_match = blood["pdf"]["page_count"] == reference["pdf"]["page_count"]
            text_match = blood["pdf"]["extracted_text"] == reference["pdf"]["extracted_text"]
            normalized_text_match = re.sub(r"\s+", " ", blood["pdf"]["extracted_text"]) == re.sub(r"\s+", " ", reference["pdf"]["extracted_text"])
            status_match = blood["status"] == reference["status"]
            column_match = blood["checks"]["diagnostics"].get("column_ok") == reference["checks"]["diagnostics"].get("column_ok")
            if not exit_match:
                differences.append("exit codes")
            if not pdf_match:
                differences.append("PDF presence")
            if not pages_match:
                differences.append("page count")
            if not text_match:
                differences.append("extracted text")
            if not status_match:
                differences.append("assertion status")
            if not column_match:
                differences.append("diagnostic column")
            comparisons.append({
                "id": ident,
                "reference_engine": engine,
                "exit_codes_match": exit_match,
                "pdf_presence_match": pdf_match,
                "page_count_match": pages_match,
                "extracted_text_match": text_match,
                "normalized_text_match": normalized_text_match,
                "status_match": status_match,
                "diagnostic_column_match": column_match,
                "bloodtex_duration_ms": record_duration_ms(blood),
                "reference_duration_ms": record_duration_ms(reference),
                "differences": differences,
            })
    return comparisons


def make_markdown(report):
    lines = [
        "# Traditional-compiler benchmark report",
        "",
        "- Generated (UTC): " + report["generated_utc"],
        "- Mode: " + report["mode"],
        "- Parity claimed: False",
        "- Corpus verified: False",
        "- Manifest SHA-256 unchanged: " + str(report["manifest_unchanged"]),
        "- Selected cases: " + str(report["selected_cases"]),
        "- Engine runs: " + str(report["engine_runs"]),
        "- Direct BloodTex/reference comparisons: " + str(len(report["comparisons"])),
        "- PDF artifacts: " + str(report["artifacts"]["pdf_count"]),
        "- PNG artifacts: " + str(report["artifacts"]["png_count"]),
        "",
        "## Summary by engine",
        "",
        "| Engine | Executed | Passed | Assertion mismatch | Missing package | Compile failed | PDF check failed | Unexpected exit |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for engine, counts in report["summary_by_engine"].items():
        lines.append(
            "| " + engine + " | " + str(counts.get("executed", 0)) + " | " + str(counts.get("passed", 0))
            + " | " + str(counts.get("assertion_mismatch", 0)) + " | " + str(counts.get("missing_package", 0))
            + " | " + str(counts.get("compile_failed", 0)) + " | " + str(counts.get("pdf_check_failed", 0))
            + " | " + str(counts.get("unexpected_exit", 0)) + " |"
        )
    lines += [
        "",
        "## BloodTex versus traditional compilers",
        "",
        "| ID | Reference engine | Exit match | PDF match | Pages match | Text match | Diagnostic column match | Differences |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for comparison in report["comparisons"]:
        lines.append(
            "| " + comparison["id"] + " | " + comparison["reference_engine"]
            + " | " + str(comparison["exit_codes_match"]) + " | " + str(comparison["pdf_presence_match"])
            + " | " + str(comparison["page_count_match"]) + " | " + str(comparison["extracted_text_match"])
            + " | " + str(comparison["diagnostic_column_match"]) + " | " + "; ".join(comparison["differences"]) + " |"
        )
    lines += ["", "## Cases", "", "| ID | Engine | Status | Exit codes | Duration ms | Pages | QPDF | Text/geometry notes |", "| --- | --- | --- | --- | ---: | ---: | --- | --- |"]
    for record in report["records"]:
        codes = ",".join(str(p.get("exit_code", -1)) for p in record["passes"] if not p.get("skipped"))
        duration = sum(p.get("duration_ms", 0) for p in record["passes"])
        notes = []
        if record["checks"]["text"]["required_text_missing"]:
            notes.append("missing required text")
        if record["checks"]["text"]["absent_text_present"]:
            notes.append("absent text present")
        if record["checks"]["page_size_ok"] is False:
            notes.append("page size mismatch")
        if record["checks"]["min_pages_ok"] is False:
            notes.append("page count mismatch")
        if record["checks"]["diagnostics"]["required_diagnostics_missing"]:
            notes.append("diagnostic mismatch")
        if record["checks"]["diagnostics"].get("column_ok") is False:
            notes.append("diagnostic column mismatch")
        lines.append(
            "| " + record["id"] + " | " + record["engine"] + " | " + record["status"]
            + " | " + codes + " | " + str(duration) + " | " + str(record["pdf"]["page_count"])
            + " | " + str(record["pdf"]["qpdf_exit"]) + " | " + "; ".join(notes) + " |"
        )
    lines += ["", "Visual inspection remains pending; PNGs are artifacts, not visual verification."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(REPO))
    parser.add_argument("--manifest", default=str(REPO / "tests" / "parity" / "manifest.json"))
    parser.add_argument("--bloodtex", default="")
    parser.add_argument("--pdflatex", default="")
    parser.add_argument("--xelatex", default="")
    parser.add_argument("--qpdf", default="")
    parser.add_argument("--pdfinfo", default="")
    parser.add_argument("--pdftotext", default="")
    parser.add_argument("--pdftoppm", default="")
    parser.add_argument("--output-root", default="")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--category", action="append", default=[])
    parser.add_argument("--milestone", type=int, action="append", default=[])
    parser.add_argument("--engines", default=",".join(ENGINES))
    parser.add_argument("--skip-render", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    manifest_path = Path(args.manifest).resolve()
    data = load_manifest(manifest_path)
    errors = validate_manifest(data, repo)
    if errors:
        for error in errors:
            print("ERROR:", error)
        return 2
    selected = select_cases(data, args.case_id, args.category, args.milestone)
    if not selected:
        print("ERROR: no cases selected")
        return 2
    if args.validate_only:
        print("MANIFEST_OK cases=" + str(len(selected)))
        return 0
    requested_engines = [name.strip() for name in args.engines.split(",") if name.strip()]
    if any(name not in ENGINES for name in requested_engines):
        print("ERROR: unknown engine")
        return 2
    if args.timeout < 1:
        print("ERROR: timeout must be >= 1")
        return 2
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    output_root = Path(args.output_root).resolve() if args.output_root else TEMP_BASE / ("traditional-compiler-benchmark-" + stamp)
    if args.dry_run:
        for case in selected:
            for engine in requested_engines:
                print("DRY-RUN case=" + case["id"] + " engine=" + engine + " passes=" + str(case["passes_required"]))
        print("DRY_RUN_OK selected=" + str(len(selected)) + " engines=" + str(len(requested_engines)))
        return 0
    try:
        bloodtex = Path(args.bloodtex).resolve() if args.bloodtex else repo / DEFAULT_EXE.name
        if not bloodtex.is_file():
            raise FileNotFoundError("BloodTex executable not found: " + str(bloodtex))
        tools = {
            "bloodtex": bloodtex,
            "pdflatex": resolve_tool(args.pdflatex, "pdflatex"),
            "xelatex": resolve_tool(args.xelatex, "xelatex"),
            "qpdf": resolve_tool(args.qpdf, "qpdf"),
            "pdfinfo": resolve_tool(args.pdfinfo, "pdfinfo"),
            "pdftotext": resolve_tool(args.pdftotext, "pdftotext"),
            "pdftoppm": resolve_tool(args.pdftoppm, "pdftoppm"),
        }
    except FileNotFoundError as exc:
        print("ERROR:", str(exc))
        return 2
    try:
        output_root.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        print("ERROR: output root already exists; refusing to reuse stale artifacts: " + str(output_root))
        return 2
    except OSError as exc:
        print("ERROR: cannot create output root: " + str(exc))
        return 2
    manifest_hash = sha256(manifest_path)
    records = []
    for case in selected:
        for engine in requested_engines:
            print("RUN case=" + case["id"] + " engine=" + engine)
            record = benchmark_case(repo, case, engine, tools, output_root, args.timeout, args.skip_render)
            record["engine"] = engine
            records.append(record)
    counts = {name: {"executed": 0, "passed": 0, "assertion_mismatch": 0, "missing_package": 0, "compile_failed": 0, "pdf_check_failed": 0, "unexpected_exit": 0} for name in requested_engines}
    for record in records:
        engine_counts = counts[record["engine"]]
        engine_counts["executed"] += 1
        status = record["status"]
        if status in engine_counts:
            engine_counts[status] += 1
    artifacts = {
        "pdf_count": len(list(output_root.glob("**/*.pdf"))),
        "png_count": len(list(output_root.glob("**/*.png"))),
        "qpdf_nonzero": sum(1 for record in records if record["pdf"]["qpdf_exit"] not in (None, 0)),
        "pdfinfo_nonzero": sum(1 for record in records if record["pdf"]["pdfinfo_exit"] not in (None, 0)),
        "pdftotext_nonzero": sum(1 for record in records if record["pdf"]["pdftotext_exit"] not in (None, 0)),
        "pdftoppm_nonzero": sum(1 for record in records if record["pdf"]["pdftoppm_exit"] not in (None, 0)),
    }
    comparisons = compare_records(records, requested_engines)
    report = {
        "generated_utc": utc_now(),
        "mode": "execute",
        "parity_claimed": False,
        "corpus_verified": False,
        "visual_inspection": False,
        "manifest_sha256_before": manifest_hash,
        "manifest_sha256_after": sha256(manifest_path),
        "manifest_unchanged": manifest_hash == sha256(manifest_path),
        "selected_cases": len(selected),
        "engine_runs": len(records),
        "tools": {
            name: version_probe(path, "-v" if name in ("pdfinfo", "pdftotext", "pdftoppm") else "--version")
            for name, path in tools.items()
        },
        "artifacts": artifacts,
        "comparisons": comparisons,
        "summary_by_engine": counts,
        "records": records,
    }
    report_path = output_root / "results.json"
    markdown_path = output_root / "results.md"
    write_text(report_path, json.dumps(report, ensure_ascii=False, indent=2))
    write_text(markdown_path, make_markdown(report))
    print("BENCHMARK_COMPLETE selected=" + str(len(selected)) + " engine_runs=" + str(len(records)))
    print("ARTIFACTS " + json.dumps(artifacts, sort_keys=True))
    print("COMPARISONS " + str(len(comparisons)))
    for engine, engine_counts in counts.items():
        print("SUMMARY engine=" + engine + " " + json.dumps(engine_counts, sort_keys=True))
    print("REPORTS: " + str(report_path) + " | " + str(markdown_path))
    print("NOTE: parity_claimed=false; visual inspection and semantic mismatches remain pending.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
