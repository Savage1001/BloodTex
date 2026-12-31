"""Unit tests for reference-engine setup, isolation and safety in verify_latex2e.py."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import verify_latex2e as v  # noqa: E402


class ReferenceExeAndSelectionTests(unittest.TestCase):
    def test_resolve_exe_ignores_cwd_shadow_and_relative_path_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "cwd"
            bin_dir = Path(tmp) / "bin"
            cwd.mkdir()
            bin_dir.mkdir()
            name = "fakeengine.exe" if os.name == "nt" else "fakeengine"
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
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", ".", str(bin_dir)])}):
                    resolved = v.resolve_exe("fakeengine")
                self.assertEqual(resolved, real.resolve())
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", "."])}):
                    with self.assertRaises(FileNotFoundError):
                        v.resolve_exe("fakeengine")
            finally:
                os.chdir(prev_cwd)

    def test_select_reference_engine_respects_explicit_and_category_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "pdflatex.exe"
            lua = Path(tmp) / "lualatex.exe"
            xe = Path(tmp) / "xelatex.exe"
            for p in (pdf, lua, xe):
                p.write_bytes(b"")

            def fake_resolve(name):
                mapping = {"pdflatex": pdf, "lualatex": lua, "xelatex": xe}
                if name in mapping:
                    return mapping[name]
                if Path(name).is_file():
                    return Path(name).resolve()
                raise FileNotFoundError(name)

            with mock.patch.object(v, "resolve_exe", side_effect=fake_resolve):
                self.assertEqual(
                    v.select_reference_engine({"category": "testfiles-math-luatex"}), lua
                )
                self.assertEqual(
                    v.select_reference_engine({"category": "math-tagging-examples"}), lua
                )
                self.assertEqual(
                    v.select_reference_engine({"category": "testfiles-table-luatex"}), lua
                )
                self.assertEqual(
                    v.select_reference_engine({"category": "testfiles-OR-luatex"}), lua
                )
                self.assertEqual(
                    v.select_reference_engine({"category": "testfiles-TU"}), xe
                )
                self.assertEqual(
                    v.select_reference_engine({"category": "testfiles"}), pdf
                )
                # Explicit --reference always overrides category mapping.
                self.assertEqual(
                    v.select_reference_engine(
                        {"category": "testfiles-math-luatex"},
                        explicit_reference="pdflatex",
                    ),
                    pdf,
                )

            def missing_lua(name):
                if name == "lualatex":
                    raise FileNotFoundError(name)
                return pdf

            with mock.patch.object(v, "resolve_exe", side_effect=missing_lua):
                self.assertEqual(
                    v.select_reference_engine(
                        {"category": "testfiles-math-luatex"}, fallback_reference=pdf
                    ),
                    pdf,
                )


class ReferenceFlagsAndEnvTests(unittest.TestCase):
    def test_sanitize_reference_options_rejects_unsafe_flags(self):
        for bad in (
            "-shell-escape",
            "--shell-escape",
            "-enable-write18",
            "--enable-write18",
            "-enable-installer",
            "--enable-installer",
            "-fmt=evil",
            "-ini",
            "-jobname=other",
            "-output-directory=C:\\tmp",
            "-aux-directory=C:\\tmp",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    v.sanitize_reference_options(["-interaction=nonstopmode", bad], True)

    def test_sanitize_reference_options_enforces_safety_and_drops_halt_on_error(self):
        miktex = v.sanitize_reference_options(["-halt-on-error"], is_miktex=True)
        self.assertNotIn("-halt-on-error", miktex)
        self.assertIn("-interaction=nonstopmode", miktex)
        self.assertIn("-disable-installer", miktex)
        self.assertIn("-disable-write18", miktex)

        tl = v.sanitize_reference_options(["--halt-on-error"], is_miktex=False)
        self.assertNotIn("--halt-on-error", tl)
        self.assertIn("-interaction=nonstopmode", tl)
        self.assertIn("-no-shell-escape", tl)

    def test_build_reference_env_hardens_file_access_and_preserves_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            supp = Path(tmp) / "supp"
            work.mkdir()
            supp.mkdir()
            poisoned = {
                "TEXINPUTS": "C:\\evil",
                "LUAINPUTS": "C:\\evil",
                "BIBINPUTS": "C:\\evil",
                "TEXMFCNF": "C:\\evil",
                "TEXMF": "C:\\evil",
                "shell_escape": "t",
                "shell_escape_commands": "cmd",
                "openin_any": "a",
                "openout_any": "a",
                "MIKTEX_AUTOINSTALL": "1",
            }
            with mock.patch.dict(os.environ, poisoned, clear=False):
                env = v.build_reference_env(work, tex_support_dirs=[supp], lua_support_dirs=[supp])
            self.assertEqual(env["openin_any"], "p")
            self.assertEqual(env["openout_any"], "p")
            self.assertEqual(env["shell_escape"], "f")
            self.assertEqual(env["MIKTEX_AUTOINSTALL"], "0")
            self.assertNotIn("shell_escape_commands", env)
            self.assertNotIn("TEXMFCNF", env)
            self.assertNotIn("TEXMF", env)
            self.assertNotIn("BIBINPUTS", env)
            self.assertNotIn("evil", env["TEXINPUTS"])
            self.assertTrue(env["TEXINPUTS"].endswith(os.pathsep))
            self.assertIn(str(work.resolve()), env["TEXINPUTS"])
            self.assertIn(str(supp.resolve()), env["TEXINPUTS"])
            self.assertTrue(env["LUAINPUTS"].endswith(os.pathsep))

    def test_upstream_texmf_support_dirs_exclude_core_kernel_shadowing(self):
        with tempfile.TemporaryDirectory() as tmp:
            upstream = Path(tmp)
            latex = upstream / "texmf" / "tex" / "latex"
            for name in ("pdfmanagement", "tagpdf", "mwe", "l3kernel", "l3packages", "graphics-def", "latexconfig"):
                (latex / name).mkdir(parents=True)
            tex_dirs, lua_dirs = v.prepare_reference_support_dirs(upstream, cache_root=None)
            tex_names = {p.name for p in tex_dirs}
            lua_names = {p.name for p in lua_dirs}
            self.assertEqual(tex_names, {"pdfmanagement", "tagpdf", "mwe"})
            self.assertEqual(lua_names, {"pdfmanagement", "tagpdf"})


class ReferenceFormatRunTests(unittest.TestCase):
    def test_uses_format_binary_and_environment_only_for_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            staged = {"input": "case.tex", "work": work, "pdf": work / "case.pdf"}
            spec = v.latex2e_formats.FormatSpec(
                binary=work / "pdftex.exe", args=("-no-shell-escape", "-fmt=local"),
                tex_paths=(), lua_paths=(), engine="pdftex"
            )
            with mock.patch.object(v.latex2e_formats, "build_env", return_value={"key": "value"}), \
                    mock.patch.object(v, "wait_for_process", return_value=(0, False)) as launch:
                result = v.run_engine("pdflatex", staged, True, 1, 10, format_spec=spec)
                self.assertTrue(result["ok"])
                self.assertEqual(launch.call_args.args[0][:3], [str(spec.binary), *spec.args])
                self.assertEqual(launch.call_args.kwargs["env"], {"key": "value"})
                with self.assertRaises(ValueError):
                    v.run_engine("bloodtex", staged, False, 1, 10, format_spec=spec)
                with self.assertRaises(ValueError):
                    v.run_engine("lualatex", staged, True, 1, 10, format_spec=spec)
                self.assertEqual(launch.call_count, 1)

    def test_multipass_diagnostics_require_verification_after_each_nonzero_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            staged = {"input": "case.tex", "work": Path(tmp)}
            with mock.patch.object(v, "resolve_exe", return_value="pdflatex"), \
                    mock.patch.object(v, "reference_engine_options", return_value=[]), \
                    mock.patch.object(v, "wait_for_process", return_value=(1, False)):
                check = mock.Mock(side_effect=[True, False])
                result = v.run_engine("pdflatex", staged, True, 3, 10, diagnostic_check=check)
                self.assertFalse(result["ok"])
                self.assertEqual(len(result["passes"]), 2)
                self.assertTrue(result["passes"][0]["diagnostic_exit"])
                self.assertNotIn("diagnostic_exit", result["passes"][1])


class ReferenceWorkspaceStagingTests(unittest.TestCase):
    def test_reused_case_output_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            old = output / "sample"
            old.mkdir(parents=True)
            marker = old / "user-data"
            marker.write_text("untouched", encoding="utf-8")
            case = dict(id="sample", relative="sample.lvt", category="base", module="base",
                        path=Path(tmp) / "sample.lvt", skipped=False, skip_reason="")
            with mock.patch.object(v, "stage_workspace", side_effect=ValueError("simulated")):
                result = v.run_case(Path(tmp), case, output, "pdflatex", "bloodtex", 1, 2,
                                    explicit_reference=True)
            self.assertEqual(result["status"], "failed")
            self.assertNotEqual(Path(result["workspace"]), old)
            self.assertEqual(marker.read_text(encoding="utf-8"), "untouched")

    def test_reference_staging_uses_authentic_upstream_regression_and_flattens_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            upstream = Path(tmp) / "upstream"
            test_dir = upstream / "base" / "testfiles-lthooks2"
            helpers = test_dir / "helpers"
            support = upstream / "support"
            helpers.mkdir(parents=True)
            support.mkdir(parents=True)
            (support / "regression-test.tex").write_text("AUTHENTIC_REGTEST", encoding="utf-8")
            (support / "regression-test.cfg").write_text("AUTHENTIC_CFG", encoding="utf-8")
            (support / "texlive.sh").write_text("#!/bin/sh\necho bad\n", encoding="utf-8")
            (support / "texlive.profile").write_text("profile", encoding="utf-8")
            (test_dir / "regression-test.tex").write_text("LOCAL_SHADOW", encoding="utf-8")
            (helpers / "ltpara.sty").write_text("% ltpara helper\n", encoding="utf-8")
            (helpers / "regression-test.tex").write_text("HELPER_SHADOW", encoding="utf-8")
            lvt = test_dir / "sample.lvt"
            lvt.write_text(
                "\\documentclass{article}\n\\input{regression-test}\n"
                "\\begin{document}\n\\START\nhi\n\\END\n\\end{document}\n",
                encoding="utf-8",
            )
            case = v.discover(upstream)[0]

            ref_work = Path(tmp) / "ref_work"
            v.stage_workspace(upstream, case, ref_work, for_reference=True)
            self.assertEqual((ref_work / "regression-test.tex").read_text(encoding="utf-8"), "AUTHENTIC_REGTEST")
            self.assertEqual((ref_work / "regression-test.cfg").read_text(encoding="utf-8"), "AUTHENTIC_CFG")
            self.assertTrue((ref_work / "ltpara.sty").is_file())
            self.assertTrue((ref_work / "helpers" / "ltpara.sty").is_file())
            self.assertFalse((ref_work / "texlive.sh").exists())
            self.assertFalse((ref_work / "texlive.profile").exists())

            bt_work = Path(tmp) / "bt_work"
            v.stage_workspace(upstream, case, bt_work, for_reference=False)
            self.assertIn("BloodTex custom compatibility shim", (bt_work / "regression-test.tex").read_text(encoding="utf-8"))
            for work in (ref_work, bt_work):
                self.assertTrue((work / "ltpara.sty").is_file())
                self.assertEqual((work / case["path"].name).read_bytes(), case["path"].read_bytes())

    def test_validate_safe_basename_rejects_traversal(self):
        for bad in ("", ".", "..", "../evil.tex", "a/b.tex", "a\\b.tex", "bad\x00.tex"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    v._validate_safe_basename(bad)


if __name__ == "__main__":
    unittest.main()
