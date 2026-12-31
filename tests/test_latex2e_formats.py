"""Unit tests for tests/latex2e_formats.py safety, configuration, and invalidation."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import latex2e_formats as lf  # noqa: E402


def _make_minimal_upstream(root: Path) -> Path:
    (root / "support").mkdir(parents=True, exist_ok=True)
    (root / "support" / "fonttext.cfg").write_text("% cfg\n", encoding="utf-8")
    (root / "base").mkdir(parents=True, exist_ok=True)
    (root / "base" / "unpack.ins").write_text("% ins\n", encoding="utf-8")
    (root / "texmf" / "tex" / "latex" / "l3kernel").mkdir(parents=True, exist_ok=True)
    (root / "texmf" / "tex" / "latex" / "latexconfig").mkdir(parents=True, exist_ok=True)
    (root / "texmf" / "tex" / "latex" / "latexconfig" / "pdflatex.ini").write_text(
        "% ini\n", encoding="utf-8"
    )
    (root / "texmf" / "tex" / "generic" / "tex-ini-files").mkdir(parents=True, exist_ok=True)
    (root / "texmf" / "tex" / "generic" / "tex-ini-files" / "lualatex.ini").write_text(
        "% ini\n", encoding="utf-8"
    )
    return root


def _make_minimal_icc(
    total_size: int = 128,
    *,
    declared_size: int | None = None,
    color_space: bytes = b"RGB ",
    signature: bytes = b"acsp",
    dev_class: bytes = b"mntr",
    pcs: bytes = b"XYZ ",
) -> bytes:
    buf = bytearray(total_size)
    size_value = total_size if declared_size is None else declared_size
    if len(buf) >= 4:
        struct.pack_into(">I", buf, 0, size_value)
    if len(buf) >= 16:
        buf[12:16] = dev_class
    if len(buf) >= 20:
        buf[16:20] = color_space
    if len(buf) >= 24:
        buf[20:24] = pcs
    if len(buf) >= 40:
        buf[36:40] = signature
    return bytes(buf)


def _make_unpacked_bundles(root: Path) -> tuple[Path, Path, dict[str, Path]]:
    base_dir = root / "unpack" / "base"
    support_dir = root / "support"
    base_dir.mkdir(parents=True, exist_ok=True)
    support_dir.mkdir(parents=True, exist_ok=True)
    bundles: dict[str, Path] = {}
    for spec in lf.REQUIRED_BUNDLES:
        bdir = root / "unpack" / spec.name
        bdir.mkdir(parents=True, exist_ok=True)
        bundles[spec.name] = bdir
    return base_dir, support_dir, bundles


class FormatSpecAndEnvTests(unittest.TestCase):
    def test_build_env_hardens_and_does_not_mutate_base_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            work = tmp_path / "work"
            tex_dir = tmp_path / "tex"
            lua_dir = tmp_path / "lua"
            fmt_dir = tmp_path / "fmt"
            for d in (work, tex_dir, lua_dir, fmt_dir):
                d.mkdir()
            spec = lf.FormatSpec(
                binary=tmp_path / "pdftex.exe",
                args=(
                    "-disable-installer",
                    "-disable-write18",
                    "-interaction=nonstopmode",
                    f"-undump={lf._to_tex_path(fmt_dir / 'pdflatex')}",
                ),
                tex_paths=(tex_dir,),
                lua_paths=(lua_dir,),
            )
            poisoned = {
                "PATH": os.pathsep.join(["", ".", str(tmp_path)]),
                "texinputs": "C:\\evil",
                "LUAINPUTS": "C:\\evil",
                "BIBINPUTS": "C:\\evil",
                "BSTINPUTS": "C:\\evil",
                "TEXFORMATS": "C:\\evil",
                "TEXMFCNF": "C:\\evil",
                "TEXMF": "C:\\evil",
                "TEXMFHOME": "C:\\evil",
                "TEXMFLOCAL": "C:\\evil",
                "shell_escape": "t",
                "shell_escape_commands": "cmd",
                "openin_any": "a",
                "openout_any": "a",
                "MIKTEX_AUTOINSTALL": "1",
                "MIKTEX_ENABLE_INSTALLER": "t",
                "MIKTEX_ENABLE_WRITE18": "t",
                "KEEP_ME": "yes",
            }
            snapshot = dict(poisoned)
            env = lf.build_env(spec, work, poisoned)

            self.assertEqual(poisoned, snapshot)
            self.assertEqual(env["KEEP_ME"], "yes")
            self.assertEqual(env["openin_any"], "p")
            self.assertEqual(env["openout_any"], "p")
            self.assertEqual(env["shell_escape"], "f")
            self.assertEqual(env["MIKTEX_AUTOINSTALL"], "0")
            self.assertEqual(env["MIKTEX_ENABLE_INSTALLER"], "f")
            self.assertEqual(env["MIKTEX_ENABLE_WRITE18"], "f")
            self.assertNotIn("shell_escape_commands", env)
            self.assertNotIn("TEXMFCNF", env)
            self.assertNotIn("TEXMF", env)
            self.assertNotIn("BIBINPUTS", env)
            self.assertNotIn("texinputs", env)
            self.assertNotIn("evil", env["TEXINPUTS"])
            self.assertNotIn("evil", env["LUAINPUTS"])
            self.assertNotIn("evil", env["TEXFORMATS"])
            self.assertTrue(env["TEXINPUTS"].endswith(os.pathsep))
            self.assertTrue(env["LUAINPUTS"].endswith(os.pathsep))
            self.assertFalse(env["TEXFORMATS"].endswith(os.pathsep))
            self.assertEqual(
                env["TEXINPUTS"].split(os.pathsep)[0],
                lf._to_tex_path(work.resolve()),
            )
            self.assertIn(lf._to_tex_path(tex_dir.resolve()), env["TEXINPUTS"])
            self.assertIn(lf._to_tex_path(lua_dir.resolve()), env["LUAINPUTS"])
            self.assertEqual(env["TEXFORMATS"], lf._to_tex_path(fmt_dir.resolve()))
            self.assertEqual(env["PATH"], str(tmp_path))

    def test_build_env_rejects_injection_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            spec = lf.FormatSpec(
                binary=tmp_path / "pdftex.exe",
                args=(),
                tex_paths=(),
                lua_paths=(),
            )
            with self.assertRaises(ValueError):
                lf.build_env(spec, tmp_path / f"bad{os.pathsep}dir", {})
            with self.assertRaises(ValueError):
                lf.build_env(spec, tmp_path / "bad\ndir", {})
            bad_spec = lf.FormatSpec(
                binary=tmp_path / "pdftex.exe",
                args=(),
                tex_paths=(tmp_path / f"bad{os.pathsep}tex",),
                lua_paths=(),
            )
            with self.assertRaises(ValueError):
                lf.build_env(bad_spec, tmp_path, {})

    def test_build_env_supports_minimal_four_field_formatspec(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fmt_dir = tmp_path / "formats" / "luatex"
            fmt_dir.mkdir(parents=True)
            spec = lf.FormatSpec(
                binary=tmp_path / "luahbtex.exe",
                args=(f"--fmt={lf._to_tex_path(fmt_dir / 'lualatex')}",),
                tex_paths=(tmp_path,),
                lua_paths=(tmp_path,),
            )
            env = lf.build_env(spec, tmp_path, {})
            self.assertEqual(env["TEXFORMATS"], lf._to_tex_path(fmt_dir.resolve()))


class ValidationAndSecurityTests(unittest.TestCase):
    def test_validate_cli_args_rejects_unsafe_flags(self):
        for bad in (
            "-shell-escape",
            "--shell-escape",
            "-enable-write18",
            "--enable-write18",
            "-enable-installer",
            "--enable-installer",
            "-ini",
            "--ini",
            "-shell-escape=1",
            "ok\x00bad",
            "ok\nbad",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    lf._validate_cli_args([bad], allow_initex=False)
        self.assertEqual(
            lf._validate_cli_args(["-ini", "-disable-installer"], allow_initex=True),
            ("-ini", "-disable-installer"),
        )
        xe_cmd = lf._initex_command("xetex", Path("xetex.exe"), True, Path("E:/fmt"), "xelatex.ini")
        self.assertIn("-enable-etex", xe_cmd)
        self.assertIn("-disable-installer", xe_cmd)
        self.assertIn("-disable-write18", xe_cmd)
        with self.assertRaises(ValueError):
            lf._validate_cli_args(["-ini", "-enable-write18"], allow_initex=True)

    def test_validate_inputs_rejects_bad_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            cache = tmp_path / "cache"

            with self.assertRaises(ValueError):
                lf._validate_inputs(upstream, cache, {"bogus"}, 60)
            with self.assertRaises(ValueError):
                lf._validate_inputs(upstream, cache, set(), 60)
            for bad_timeout in (0, -5, True, False, 1.5):
                with self.subTest(timeout=bad_timeout):
                    with self.assertRaises(ValueError):
                        lf._validate_inputs(upstream, cache, {"pdftex"}, bad_timeout)
            with self.assertRaises(ValueError):
                lf._validate_inputs(upstream, upstream / "nested", {"pdftex"}, 60)
            with self.assertRaises(ValueError):
                lf._validate_inputs(upstream, tmp_path, {"pdftex"}, 60)
            with self.assertRaises(ValueError):
                fs_root = Path(upstream.anchor)
                lf._validate_inputs(upstream, fs_root, {"pdftex"}, 60)
            with self.assertRaises(FileNotFoundError):
                lf._validate_inputs(tmp_path / "missing", cache, {"pdftex"}, 60)

    def test_safe_which_ignores_cwd_and_relative_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "cwd"
            bin_dir = Path(tmp) / "bin"
            cwd.mkdir()
            bin_dir.mkdir()
            name = "pdftex.exe" if os.name == "nt" else "pdftex"
            rogue = cwd / name
            real = bin_dir / name
            rogue.write_text("rogue", encoding="utf-8")
            real.write_text("real", encoding="utf-8")
            if os.name != "nt":
                os.chmod(rogue, 0o755)
                os.chmod(real, 0o755)
            prev_cwd = os.getcwd()
            try:
                os.chdir(cwd)
                safe_path = lf._safe_path_env({"PATH": os.pathsep.join(["", ".", str(bin_dir)])})
                self.assertEqual(lf._safe_which("pdftex", safe_path), real.resolve())
                empty_safe = lf._safe_path_env({"PATH": os.pathsep.join(["", "."])})
                self.assertIsNone(lf._safe_which("pdftex", empty_safe))
            finally:
                os.chdir(prev_cwd)

    def test_safe_remove_owned_dir_refuses_escape_and_unknown_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            owned = tmp_path / "owned"
            outside = tmp_path / "outside"
            unknown = owned / "keepme"
            allowed = owned / "base"
            for d in (owned, outside, unknown, allowed):
                d.mkdir(parents=True)
            with self.assertRaises(lf.FormatBuildError):
                lf._safe_remove_owned_dir(outside, owned)
            with self.assertRaises(lf.FormatBuildError):
                lf._safe_remove_owned_dir(owned, owned)
            with self.assertRaises(lf.FormatBuildError):
                lf._safe_remove_owned_dir(unknown, owned, allowed_names=frozenset({"base"}))
            self.assertTrue(outside.is_dir())
            self.assertTrue(unknown.is_dir())
            lf._safe_remove_owned_dir(allowed, owned, allowed_names=frozenset({"base"}))
            self.assertFalse(allowed.exists())

    def test_manifest_corrupt_or_wrong_schema_invalidates_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(lf._load_manifest(manifest), {})
            manifest.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
            self.assertEqual(lf._load_manifest(manifest), {})
            lf._save_manifest(manifest, {"schema_version": lf.SCHEMA_VERSION, "ok": True})
            loaded = lf._load_manifest(manifest)
            self.assertEqual(loaded["ok"], True)

    def test_runtime_and_initex_args_never_enable_shell_escape_or_installer(self):
        for engine in ("pdftex", "luatex", "xetex"):
            for is_miktex in (True, False):
                fmt_stem = Path("E:/cache/_latex2e_formats/formats") / engine / "fmt"
                args = lf._runtime_args(engine, is_miktex, fmt_stem)
                joined = " ".join(args).lower()
                self.assertNotIn("shell-escape", joined.replace("-no-shell-escape", ""))
                self.assertNotIn("enable-write18", joined)
                self.assertNotIn("enable-installer", joined)
                self.assertNotIn("-ini", args)
                self.assertNotIn("--ini", args)
                if is_miktex:
                    if engine == "luatex":
                        self.assertIn("--disable-installer", args)
                        self.assertIn("--disable-write18", args)
                        self.assertTrue(any(a.startswith("--fmt=") for a in args))
                    else:
                        self.assertIn("-disable-installer", args)
                        self.assertIn("-disable-write18", args)
                        self.assertTrue(any(a.startswith("-undump=") for a in args))
                else:
                    self.assertTrue(any("no-shell-escape" in a for a in args))

    def test_format_build_error_is_runtime_error_with_metadata(self):
        err = lf.FormatBuildError(
            "boom", stage="initex", engine="pdftex", exit_code=1, timed_out=False
        )
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(err.stage, "initex")
        self.assertEqual(err.engine, "pdftex")
        self.assertEqual(err.exit_code, 1)
        self.assertFalse(err.timed_out)

    def test_format_input_digest_changes_on_binary_or_source_change(self):
        base_hashes = {
            "base": "a",
            "bundle:firstaid": "b",
            "support": "c",
            "texmf_format_inputs": "d",
        }
        fp1 = {"path": "C:/bin/pdftex.exe", "size": 100, "mtime_ns": 1, "version": "4.23"}
        fp2 = {"path": "C:/bin/pdftex.exe", "size": 101, "mtime_ns": 2, "version": "4.24"}
        d1 = lf._format_input_digest(base_hashes, fp1)
        d2 = lf._format_input_digest(base_hashes, fp2)
        d3 = lf._format_input_digest({**base_hashes, "base": "changed"}, fp1)
        self.assertNotEqual(d1, d2)
        self.assertNotEqual(d1, d3)

    def test_format_input_digest_refreshes_policy_from_legacy_nonrecursive(self):
        base_hashes = {
            "base": "a",
            "bundle:firstaid": "b",
            "support": "c",
            "texmf_format_inputs": "d",
        }
        fp = {"path": "C:/bin/pdftex.exe", "size": 100, "mtime_ns": 1, "version": "4.23"}
        legacy_payload = {
            "schema_version": lf.SCHEMA_VERSION,
            "base": base_hashes["base"],
            "firstaid": base_hashes["bundle:firstaid"],
            "support": base_hashes["support"],
            "texmf_format_inputs": base_hashes["texmf_format_inputs"],
            "binary": fp,
            "policy": "openin_any=p;openout_any=p;strict_initex",
        }
        legacy_digest = hashlib.sha256(
            json.dumps(legacy_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        current_digest = lf._format_input_digest(base_hashes, fp)
        self.assertIn("l3packages_recursive=1", lf.FORMAT_POLICY)
        self.assertNotEqual(current_digest, legacy_digest)

    def test_l3packages_enumerated_recursively_at_initex_and_runtime_without_reparse(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            for bundle in lf.REQUIRED_BUNDLES:
                bsrc = upstream.joinpath(*bundle.src_rel)
                bsrc.mkdir(parents=True, exist_ok=True)
                for ins_file in bundle.ins_files:
                    (bsrc / ins_file).write_text("% ins\n", encoding="utf-8")
            l3pkg = upstream / "texmf" / "tex" / "latex" / "l3packages"
            xparse = l3pkg / "xparse"
            xtemplate = l3pkg / "xtemplate"
            nested = xtemplate / "sub"
            reparse_dir = l3pkg / "evil_junction"
            for d in (xparse, xtemplate, nested, reparse_dir):
                d.mkdir(parents=True)
            base_dir, support_dir, bundles = _make_unpacked_bundles(tmp_path / "cache")

            orig_is_reparse = lf._is_reparse_or_symlink
            reparse_resolved = reparse_dir.resolve()

            def fake_is_reparse(path: Path) -> bool:
                try:
                    if Path(os.path.abspath(path)).resolve() == reparse_resolved:
                        return True
                except OSError:
                    pass
                return orig_is_reparse(path)

            with mock.patch.object(lf, "_is_reparse_or_symlink", side_effect=fake_is_reparse):
                initex_tex, _ = lf._format_initex_search_paths(
                    upstream, base_dir, bundles["firstaid"], support_dir
                )
                initex_resolved = {p.resolve() for p in initex_tex}
                for expected in (l3pkg, xparse, xtemplate, nested):
                    self.assertIn(expected.resolve(), initex_resolved)
                self.assertNotIn(reparse_resolved, initex_resolved)

                for engine in ("pdftex", "luatex", "xetex"):
                    with self.subTest(engine=engine):
                        rt_tex, _ = lf._runtime_search_paths(
                            upstream, engine, base_dir, support_dir, bundles
                        )
                        for expected in (l3pkg, xparse, xtemplate, nested):
                            self.assertIn(expected.resolve(), rt_tex)
                        self.assertNotIn(reparse_resolved, rt_tex)

    def test_expand_tree_dirs_rejects_boundary_escape_and_reparse_ancestors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            outside = tmp_path / "outside"
            outside.mkdir()
            l3pkg = upstream / "texmf" / "tex" / "latex" / "l3packages"
            xparse = l3pkg / "xparse"
            xparse.mkdir(parents=True)

            # Outside boundary must return empty.
            self.assertEqual(lf._expand_tree_dirs(outside, boundary=upstream), [])

            orig_is_reparse = lf._is_reparse_or_symlink

            # Reparse intermediate directory between upstream and l3packages.
            latex_parent = upstream / "texmf" / "tex" / "latex"
            with mock.patch.object(
                lf,
                "_is_reparse_or_symlink",
                side_effect=lambda p: Path(os.path.abspath(p)) == Path(os.path.abspath(latex_parent))
                or orig_is_reparse(p),
            ):
                self.assertEqual(lf._expand_tree_dirs(l3pkg, boundary=upstream), [])

            # Reparse root directory itself.
            with mock.patch.object(
                lf,
                "_is_reparse_or_symlink",
                side_effect=lambda p: Path(os.path.abspath(p)) == Path(os.path.abspath(l3pkg))
                or orig_is_reparse(p),
            ):
                self.assertEqual(lf._expand_tree_dirs(l3pkg, boundary=upstream), [])
                self.assertEqual(
                    lf._hash_selected_files(l3pkg, recursive=True),
                    lf._hash_selected_files(tmp_path / "does-not-exist", recursive=True),
                )

    def test_srgb_icc_validation_accepts_valid_and_rejects_invalid(self):
        valid = _make_minimal_icc(256)
        self.assertTrue(lf._is_valid_srgb_icc_bytes(valid))
        self.assertFalse(lf._is_valid_srgb_icc_bytes(b""))
        self.assertFalse(lf._is_valid_srgb_icc_bytes(_make_minimal_icc(64)))
        self.assertFalse(
            lf._is_valid_srgb_icc_bytes(_make_minimal_icc(256, declared_size=512))
        )
        self.assertFalse(
            lf._is_valid_srgb_icc_bytes(_make_minimal_icc(256, color_space=b"CMYK"))
        )
        self.assertFalse(
            lf._is_valid_srgb_icc_bytes(_make_minimal_icc(256, color_space=b"GRAY"))
        )
        self.assertFalse(
            lf._is_valid_srgb_icc_bytes(_make_minimal_icc(256, signature=b"NOPE"))
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            icm = tmp_path / "sRGB Color Space Profile.icm"
            icm.write_bytes(valid)
            result = lf._read_verified_srgb_icc(icm)
            self.assertIsNotNone(result)
            data, digest = result
            self.assertEqual(data, valid)
            self.assertEqual(digest, hashlib.sha256(valid).hexdigest())

            # Wrong extension rejected.
            wrong_ext = tmp_path / "profile.txt"
            wrong_ext.write_bytes(valid)
            self.assertIsNone(lf._read_verified_srgb_icc(wrong_ext))

            # Directory rejected.
            dir_icm = tmp_path / "dir.icm"
            dir_icm.mkdir()
            self.assertIsNone(lf._read_verified_srgb_icc(dir_icm))

            # Corrupted bytes rejected.
            bad_icm = tmp_path / "bad.icm"
            bad_icm.write_bytes(_make_minimal_icc(256, signature=b"bad!"))
            self.assertIsNone(lf._read_verified_srgb_icc(bad_icm))

            # Oversized profile rejected.
            oversized = tmp_path / "big.icm"
            oversized.write_bytes(b"\x00" * (lf.MAX_ICC_PROFILE_SIZE + 1))
            self.assertIsNone(lf._read_verified_srgb_icc(oversized))

            # Reparse point rejected.
            with mock.patch.object(lf, "_is_reparse_or_symlink", return_value=True):
                self.assertIsNone(lf._read_verified_srgb_icc(icm))

    def test_find_windows_srgb_profile_graceful_skip_and_trust_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            color_dir = tmp_path / "System32" / "spool" / "drivers" / "color"
            color_dir.mkdir(parents=True)
            icm = color_dir / lf.WINDOWS_SRGB_PROFILE_NAME
            icm.write_bytes(_make_minimal_icc(256))

            # Non-Windows gracefully skips.
            with mock.patch.object(lf.os, "name", "posix"):
                self.assertIsNone(lf._find_windows_srgb_profile({"SystemRoot": str(tmp_path)}))

            # Simulate Windows lookup with trusted SystemRoot.
            with mock.patch.object(lf.os, "name", "nt"):
                self.assertEqual(
                    lf._find_windows_srgb_profile({"SystemRoot": str(tmp_path)}),
                    icm.resolve(),
                )
                self.assertIsNone(lf._find_windows_srgb_profile({}))
                self.assertIsNone(lf._find_windows_srgb_profile({"SystemRoot": "relative/path"}))
                self.assertIsNone(
                    lf._find_windows_srgb_profile({"SystemRoot": f"{tmp_path}{os.pathsep}evil"})
                )
                self.assertIsNone(
                    lf._find_windows_srgb_profile({"SystemRoot": f"{tmp_path}\n"})
                )
                # Reparse point anywhere on the Windows profile path is skipped.
                orig_is_reparse = lf._is_reparse_or_symlink
                with mock.patch.object(
                    lf,
                    "_is_reparse_or_symlink",
                    side_effect=lambda p: Path(os.path.abspath(p)) == Path(os.path.abspath(color_dir))
                    or orig_is_reparse(p),
                ):
                    self.assertIsNone(lf._find_windows_srgb_profile({"SystemRoot": str(tmp_path)}))

    def test_stage_srgb_icc_stages_reuses_updates_and_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            managed = tmp_path / "cache" / lf.MANAGED_DIR_NAME
            managed.mkdir(parents=True)
            src = tmp_path / lf.WINDOWS_SRGB_PROFILE_NAME
            v1 = _make_minimal_icc(256)
            v2 = _make_minimal_icc(384)
            src.write_bytes(v1)
            manifest: dict[str, object] = {}

            # Stage initial valid ICC.
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                icc_dir = lf._stage_srgb_icc(managed, manifest)
            self.assertEqual(icc_dir, (managed / lf.ICC_DIR_NAME).resolve())
            staged_file = icc_dir / lf.SRGB_ICC_NAME
            self.assertTrue(staged_file.is_file())
            self.assertEqual(staged_file.read_bytes(), v1)
            self.assertEqual(manifest["icc"]["sha256"], hashlib.sha256(v1).hexdigest())
            self.assertEqual(manifest["icc"]["size"], len(v1))
            self.assertEqual(manifest["icc"]["file"], lf.SRGB_ICC_NAME)

            # Reuse cache without replacing directory when hash matches.
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                with mock.patch.object(lf, "_safe_replace_dir") as replace_spy:
                    reused = lf._stage_srgb_icc(managed, manifest)
            self.assertEqual(reused, icc_dir)
            replace_spy.assert_not_called()

            # Re-stage when cached file is tampered with on disk.
            staged_file.write_bytes(_make_minimal_icc(256, signature=b"evil"))
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                restaged = lf._stage_srgb_icc(managed, manifest)
            self.assertEqual(restaged, icc_dir)
            self.assertEqual(staged_file.read_bytes(), v1)

            # Update cache when source profile changes.
            src.write_bytes(v2)
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                updated = lf._stage_srgb_icc(managed, manifest)
            self.assertEqual(updated, icc_dir)
            self.assertEqual(staged_file.read_bytes(), v2)
            self.assertEqual(manifest["icc"]["sha256"], hashlib.sha256(v2).hexdigest())

            # Graceful skip when unavailable clears stale manifest metadata.
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=None):
                skipped = lf._stage_srgb_icc(managed, manifest)
            self.assertIsNone(skipped)
            self.assertNotIn("icc", manifest)

            # Graceful skip when source fails verification.
            src.write_bytes(b"not-an-icc")
            manifest["icc"] = {"stale": True}
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                self.assertIsNone(lf._stage_srgb_icc(managed, manifest))
            self.assertNotIn("icc", manifest)

            # Refuses tampered reparse-point managed icc directory.
            src.write_bytes(v1)
            orig_is_reparse = lf._is_reparse_or_symlink
            with mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src.resolve()):
                with mock.patch.object(
                    lf,
                    "_is_reparse_or_symlink",
                    side_effect=lambda p: Path(os.path.abspath(p)) == Path(os.path.abspath(icc_dir))
                    or orig_is_reparse(p),
                ):
                    with self.assertRaises(lf.FormatBuildError):
                        lf._stage_srgb_icc(managed, manifest)

    def test_runtime_search_paths_include_icc_dir_only_in_tex_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            base_dir, support_dir, bundles = _make_unpacked_bundles(tmp_path / "cache")
            icc_dir = tmp_path / "cache" / lf.MANAGED_DIR_NAME / lf.ICC_DIR_NAME
            icc_dir.mkdir(parents=True)

            for engine in ("pdftex", "luatex", "xetex"):
                with self.subTest(engine=engine):
                    tex_paths, lua_paths = lf._runtime_search_paths(
                        upstream, engine, base_dir, support_dir, bundles, icc_dir=icc_dir
                    )
                    self.assertIn(icc_dir.resolve(), tex_paths)
                    self.assertNotIn(icc_dir.resolve(), lua_paths)

            orig_is_reparse = lf._is_reparse_or_symlink
            with mock.patch.object(
                lf,
                "_is_reparse_or_symlink",
                side_effect=lambda p: Path(os.path.abspath(p)) == Path(os.path.abspath(icc_dir))
                or orig_is_reparse(p),
            ):
                tex_paths, lua_paths = lf._runtime_search_paths(
                    upstream, "pdftex", base_dir, support_dir, bundles, icc_dir=icc_dir
                )
                self.assertNotIn(icc_dir.resolve(), tex_paths)
                self.assertNotIn(icc_dir.resolve(), lua_paths)

    def test_prepare_formats_stages_icc_for_runtime_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            for bundle in lf.REQUIRED_BUNDLES:
                bsrc = upstream.joinpath(*bundle.src_rel)
                bsrc.mkdir(parents=True, exist_ok=True)
                for ins_file in bundle.ins_files:
                    (bsrc / ins_file).write_text("% ins\n", encoding="utf-8")
            l3pkg = upstream / "texmf" / "tex" / "latex" / "l3packages"
            (l3pkg / "xparse").mkdir(parents=True)
            (l3pkg / "xtemplate").mkdir(parents=True)
            cache = tmp_path / "cache"
            fake_bin = tmp_path / "pdftex.exe"
            fake_bin.write_bytes(b"bin")
            src_icm = tmp_path / lf.WINDOWS_SRGB_PROFILE_NAME
            icc_bytes = _make_minimal_icc(256)
            src_icm.write_bytes(icc_bytes)
            initex_texinputs: list[str] = []

            def fake_run(command, *, cwd, timeout, log_path, env, stdin_file=None):
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text("ok\n", encoding="utf-8")
                cmd_str = " ".join(command)
                if "-ini" in command:
                    initex_texinputs.append(env["TEXINPUTS"])
                    (cwd / "pdflatex.fmt").write_bytes(b"fmt")
                elif "unpack.ins" in cmd_str:
                    (cwd / "latex.ltx").write_text("% ltx\n", encoding="utf-8")
                return 0, False

            with (
                mock.patch.object(
                    lf, "_resolve_engine_binary", return_value=(fake_bin.resolve(), True, "pdftex 1")
                ),
                mock.patch.object(lf, "_find_windows_srgb_profile", return_value=src_icm.resolve()),
                mock.patch.object(lf, "_run_process", side_effect=fake_run),
            ):
                specs = lf.prepare_formats(upstream, cache, {"pdftex"}, timeout=30)

            icc_dir = (cache / lf.MANAGED_DIR_NAME / lf.ICC_DIR_NAME).resolve()
            self.assertEqual(len(initex_texinputs), 1)
            self.assertNotIn(lf._to_tex_path(icc_dir), initex_texinputs[0])
            self.assertIn(lf._to_tex_path((l3pkg / "xparse").resolve()), initex_texinputs[0])
            self.assertIn(lf._to_tex_path((l3pkg / "xtemplate").resolve()), initex_texinputs[0])
            self.assertIn(icc_dir, specs["pdftex"].tex_paths)
            self.assertNotIn(icc_dir, specs["pdftex"].lua_paths)
            self.assertIn((l3pkg / "xparse").resolve(), specs["pdftex"].tex_paths)
            self.assertIn((l3pkg / "xtemplate").resolve(), specs["pdftex"].tex_paths)
            self.assertEqual((icc_dir / lf.SRGB_ICC_NAME).read_bytes(), icc_bytes)
            manifest = lf._load_manifest(cache / lf.MANAGED_DIR_NAME / lf.MANIFEST_NAME)
            self.assertEqual(manifest["icc"]["sha256"], hashlib.sha256(icc_bytes).hexdigest())

            # When unavailable on a subsequent call, gracefully skip ICC without rebuilding initex.
            initex_texinputs.clear()
            with (
                mock.patch.object(
                    lf, "_resolve_engine_binary", return_value=(fake_bin.resolve(), True, "pdftex 1")
                ),
                mock.patch.object(lf, "_find_windows_srgb_profile", return_value=None),
                mock.patch.object(lf, "_run_process", side_effect=fake_run),
            ):
                specs_no_icc = lf.prepare_formats(upstream, cache, {"pdftex"}, timeout=30)
            self.assertEqual(initex_texinputs, [])
            self.assertNotIn(icc_dir, specs_no_icc["pdftex"].tex_paths)
            manifest_after = lf._load_manifest(cache / lf.MANAGED_DIR_NAME / lf.MANIFEST_NAME)
            self.assertNotIn("icc", manifest_after)

    @unittest.skipUnless(os.name == "nt", "Windows-only system sRGB profile probe")
    def test_windows_system_srgb_profile_verifies_if_present(self):
        src = lf._find_windows_srgb_profile()
        if src is None:
            self.skipTest("Windows sRGB Color Space Profile.icm unavailable")
        verified = lf._read_verified_srgb_icc(src)
        self.assertIsNotNone(verified)
        data, digest = verified
        self.assertEqual(len(digest), 64)
        self.assertGreaterEqual(len(data), lf.MIN_ICC_PROFILE_SIZE)
        self.assertEqual(data[16:20], b"RGB ")
        self.assertEqual(data[36:40], b"acsp")

    def test_stage_support_skips_texlive_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            (upstream / "support" / "texlive.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (upstream / "support" / "texlive.profile").write_text("p\n", encoding="utf-8")
            managed = tmp_path / "cache" / lf.MANAGED_DIR_NAME
            managed.mkdir(parents=True)
            manifest: dict[str, object] = {}
            hashes = lf._compute_upstream_hashes(upstream)
            supp_dir = lf._stage_support(upstream, managed, manifest, hashes["support"])
            self.assertTrue((supp_dir / "fonttext.cfg").is_file())
            self.assertFalse((supp_dir / "texlive.sh").exists())
            self.assertFalse((supp_dir / "texlive.profile").exists())

    def test_prepare_formats_detects_missing_pdftex_with_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_minimal_upstream(tmp_path / "upstream")
            cache = tmp_path / "cache"
            with mock.patch.object(lf, "_safe_which", return_value=None):
                with self.assertRaises(lf.FormatBuildError) as ctx:
                    lf.prepare_formats(upstream, cache, {"pdftex"}, timeout=30)
            self.assertEqual(ctx.exception.stage, "resolve_engine")
            self.assertEqual(ctx.exception.engine, "pdftex")


if __name__ == "__main__":
    unittest.main()
