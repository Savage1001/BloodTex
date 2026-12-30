"""Measure end-to-end compiler wall time on clean jobs with matched pass counts.

Run a release build first. Includes process startup, file reading, layout, PDF
generation and all sidecars. Excludes staging, engine discovery and validation.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import tempfile
import time

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, ROOT, latex_options

MANIFEST = ROOT / "tests/parity/manifest.json"
RECORDS_PER_PAGE = 15


def scale_source(kind, pages):
    lines = [r"\documentclass[11pt,letterpaper]{article}",
             r"\usepackage[letterpaper,margin=1in]{geometry}", r"\pagestyle{empty}"]
    if kind == "math":
        lines.append(r"\usepackage{amsmath}")
    lines.append(r"\begin{document}")
    prose = ("The library receives the morning paper and the mail before opening its doors. "
             "Readers arrive in groups and settle into their usual chairs.")
    formula = r"The value of $f(x) = x^2 + \frac{1}{n} + \alpha_k$ determines the next term."
    for page in range(pages):
        if page:
            lines.append(r"\newpage")
        for j in range(RECORDS_PER_PAGE):
            number = page * RECORDS_PER_PAGE + j + 1
            lines.append(rf"\noindent Record {number}. " + (formula if kind == "math" else prose) + r"\par")
    lines.append(r"\end{document}")
    return "\n".join(lines)


def all_cases(args):
    if args.suite != "scale":
        for entry in json.loads(MANIFEST.read_text(encoding="utf-8"))["cases"]:
            if entry["expected_exit"] == "zero":
                yield dict(entry, suite="corpus")
    if args.suite != "corpus":
        for count in args.pages:
            for kind in ("prose", "math"):
                yield dict(id=f"{kind}-{count}", suite="scale", kind=kind, pages=count,
                           reference_engine="pdflatex", passes_required=1,
                           source=scale_source(kind, count))


def stage(case, folder):
    folder.mkdir(parents=True, exist_ok=False)
    if case["suite"] == "scale":
        source = folder / "input.tex"
        source.write_text(case["source"], encoding="utf-8", newline="\n")
    else:
        original = ROOT / case["file"]
        source = folder / original.name
        shutil.copyfile(original, source)
        for dependency in case.get("auxiliary_files", []):
            shutil.copyfile(ROOT / dependency, folder / Path(dependency).name)
    return source


def check_pdf(case, pdf):
    with mu.open(pdf) as doc:
        if not doc.is_pdf or not len(doc) or doc.is_repaired:
            raise RuntimeError(f"Unreadable or repaired PDF in {pdf}")
        if case["suite"] == "scale":
            if len(doc) != case["pages"]:
                raise RuntimeError(f"Unexpected page count in {pdf}")
            for page in doc:
                start = page.number * RECORDS_PER_PAGE + 1
                numbers = re.findall(r"Record\s+(\d+)", page.get_text())
                if list(map(int, numbers)) != list(range(start, start + RECORDS_PER_PAGE)):
                    raise RuntimeError(f"Missing or misplaced record on page {page.number + 1} in {pdf}")
        return len(doc)


def measure(case, engine, command, folder, iteration, timeout):
    source = stage(case, folder)
    pdf = source.with_suffix(".pdf")
    cmd = [*command, source.name]
    elapsed = []
    for i in range(case["passes_required"]):
        start = time.perf_counter_ns()
        proc = subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        elapsed.append((time.perf_counter_ns() - start) / 1_000_000)
        if proc.returncode or not pdf.is_file():
            raise RuntimeError(f"{case['id']} {engine} pass {i+1} failed\n"
                               + proc.stdout.decode("utf-8", errors="replace")[-800:])
    return dict(engine=engine, case=case["id"], reference=case["reference_engine"],
                suite=case["suite"], iteration=iteration, passes_ms=elapsed,
                pages=check_pdf(case, pdf), size=pdf.stat().st_size)


def summarize(cases, records):
    case_stats = []
    for case in cases:
        name, ref = case["id"], case["reference_engine"]
        row = {"name": name, "suite": case["suite"], "reference": ref,
               "passes": case["passes_required"]}
        for engine in ("bloodtex", ref):
            runs = [r for r in records if r["case"] == name and r["engine"] == engine]
            pages = {r["pages"] for r in runs}
            if len(pages) != 1:
                raise RuntimeError(f"Inconsistent output page count for {name} {engine}")
            row[engine] = dict(pages=pages.pop(),
                               first_ms=statistics.median(r["passes_ms"][0] for r in runs),
                               job_ms=statistics.median(sum(r["passes_ms"]) for r in runs))
        row["same_pages"] = row["bloodtex"]["pages"] == row[ref]["pages"]
        row["speedup"] = row[ref]["first_ms"] / row["bloodtex"]["first_ms"]
        case_stats.append(row)

    groups = []
    for ref in ("pdflatex", "xelatex"):
        rows = [r for r in case_stats if r["suite"] == "corpus" and r["reference"] == ref]
        if not rows:
            continue
        group = dict(reference=ref, documents=len(rows), passes=sum(r["passes"] for r in rows),
                     equal_page_counts=sum(r["same_pages"] for r in rows))
        for engine in ("bloodtex", ref):
            group[engine] = dict(median_first_ms=statistics.median(r[engine]["first_ms"] for r in rows),
                                 total_job_ms=sum(r[engine]["job_ms"] for r in rows),
                                 pages=sum(r[engine]["pages"] for r in rows))
        group["speedup"] = group[ref]["median_first_ms"] / group["bloodtex"]["median_first_ms"]
        group["total_speedup"] = group[ref]["total_job_ms"] / group["bloodtex"]["total_job_ms"]
        groups.append(group)
    return groups, case_stats


def run(args, root):
    cases = list(all_cases(args))
    commands = {"bloodtex": [str(args.bloodtex.resolve(strict=True))]}
    versions = {}
    for key in sorted({c["reference_engine"] for c in cases}):
        exe = shutil.which(getattr(args, key))
        if not exe:
            raise FileNotFoundError(f"Set --{key} to the local {key} binary")
        commands[key] = [exe, *latex_options(exe)]
        versions[key] = subprocess.check_output([exe, "--version"], stderr=subprocess.STDOUT,
                                                timeout=15).decode(errors="replace").splitlines()[0]
    info = dict(utc=datetime.now(timezone.utc).isoformat(), system=platform.platform(),
                processor=platform.processor(), rounds=args.rounds, commands=commands, versions=versions,
                bloodtex_sha256=hashlib.sha256(args.bloodtex.read_bytes()).hexdigest(),
                manifest_sha256=hashlib.sha256(MANIFEST.read_bytes()).hexdigest())
    for engine, command in commands.items():
        case = next(c for c in cases if engine in ("bloodtex", c["reference_engine"]))
        measure(case, engine, command, root / "warmup" / engine, -1, args.timeout)
    records = []
    for r in range(args.rounds):
        for i, case in enumerate(cases):
            engines = ["bloodtex", case["reference_engine"]]
            if (r + i) % 2:
                engines.reverse()
            for engine in engines:
                folder = root / str(r) / case["id"] / engine
                records.append(measure(case, engine, commands[engine], folder, r, args.timeout))
        groups, stats = summarize(cases, records)
        print(f"Round {r + 1}/{args.rounds} complete", flush=True)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            report = dict(info, rounds_completed=r + 1, groups=groups, cases=stats, records=records)
            args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for row in groups:
        ref = row["reference"]
        print(f"{row['documents']} documents, BloodTex {row['bloodtex']['median_first_ms']:.2f} ms "
              f"vs {ref} {row[ref]['median_first_ms']:.2f} ms, {row['speedup']:.2f}x first pass, "
              f"{row['total_speedup']:.2f}x summed matched-pass jobs")
    for row in stats:
        if row["suite"] == "scale":
            print(f"{row['name']} BloodTex {row['bloodtex']['first_ms']:.2f} ms "
                  f"vs pdfLaTeX {row['pdflatex']['first_ms']:.2f} ms, {row['speedup']:.2f}x")
    differences = [r["name"] for r in stats if not r["same_pages"]]
    if differences:
        print("Different page counts", *differences)
    return int(bool(differences))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default="pdflatex")
    parser.add_argument("--xelatex", default="xelatex")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--suite", choices=("corpus", "scale", "all"), default="all")
    parser.add_argument("--pages", type=int, nargs="+", default=[1, 10, 30, 60])
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--keep", type=Path, help="Keep staged jobs in a fresh directory")
    parser.add_argument("--report", type=Path, help="JSON with per-pass timings and environment details")
    args = parser.parse_args()
    if (min(args.pages) < 1 or len(set(args.pages)) != len(args.pages)
            or args.rounds < 1 or args.timeout <= 0):
        parser.error("Use positive, distinct page counts, positive rounds and a positive timeout")
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-perf-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())

