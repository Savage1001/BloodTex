"""Isolated unpack, initex format builder, and engine configuration for upstream LaTeX2e.

Reproduces the isolated format probe workflow in Python without modifying the
upstream checkout, global MiKTeX configuration, or existing cached files
outside this module's managed subdirectory below ``cache_root``.

Safety guarantees:
- No auto-installers, no shell escape / write18, restricted file I/O
  (``openin_any=p``, ``openout_any=p``).
- Executables are resolved strictly from absolute ``PATH`` entries (no cwd
  shadowing on Windows).
- Symlinks / reparse points are rejected when reading upstream sources or
  removing owned staging/cache directories.
- Arbitrary CLI flags and path-separator injection characters are rejected.
- Rebuilds stage into owned temp directories under ``cache_root/_latex2e_formats``
  and never perform destructive deletions outside verified owned directories.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import threading
from typing import Iterable, Mapping, Sequence


SCHEMA_VERSION = 1
MANAGED_DIR_NAME = "_latex2e_formats"
MANIFEST_NAME = "manifest.json"
STAGING_PREFIX = ".staging-"
FORMAT_POLICY = "openin_any=p;openout_any=p;strict_initex;l3packages_recursive=1"
ICC_DIR_NAME = "icc"
SRGB_ICC_NAME = "sRGB.icc"
WINDOWS_SRGB_PROFILE_NAME = "sRGB Color Space Profile.icm"
MIN_ICC_PROFILE_SIZE = 128
MAX_ICC_PROFILE_SIZE = 1024 * 1024

SUPPORTED_ENGINES: frozenset[str] = frozenset({"pdftex", "luatex", "xetex"})

ENGINE_BINARY_NAMES: dict[str, str] = {
    "pdftex": "pdftex",
    "luatex": "luahbtex",
    "xetex": "xetex",
}

FORMAT_NAMES: dict[str, str] = {
    "pdftex": "pdflatex",
    "luatex": "lualatex",
    "xetex": "xelatex",
}

ENGINE_INI_REL: dict[str, tuple[str, ...]] = {
    "pdftex": ("texmf", "tex", "latex", "latexconfig", "pdflatex.ini"),
    "luatex": ("texmf", "tex", "generic", "tex-ini-files", "lualatex.ini"),
    "xetex": ("texmf", "tex", "generic", "tex-ini-files", "xelatex.ini"),
}

SKIP_SUPPORT_FILES: frozenset[str] = frozenset({"texlive.sh", "texlive.profile"})

BASE_COPY_PATTERNS: tuple[str, ...] = (
    "*.cls",
    "*.dtx",
    "*.fdd",
    "*.ins",
    "idx.tex",
    "lablst.tex",
    "ltxcheck.tex",
    "sample2e.tex",
    "small2e.tex",
    "testpage.tex",
    "*-????-??-??.sty",
    "*.txt",
)

REQUIRED_COPY_PATTERNS: tuple[str, ...] = (
    "*.dtx",
    "*.ins",
    "*.sty",
    "*.ltx",
    "*.tex",
    "*.def",
    "*.cfg",
    "*.txt",
)


@dataclass(frozen=True)
class _BundleSpec:
    name: str
    src_rel: tuple[str, ...]
    ins_files: tuple[str, ...]


REQUIRED_BUNDLES: tuple[_BundleSpec, ...] = (
    _BundleSpec("firstaid", ("required", "firstaid"), ("firstaid.ins",)),
    _BundleSpec(
        "amsmath",
        ("required", "amsmath"),
        (
            "amsbsy.ins",
            "amscd.ins",
            "amsgen.ins",
            "amsmath.ins",
            "amsopn.ins",
            "amstext.ins",
            "amsxtra.ins",
        ),
    ),
    _BundleSpec(
        "graphics",
        ("required", "graphics"),
        ("graphics.ins", "graphics-drivers.ins"),
    ),
    _BundleSpec(
        "tools",
        ("required", "tools"),
        (
            "tools.ins",
            "afterpage.ins",
            "bm.ins",
            "l3sys-query.ins",
            "longtable.ins",
            "multicol.ins",
            "tabularx.ins",
            "varioref.ins",
        ),
    ),
    _BundleSpec("latex-lab", ("required", "latex-lab"), ("latex-lab.ins",)),
)

OWNED_UNPACK_NAMES: frozenset[str] = frozenset(
    {"base", *(bundle.name for bundle in REQUIRED_BUNDLES)}
)

FORBIDDEN_CLI_FLAGS: frozenset[str] = frozenset(
    {
        "-shell-escape",
        "--shell-escape",
        "-enable-write18",
        "--enable-write18",
        "-enable-installer",
        "--enable-installer",
        "-ini",
        "--ini",
    }
)

STRIPPED_ENV_KEYS: frozenset[str] = frozenset(
    {
        "TEXINPUTS",
        "LUAINPUTS",
        "BIBINPUTS",
        "BSTINPUTS",
        "TEXFORMATS",
        "TEXMFCNF",
        "TEXMF",
        "TEXMFHOME",
        "TEXMFLOCAL",
        "TEXMFVAR",
        "TEXMFCONFIG",
        "shell_escape",
        "shell_escape_commands",
        "openin_any",
        "openout_any",
        "MIKTEX_AUTOINSTALL",
        "MIKTEX_ENABLE_INSTALLER",
        "MIKTEX_ENABLE_WRITE18",
    }
)
STRIPPED_ENV_KEYS_LOWER: frozenset[str] = frozenset(k.lower() for k in STRIPPED_ENV_KEYS)

_LOCKS_GUARD = threading.Lock()
_CACHE_LOCKS: dict[str, threading.Lock] = {}

_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class FormatBuildError(RuntimeError):
    """Raised when validating, unpacking, or building an isolated LaTeX2e format fails."""

    def __init__(
        self,
        message: str,
        *,
        stage: str = "",
        engine: str = "",
        exit_code: int | None = None,
        timed_out: bool = False,
        log_path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.engine = engine
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.log_path = log_path


@dataclass(frozen=True)
class FormatSpec:
    """Validated specification for running an engine against a local LaTeX2e format."""

    binary: Path
    args: tuple[str, ...]
    tex_paths: tuple[Path, ...]
    lua_paths: tuple[Path, ...]
    engine: str = ""
    fmt_dir: Path | None = None
    fmt_path: Path | None = None


def _cache_lock(managed_root: Path) -> threading.Lock:
    key = os.path.normcase(str(managed_root.resolve()))
    with _LOCKS_GUARD:
        lock = _CACHE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CACHE_LOCKS[key] = lock
        return lock


def _to_tex_path(path: Path) -> str:
    return str(path).replace("\\", "/")


def _validate_path_string(value: str, label: str, *, forbid_pathsep: bool = True) -> str:
    if not value:
        raise ValueError(f"{label} must not be empty")
    if any(ch in value for ch in ("\x00", "\r", "\n")):
        raise ValueError(f"{label} contains forbidden control character")
    if forbid_pathsep and os.pathsep in value:
        raise ValueError(f"{label} contains path separator {os.pathsep!r}: {value!r}")
    return value


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _assert_no_reparse_between(target: Path, boundary: Path) -> None:
    """Ensure target and every component strictly below boundary are not links/junctions."""
    boundary_abs = Path(os.path.abspath(boundary))
    target_abs = Path(os.path.abspath(target))
    try:
        rel = target_abs.relative_to(boundary_abs)
    except ValueError as exc:
        raise FormatBuildError(
            f"path escapes boundary: {target_abs} is not inside {boundary_abs}",
            stage="validate",
        ) from exc
    current = boundary_abs
    if _is_reparse_or_symlink(current):
        raise FormatBuildError(
            f"refusing to traverse symlink/reparse point: {current}",
            stage="validate",
        )
    for part in rel.parts:
        current = current / part
        if _is_reparse_or_symlink(current):
            raise FormatBuildError(
                f"refusing to traverse symlink/reparse point: {current}",
                stage="validate",
            )


def _assert_strictly_within(target: Path, boundary: Path) -> None:
    _assert_no_reparse_between(target, boundary)
    resolved_boundary = boundary.resolve()
    resolved_target = target.resolve()
    if resolved_target == resolved_boundary or not resolved_target.is_relative_to(resolved_boundary):
        raise FormatBuildError(
            f"refusing path outside owned directory: {target} (boundary: {boundary})",
            stage="validate",
        )


def _ensure_no_reparse_descendants(directory: Path) -> None:
    for root, dirs, files in os.walk(directory, topdown=True, followlinks=False):
        root_path = Path(root)
        for name in dirs + files:
            candidate = root_path / name
            if _is_reparse_or_symlink(candidate):
                raise FormatBuildError(
                    f"refusing to delete directory containing symlink/reparse point: {candidate}",
                    stage="cleanup",
                )


def _safe_remove_owned_dir(
    target: Path,
    owned_root: Path,
    *,
    allowed_names: frozenset[str] | None = None,
) -> None:
    """Safely remove a directory strictly owned inside ``owned_root``."""
    if not target.exists() and not _is_reparse_or_symlink(target):
        return
    _assert_strictly_within(target, owned_root)
    if allowed_names is not None:
        if target.name not in allowed_names and not target.name.startswith(STAGING_PREFIX):
            raise FormatBuildError(
                f"refusing to delete unrecognized directory name: {target.name!r}",
                stage="cleanup",
            )
    if not target.is_dir():
        raise FormatBuildError(
            f"expected owned directory but found non-directory: {target}",
            stage="cleanup",
        )
    _ensure_no_reparse_descendants(target)
    shutil.rmtree(target)


def _safe_replace_dir(staging: Path, target: Path, owned_root: Path, allowed_names: frozenset[str]) -> None:
    """Replace an owned directory using a verified staging sibling."""
    _assert_strictly_within(staging, owned_root)
    _assert_strictly_within(target, owned_root)
    if target.name not in allowed_names:
        raise FormatBuildError(
            f"refusing to replace unrecognized directory: {target.name!r}",
            stage="stage",
        )
    backup: Path | None = None
    try:
        if target.exists() or _is_reparse_or_symlink(target):
            backup = Path(
                tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}old-", dir=str(target.parent))
            )
            # Remove empty placeholder so os.replace/rename works on Windows.
            backup.rmdir()
            os.replace(target, backup)
        os.replace(staging, target)
    except Exception:
        if backup is not None and backup.exists() and not target.exists():
            try:
                os.replace(backup, target)
            except OSError:
                pass
        raise
    else:
        if backup is not None and backup.exists():
            _safe_remove_owned_dir(backup, owned_root)


def _safe_path_env(env: Mapping[str, str]) -> str:
    raw_path = ""
    for key, value in env.items():
        if key.lower() == "path":
            raw_path = value
            break
    entries: list[str] = []
    for raw in raw_path.split(os.pathsep):
        cleaned = raw.strip()
        if not cleaned or cleaned in {".", "./", ".\\"}:
            continue
        if not os.path.isabs(cleaned):
            continue
        entries.append(cleaned)
    return os.pathsep.join(entries)


def _safe_which(name: str, safe_path: str) -> Path | None:
    if not safe_path:
        return None
    if os.name == "nt":
        pathext = [
            ext for ext in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT;.COM").split(";") if ext
        ]
        _, ext = os.path.splitext(name)
        candidates = (
            [name]
            if ext and ext.upper() in {e.upper() for e in pathext}
            else [name] + [name + e for e in pathext]
        )
    else:
        candidates = [name]
    for directory in safe_path.split(os.pathsep):
        dir_path = Path(directory)
        for candidate in candidates:
            full = dir_path / candidate
            if full.is_file() and os.access(full, os.X_OK):
                return full.resolve()
    return None


def _resolve_engine_binary(engine_key: str) -> tuple[Path, bool, str]:
    """Return ``(resolved_binary, is_miktex, version_first_line)``."""
    binary_name = ENGINE_BINARY_NAMES[engine_key]
    safe_path = _safe_path_env(os.environ)
    found = _safe_which(binary_name, safe_path)
    if found is None:
        raise FormatBuildError(
            f"required TeX binary {binary_name!r} for engine {engine_key!r} not found on safe PATH",
            stage="resolve_engine",
            engine=engine_key,
        )
    try:
        output = subprocess.check_output(
            [str(found), "--version"],
            timeout=15,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise FormatBuildError(
            f"failed to query version for {found}: {exc}",
            stage="resolve_engine",
            engine=engine_key,
        ) from exc
    text = output.decode("utf-8", errors="replace")
    is_miktex = "miktex" in text.lower()
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and "not checked for miktex updates" not in line.lower()
    ]
    version_line = lines[0] if lines else ""
    return found, is_miktex, version_line


def _validate_cli_args(args: Sequence[str], *, allow_initex: bool = False) -> tuple[str, ...]:
    validated: list[str] = []
    for raw in args:
        arg = str(raw)
        if any(ch in arg for ch in ("\x00", "\r", "\n")):
            raise ValueError(f"CLI argument contains forbidden control character: {arg!r}")
        low = arg.lower()
        for bad in FORBIDDEN_CLI_FLAGS:
            if allow_initex and bad in {"-ini", "--ini"}:
                continue
            if low == bad or low.startswith(bad + "="):
                raise ValueError(f"unsafe TeX CLI flag rejected: {arg!r}")
        validated.append(arg)
    return tuple(validated)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_selected_files(root: Path, patterns: Sequence[str] | None = None, *, recursive: bool = False, skip: frozenset[str] = frozenset()) -> str:
    """Hash relative paths and contents of matching non-symlink regular files."""
    digest = hashlib.sha256()
    if _is_reparse_or_symlink(root) or not root.is_dir():
        digest.update(b"<missing>")
        return digest.hexdigest()
    boundary = root.resolve()
    matched: list[Path] = []
    if recursive:
        for cur, dirs, files in os.walk(root, topdown=True, followlinks=False):
            dirs.sort()
            cur_path = Path(cur)
            dirs[:] = [d for d in dirs if not _is_reparse_or_symlink(cur_path / d)]
            for name in sorted(files):
                if name in skip:
                    continue
                if patterns and not any(fnmatch.fnmatchcase(name.lower(), p.lower()) for p in patterns):
                    continue
                candidate = cur_path / name
                if _is_reparse_or_symlink(candidate) or not candidate.is_file():
                    continue
                matched.append(candidate)
    else:
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.name in skip:
                continue
            if _is_reparse_or_symlink(entry) or not entry.is_file():
                continue
            if patterns and not any(fnmatch.fnmatchcase(entry.name.lower(), p.lower()) for p in patterns):
                continue
            matched.append(entry)
    matched.sort(key=lambda p: p.relative_to(root).as_posix().lower())
    for item in matched:
        _assert_strictly_within(item, boundary)
        rel = item.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(_sha256_file(item).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _copy_file_no_symlink(src: Path, dst: Path, boundary_root: Path) -> None:
    _assert_strictly_within(src, boundary_root)
    if not src.is_file():
        raise FormatBuildError(f"expected regular file: {src}", stage="stage")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def _copy_matching_files(
    src_dir: Path,
    dst_dir: Path,
    patterns: Sequence[str],
    boundary_root: Path,
    *,
    skip: frozenset[str] = frozenset(),
) -> int:
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for entry in sorted(src_dir.iterdir(), key=lambda p: p.name.lower()):
        if entry.name in skip:
            continue
        if _is_reparse_or_symlink(entry) or not entry.is_file():
            continue
        if not any(fnmatch.fnmatchcase(entry.name.lower(), pat.lower()) for pat in patterns):
            continue
        _copy_file_no_symlink(entry, dst_dir / entry.name, boundary_root)
        copied += 1
    return copied


def _upstream_git_commit(upstream: Path) -> str:
    safe_path = _safe_path_env(os.environ)
    git_exe = _safe_which("git", safe_path)
    if git_exe is None or not (upstream / ".git").exists():
        return ""
    try:
        out = subprocess.check_output(
            [str(git_exe), "-C", str(upstream), "rev-parse", "HEAD"],
            timeout=10,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.decode("utf-8", errors="replace").strip()


def _binary_fingerprint(binary: Path, version_line: str) -> dict[str, object]:
    st = binary.stat()
    return {
        "path": str(binary),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "version": version_line,
    }


def _validate_inputs(
    upstream: Path,
    cache_root: Path,
    engines: Iterable[str],
    timeout: int,
) -> tuple[Path, Path, tuple[str, ...]]:
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise ValueError(f"timeout must be a positive integer, got {timeout!r}")

    engine_set = {str(e) for e in engines}
    if not engine_set:
        raise ValueError("engines must be non-empty")
    unknown = sorted(engine_set - SUPPORTED_ENGINES)
    if unknown:
        raise ValueError(
            f"unsupported engine(s): {', '.join(unknown)}; "
            f"supported: {', '.join(sorted(SUPPORTED_ENGINES))}"
        )
    ordered_engines = tuple(e for e in ("pdftex", "luatex", "xetex") if e in engine_set)

    if not upstream:
        raise ValueError("upstream path must not be empty")
    upstream_path = Path(upstream)
    _validate_path_string(str(upstream_path), "upstream path")
    if _is_reparse_or_symlink(upstream_path):
        raise ValueError(f"upstream path must not be a symlink/reparse point: {upstream_path}")
    if not upstream_path.is_dir():
        raise FileNotFoundError(f"upstream checkout directory not found: {upstream_path}")
    upstream_resolved = upstream_path.resolve()

    required_upstream = (
        upstream_resolved / "support",
        upstream_resolved / "base" / "unpack.ins",
        upstream_resolved / "texmf" / "tex" / "latex" / "l3kernel",
    )
    for req in required_upstream:
        if not req.exists():
            raise FileNotFoundError(f"missing required upstream LaTeX2e path: {req}")

    if not cache_root:
        raise ValueError("cache_root must not be empty")
    cache_path = Path(cache_root)
    _validate_path_string(str(cache_path), "cache_root")
    if _is_reparse_or_symlink(cache_path):
        raise ValueError(f"cache_root must not be a symlink/reparse point: {cache_path}")
    cache_resolved = Path(os.path.abspath(cache_path))
    if cache_resolved.parent == cache_resolved:
        raise ValueError(f"refusing to use filesystem root as cache_root: {cache_resolved}")
    if cache_resolved.exists():
        cache_resolved = cache_resolved.resolve()
    if cache_resolved == upstream_resolved or cache_resolved.is_relative_to(upstream_resolved):
        raise ValueError(
            f"cache_root ({cache_resolved}) must not be inside upstream ({upstream_resolved})"
        )
    if upstream_resolved.is_relative_to(cache_resolved):
        raise ValueError(
            f"upstream ({upstream_resolved}) must not be inside cache_root ({cache_resolved})"
        )
    return upstream_resolved, cache_resolved, ordered_engines


def _process_group_options() -> dict[str, object]:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill:
            subprocess.run(
                [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (AttributeError, OSError):
            pass
    if proc.poll() is None:
        proc.kill()


def _log_tail(log_path: Path, max_lines: int = 20) -> str:
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-max_lines:])


def _run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout: int,
    log_path: Path,
    env: Mapping[str, str],
    stdin_file: Path | None = None,
) -> tuple[int | None, bool]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log_fh:
        stdin_fh = stdin_file.open("rb") if stdin_file is not None else None
        try:
            proc = subprocess.Popen(
                list(command),
                cwd=cwd,
                stdin=stdin_fh if stdin_fh is not None else subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=dict(env),
                **_process_group_options(),
            )
            timed_out = False
            try:
                returncode = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                _terminate_process_tree(proc)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                returncode = None
        finally:
            if stdin_fh is not None:
                stdin_fh.close()
    return returncode, timed_out


def _build_hardened_base_env(base_env: Mapping[str, str]) -> dict[str, str]:
    env = {
        key: value
        for key, value in base_env.items()
        if key.lower() not in STRIPPED_ENV_KEYS_LOWER
    }
    env["PATH"] = _safe_path_env(base_env)
    env["openin_any"] = "p"
    env["openout_any"] = "p"
    env["shell_escape"] = "f"
    env["MIKTEX_AUTOINSTALL"] = "0"
    env["MIKTEX_ENABLE_INSTALLER"] = "f"
    env["MIKTEX_ENABLE_WRITE18"] = "f"
    return env


def _join_search_paths(paths: Iterable[Path], *, allow_system_fallback: bool) -> str:
    entries: list[str] = []
    seen: set[str] = set()
    for path in paths:
        raw = _validate_path_string(_to_tex_path(path), "search path")
        norm = os.path.normcase(raw) if os.name == "nt" else raw
        if norm in seen:
            continue
        seen.add(norm)
        entries.append(raw)
    joined = os.pathsep.join(entries)
    if allow_system_fallback:
        return joined + os.pathsep
    return joined


def _expand_tree_dirs(root: Path, *, boundary: Path | None = None) -> list[Path]:
    """Return ``root`` plus all non-symlink descendant directories in sorted order.

    When ``boundary`` is given, refuse to traverse if ``root`` escapes
    ``boundary`` or if any component from ``boundary`` through ``root`` is a
    symlink or reparse point.
    """
    boundary_resolved: Path | None = None
    if boundary is not None:
        boundary_abs = Path(os.path.abspath(boundary))
        root_abs = Path(os.path.abspath(root))
        try:
            rel = root_abs.relative_to(boundary_abs)
        except ValueError:
            return []
        current = boundary_abs
        if _is_reparse_or_symlink(current):
            return []
        for part in rel.parts:
            current = current / part
            if _is_reparse_or_symlink(current):
                return []
        try:
            boundary_resolved = boundary_abs.resolve()
        except OSError:
            return []
    if _is_reparse_or_symlink(root) or not root.is_dir():
        return []
    try:
        root_resolved = root.resolve()
    except OSError:
        return []
    if boundary_resolved is not None and not root_resolved.is_relative_to(boundary_resolved):
        return []
    result: list[Path] = [root_resolved]
    for cur, dirs, _files in os.walk(root, topdown=True, followlinks=False):
        dirs.sort()
        cur_path = Path(cur)
        safe_dirs: list[str] = []
        for name in dirs:
            candidate = cur_path / name
            if _is_reparse_or_symlink(candidate):
                continue
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if not resolved.is_relative_to(root_resolved):
                continue
            if boundary_resolved is not None and not resolved.is_relative_to(boundary_resolved):
                continue
            safe_dirs.append(name)
            result.append(resolved)
        dirs[:] = safe_dirs
    return result


def _is_valid_srgb_icc_bytes(data: bytes) -> bool:
    """Validate an ICC profile header for bounded size, RGB color space, and ``acsp``."""
    length = len(data)
    if not (MIN_ICC_PROFILE_SIZE <= length <= MAX_ICC_PROFILE_SIZE):
        return False
    declared_size = struct.unpack_from(">I", data, 0)[0]
    if declared_size != length:
        return False
    if data[16:20] != b"RGB ":
        return False
    if data[36:40] != b"acsp":
        return False
    return True


def _read_verified_srgb_icc(src: Path) -> tuple[bytes, str] | None:
    """Read and validate an sRGB ICC/ICM regular file, returning ``(data, sha256)``."""
    if _is_reparse_or_symlink(src):
        return None
    if src.suffix.lower() not in {".icm", ".icc"}:
        return None
    try:
        lst = os.lstat(src)
    except OSError:
        return None
    if not stat.S_ISREG(lst.st_mode):
        return None
    if not (MIN_ICC_PROFILE_SIZE <= lst.st_size <= MAX_ICC_PROFILE_SIZE):
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(src, flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None
        if fst.st_size != lst.st_size:
            return None
        if lst.st_ino and (fst.st_ino != lst.st_ino or fst.st_dev != lst.st_dev):
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1  # Ownership transferred to file object.
            data = fh.read(MAX_ICC_PROFILE_SIZE + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(data) != lst.st_size:
        return None
    if not _is_valid_srgb_icc_bytes(data):
        return None
    return data, hashlib.sha256(data).hexdigest()


def _find_windows_srgb_profile(env: Mapping[str, str] | None = None) -> Path | None:
    """Return the trusted Windows sRGB Color Space Profile path if available."""
    if os.name != "nt":
        return None
    source_env = os.environ if env is None else env
    system_root = ""
    for key in ("SystemRoot", "WINDIR"):
        for env_key, value in source_env.items():
            if env_key.lower() == key.lower() and value:
                system_root = value
                break
        if system_root:
            break
    if not system_root:
        return None
    try:
        _validate_path_string(system_root, "SystemRoot")
    except ValueError:
        return None
    if not os.path.isabs(system_root):
        return None
    root_path = Path(system_root)
    if _is_reparse_or_symlink(root_path):
        return None
    current = root_path
    for part in ("System32", "spool", "drivers", "color", WINDOWS_SRGB_PROFILE_NAME):
        current = current / part
        if _is_reparse_or_symlink(current):
            return None
    if not current.is_file():
        return None
    try:
        resolved_root = root_path.resolve()
        resolved_current = current.resolve()
    except OSError:
        return None
    if not resolved_current.is_relative_to(resolved_root):
        return None
    return resolved_current


def _stage_srgb_icc(
    managed_root: Path,
    manifest: dict[str, object],
) -> Path | None:
    """Stage a verified Windows sRGB profile as ``sRGB.icc`` inside ``managed_root/icc``.

    Gracefully skips (returning ``None``) on non-Windows hosts or when the
    system profile is unavailable or fails verification.
    """
    src = _find_windows_srgb_profile()
    if src is None:
        manifest.pop("icc", None)
        return None
    verified = _read_verified_srgb_icc(src)
    if verified is None:
        manifest.pop("icc", None)
        return None
    data, src_sha256 = verified
    src_str = str(src)
    src_size = len(data)

    icc_dir = managed_root / ICC_DIR_NAME
    icc_file = icc_dir / SRGB_ICC_NAME
    if icc_dir.exists() or _is_reparse_or_symlink(icc_dir):
        _assert_strictly_within(icc_dir, managed_root)
        if not icc_dir.is_dir():
            raise FormatBuildError(
                f"expected owned ICC directory but found non-directory: {icc_dir}",
                stage="stage_icc",
            )
        _ensure_no_reparse_descendants(icc_dir)

    cached = manifest.get("icc")
    if isinstance(cached, dict):
        cached_source = cached.get("source")
        if (
            cached.get("file") == SRGB_ICC_NAME
            and isinstance(cached_source, str)
            and os.path.normcase(cached_source) == os.path.normcase(src_str)
            and cached.get("size") == src_size
            and cached.get("sha256") == src_sha256
            and icc_dir.is_dir()
            and not _is_reparse_or_symlink(icc_dir)
            and icc_file.is_file()
            and not _is_reparse_or_symlink(icc_file)
            and stat.S_ISREG(os.lstat(icc_file).st_mode)
            and icc_file.stat().st_size == src_size
            and _sha256_file(icc_file) == src_sha256
        ):
            return icc_dir.resolve()

    staging = Path(tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}{ICC_DIR_NAME}-", dir=str(managed_root)))
    try:
        staged_file = staging / SRGB_ICC_NAME
        staged_file.write_bytes(data)
        if staged_file.stat().st_size != src_size or _sha256_file(staged_file) != src_sha256:
            raise FormatBuildError(
                f"staged ICC verification failed for {staged_file}",
                stage="stage_icc",
            )
        _safe_replace_dir(staging, icc_dir, managed_root, frozenset({ICC_DIR_NAME}))
    except Exception:
        if staging.exists():
            _safe_remove_owned_dir(staging, managed_root)
        raise

    manifest["icc"] = {
        "file": SRGB_ICC_NAME,
        "source": src_str,
        "size": src_size,
        "sha256": src_sha256,
    }
    return icc_dir.resolve()


def _infer_fmt_dir(spec: FormatSpec) -> Path | None:
    if spec.fmt_dir is not None:
        return Path(spec.fmt_dir)
    if spec.fmt_path is not None:
        return Path(spec.fmt_path).parent
    for arg in spec.args:
        for prefix in ("-undump=", "--undump=", "--fmt=", "-fmt="):
            if arg.startswith(prefix):
                value = arg[len(prefix) :].strip()
                if value:
                    candidate = Path(value)
                    if candidate.is_absolute():
                        return candidate.parent
    return None


def build_env(
    spec: FormatSpec,
    work: Path,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a hardened subprocess environment for running ``spec`` in ``work``.

    Does not mutate ``base_env``. Sets isolated ``TEXINPUTS``, ``LUAINPUTS``,
    and ``TEXFORMATS`` (strictly without system fallback for formats), disables
    auto-installers and shell escape, and restricts file access to paranoid mode.
    """
    if not isinstance(spec, FormatSpec):
        raise TypeError(f"spec must be a FormatSpec, got {type(spec).__name__}")
    work_path = Path(work)
    _validate_path_string(str(work_path), "work directory")
    work_resolved = Path(os.path.abspath(work_path))
    if work_resolved.exists():
        work_resolved = work_resolved.resolve()

    source_env = os.environ if base_env is None else base_env
    env = _build_hardened_base_env(source_env)

    tex_entries: list[Path] = [work_resolved]
    for p in spec.tex_paths:
        path_obj = Path(p)
        _validate_path_string(str(path_obj), "tex_paths entry")
        if path_obj.is_dir():
            tex_entries.append(path_obj.resolve())
    env["TEXINPUTS"] = _join_search_paths(tex_entries, allow_system_fallback=True)

    lua_entries: list[Path] = [work_resolved]
    for p in spec.lua_paths:
        path_obj = Path(p)
        _validate_path_string(str(path_obj), "lua_paths entry")
        if path_obj.is_dir():
            lua_entries.append(path_obj.resolve())
    env["LUAINPUTS"] = _join_search_paths(lua_entries, allow_system_fallback=True)

    fmt_dir = _infer_fmt_dir(spec)
    if fmt_dir is not None:
        _validate_path_string(str(fmt_dir), "TEXFORMATS directory")
        env["TEXFORMATS"] = _to_tex_path(fmt_dir.resolve() if fmt_dir.exists() else fmt_dir)

    return env


def _load_manifest(manifest_path: Path) -> dict[str, object]:
    if not manifest_path.is_file() or _is_reparse_or_symlink(manifest_path):
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return {}
    return data


def _save_manifest(manifest_path: Path, data: dict[str, object]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{STAGING_PREFIX}manifest-",
        suffix=".tmp",
        dir=str(manifest_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_path, manifest_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _write_docstrip_yes_file(path: Path) -> None:
    path.write_bytes(b"y\n" * 400)


def _unpacker_flags(is_miktex: bool, *, nonstop: bool, halt_on_error: bool, output_dir: Path) -> tuple[str, ...]:
    flags: list[str] = []
    if is_miktex:
        flags.extend(["-disable-installer", "-disable-write18"])
    else:
        flags.append("-no-shell-escape")
    if nonstop:
        flags.append("-interaction=nonstopmode")
    if halt_on_error:
        flags.append("-halt-on-error")
    flags.append(f"-output-directory={_to_tex_path(output_dir)}")
    return _validate_cli_args(flags)


def _initex_command(
    engine_key: str,
    binary: Path,
    is_miktex: bool,
    fmt_dir: Path,
    ini_name: str,
) -> list[str]:
    out_dir = _to_tex_path(fmt_dir)
    if engine_key == "luatex":
        args = [
            *(("--disable-installer", "--disable-write18") if is_miktex else ("--no-shell-escape",)),
            "--ini",
            "--recorder",
            "--interaction=nonstopmode",
            f"--output-directory={out_dir}",
            ini_name,
        ]
    elif engine_key == "xetex":
        args = [
            *(("-disable-installer", "-disable-write18", "-enable-etex") if is_miktex else ("-no-shell-escape", "-etex")),
            "-ini",
            "-recorder",
            "-interaction=nonstopmode",
            f"-output-directory={out_dir}",
            ini_name,
        ]
    else:
        args = [
            *(("-disable-installer", "-disable-write18") if is_miktex else ("-no-shell-escape",)),
            "-enable-etex",
            "-ini",
            "-recorder",
            "-interaction=nonstopmode",
            f"-output-directory={out_dir}",
            ini_name,
        ]
    return [str(binary), *_validate_cli_args(args, allow_initex=True)]


def _runtime_args(engine_key: str, is_miktex: bool, fmt_stem: Path) -> tuple[str, ...]:
    fmt_posix = _to_tex_path(fmt_stem)
    if engine_key == "luatex":
        args = [
            *(("--disable-installer", "--disable-write18") if is_miktex else ("--no-shell-escape",)),
            "--recorder",
            "--interaction=nonstopmode",
            f"--fmt={fmt_posix}",
        ]
    else:
        fmt_flag = f"-undump={fmt_posix}" if is_miktex else f"-fmt={fmt_posix}"
        args = [
            *(("-disable-installer", "-disable-write18") if is_miktex else ("-no-shell-escape",)),
            "-recorder",
            "-interaction=nonstopmode",
            fmt_flag,
        ]
    return _validate_cli_args(args, allow_initex=False)


def _compute_upstream_hashes(upstream: Path) -> dict[str, str]:
    texmf_tex = upstream / "texmf" / "tex"
    hashes: dict[str, str] = {
        "support": _hash_selected_files(upstream / "support", skip=SKIP_SUPPORT_FILES),
        "base": _hash_selected_files(upstream / "base", BASE_COPY_PATTERNS),
    }
    for bundle in REQUIRED_BUNDLES:
        hashes[f"bundle:{bundle.name}"] = _hash_selected_files(
            upstream.joinpath(*bundle.src_rel), REQUIRED_COPY_PATTERNS
        )
    fmt_input_digest = hashlib.sha256()
    for rel in (
        ("latex", "l3kernel"),
        ("latex", "latexconfig"),
        ("generic", "tex-ini-files"),
        ("generic", "unicode-data"),
        ("latex", "l3packages"),
        ("luatex",),
        ("lualatex",),
    ):
        sub = texmf_tex.joinpath(*rel)
        fmt_input_digest.update("/".join(rel).encode("utf-8"))
        fmt_input_digest.update(b":")
        fmt_input_digest.update(_hash_selected_files(sub, recursive=True).encode("ascii"))
        fmt_input_digest.update(b"\n")
    hashes["texmf_format_inputs"] = fmt_input_digest.hexdigest()
    return hashes


def _stage_support(
    upstream: Path,
    managed_root: Path,
    manifest: dict[str, object],
    support_hash: str,
) -> Path:
    support_dir = managed_root / "support"
    cached_hash = manifest.get("support_hash")
    if (
        cached_hash == support_hash
        and (support_dir / "fonttext.cfg").is_file()
        and not _is_reparse_or_symlink(support_dir)
    ):
        return support_dir

    staging = Path(tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}support-", dir=str(managed_root)))
    try:
        src_support = upstream / "support"
        for entry in sorted(src_support.iterdir(), key=lambda p: p.name.lower()):
            if entry.name in SKIP_SUPPORT_FILES:
                continue
            if _is_reparse_or_symlink(entry) or not entry.is_file():
                continue
            _copy_file_no_symlink(entry, staging / entry.name, upstream)
        _safe_replace_dir(staging, support_dir, managed_root, frozenset({"support"}))
    except Exception:
        _safe_remove_owned_dir(staging, managed_root)
        raise
    manifest["support_hash"] = support_hash
    return support_dir


def _unpack_base(
    upstream: Path,
    managed_root: Path,
    unpack_root: Path,
    manifest: dict[str, object],
    base_hash: str,
    pdftex_bin: Path,
    pdftex_miktex: bool,
    pdftex_fp: dict[str, object],
    timeout: int,
) -> Path:
    base_dir = unpack_root / "base"
    base_meta = manifest.get("bundles", {})
    if not isinstance(base_meta, dict):
        base_meta = {}
    cached = base_meta.get("base")
    if (
        isinstance(cached, dict)
        and cached.get("src_hash") == base_hash
        and cached.get("unpacker") == pdftex_fp
        and (base_dir / "latex.ltx").is_file()
        and not _is_reparse_or_symlink(base_dir)
    ):
        return base_dir

    unpack_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}base-", dir=str(unpack_root)))
    try:
        _copy_matching_files(upstream / "base", staging, BASE_COPY_PATTERNS, upstream)
        yes_file = staging / "_docstrip_yes.txt"
        _write_docstrip_yes_file(yes_file)
        env = _build_hardened_base_env(os.environ)
        env["TEXINPUTS"] = _join_search_paths([staging], allow_system_fallback=True)
        flags = _unpacker_flags(pdftex_miktex, nonstop=True, halt_on_error=False, output_dir=staging)
        log_path = staging / "_unpack_stdout.log"
        returncode, timed_out = _run_process(
            [str(pdftex_bin), *flags, "unpack.ins"],
            cwd=staging,
            timeout=timeout,
            log_path=log_path,
            env=env,
            stdin_file=yes_file,
        )
        if timed_out or not (staging / "latex.ltx").is_file():
            tail = _log_tail(log_path)
            raise FormatBuildError(
                f"base unpack failed (exit={returncode}, timed_out={timed_out}); "
                f"log: {log_path}\n{tail}",
                stage="unpack_base",
                engine="pdftex",
                exit_code=returncode,
                timed_out=timed_out,
                log_path=log_path,
            )
        _safe_replace_dir(staging, base_dir, managed_root, OWNED_UNPACK_NAMES)
    except Exception:
        if staging.exists():
            _safe_remove_owned_dir(staging, managed_root)
        raise

    base_meta["base"] = {
        "src_hash": base_hash,
        "unpacker": pdftex_fp,
    }
    manifest["bundles"] = base_meta
    return base_dir


def _unpack_required_bundles(
    upstream: Path,
    managed_root: Path,
    unpack_root: Path,
    base_dir: Path,
    support_dir: Path,
    manifest: dict[str, object],
    hashes: dict[str, str],
    pdftex_bin: Path,
    pdftex_miktex: bool,
    pdftex_fp: dict[str, object],
    timeout: int,
) -> dict[str, Path]:
    bundles_meta = manifest.get("bundles", {})
    if not isinstance(bundles_meta, dict):
        bundles_meta = {}
    texmf_tex = upstream / "texmf" / "tex"
    texmf_tex_recursive = _expand_tree_dirs(texmf_tex)

    result: dict[str, Path] = {}
    for spec in REQUIRED_BUNDLES:
        dst = unpack_root / spec.name
        src_hash = hashes[f"bundle:{spec.name}"]
        base_hash = hashes["base"]
        cached = bundles_meta.get(spec.name)
        if (
            isinstance(cached, dict)
            and cached.get("src_hash") == src_hash
            and cached.get("base_hash") == base_hash
            and cached.get("unpacker") == pdftex_fp
            and (dst / "_unpacked.ok").is_file()
            and not _is_reparse_or_symlink(dst)
        ):
            result[spec.name] = dst
            continue

        staging = Path(tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}{spec.name}-", dir=str(unpack_root)))
        try:
            _copy_matching_files(
                upstream.joinpath(*spec.src_rel),
                staging,
                REQUIRED_COPY_PATTERNS,
                upstream,
            )
            yes_file = staging / "_docstrip_yes.txt"
            _write_docstrip_yes_file(yes_file)
            env = _build_hardened_base_env(os.environ)
            # Strict TEXINPUTS (no trailing pathsep) matching upstream l3build unpack.
            env["TEXINPUTS"] = _join_search_paths(
                [staging, base_dir, support_dir, *texmf_tex_recursive],
                allow_system_fallback=False,
            )
            flags = _unpacker_flags(pdftex_miktex, nonstop=False, halt_on_error=True, output_dir=staging)
            for ins_file in spec.ins_files:
                log_path = staging / f"_unpack_{Path(ins_file).stem}.log"
                returncode, timed_out = _run_process(
                    [str(pdftex_bin), *flags, ins_file],
                    cwd=staging,
                    timeout=timeout,
                    log_path=log_path,
                    env=env,
                    stdin_file=yes_file,
                )
                if timed_out or returncode != 0:
                    tail = _log_tail(log_path)
                    raise FormatBuildError(
                        f"bundle unpack failed for {spec.name}/{ins_file} "
                        f"(exit={returncode}, timed_out={timed_out}); log: {log_path}\n{tail}",
                        stage=f"unpack_{spec.name}",
                        engine="pdftex",
                        exit_code=returncode,
                        timed_out=timed_out,
                        log_path=log_path,
                    )
            (staging / "_unpacked.ok").write_text("ok\n", encoding="utf-8", newline="\n")
            _safe_replace_dir(staging, dst, managed_root, OWNED_UNPACK_NAMES)
        except Exception:
            if staging.exists():
                _safe_remove_owned_dir(staging, managed_root)
            raise

        bundles_meta[spec.name] = {
            "src_hash": src_hash,
            "base_hash": base_hash,
            "unpacker": pdftex_fp,
        }
        result[spec.name] = dst

    manifest["bundles"] = bundles_meta
    return result


def _format_initex_search_paths(
    upstream: Path,
    base_dir: Path,
    firstaid_dir: Path,
    support_dir: Path,
) -> tuple[list[Path], list[Path]]:
    texmf_tex = upstream / "texmf" / "tex"
    l3packages_dirs = _expand_tree_dirs(texmf_tex / "latex" / "l3packages", boundary=upstream)
    luatex_dirs = _expand_tree_dirs(texmf_tex / "luatex", boundary=upstream)
    lualatex_dirs = _expand_tree_dirs(texmf_tex / "lualatex", boundary=upstream)
    tex_dirs = [
        base_dir,
        firstaid_dir,
        support_dir,
        texmf_tex / "latex" / "l3kernel",
        texmf_tex / "latex" / "latexconfig",
        texmf_tex / "generic" / "tex-ini-files",
        texmf_tex / "generic" / "unicode-data",
        *l3packages_dirs,
        *luatex_dirs,
        *lualatex_dirs,
    ]
    lua_dirs = [
        base_dir,
        firstaid_dir,
        support_dir,
        *_expand_tree_dirs(texmf_tex, boundary=upstream),
    ]
    return (
        [p for p in tex_dirs if p.is_dir() and not _is_reparse_or_symlink(p)],
        [p for p in lua_dirs if p.is_dir() and not _is_reparse_or_symlink(p)],
    )


def _runtime_search_paths(
    upstream: Path,
    engine_key: str,
    base_dir: Path,
    support_dir: Path,
    bundles: dict[str, Path],
    icc_dir: Path | None = None,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    texmf_tex = upstream / "texmf" / "tex"
    texmf_ctx = upstream / "texmf" / "context" / "base" / "mkii"
    l3packages_dirs = _expand_tree_dirs(texmf_tex / "latex" / "l3packages", boundary=upstream)
    common_unpacked = [
        bundles["latex-lab"],
        bundles["firstaid"],
        bundles["amsmath"],
        bundles["graphics"],
        bundles["tools"],
        base_dir,
        support_dir,
    ]
    tex_dirs: list[Path] = [
        *common_unpacked,
        texmf_tex / "latex" / "l3kernel",
        *l3packages_dirs,
        texmf_tex / "latex" / "pdfmanagement",
        texmf_tex / "latex" / "tagpdf",
        texmf_tex / "latex" / "graphics-def",
        texmf_tex / "latex" / "mwe",
        texmf_ctx,
        texmf_tex / "generic" / "unicode-data",
        texmf_tex / "latex" / "latexconfig",
    ]
    luatex_dirs = _expand_tree_dirs(texmf_tex / "luatex", boundary=upstream)
    lualatex_dirs = _expand_tree_dirs(texmf_tex / "lualatex", boundary=upstream)
    if engine_key == "luatex":
        tex_dirs.extend(luatex_dirs)
        tex_dirs.extend(lualatex_dirs)
    if icc_dir is not None:
        tex_dirs.append(icc_dir)

    lua_dirs: list[Path] = [
        *common_unpacked,
        texmf_tex / "latex" / "pdfmanagement",
        texmf_tex / "latex" / "tagpdf",
        texmf_tex / "latex" / "l3kernel",
        texmf_tex / "latex" / "latexconfig",
        *luatex_dirs,
        *lualatex_dirs,
    ]

    def _dedupe_existing(items: Iterable[Path]) -> tuple[Path, ...]:
        out: list[Path] = []
        seen: set[str] = set()
        for item in items:
            if _is_reparse_or_symlink(item) or not item.is_dir():
                continue
            resolved = item.resolve()
            key = os.path.normcase(str(resolved))
            if key in seen:
                continue
            seen.add(key)
            out.append(resolved)
        return tuple(out)

    return _dedupe_existing(tex_dirs), _dedupe_existing(lua_dirs)


def _format_input_digest(hashes: dict[str, str], binary_fp: dict[str, object]) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "base": hashes["base"],
        "firstaid": hashes["bundle:firstaid"],
        "support": hashes["support"],
        "texmf_format_inputs": hashes["texmf_format_inputs"],
        "binary": binary_fp,
        "policy": FORMAT_POLICY,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _build_engine_format(
    upstream: Path,
    managed_root: Path,
    formats_root: Path,
    engine_key: str,
    binary: Path,
    is_miktex: bool,
    binary_fp: dict[str, object],
    manifest: dict[str, object],
    hashes: dict[str, str],
    base_dir: Path,
    firstaid_dir: Path,
    support_dir: Path,
    bundles: dict[str, Path],
    timeout: int,
    icc_dir: Path | None = None,
) -> FormatSpec:
    fmt_name = FORMAT_NAMES[engine_key]
    ini_path = upstream.joinpath(*ENGINE_INI_REL[engine_key])
    if not ini_path.is_file() or _is_reparse_or_symlink(ini_path):
        raise FormatBuildError(
            f"missing upstream ini file for {engine_key!r}: {ini_path}",
            stage="initex",
            engine=engine_key,
        )

    engine_fmt_dir = formats_root / engine_key
    fmt_file = engine_fmt_dir / f"{fmt_name}.fmt"
    fmt_stem = engine_fmt_dir / fmt_name

    formats_meta = manifest.get("formats", {})
    if not isinstance(formats_meta, dict):
        formats_meta = {}

    input_digest = _format_input_digest(hashes, binary_fp)
    cached = formats_meta.get(engine_key)
    cache_valid = (
        isinstance(cached, dict)
        and cached.get("input_digest") == input_digest
        and fmt_file.is_file()
        and not _is_reparse_or_symlink(fmt_file)
        and fmt_file.stat().st_size > 0
        and cached.get("fmt_size") == fmt_file.stat().st_size
        and cached.get("fmt_sha256") == _sha256_file(fmt_file)
    )

    if not cache_valid:
        formats_root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f"{STAGING_PREFIX}{engine_key}-", dir=str(formats_root)))
        try:
            initex_tex, initex_lua = _format_initex_search_paths(
                upstream, base_dir, firstaid_dir, support_dir
            )
            env = _build_hardened_base_env(os.environ)
            # Strict initex search paths (no trailing pathsep) to avoid global format/core leaks.
            env["TEXINPUTS"] = _join_search_paths(initex_tex, allow_system_fallback=False)
            env["LUAINPUTS"] = _join_search_paths(initex_lua, allow_system_fallback=False)
            env["TEXFORMATS"] = _to_tex_path(staging)

            cmd = _initex_command(engine_key, binary, is_miktex, staging, ini_path.name)
            stdout_log = staging / f"{fmt_name}_initex_stdout.log"
            returncode, timed_out = _run_process(
                cmd,
                cwd=staging,
                timeout=timeout,
                log_path=stdout_log,
                env=env,
            )
            staged_fmt = staging / f"{fmt_name}.fmt"
            if timed_out or not staged_fmt.is_file() or staged_fmt.stat().st_size == 0:
                tail = _log_tail(stdout_log)
                raise FormatBuildError(
                    f"{engine_key} initex failed for {fmt_name}.fmt "
                    f"(exit={returncode}, timed_out={timed_out}); log: {stdout_log}\n{tail}",
                    stage="initex",
                    engine=engine_key,
                    exit_code=returncode,
                    timed_out=timed_out,
                    log_path=stdout_log,
                )
            _safe_replace_dir(staging, engine_fmt_dir, managed_root, SUPPORTED_ENGINES)
        except Exception:
            if staging.exists():
                _safe_remove_owned_dir(staging, managed_root)
            raise

        formats_meta[engine_key] = {
            "input_digest": input_digest,
            "fmt_file": fmt_file.name,
            "fmt_size": fmt_file.stat().st_size,
            "fmt_sha256": _sha256_file(fmt_file),
            "binary": binary_fp,
        }
        manifest["formats"] = formats_meta

    tex_paths, lua_paths = _runtime_search_paths(
        upstream, engine_key, base_dir, support_dir, bundles, icc_dir=icc_dir
    )
    return FormatSpec(
        binary=binary,
        args=_runtime_args(engine_key, is_miktex, fmt_stem),
        tex_paths=tex_paths,
        lua_paths=lua_paths,
        engine=engine_key,
        fmt_dir=engine_fmt_dir.resolve(),
        fmt_path=fmt_file.resolve(),
    )


def prepare_formats(
    upstream: Path,
    cache_root: Path,
    engines: set[str] | Iterable[str] = ("pdftex", "luatex"),
    timeout: int = 180,
) -> dict[str, FormatSpec]:
    """Unpack authentic upstream LaTeX2e and build isolated local formats.

    Parameters
    ----------
    upstream:
        Read-only upstream LaTeX2e repository root.
    cache_root:
        Directory below which ``_latex2e_formats/`` holds generated artifacts.
    engines:
        Subset of ``{'pdftex', 'luatex', 'xetex'}``.
    timeout:
        Per-subprocess timeout in seconds (must be a positive integer).

    Returns
    -------
    dict[str, FormatSpec]
        Mapping from canonical engine key to its validated ``FormatSpec``.
    """
    upstream_resolved, cache_resolved, ordered_engines = _validate_inputs(
        upstream, cache_root, engines, timeout
    )
    managed_root = cache_resolved / MANAGED_DIR_NAME
    if _is_reparse_or_symlink(managed_root):
        raise FormatBuildError(
            f"managed cache directory must not be a symlink/reparse point: {managed_root}",
            stage="validate",
        )

    lock = _cache_lock(managed_root)
    with lock:
        managed_root.mkdir(parents=True, exist_ok=True)
        unpack_root = managed_root / "unpack"
        formats_root = managed_root / "formats"
        manifest_path = managed_root / MANIFEST_NAME
        manifest = _load_manifest(manifest_path)

        # Invalidate cleanly if switched to a different upstream checkout.
        upstream_str = str(upstream_resolved)
        upstream_commit = _upstream_git_commit(upstream_resolved)
        if manifest.get("upstream_root") != upstream_str:
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "upstream_root": upstream_str,
                "upstream_commit": upstream_commit,
                "bundles": {},
                "formats": {},
            }
        else:
            manifest["upstream_commit"] = upstream_commit

        hashes = _compute_upstream_hashes(upstream_resolved)

        # Resolve pdftex (required for unpacking base and required bundles).
        resolved_engines: dict[str, tuple[Path, bool, dict[str, object]]] = {}
        pdftex_bin, pdftex_miktex, pdftex_ver = _resolve_engine_binary("pdftex")
        pdftex_fp = _binary_fingerprint(pdftex_bin, pdftex_ver)
        resolved_engines["pdftex"] = (pdftex_bin, pdftex_miktex, pdftex_fp)

        for engine_key in ordered_engines:
            if engine_key not in resolved_engines:
                ebin, emiktex, ever = _resolve_engine_binary(engine_key)
                resolved_engines[engine_key] = (
                    ebin,
                    emiktex,
                    _binary_fingerprint(ebin, ever),
                )

        support_dir = _stage_support(
            upstream_resolved, managed_root, manifest, hashes["support"]
        )
        icc_dir = _stage_srgb_icc(managed_root, manifest)
        base_dir = _unpack_base(
            upstream_resolved,
            managed_root,
            unpack_root,
            manifest,
            hashes["base"],
            pdftex_bin,
            pdftex_miktex,
            pdftex_fp,
            timeout,
        )
        bundles = _unpack_required_bundles(
            upstream_resolved,
            managed_root,
            unpack_root,
            base_dir,
            support_dir,
            manifest,
            hashes,
            pdftex_bin,
            pdftex_miktex,
            pdftex_fp,
            timeout,
        )

        specs: dict[str, FormatSpec] = {}
        for engine_key in ordered_engines:
            ebin, emiktex, efp = resolved_engines[engine_key]
            specs[engine_key] = _build_engine_format(
                upstream=upstream_resolved,
                managed_root=managed_root,
                formats_root=formats_root,
                engine_key=engine_key,
                binary=ebin,
                is_miktex=emiktex,
                binary_fp=efp,
                manifest=manifest,
                hashes=hashes,
                base_dir=base_dir,
                firstaid_dir=bundles["firstaid"],
                support_dir=support_dir,
                bundles=bundles,
                timeout=timeout,
                icc_dir=icc_dir,
            )

        manifest["schema_version"] = SCHEMA_VERSION
        manifest["upstream_root"] = upstream_str
        manifest["upstream_commit"] = upstream_commit
        _save_manifest(manifest_path, manifest)
        return specs
