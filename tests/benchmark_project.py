"""Compare a single BloodTex build with one and multiple LaTeX passes.

Run both compilers against independent copies of an existing project. Timing
includes fresh process launches, file reads and output writes. Directory setup,
PDF inspection and the optional warm-up are outside the timed intervals.
--rebuild first prepares both working trees, then modifies the root with a
harmless TeX comment, clears the prior PDF and invokes each compiler once.
--synctex enables compressed source maps in both engines. Their presence
and gzip headers are checked after every job, outside measured intervals.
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

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, latex_options


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(root, source, dest):
    """Avoid carrying build products or symlinks into a clean job."""
    def ignore(folder, names):
        excluded = []
        for name in names:
            entry = Path(folder) / name
            if (name.startswith(".") or entry.is_symlink() or
                    getattr(entry, "is_junction", lambda: False)() or
                    entry.suffix.lower() in {".log", ".aux", ".toc", ".lot", ".lof",
                                             ".fls", ".synctex", ".out", ".fdb_latexmk"} or
                    name.endswith(".synctex.gz") or entry == source.with_suffix(".pdf")):
                excluded.append(name)
        return excluded

    shutil.copytree(root, dest, ignore=ignore, copy_function=shutil.copyfile)
    return dest / source.relative_to(root)


def output_info(path):
    with pdf.open(path) as doc:
        if not doc.is_pdf or not len(doc) or doc.is_repaired:
            raise RuntimeError("Expected a valid, unrepaired PDF")
        return dict(pages=len(doc), images=sum(len(p.get_image_info()) for p in doc),
                    links=sum(len(p.get_links()) for p in doc), bookmarks=len(doc.get_toc()),
                    size_bytes=path.stat().st_size)


def labels(path):
    if not path.exists():
        return {}
    contents = path.read_text(encoding="utf-8", errors="replace")
    return {key: (number, page) for key, number, page in re.findall(
        r"(?m)^\\newlabel\{([^{}]+)\}\{\{([^{}]*)\}\{([^{}]*)\}", contents
    )}


def run_job(args, root, src, folder, command, passes, iteration):
    if args.rebuild and iteration >= 0:
        job = folder / src.relative_to(root)
        job.write_bytes(src.read_bytes() + f"\n% edit {iteration}\n".encode("ascii"))
        job.with_suffix(".pdf").unlink()
    else:
        job = stage(root, src, folder)
    result = job.with_suffix(".pdf")
    times = []
    cmd = [*command, job.relative_to(folder)]
    if result.exists():
        raise ValueError("Expected a clean project copy")
    for i in range(passes):
        start = time.perf_counter_ns()
        proc = subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=args.timeout)
        times.append((time.perf_counter_ns() - start) / 1_000_000)
        if proc.returncode or not result.is_file():
            raise RuntimeError(f"{Path(command[0]).name} pass {i + 1} failed\n"
                               + proc.stdout.decode("utf-8", errors="replace")[-800:])
    info = output_info(result)
    if args.synctex:
        mapping = result.with_suffix(".synctex.gz")
        with mapping.open("rb") as handle:
            if handle.read(2) != b"\x1f\x8b":
                raise RuntimeError(f"Expected compressed SyncTeX output for {result}")
        info["synctex_bytes"] = mapping.stat().st_size
    records = labels(job.with_suffix(".aux"))
    return dict(passes_ms=times, job_ms=sum(times), output=info, labels=len(records)), records


def run(args, tmp):
    src = args.project.resolve(strict=True)
    if src.suffix.lower() != ".tex" or not src.is_file():
        raise ValueError("Select a project .tex file")
    root = src.parent
    if tmp.is_relative_to(root) or (args.report and args.report.resolve().is_relative_to(root)):
        raise ValueError("Use a temporary directory and report location outside the source project")
    exe = args.bloodtex.resolve(strict=True)
    ref = shutil.which(args.engine)
    if not ref:
        raise FileNotFoundError(args.engine)
    commands = {"bloodtex": [str(exe)], "reference": [ref, *latex_options(ref)]}
    if args.synctex:
        for command in commands.values():
            command.append("-synctex=1")
    version = subprocess.check_output([ref, "--version"], stderr=subprocess.STDOUT,
                                      timeout=15).decode(errors="replace").splitlines()[0]
    report = dict(utc=datetime.now(timezone.utc).isoformat(), system=platform.platform(),
                  reference=version, bloodtex_sha256=sha256(exe), source_sha256=sha256(src),
                  reference_options=commands["reference"][1:], warmup=args.warmup, synctex=args.synctex,
                  passes=1 if args.rebuild else args.passes, rebuild=args.rebuild, rounds=[])
    for i in range(-int(args.warmup), args.rounds):
        engines = ["bloodtex", "reference"]
        if i % 2:
            engines.reverse()
        row = {}
        refs = {}
        for engine in engines:
            folder = tmp / ("working" if args.rebuild else str(i)) / engine
            passes = 1 if engine == "bloodtex" or (args.rebuild and i >= 0) else args.passes
            row[engine], refs[engine] = run_job(args, root, src, folder, commands[engine], passes, i)
        if i < 0:
            print("Warm-up complete", flush=True)
            continue
        row["matching_labels"] = sum(refs["bloodtex"].get(k) == v for k, v in refs["reference"].items())
        row["equal_labels"] = refs["bloodtex"] == refs["reference"]
        row["equal_geometry_counts"] = all(row["bloodtex"]["output"][key] == row["reference"]["output"][key]
                                           for key in ("pages", "images"))
        report["rounds"].append(row)
        print(f"Round {i + 1}/{args.rounds} complete", flush=True)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    rows = report["rounds"]
    summary = {k: dict(first_ms=statistics.median(r[k]["passes_ms"][0] for r in rows),
                       job_ms=statistics.median(r[k]["job_ms"] for r in rows))
               for k in commands}
    summary["same_counts"] = all(r["equal_geometry_counts"] and r["equal_labels"] for r in rows)
    report["summary"] = summary
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if not summary["same_counts"]:
        print("Page counts, image counts or simple label values differed. Inspect the individual rounds.")
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--project", required=True, type=Path, help="root .tex file in a project directory")
    parser.add_argument("--engine", default="xelatex", help="reference engine name or absolute path")
    parser.add_argument("--passes", type=int, default=3, help="number of reference passes per clean job")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--synctex", action="store_true", help="require compressed source maps from both compilers")
    parser.add_argument("--rebuild", action="store_true",
                        help="time single-pass editing with warm inputs and auxiliary files")
    parser.add_argument("--warmup", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.rebuild and not args.warmup:
        parser.error("--rebuild requires the warm-up to prepare the auxiliary files")
    if args.rounds < 1 or args.passes < 1 or args.timeout <= 0:
        parser.error("use positive rounds, passes and timeout")
    with tempfile.TemporaryDirectory(prefix="bt-project-") as tmp:
        return run(args, Path(tmp).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
