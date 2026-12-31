"""Run upstream LaTeX2e regression documents with BloodTex and a reference engine.

The upstream checkout is read-only. Each selected .lvt file is copied into an
isolated workspace with a small BloodTex compatibility shim for the l3build
regression-test macros. The shim is not the upstream regression-test.tex and
is identified as a BloodTex modification. Disabled, unused and broken test
directories, non-standalone files and legacy test2e inputs are reported as
skipped rather than counted as passes.

After successful compilation, compare PDF page counts and normalized text (when
the reference produces a PDF) and compare the marked BloodTex log section
against the upstream engine-specific .tlg expectation on every eligible case
after l3build-style normalization. The report always sets parity_claimed to false.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import difflib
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

import latex2e_formats
from latex2e_shim import SHIM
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
SKIP_SUPPORT_FILES = {"texlive.sh", "texlive.profile"}
REFERENCE_CATEGORY_ENGINES = {
    "testfiles-math-luatex": "lualatex",
    "math-tagging-examples": "lualatex",
    "testfiles-OR-luatex": "lualatex",
    "testfiles-table-luatex": "lualatex",
    "testfiles-TU": "xelatex",
}
FORBIDDEN_TEX_FLAGS = (
    "-shell-escape",
    "--shell-escape",
    "-enable-write18",
    "--enable-write18",
    "-enable-installer",
    "--enable-installer",
    "-ini",
    "--ini",
    "-fmt",
    "--fmt",
    "-jobname",
    "--jobname",
    "-output-directory",
    "--output-directory",
    "-aux-directory",
    "--aux-directory",
)
STRIPPED_REFERENCE_ENV_KEYS = (
    "TEXINPUTS",
    "LUAINPUTS",
    "BIBINPUTS",
    "BSTINPUTS",
    "TEXFORMATS",
    "TEXMFCNF",
    "TEXMF",
    "TEXMFHOME",
    "TEXMFLOCAL",
    "shell_escape",
    "shell_escape_commands",
    "openin_any",
    "openout_any",
    "MIKTEX_AUTOINSTALL",
)
UNPACKED_LAB_LOCK = threading.Lock()
UNPACKED_LAB_CACHE = {}
UPSTREAM_HEADER_RE = re.compile(
    r"^This is a generated file for the (?:l3build|LaTeX2e|LaTeX 2\.09) validation system\.$"
)
UPSTREAM_HEADER_LINE2 = "Don't change this file in any respect."
OMIT_PAIRS = {
    "OMIT": "TIMO",
    "OMIT-TEST-LOG": "TIMO-TEST-LOG",
}
TIMO_MARKERS = set(OMIT_PAIRS.values())
MAX_DIFF_LINES = 24
MAX_DIAGNOSTIC_SAMPLES = 5
TEX_FILE_EXT_RE = (
    r"(?:cls|clo|sty|def|fd|cfg|ltx|tex|aux|toc|lof|lot|idx|ind|bbl|brf|"
    r"out|nav|snm|vrb|lua|enc|map|pfb|ttf|otf|tfm|vf|pdf|png|jpe?g)"
)
REGISTER_TYPES_RE = (
    r"count|skip|dimen|muskip|toks|box|write|read|insert|"
    r"catcodetable|luafunction|language|attribute|fam"
)
NEW_LOG_RECORD_RE = re.compile(
    r"^(?:Applying:|Already applied:|Skipping:|LaTeX\b|Package\b|Class\b|"
    r"Document Class:|File:|Package:|No file |Completed box |Output written |"
    r"Underfull |Overfull |Missing character:|Hook '|TEST \d+:|===+|----+|\.\.|"
    r"\\|-> |> |! |\[|l\.)"
)
FILE_TOKEN_PATH_RE = re.compile(
    r"(?P<prefix>\(|<|Output written on |File: )"
    r"(?P<path>(?:[A-Za-z]:[/\\]|/(?:usr|opt|home|var|tmp|Users|nix)[/\\]|\.\./|\./)"
    r"[^\s()<>,;]*?\." + TEX_FILE_EXT_RE + r")(?=$|[\s()<>,;])",
    re.IGNORECASE,
)
METADATA_LINE_RE = re.compile(
    r"^(?P<head>(?:Document Class|Package|File):\s+\S+\s+)"
    r"(?P<date>(?:\d{4}[-/]\d{2}[-/]\d{2}|\.\.\.\.-\.\.-\.\.|\.\.\.\./\.\./\.\.))"
    r"(?P<ver>\s+v(?:\d+(?:\.\d+)*[A-Za-z0-9+.\-]*|\.\.\.))?"
    r"(?P<rest>.*)$"
)
APPLIED_DATE_RE = re.compile(
    r"^((?:Applying|Already applied|Skipping):\s+\[)\d{4}[-/]\d{2}[-/]\d{2}(\])"
)
BANNER_DATE_RE = re.compile(
    r"^((?:LaTeX2e|L3 programming layer)\s+<)\d{4}[-/]\d{2}[-/]\d{2}[^>]*(>)"
    r"(?:\s+(?:patch level|pre-release)\s+\d+)?"
)
QUOTED_PKG_VER_RE = re.compile(
    r"(`)\d{4}[-/]\d{2}[-/]\d{2}(\s+v)\d+(?:\.\d+)*[A-Za-z0-9+.\-]*"
)
FIRSTAID_VER_RE = re.compile(
    r"(\\FirstAidNeededT\s*\{[^}]*\}\{[^}]*\}\{)\d{4}[-/]\d{2}[-/]\d{2}"
    r"(\s+v)\d+(?:\.\d+)*[A-Za-z0-9+.\-]*"
)
REGISTER_ASSIGN_RE = re.compile(
    r"(\\[A-Za-z@_:]+)=\\(" + REGISTER_TYPES_RE + r")\d+"
)
INPUT_LINE_RE = re.compile(r"(on (?:input )?line )\d+")
WRAPPED_MESSAGE_LINE_RE = re.compile(r"^(\([a-zA-Z0-9]+\)\s+)\d+\.$")
STREAM_OPEN_RE = re.compile(r"^\\open(?:in|out)\d{1,2} = ")
AT_LINES_RE = re.compile(r"(at lines )\d+(?:--\d+)?")
L_DOT_LINE_RE = re.compile(r"^(l\.)\s*\d+ ?")
PAREN_LOAD_START_RE = re.compile(
    r"^\((?:[A-Za-z]:[/\\]|/|\.\./|\./)?[^\s()]*?\." + TEX_FILE_EXT_RE + r"(?:$|\s|\))",
    re.IGNORECASE,
)
FILECONTENTS_BEGIN_RE = re.compile(r"\\begin\{filecontents\*?\}")
FILECONTENTS_END_RE = re.compile(r"\\end\{filecontents\*?\}")
DOC_END_RE = re.compile(r"\\end\{document\}")
EXPLICIT_END_RE = re.compile(r"\\END\b")
START_MACRO_RE = re.compile(r"\\START\b")
DOCCLASS_RE = re.compile(r"\\documentclass\b")


def _safe_path_env():
    """Return PATH with empty/relative cwd entries removed to prevent binary shadowing."""
    entries = []
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        cleaned = raw.strip()
        if not cleaned or cleaned in {".", "./", ".\\"}:
            continue
        if not os.path.isabs(cleaned):
            continue
        entries.append(cleaned)
    return os.pathsep.join(entries)


def _safe_which(name, safe_path):
    """Locate an executable strictly within safe_path without Windows cwd lookup."""
    if not safe_path:
        return None
    if os.name == "nt":
        pathext = [ext for ext in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT;.COM").split(";") if ext]
        _, ext = os.path.splitext(name)
        candidates = [name] if ext and ext.upper() in {e.upper() for e in pathext} else [name] + [name + e for e in pathext]
    else:
        candidates = [name]
    for directory in safe_path.split(os.pathsep):
        for candidate in candidates:
            full = Path(directory) / candidate
            if full.is_file() and os.access(full, os.X_OK):
                return str(full)
    return None


def resolve_exe(value):
    if not value:
        return None
    raw = str(value)
    has_sep = any(sep in raw for sep in (os.sep, os.altsep) if sep)
    if not has_sep:
        safe_path = _safe_path_env()
        found = _safe_which(raw, safe_path)
        if found:
            return Path(found).resolve()
        raise FileNotFoundError(f"executable not found on safe PATH: {raw}")
    path = Path(raw).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"executable is not a file: {path}")
    return path


def select_reference_engine(case, explicit_reference=None, fallback_reference=None):
    """Return resolved reference engine Path for a case.

    Explicit --reference always wins. Otherwise prefer category-appropriate
    upstream engines (LuaLaTeX / XeLaTeX) when installed, falling back to
    the default pdfLaTeX engine.
    """
    if explicit_reference:
        return resolve_exe(str(explicit_reference))
    preferred = REFERENCE_CATEGORY_ENGINES.get(case.get("category", ""))
    if preferred:
        try:
            return resolve_exe(preferred)
        except (FileNotFoundError, ValueError):
            pass
    if fallback_reference:
        return resolve_exe(str(fallback_reference))
    return resolve_exe("pdflatex")


def safe_id(relative):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", relative.as_posix())


def module_name(relative):
    if relative.parts and relative.parts[0] == "base":
        return "base"
    if len(relative.parts) > 1 and relative.parts[0] == "required":
        return relative.parts[1]
    return "other"


def reference_engine_key(reference):
    if not reference:
        return ""
    name = Path(str(reference)).stem.lower()
    if "lua" in name:
        return "luatex"
    if "xe" in name:
        return "xetex"
    if "pdf" in name:
        return "pdftex"
    if "etex" in name or name in {"latex", "elatex"}:
        return "etex"
    return name


def resolve_tlg_path(case_path, reference):
    """Return (tlg_path, engine_label) preferring engine-specific .tlg."""
    engine = reference_engine_key(reference)
    if engine:
        specific = case_path.with_suffix(f".{engine}.tlg")
        if specific.is_file():
            return specific, engine
    default = case_path.with_suffix(".tlg")
    if default.is_file():
        return default, "default"
    return None, ""


def strip_tex_comment(line):
    """Return line prefix before the first unescaped TeX '%' comment."""
    i = 0
    length = len(line)
    while i < length:
        if line[i] == "%":
            backslashes = 0
            j = i - 1
            while j >= 0 and line[j] == "\\":
                backslashes += 1
                j -= 1
            if backslashes % 2 == 0:
                return line[:i]
        i += 1
    return line


def _find_uncommented_tokens(text):
    """Locate uncommented \\documentclass, \\START, \\END, \\end{document} outside filecontents."""
    found = {
        "documentclass": False,
        "start": False,
        "explicit_end": None,
        "end_document": None,
    }
    in_filecontents = 0
    offset = 0
    for raw_line in text.splitlines(keepends=True):
        code = strip_tex_comment(raw_line.rstrip("\r\n"))
        if in_filecontents > 0:
            if FILECONTENTS_END_RE.search(code):
                in_filecontents -= 1
            offset += len(raw_line)
            continue
        if FILECONTENTS_BEGIN_RE.search(code):
            if not FILECONTENTS_END_RE.search(code):
                in_filecontents += 1
            offset += len(raw_line)
            continue
        if not found["documentclass"] and DOCCLASS_RE.search(code):
            found["documentclass"] = True
        if not found["start"] and START_MACRO_RE.search(code):
            found["start"] = True
        if found["explicit_end"] is None:
            m_end = EXPLICIT_END_RE.search(code)
            if m_end:
                found["explicit_end"] = (offset + m_end.start(), offset + m_end.end(), code[:m_end.start()])
        if found["end_document"] is None:
            m_doc = DOC_END_RE.search(code)
            if m_doc:
                found["end_document"] = (offset + m_doc.start(), offset + m_doc.end(), code[:m_doc.start()])
        offset += len(raw_line)
    return found


def stage_text(text):
    """Stage .lvt source with implicit \\END after \\end{document}, respecting explicit \\END."""
    tokens = _find_uncommented_tokens(text)
    if tokens["explicit_end"] is not None:
        if tokens["end_document"] is None and tokens["documentclass"]:
            _, end_pos, _ = tokens["explicit_end"]
            return text[:end_pos] + "\n\\end{document}\n", True, "append_end_document_after_explicit_END"
        return text, False, ""
    if tokens["start"] and tokens["end_document"] is not None:
        _, doc_end_pos, prefix = tokens["end_document"]
        indent = prefix if prefix and not prefix.strip() else ""
        # Place implicit \\END after \\end{document} so enddocument hooks and
        # auxiliary closing are logged inside the marked region. Truncate dead
        # trailing text after \\end{document} (TeX stops reading there).
        return text[:doc_end_pos] + f"\n{indent}\\END\n", True, "insert_implicit_END_after_end_document"
    return text, False, ""


def discover(upstream, include_disabled=False):
    upstream = upstream.resolve(strict=True)
    cases = []
    for path in sorted(upstream.rglob("*.lvt")):
        if not path.is_file():
            continue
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


def _is_within(path, root):
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def _validate_copy_source(source, boundary_root):
    if source.is_symlink():
        raise ValueError(f"refusing to copy symlink: {source}")
    if boundary_root is not None and not _is_within(source, boundary_root):
        raise ValueError(f"refusing to copy file outside {boundary_root}: {source}")


def _validate_safe_basename(name, label="filename"):
    if not name or name in {".", ".."} or any(c in name for c in ("/", "\\", "\x00")):
        raise ValueError(f"unsafe {label}: {name!r}")
    return name


def copy_file(source, destination, boundary_root=None):
    _validate_copy_source(source, boundary_root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_tree(source, destination, boundary_root=None, skip_names=()):
    if not source.is_dir():
        return
    if source.is_symlink():
        raise ValueError(f"refusing to copy symlink directory: {source}")
    root = boundary_root if boundary_root is not None else source
    for entry in sorted(source.rglob("*")):
        if entry.is_symlink():
            continue
        if entry.name in skip_names:
            continue
        if not _is_within(entry, root):
            continue
        rel = entry.relative_to(source)
        target = destination / rel
        if entry.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif entry.is_file():
            copy_file(entry, target, boundary_root=root)


def copy_module_files(module_dir, work, boundary_root=None):
    if not module_dir.is_dir():
        return
    for pattern in ("*.sty", "*.cls", "*.def", "*.cfg", "*.fd", "*.ltx", "*.tex"):
        for source in sorted(module_dir.glob(pattern)):
            if source.is_symlink() or not source.is_file():
                continue
            copy_file(source, work / source.name, boundary_root=boundary_root)


def _flatten_support_dir(source_dir, work, boundary_root, protected_names=()):
    if not source_dir.is_dir() or source_dir.is_symlink():
        return
    for entry in sorted(source_dir.iterdir()):
        if entry.is_symlink():
            continue
        if entry.name in protected_names:
            continue
        if not _is_within(entry, boundary_root):
            continue
        if entry.is_file():
            copy_file(entry, work / entry.name, boundary_root=boundary_root)
        elif entry.is_dir():
            copy_tree(entry, work / entry.name, boundary_root=boundary_root)


def stage_workspace(upstream, case, work, *, for_reference=False):
    work.mkdir(parents=True, exist_ok=True)
    upstream_root = upstream.resolve()
    source = case["path"]
    _validate_copy_source(source, upstream_root)
    text = source.read_text(encoding="utf-8", errors="replace")
    text, transformed, transform_reason = stage_text(text)
    input_name = _validate_safe_basename(source.stem + ".tex", "input filename")
    (work / input_name).write_text(text, encoding="utf-8", newline="\n")

    # Global support files are copied first; module and test-local files win
    # when names collide. Regression harness files are restored last so a
    # staged test-local file cannot shadow them.
    support_dir = upstream / "support"
    copy_tree(
        support_dir, work, boundary_root=upstream_root,
        skip_names=SKIP_SUPPORT_FILES if for_reference else (),
    )
    copy_module_files(upstream / "base", work, boundary_root=upstream_root)
    module_dir = upstream / "required" / case["module"]
    if _is_within(module_dir, upstream_root):
        copy_module_files(module_dir, work, boundary_root=upstream_root)
    copy_module_files(upstream / "required" / "firstaid", work, boundary_root=upstream_root)

    protected = {"regression-test.tex", "regression-test.cfg", input_name, source.name}
    for source_file in sorted(source.parent.iterdir()):
        if not source_file.is_file() or source_file.is_symlink():
            continue
        if source_file.suffix not in COPY_SUFFIXES:
            continue
        if source_file.suffix in {".lvt", ".tlg"}:
            continue
        if source_file.name in protected:
            continue
        copy_file(source_file, work / source_file.name, boundary_root=upstream_root)
    copy_tree(source.parent / "helpers", work / "helpers", boundary_root=upstream_root)
    copy_tree(source.parent / "support", work / "support", boundary_root=upstream_root)
    # Some documents inspect their own .lvt file, e.g. with \GetFileInfo.
    # Stage the original source under its own name alongside the .tex driver.
    copy_file(source, work / source.name, boundary_root=upstream_root)
    for folder in ("helpers", "support"):
        _flatten_support_dir(
            source.parent / folder, work, upstream_root, protected_names=protected
        )
    if for_reference:
        for name in ("regression-test.tex", "regression-test.cfg"):
            upstream_file = support_dir / name
            if upstream_file.is_file() and not upstream_file.is_symlink():
                copy_file(upstream_file, work / name, boundary_root=upstream_root)
    else:
        (work / "regression-test.tex").write_text(SHIM, encoding="utf-8", newline="\n")
        (work / "regression-test.cfg").write_text(
            "% BloodTex empty regression-test.cfg replacement\n", encoding="utf-8", newline="\n"
        )
    return {
        "work": work,
        "input": input_name,
        "pdf": work / (source.stem + ".pdf"),
        "log": work / (source.stem + ".log"),
        "source_transformed": transformed,
        "transform_reason": transform_reason,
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


def sanitize_reference_options(options, is_miktex):
    """Validate and normalize reference-engine TeX CLI flags safely."""
    safe = []
    for opt in options:
        low = str(opt).lower()
        for bad in FORBIDDEN_TEX_FLAGS:
            if low == bad or low.startswith(bad + "="):
                raise ValueError(f"unsafe TeX flag rejected: {opt}")
        # Omit -halt-on-error so upstream \\show / expected-error checks match
        # l3build's nonstopmode logging; TeX still exits non-zero on errors.
        if low in {"-halt-on-error", "--halt-on-error"}:
            continue
        safe.append(str(opt))
    if "-interaction=nonstopmode" not in safe and "--interaction=nonstopmode" not in safe:
        safe.append("-interaction=nonstopmode")
    if is_miktex:
        if "-disable-installer" not in safe:
            safe.append("-disable-installer")
        if "-disable-write18" not in safe:
            safe.append("-disable-write18")
    else:
        if "-no-shell-escape" not in safe:
            safe.append("-no-shell-escape")
    return safe


def reference_engine_options(resolved_engine):
    raw = latex_options(str(resolved_engine))
    is_miktex = "-disable-installer" in raw or "-disable-write18" in raw
    return sanitize_reference_options(raw, is_miktex)


def build_reference_env(work, tex_support_dirs=(), lua_support_dirs=()):
    """Build a hardened subprocess environment for reference TeX engines."""
    env = {
        key: value for key, value in os.environ.items()
        if key not in STRIPPED_REFERENCE_ENV_KEYS
    }
    env["PATH"] = _safe_path_env()
    env["openin_any"] = "p"
    env["openout_any"] = "p"
    env["shell_escape"] = "f"
    env["MIKTEX_AUTOINSTALL"] = "0"
    tex_entries = [str(Path(work).resolve())]
    for directory in tex_support_dirs:
        p = Path(directory)
        if p.is_dir():
            tex_entries.append(str(p.resolve()))
    # Trailing separator preserves system texmf search after local support dirs.
    env["TEXINPUTS"] = os.pathsep.join(tex_entries) + os.pathsep
    lua_entries = [str(Path(work).resolve())]
    for directory in lua_support_dirs:
        p = Path(directory)
        if p.is_dir():
            lua_entries.append(str(p.resolve()))
    env["LUAINPUTS"] = os.pathsep.join(lua_entries) + os.pathsep
    return env


def _upstream_texmf_support_dirs(upstream):
    """Return non-core upstream texmf dirs that do not shadow system l3kernel."""
    base = upstream / "texmf" / "tex" / "latex"
    tex_dirs = [base / name for name in ("pdfmanagement", "tagpdf", "mwe") if (base / name).is_dir()]
    lua_dirs = [base / name for name in ("pdfmanagement", "tagpdf") if (base / name).is_dir()]
    return tex_dirs, lua_dirs


def prepare_reference_support_dirs(upstream, cache_root=None, timeout=30):
    """Return (tex_dirs, lua_dirs) of authentic upstream support files.

    If upstream/required/latex-lab/latex-lab.ins is present and cache_root is
    given, unpack it once in an isolated directory using local TeX with
    installers, write18 and unrestricted file access disabled.
    """
    upstream_root = upstream.resolve()
    tex_dirs, lua_dirs = _upstream_texmf_support_dirs(upstream_root)
    lab_dir = upstream_root / "required" / "latex-lab"
    lab_ins = lab_dir / "latex-lab.ins"
    if cache_root is None or not lab_ins.is_file() or lab_ins.is_symlink():
        return tex_dirs, lua_dirs
    inputs = [p for p in sorted(lab_dir.iterdir())
              if p.is_file() and not p.is_symlink() and p.suffix in {".dtx", ".ins"}]
    digest = sha256()
    for source in inputs:
        digest.update(source.name.encode("utf-8"))
        digest.update(sha256(source.read_bytes()).digest())
    root = Path(cache_root).resolve()
    target = root / "_reference_support" / ("latex-lab-" + digest.hexdigest()[:16])
    if not target.resolve().is_relative_to(root):
        raise ValueError("reference support directory escapes output root")
    cache_key = (str(upstream_root), str(target))
    with UNPACKED_LAB_LOCK:
        if cache_key in UNPACKED_LAB_CACHE:
            cached = UNPACKED_LAB_CACHE[cache_key]
            if cached and cached.is_dir():
                return [cached, *tex_dirs], lua_dirs
            return tex_dirs, lua_dirs
        marker = target / "documentmetadata-support.ltx"
        if not marker.is_file():
            try:
                unpacker = None
                for candidate in ("pdftex", "tex"):
                    try:
                        unpacker = resolve_exe(candidate)
                        break
                    except (FileNotFoundError, ValueError):
                        continue
                if unpacker is None:
                    UNPACKED_LAB_CACHE[cache_key] = None
                    return tex_dirs, lua_dirs
                if target.exists():
                    # Never recursively remove a directory supplied by a caller.
                    target = Path(tempfile.mkdtemp(prefix="latex-lab-", dir=target.parent))
                    marker = target / "documentmetadata-support.ltx"
                else:
                    target.mkdir(parents=True)
                for entry in inputs:
                    copy_file(entry, target / entry.name, boundary_root=upstream_root)
                opts = reference_engine_options(unpacker)
                if "-halt-on-error" not in opts:
                    opts.append("-halt-on-error")
                env = build_reference_env(target)
                log = target / "unpack.txt"
                returncode, timed_out = wait_for_process(
                    [str(unpacker), *opts, "latex-lab.ins"], target, timeout, log, env=env
                )
                if timed_out or returncode != 0 or not marker.is_file():
                    UNPACKED_LAB_CACHE[cache_key] = None
                    return tex_dirs, lua_dirs
            except Exception:
                UNPACKED_LAB_CACHE[cache_key] = None
                return tex_dirs, lua_dirs
        UNPACKED_LAB_CACHE[cache_key] = target
        return [target, *tex_dirs], lua_dirs


def wait_for_process(command, cwd, timeout, log_path, env=None):
    # File-backed output avoids the Windows subprocess.run timeout trap: after
    # killing a direct child, communicate() can wait forever for a pipe held by
    # a grandchild. Wait on the process itself and terminate the whole tree.
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, env=env,
            **process_group_options(),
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


def run_engine(engine, staged, reference, passes, timeout, *,
               tex_support_dirs=(), lua_support_dirs=(), format_spec=None,
               diagnostic_check=None):
    records = []
    work_dir = Path(staged["work"]).resolve()
    input_name = _validate_safe_basename(staged["input"], "input filename")
    if format_spec is not None:
        if not reference or format_spec.engine != reference_engine_key(engine):
            raise ValueError("incompatible upstream reference format")
        resolved = format_spec.binary
        options = format_spec.args
        env = latex2e_formats.build_env(format_spec, work_dir)
    else:
        resolved = resolve_exe(str(engine))
        options = reference_engine_options(resolved) if reference else []
        env = (build_reference_env(work_dir, tex_support_dirs, lua_support_dirs)
               if reference else None)
    for index in range(passes):
        if reference:
            flag = "--" if reference_engine_key(resolved) == "luatex" else "-"
            command = [str(resolved), *options,
                       f"{flag}output-directory={work_dir}", input_name]
        else:
            command = [str(resolved), "-interaction=nonstopmode", input_name, "-o", str(staged["pdf"])]
        log = work_dir / f"pass{index + 1}.txt"
        returncode, timed_out = wait_for_process(
            command, work_dir, timeout, log, env=env
        )
        records.append({
            "pass": index + 1,
            "command": command,
            "exit_code": returncode,
            "timed_out": timed_out,
            "log": str(log),
        })
        if timed_out:
            break
        if returncode != 0:
            if not (returncode == 1 and diagnostic_check
                    and diagnostic_check({"passes": records}, index + 1)):
                break
            records[-1]["diagnostic_exit"] = True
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


def first_text_diff(expected_text, actual_text, context=32):
    if expected_text == actual_text:
        return None
    limit = min(len(expected_text), len(actual_text))
    pos = 0
    while pos < limit and expected_text[pos] == actual_text[pos]:
        pos += 1
    start = max(0, pos - context)
    return {
        "offset": pos,
        "expected": expected_text[start:pos + context],
        "actual": actual_text[start:pos + context],
    }


def compare_pdfs(reference, bloodtex):
    if not reference["valid"] or not bloodtex["valid"]:
        return False, "PDF readability mismatch", None
    if reference["page_count"] != bloodtex["page_count"]:
        detail = f"ref={reference['page_count']} bloodtex={bloodtex['page_count']}"
        return False, f"page count mismatch ({detail})", {"pages": detail}
    reference_text = normalize_text(reference["text"])
    bloodtex_text = normalize_text(bloodtex["text"])
    if not reference_text and not bloodtex_text:
        return None, "empty or log-only PDF text", None
    if reference_text == bloodtex_text:
        return True, "normalized text and page count match", None
    diff = first_text_diff(reference_text, bloodtex_text)
    return False, "normalized text mismatch", diff


def _strip_blank_edges(lines):
    start = 0
    end = len(lines)
    while start < end and lines[start] == "":
        start += 1
    while end > start and lines[end - 1] == "":
        end -= 1
    return lines[start:end]


def _unwrap_tex_log_lines(lines):
    """Unwrap raw 79-column TeX log hard-wraps without merging distinct records."""
    if not lines:
        return []
    result = []
    i = 0
    total = len(lines)
    while i < total:
        current = lines[i]
        seg_len = len(current)
        while seg_len == 79 and i + 1 < total:
            nxt = lines[i + 1]
            if not nxt or NEW_LOG_RECORD_RE.match(nxt):
                break
            if current.endswith(":") or current.endswith(").") or (
                current.endswith(".") and nxt[0].isupper()
            ):
                break
            current += nxt
            seg_len = len(nxt)
            i += 1
        result.append(current)
        i += 1
    return result


def _normalize_path_match(match, work_dir_norm):
    prefix = match.group("prefix")
    raw_path = match.group("path").replace("\\", "/")
    if work_dir_norm:
        raw_cmp = raw_path.lower() if os.name == "nt" else raw_path
        work_cmp = work_dir_norm.lower() if os.name == "nt" else work_dir_norm
        if raw_cmp.startswith(work_cmp + "/"):
            return prefix + raw_path[len(work_dir_norm) + 1:]
    if raw_path.startswith("./"):
        return prefix + raw_path[2:]
    if raw_path.startswith("../"):
        return prefix + raw_path.rsplit("/", 1)[-1]
    return prefix + raw_path.rsplit("/", 1)[-1]


def _join_adjacent_paren_loads(lines):
    """Symmetrically normalize ')\\n(<file.ext>' to ') (<file.ext>'."""
    if not lines:
        return []
    joined = []
    i = 0
    total = len(lines)
    while i < total:
        current = lines[i]
        if current.endswith(")") and i + 1 < total and PAREN_LOAD_START_RE.match(lines[i + 1]):
            joined.append(f"{current} {lines[i + 1]}")
            i += 2
        else:
            joined.append(current)
            i += 1
    return joined


def normalize_l3build_line(line, work_dir=None):
    """Apply precise l3build-style normalization to one TeX/LaTeX log line."""
    work_dir_norm = ""
    if work_dir:
        work_dir_norm = str(work_dir).replace("\\", "/").rstrip("/")
    line = BANNER_DATE_RE.sub(r"\1....-..-..\2", line)
    line = APPLIED_DATE_RE.sub(r"\1....-..-..\2", line)
    meta = METADATA_LINE_RE.match(line)
    if meta:
        ver = " v..." if meta.group("ver") else ""
        line = f"{meta.group('head')}....-..-..{ver}{meta.group('rest')}"
    line = QUOTED_PKG_VER_RE.sub(r"\1....-..-..\2...", line)
    line = FIRSTAID_VER_RE.sub(r"\1....-..-..\2...", line)
    line = REGISTER_ASSIGN_RE.sub(r"\1=\\\2...", line)
    line = INPUT_LINE_RE.sub(r"\1...", line)
    line = WRAPPED_MESSAGE_LINE_RE.sub(r"\1....", line)
    line = AT_LINES_RE.sub(r"\1...", line)
    line = L_DOT_LINE_RE.sub(r"\1 ...", line)
    line = FILE_TOKEN_PATH_RE.sub(lambda m: _normalize_path_match(m, work_dir_norm), line)
    return line


def normalize_l3build_lines(lines, work_dir=None, unwrap=False):
    working = _unwrap_tex_log_lines(lines) if unwrap else list(lines)
    # l3build's killcheck removes engine stream-open tracing. Keep actual
    # file-load records, user output and diagnostics about opening files.
    normalized = [normalize_l3build_line(line, work_dir=work_dir)
                  for line in working if not STREAM_OPEN_RE.match(line)]
    normalized = _join_adjacent_paren_loads(normalized)
    # l3build-check.lua discards space-only TeX context padding, including
    # between diagnostics. Preserve all whitespace on nonempty records.
    return [line for line in normalized if line.strip(" ")]


def parse_upstream_tlg(expected_path):
    """Parse an upstream .tlg file, returning (body_lines, error_reason)."""
    if expected_path is None or not expected_path.is_file():
        return None, "upstream expectation missing"
    lines = expected_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return None, "upstream .tlg expectation is empty"
    if len(lines) < 2 or not UPSTREAM_HEADER_RE.match(lines[0]):
        return None, "unrecognized upstream log header"
    if lines[1] != UPSTREAM_HEADER_LINE2:
        return None, "unrecognized upstream log header"
    return _strip_blank_edges(lines[2:]), ""


def inspect_expected_diagnostics(expected_path):
    """Summarize errors and warnings explicitly expected in an upstream .tlg."""
    info = {
        "has_error": False,
        "has_show": False,
        "has_latex_error": False,
        "has_warning": False,
        "has_box_warning": False,
        "has_missing_char": False,
        "error_count": 0,
        "warning_count": 0,
        "sample": [],
    }
    body, err = parse_upstream_tlg(expected_path)
    if body is None or err:
        return info
    for line in body:
        if line.startswith("l. ...") and re.search(r"\\(?:[a-zA-Z@:_]*[Ss]how[a-zA-Z@:_]*)", line):
            info["has_show"] = True
        if line.startswith("! "):
            info["has_error"] = True
            info["error_count"] += 1
            if line.startswith("! LaTeX Error:"):
                info["has_latex_error"] = True
            if len(info["sample"]) < MAX_DIAGNOSTIC_SAMPLES:
                info["sample"].append(line)
        elif re.match(r"^(?:LaTeX|Package\s+\S+|Class\s+\S+)\s+Warning:", line):
            info["has_warning"] = True
            info["warning_count"] += 1
            if len(info["sample"]) < MAX_DIAGNOSTIC_SAMPLES:
                info["sample"].append(line)
        elif line.startswith(("Overfull \\", "Underfull \\")):
            info["has_box_warning"] = True
        elif line.startswith("Missing character:"):
            info["has_missing_char"] = True
    return info


def extract_marked_log_lines(actual_path):
    """Extract lines between START-TEST-LOG and END-TEST-LOG honoring OMIT/TIMO."""
    if actual_path is None or not actual_path.is_file():
        return None, "BloodTex log missing"
    actual = actual_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if actual.count("START-TEST-LOG") != 1 or actual.count("END-TEST-LOG") != 1:
        return None, "BloodTex log lacks a unique regression section"
    start, end = actual.index("START-TEST-LOG"), actual.index("END-TEST-LOG")
    if end <= start:
        return None, "BloodTex regression markers out of order"
    lines = []
    active_omit = None
    for line in actual[start + 1:end]:
        if line in OMIT_PAIRS:
            if active_omit is not None:
                return None, "BloodTex log has unbalanced omission markers"
            active_omit = OMIT_PAIRS[line]
        elif line in TIMO_MARKERS:
            if active_omit != line:
                return None, "BloodTex log has unbalanced omission markers"
            active_omit = None
        elif active_omit is None:
            lines.append(line)
    if active_omit is not None:
        return None, "BloodTex log has an unterminated omission section"
    lines = _strip_blank_edges(lines)
    # Strip optional upstream STARTMESSAGE header when emitted by the shim.
    if (
        len(lines) >= 2
        and UPSTREAM_HEADER_RE.match(lines[0])
    ):
        if len(lines) >= 3 and lines[1] == "" and lines[2] == UPSTREAM_HEADER_LINE2:
            lines = _strip_blank_edges(lines[3:])
        elif lines[1] == UPSTREAM_HEADER_LINE2:
            lines = _strip_blank_edges(lines[2:])
    return lines, ""


def make_concise_diff(expected_lines, actual_lines, expected_label, actual_label="bloodtex.log",
                      max_lines=MAX_DIFF_LINES):
    first_diff = None
    limit = min(len(expected_lines), len(actual_lines))
    for idx in range(limit):
        if expected_lines[idx] != actual_lines[idx]:
            first_diff = {
                "line": idx + 1,
                "expected": expected_lines[idx],
                "actual": actual_lines[idx],
            }
            break
    if first_diff is None and len(expected_lines) != len(actual_lines):
        first_diff = {
            "line": limit + 1,
            "expected": expected_lines[limit] if limit < len(expected_lines) else "<EOF>",
            "actual": actual_lines[limit] if limit < len(actual_lines) else "<EOF>",
        }
    unified = list(difflib.unified_diff(
        expected_lines, actual_lines,
        fromfile=expected_label, tofile=actual_label,
        lineterm="", n=2,
    ))
    truncated = len(unified) > max_lines
    if truncated:
        extra = len(unified) - max_lines
        unified = unified[:max_lines] + [f"... ({extra} more diff lines)"]
    return first_diff, unified


def compare_upstream_log_detailed(expected_path, actual_path, work_dir=None):
    expected_body, exp_err = parse_upstream_tlg(expected_path)
    if expected_body is None:
        return {
            "match": None, "note": exp_err, "mode": "none",
            "expected_lines": None, "actual_lines": None,
            "first_diff": None, "diff": [],
        }
    actual_body, act_err = extract_marked_log_lines(actual_path)
    if actual_body is None:
        return {
            "match": None, "note": act_err, "mode": "none",
            "expected_lines": len(expected_body), "actual_lines": None,
            "first_diff": None, "diff": [],
        }
    exact_match = actual_body == expected_body
    if exact_match:
        return {
            "match": True, "note": "upstream regression log matches", "mode": "exact",
            "expected_lines": len(expected_body), "actual_lines": len(actual_body),
            "first_diff": None, "diff": [],
        }
    norm_expected = normalize_l3build_lines(expected_body, work_dir=None, unwrap=False)
    norm_actual = normalize_l3build_lines(actual_body, work_dir=work_dir, unwrap=True)
    if norm_actual == norm_expected:
        return {
            "match": True, "note": "upstream regression log matches (normalized)",
            "mode": "normalized",
            "expected_lines": len(norm_expected), "actual_lines": len(norm_actual),
            "first_diff": None, "diff": [],
        }
    label = expected_path.name if expected_path is not None else "expected.tlg"
    first_diff, diff_lines = make_concise_diff(norm_expected, norm_actual, label)
    return {
        "match": False, "note": "upstream regression log differs", "mode": "normalized",
        "expected_lines": len(norm_expected), "actual_lines": len(norm_actual),
        "first_diff": first_diff, "diff": diff_lines,
    }


def compare_upstream_log(expected_path, actual_path, work_dir=None):
    detail = compare_upstream_log_detailed(expected_path, actual_path, work_dir=work_dir)
    return detail["match"], detail["note"]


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


def _classify_reference_failure(reference_run, reference_pdf, expected_diagnostics):
    if any(item["timed_out"] for item in reference_run["passes"]):
        return "timed_out"
    if not reference_run["ok"]:
        if expected_diagnostics["has_error"]:
            return "expected_diagnostics_incomplete_or_different"
        return "compile_error"
    if reference_pdf["exists"] and not reference_pdf["valid"]:
        return "invalid_pdf"
    return ""


def matches_diagnostic_run(run, passes, staged, expectation, diagnostics, *, settling=False):
    r"""Accept TeX's exit 1 only for a complete, verified diagnostic transcript.

    In nonstop mode even a successful \show operation sets TeX's error
    history. A matching .tlg and all requested passes are required, and
    errors outside the checked section must never be hidden.
    """
    if not (diagnostics.get("has_show") or diagnostics.get("has_error")):
        return False
    records = run["passes"]
    if len(records) != passes or not records or records[-1]["exit_code"] != 1:
        return False
    if any(r["timed_out"] or r["exit_code"] not in (0, 1) for r in records):
        return False
    path = staged["log"]
    if not path.is_file():
        return False
    log = path.read_text(encoding="utf-8", errors="replace")
    before, _, rest = log.partition("START-TEST-LOG")
    _, _, after = rest.partition("END-TEST-LOG")
    if re.search(r"(?m)^!|Emergency stop|Fatal error occurred", before + "\n" + after):
        return False
    if not diagnostics.get("has_error") and re.search(r"(?m)^!", log):
        return False
    if settling:
        # Some diagnostics occur on every pass, while last-page numbers
        # and labels depend on the previous aux file. Allow another pass
        # only after a complete diagnostic run. This never awards a pass.
        lines, err = extract_marked_log_lines(path)
        if err or lines is None:
            return False
        return any(line.startswith(("! ", "> ")) for line in lines)
    return compare_upstream_log_detailed(expectation, path, staged["work"])["match"] is True


def _combine_comparison(reference_no_pdf, pdf_match, pdf_note, log_detail):
    log_match = log_detail["match"]
    log_note = log_detail["note"]
    if reference_no_pdf:
        return "log_only", log_match, log_note
    if pdf_match is True and log_match is True:
        return "pdf_and_log", True, "PDF and upstream log match"
    if pdf_match is False and log_match is False:
        return "pdf_and_log", False, f"PDF ({pdf_note}) and log ({log_note}) mismatch"
    if pdf_match is False:
        return "pdf_and_log", False, f"PDF mismatch ({pdf_note}); log: {log_note}"
    if log_match is False:
        return "pdf_and_log", False, f"PDF matches; log mismatch ({log_note})"
    if pdf_match is None and log_match is True:
        return "pdf_and_log", True, "upstream log matches (empty PDF text)"
    return "pdf_and_log", None, f"PDF: {pdf_note}; log not comparable ({log_note})"


def _short_diff_summary(log_detail):
    first = log_detail.get("first_diff")
    if not first:
        return ""
    exp = first["expected"][:80]
    act = first["actual"][:80]
    return f"log L{first['line']}: expected {exp!r}, got {act!r}"


def run_case(upstream, case, output_root, reference, bloodtex, passes, timeout, *,
             explicit_reference=False, reference_support_dirs=None, formats=None):
    result = {
        "id": case["id"], "relative": case["relative"],
        "category": case["category"], "module": case["module"],
        "skipped": case["skipped"], "status": "skipped" if case["skipped"] else "failed",
        "skip_reason": case["skip_reason"], "errors": [], "warnings": [],
        "reference": None, "bloodtex": None, "comparison": None,
        "expected_tlg": "", "expected_tlg_engine": "", "expected_diagnostics": None,
        "reference_failure_reason": "",
    }
    if case["skipped"]:
        return result
    case_reference = (
        reference if explicit_reference
        else select_reference_engine(case, explicit_reference=None, fallback_reference=reference)
    )
    tlg_path, tlg_engine = resolve_tlg_path(case["path"], case_reference)
    if tlg_path is not None:
        try:
            result["expected_tlg"] = tlg_path.relative_to(upstream).as_posix()
        except ValueError:
            result["expected_tlg"] = str(tlg_path)
        result["expected_tlg_engine"] = tlg_engine
    expected_diagnostics = inspect_expected_diagnostics(tlg_path)
    result["expected_diagnostics"] = expected_diagnostics
    case_dir = output_root / _validate_safe_basename(case["id"], "case ID")
    try:
        output_root.mkdir(parents=True, exist_ok=True)
        try:
            case_dir.mkdir()
        except FileExistsError:
            # A prior run or user file may occupy the deterministic name.
            # Keep it intact and isolate this run from any stale sidecars.
            case_dir = Path(tempfile.mkdtemp(prefix=case["id"] + "-", dir=output_root))
        result["workspace"] = str(case_dir)
        reference_staged = stage_workspace(
            upstream, case, case_dir / "reference" / "work", for_reference=True
        )
        bloodtex_staged = stage_workspace(
            upstream, case, case_dir / "bloodtex" / "work", for_reference=False
        )
        result["source_transformed"] = reference_staged["source_transformed"]
        result["transform_reason"] = reference_staged["transform_reason"]
        tex_dirs, lua_dirs = reference_support_dirs or ((), ())
        ref_kwargs = {}
        if tex_dirs or lua_dirs:
            ref_kwargs = {
                "tex_support_dirs": tex_dirs,
                "lua_support_dirs": lua_dirs,
            }
        if formats is not None:
            spec = formats[reference_engine_key(case_reference)]
            ref_kwargs["format_spec"] = spec
            result["reference_format"] = str(spec.fmt_path)
        bt_kwargs = {}
        if passes > 1 and (expected_diagnostics["has_error"] or expected_diagnostics["has_show"]):
            def diagnostic_checker(staged):
                def check(run, count):
                    return matches_diagnostic_run(
                        run, count, staged, tlg_path, expected_diagnostics,
                        settling=count < passes,
                    )
                return check
            ref_kwargs["diagnostic_check"] = diagnostic_checker(reference_staged)
            bt_kwargs["diagnostic_check"] = diagnostic_checker(bloodtex_staged)
        reference_run = run_engine(
            case_reference, reference_staged, True, passes, timeout, **ref_kwargs
        )
        bloodtex_run = run_engine(bloodtex, bloodtex_staged, False, passes, timeout, **bt_kwargs)
        reference_pdf = inspect_pdf(reference_staged["pdf"])
        bloodtex_pdf = inspect_pdf(bloodtex_staged["pdf"])
        diagnostic_exit = not reference_run["ok"] and matches_diagnostic_run(
            reference_run, passes, reference_staged, tlg_path, expected_diagnostics
        )
        reference_ok = (reference_run["ok"] or diagnostic_exit) and (
            reference_pdf["valid"] or not reference_pdf["exists"]
        )
        bloodtex_diagnostic_exit = not bloodtex_run["ok"] and matches_diagnostic_run(
            bloodtex_run, passes, bloodtex_staged, tlg_path, expected_diagnostics
        )
        bloodtex_ok = (bloodtex_run["ok"] or bloodtex_diagnostic_exit) and (
            bloodtex_pdf["valid"] or not bloodtex_pdf["exists"]
        )
        reference_no_pdf = reference_ok and not reference_pdf["exists"]
        bloodtex_no_pdf = bloodtex_ok and not bloodtex_pdf["exists"]
        if reference_no_pdf:
            pdf_match, pdf_note, pdf_diff = None, "reference produced no PDF (log-only)", None
            if bloodtex_pdf["exists"]:
                result["warnings"].append("bloodtex produced a PDF though reference produced none")
        else:
            pdf_match, pdf_note, pdf_diff = compare_pdfs(reference_pdf, bloodtex_pdf)
        log_detail = compare_upstream_log_detailed(
            tlg_path, bloodtex_staged["log"], work_dir=bloodtex_staged["work"]
        )
        if not reference_ok:
            result["status"] = "reference_failed"
            ref_reason = _classify_reference_failure(
                reference_run, reference_pdf, expected_diagnostics
            )
            result["reference_failure_reason"] = ref_reason
            comparison_mode = "reference_failed"
            match, comparison_note = None, f"reference failed ({ref_reason})"
        else:
            comparison_mode, match, comparison_note = _combine_comparison(
                reference_no_pdf, pdf_match, pdf_note, log_detail
            )
            if not bloodtex_ok:
                result["status"] = "failed"
            elif match is True:
                result["status"] = "passed"
            elif match is None:
                result["status"] = "not_comparable"
            else:
                result["status"] = "failed"
        result["reference"] = {
            "engine": str(spec.binary if formats is not None else case_reference),
            "engine_key": reference_engine_key(case_reference),
            "verified_diagnostic_exit": diagnostic_exit,
            "run": reference_run, "pdf": reference_pdf,
            "compile_ok": reference_ok, "no_pdf": reference_no_pdf,
        }
        result["bloodtex"] = {
            "verified_diagnostic_exit": bloodtex_diagnostic_exit,
            "run": bloodtex_run, "pdf": bloodtex_pdf,
            "compile_ok": bloodtex_ok, "no_pdf": bloodtex_no_pdf,
        }
        result["comparison"] = {
            "mode": comparison_mode,
            "match": match,
            "note": comparison_note,
            "pdf": {"match": pdf_match, "note": pdf_note, "diff": pdf_diff},
            "log": log_detail,
        }
        if reference_pdf["error"] and not reference_ok:
            result["errors"].append("reference: " + reference_pdf["error"])
        if bloodtex_pdf["error"] and (not bloodtex_ok or reference_pdf["valid"]):
            result["errors"].append("bloodtex: " + bloodtex_pdf["error"])
        if reference_ok and match is False:
            result["errors"].append(comparison_note)
            if log_detail and log_detail["match"] is False:
                summary_line = _short_diff_summary(log_detail)
                if summary_line:
                    result["errors"].append(summary_line)
            if pdf_match is False and pdf_diff and "pages" not in pdf_diff:
                result["errors"].append(
                    f"pdf offset {pdf_diff['offset']}: expected {pdf_diff['expected']!r}, got {pdf_diff['actual']!r}"
                )
    except Exception as error:
        result["errors"].append(str(error))
        result["status"] = "failed"
    if "workspace" in result:
        # Persist completed cases even if the caller interrupts a long run.
        # A new run always stages a fresh workspace and reruns both engines.
        (case_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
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
    pdf_comparable = 0
    pdf_passed = 0
    pdf_failed = 0
    pdf_not_comparable = 0
    log_comparable = 0
    log_passed = 0
    log_failed = 0
    log_not_comparable = 0
    comparable = 0
    comparable_passed = 0
    ref_no_pdf = 0
    bt_no_pdf = 0
    both_no_pdf = 0
    bt_unexpected_pdf = 0
    expected_errors = 0
    expected_warnings = 0
    engine_specific_tlg = 0
    ref_fail_reasons = Counter()
    for item in results:
        if item["skipped"]:
            continue
        diag = item.get("expected_diagnostics") or {}
        if diag.get("has_error"):
            expected_errors += 1
        if diag.get("has_warning"):
            expected_warnings += 1
        if item.get("expected_tlg_engine") and item.get("expected_tlg_engine") != "default":
            engine_specific_tlg += 1
        if item["status"] == "reference_failed":
            ref_fail_reasons[item.get("reference_failure_reason") or "unknown"] += 1
        ref = item.get("reference") or {}
        bt = item.get("bloodtex") or {}
        if ref.get("no_pdf"):
            ref_no_pdf += 1
            if (bt.get("pdf") or {}).get("exists"):
                bt_unexpected_pdf += 1
        if bt.get("no_pdf"):
            bt_no_pdf += 1
        if ref.get("no_pdf") and bt.get("no_pdf"):
            both_no_pdf += 1
        if ref.get("compile_ok") and bt.get("compile_ok"):
            comp = item.get("comparison") or {}
            if comp.get("match") is not None:
                comparable += 1
                if item["status"] == "passed":
                    comparable_passed += 1
            pdf_comp = comp.get("pdf") or {}
            if not ref.get("no_pdf"):
                if pdf_comp.get("match") is True:
                    pdf_comparable += 1
                    pdf_passed += 1
                elif pdf_comp.get("match") is False:
                    pdf_comparable += 1
                    pdf_failed += 1
                else:
                    pdf_not_comparable += 1
            log_comp = comp.get("log")
            if isinstance(log_comp, dict):
                if log_comp.get("match") is True:
                    log_comparable += 1
                    log_passed += 1
                elif log_comp.get("match") is False:
                    log_comparable += 1
                    log_failed += 1
                else:
                    log_not_comparable += 1
    return {
        "schema_version": 2,
        "parity_claimed": parity_claimed,
        "corpus_verified": False,
        "upstream": str(upstream),
        "upstream_license": "LPPL-1.3c; complete checkout required for redistribution",
        "reference_engine": str(reference) if reference else "",
        "reference_engine_key": reference_engine_key(reference),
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
            "pdf_comparable_cases": pdf_comparable,
            "pdf_passed": pdf_passed,
            "pdf_failed": pdf_failed,
            "pdf_not_comparable": pdf_not_comparable,
            "log_comparable_cases": log_comparable,
            "log_passed": log_passed,
            "log_failed": log_failed,
            "log_not_comparable": log_not_comparable,
            "reference_no_pdf_cases": ref_no_pdf,
            "bloodtex_no_pdf_cases": bt_no_pdf,
            "both_no_pdf_cases": both_no_pdf,
            "bloodtex_unexpected_pdf_cases": bt_unexpected_pdf,
            "expected_error_cases": expected_errors,
            "verified_bloodtex_diagnostic_exits": sum(
                bool((r["bloodtex"] or {}).get("verified_diagnostic_exit")) for r in results
            ),
            "verified_reference_diagnostic_exits": sum(
                bool((r["reference"] or {}).get("verified_diagnostic_exit")) for r in results
            ),
            "expected_warning_cases": expected_warnings,
            "engine_specific_tlg_cases": engine_specific_tlg,
            "reference_failure_reasons": dict(sorted(ref_fail_reasons.items())),
            "bloodtex_compile_rate": (bloodtex_ok / executed if executed else 0.0),
            "full_parity_rate": (counts["passed"] / executed if executed else 0.0),
            "comparable_parity_rate": (
                comparable_passed / comparable if comparable else 0.0
            ),
            "pdf_comparable_parity_rate": (
                pdf_passed / pdf_comparable if pdf_comparable else 0.0
            ),
            "log_comparable_parity_rate": (
                log_passed / log_comparable if log_comparable else 0.0
            ),
        },
        "cases": results,
    }


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _format_check(check):
    if not isinstance(check, dict):
        return "-"
    match = check.get("match")
    if match is True:
        return "match"
    if match is False:
        return "diff"
    return "n/a"


def markdown_report(report):
    summary = report["summary"]
    lines = [
        "# BloodTex LaTeX2e upstream-test report", "",
        f"- Parity claimed: {str(report['parity_claimed']).lower()}",
        f"- Reference engine: {report.get('reference_engine_key') or '-'} ({report.get('reference_engine') or '-'})",
        f"- Discovered: {summary['discovered']} | selected: {summary['selected']} | executed: {summary['executed']}",
        f"- Skipped: {summary['skipped']} | reasons: {json.dumps(summary['skip_reasons'], sort_keys=True)}",
        f"- Full parity passed: {summary['passed']} | failed: {summary['failed']} | reference failed: {summary['reference_failed']} | not comparable: {summary['not_comparable']}",
        f"- Reference failure reasons: {json.dumps(summary.get('reference_failure_reasons', {}), sort_keys=True)}",
        f"- Expected diagnostics in .tlg: errors={summary.get('expected_error_cases', 0)} | warnings={summary.get('expected_warning_cases', 0)} | engine-specific .tlg={summary.get('engine_specific_tlg_cases', 0)}",
        f"- No-PDF cases: reference={summary.get('reference_no_pdf_cases', 0)} | bloodtex={summary.get('bloodtex_no_pdf_cases', 0)} | both={summary.get('both_no_pdf_cases', 0)} | bloodtex unexpected PDF={summary.get('bloodtex_unexpected_pdf_cases', 0)}",
        f"- BloodTex compile passed: {summary['bloodtex_compile_passed']} | reference compile passed: {summary['reference_compile_passed']} | both: {summary['both_compile_passed']}",
        f"- BloodTex compile rate: {summary['bloodtex_compile_rate']:.2%} | full parity rate: {summary['full_parity_rate']:.2%}",
        f"- Comparable cases: {summary['comparable_cases']} | comparable parity rate: {summary['comparable_parity_rate']:.2%}",
        f"- PDF comparable: {summary.get('pdf_comparable_cases', 0)} (pass={summary.get('pdf_passed', 0)}, fail={summary.get('pdf_failed', 0)}, n/a={summary.get('pdf_not_comparable', 0)}, rate={summary.get('pdf_comparable_parity_rate', 0.0):.2%})",
        f"- Log comparable: {summary.get('log_comparable_cases', 0)} (pass={summary.get('log_passed', 0)}, fail={summary.get('log_failed', 0)}, n/a={summary.get('log_not_comparable', 0)}, rate={summary.get('log_comparable_parity_rate', 0.0):.2%})",
        "",
        "| ID | Category | Status | Reference | BloodTex | TLG | PDF | Log | Comparison | Details |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in report["cases"]:
        reference = case["reference"]
        bloodtex = case["bloodtex"]
        ref_state = "skipped" if case["skipped"] else (
            "verified diagnostic exit" if reference and reference.get("verified_diagnostic_exit")
            else "ok (no-pdf)" if reference and reference.get("no_pdf")
            else ("ok" if reference and reference["compile_ok"] else "failed")
        )
        blood_state = "skipped" if case["skipped"] else (
            "verified diagnostic exit" if bloodtex and bloodtex.get("verified_diagnostic_exit")
            else "ok (no-pdf)" if bloodtex and bloodtex.get("no_pdf")
            else ("ok" if bloodtex and bloodtex["compile_ok"] else "failed")
        )
        comp = case["comparison"] or {}
        comparison = comp.get("note", "-") if case["comparison"] else "-"
        tlg_col = case.get("expected_tlg_engine") or "-"
        pdf_col = "-" if case["skipped"] else _format_check(comp.get("pdf"))
        log_col = "-" if case["skipped"] else _format_check(comp.get("log"))
        parts = list(case["errors"])
        if case.get("warnings"):
            parts.extend("warn: " + w for w in case["warnings"])
        details = "; ".join(parts)
        if not details and case["skipped"]:
            details = case["skip_reason"]
        lines.append(
            f"| {_cell(case['id'])} | {_cell(case['category'])} | {_cell(case['status'])} | "
            f"{_cell(ref_state)} | {_cell(blood_state)} | {_cell(tlg_col)} | "
            f"{_cell(pdf_col)} | {_cell(log_col)} | {_cell(comparison)} | {_cell(details)} |"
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
        match, _, _ = compare_pdfs(
            {"valid": True, "page_count": 1, "text": "A fi B C"},
            {"valid": True, "page_count": 1, "text": "A fi B C"},
        )
        assert match is True
        implicit_text, implicit_changed, implicit_reason = stage_text(
            "\\documentclass{article}\n\\begin{document}\n\\START\nhi\n\\end{document}\nTRAILING\n"
        )
        assert implicit_changed and implicit_reason == "insert_implicit_END_after_end_document"
        assert implicit_text.index("\\end{document}") < implicit_text.index("\\END")
        assert "TRAILING" not in implicit_text
        explicit_text, explicit_changed, _ = stage_text(
            "\\documentclass{article}\n\\begin{document}\n\\START\n\\END\n\\end{document}\n"
        )
        assert not explicit_changed and "\\END" in explicit_text
        assert normalize_l3build_line(
            "Document Class: article 2025/01/22 v1.4n Standard LaTeX document class"
        ) == "Document Class: article ....-..-.. v... Standard LaTeX document class"
        assert normalize_l3build_line("\\c@part=\\count275") == "\\c@part=\\count..."
        assert normalize_l3build_line(
            "LaTeX Font Info:    ... okay on input line 13."
        ) == "LaTeX Font Info:    ... okay on input line ...."
        assert normalize_l3build_line(
            r"(C:\Users\x\tex/latex/l3backend\l3backend-pdftex.def"
        ) == "(l3backend-pdftex.def"
        assert normalize_l3build_line("(../l3backend-pdftex.def") == "(l3backend-pdftex.def"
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
    reference_options = parser.add_mutually_exclusive_group()
    reference_options.add_argument("--reference", default=None, help="explicit reference TeX engine; omit for auto selection (pdfLaTeX default, LuaLaTeX/XeLaTeX by category)")
    reference_options.add_argument("--upstream-format", action="store_true",
                                   help="build reference formats from the selected upstream checkout")
    parser.add_argument("--format-cache", type=Path,
                        help="reuse built upstream formats across reports (default: output directory)")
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
    if args.format_cache and not args.upstream_format:
        parser.error("--format-cache requires --upstream-format")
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
    for path in (output_root, report_path, markdown_path, args.format_cache):
        if path is not None and path.resolve().is_relative_to(upstream):
            parser.error("outputs and caches must be outside the upstream checkout")
    explicit_reference = bool(args.reference)
    if args.dry_run:
        bloodtex = resolve_exe(str(args.bloodtex)) if args.bloodtex else None
        reference = resolve_exe(args.reference) if args.reference else resolve_exe("pdflatex")
        for case in selected:
            if case["skipped"]:
                print(f"SKIPPED: {case['id']} reason={case['skip_reason']}")
            else:
                case_ref = reference if explicit_reference else select_reference_engine(case, fallback_reference=reference)
                print(
                    f"DRY-RUN: {case['id']} ref={reference_engine_key(case_ref)} "
                    f"passes={automatic_passes(case) if not args.passes else args.passes}"
                )
        print(f"DRY_RUN_OK: selected={len(selected)} executed=0 parity_claimed=false")
        return
    bloodtex = resolve_exe(str(args.bloodtex))
    reference = resolve_exe(args.reference) if args.reference else resolve_exe("pdflatex")
    formats = None
    reference_support_dirs = None
    if args.upstream_format:
        engines = {reference_engine_key(select_reference_engine(case, fallback_reference=reference))
                   for case in selected if not case["skipped"]}
        try:
            formats = latex2e_formats.prepare_formats(
                upstream, args.format_cache or output_root, engines,
                timeout=max(180, args.timeout)
            ) if engines else {}
        except latex2e_formats.FormatBuildError as error:
            parser.error(str(error))
    else:
        reference_support_dirs = prepare_reference_support_dirs(
            upstream, cache_root=output_root, timeout=max(args.timeout, 30)
        )
    passes = args.passes or None
    results = []
    lock = threading.Lock()
    if args.jobs == 1:
        for case in selected:
            item = run_case(
                upstream, case, output_root, reference, bloodtex,
                passes or automatic_passes(case), args.timeout,
                explicit_reference=explicit_reference,
                reference_support_dirs=reference_support_dirs,
                formats=formats,
            )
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
                    explicit_reference=explicit_reference,
                    reference_support_dirs=reference_support_dirs,
                    formats=formats,
                )
                futures.append(future)
            for future in futures:
                item = future.result()
                results.append(item)
                with lock:
                    print(f"[{item['status'].upper()}] {item['id']}")
    report = make_report(cases, results, upstream, reference, bloodtex, output_root,
                         args.include_disabled)
    if formats is not None:
        report["upstream_formats"] = {
            key: {"binary": str(spec.binary), "format": str(spec.fmt_path)}
            for key, spec in formats.items()
        }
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
