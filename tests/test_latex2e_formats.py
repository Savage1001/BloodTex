"""Unit tests for tests/latex2e_formats.py safety, configuration, and invalidation."""

from __future__ import annotations

import json
import os
from pathlib import Path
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
