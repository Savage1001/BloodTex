"""Focused unit tests for tests/verify_latex2e.py harness logic."""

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


UPSTREAM = Path(os.environ.get("LATEX2E_UPSTREAM", TESTS_DIR.parent / "out" / "latex2e-upstream"))


def _make_tlg(path, body, header="This is a generated file for the l3build validation system."):
    lines = [header, "Don't change this file in any respect."]
    if body:
        lines.extend(body)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_log(path, body, start_header=False):
    lines = ["This is BloodTex test", "START-TEST-LOG"]
    if start_header:
        lines.extend([
            "",
            "This is a generated file for the LaTeX2e validation system.",
            "",
            "Don't change this file in any respect.",
            "",
        ])
    lines.extend(body)
    lines.append("END-TEST-LOG")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class DiagnosticExitTests(unittest.TestCase):
    def test_stream_records_and_wrapped_diagnostic_lines(self):
        self.assertEqual(v.normalize_l3build_lines([
            r"\openout15 = `x.tex'.", r"\openin1 = `sample.sty'.",
            "LaTeX Warning: Page 33 on line 12.", "(hooks)          123.",
            "File opened on input line 7", r"\openout123 = kept", r"literal \openin1 = kept",
        ]), [
            "LaTeX Warning: Page 33 on line ....", "(hooks)          ....",
            "File opened on input line ...", r"\openout123 = kept", r"literal \openin1 = kept",
        ])

    def test_nonzero_reference_needs_a_complete_matching_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = root / "demo.tlg"
            actual = root / "demo.log"
            context = [r"> \foo=undefined.", r"l. ...\show\foo"]
            _make_tlg(expected, context)
            _make_log(actual, [context[0], "   ", r"l.34 \show\foo"])
            staged = {"log": actual, "work": root}
            run = {"passes": [{"exit_code": 1, "timed_out": False}]}

            def verified(passes=1):
                return v.matches_diagnostic_run(
                    run, passes, staged, expected, v.inspect_expected_diagnostics(expected)
                )

            self.assertTrue(verified())
            self.assertFalse(verified(2))
            for key, value in (("timed_out", True), ("exit_code", 2)):
                with mock.patch.dict(run["passes"][0], {key: value}):
                    self.assertFalse(verified())
            original = actual.read_text(encoding="utf-8")
            for broken in (
                "! Unexpected preamble error\n" + original,
                original + "! Emergency stop\n",
                original.replace("undefined", "defined"),
                original.replace("END-TEST-LOG", ""),
            ):
                actual.write_text(broken, encoding="utf-8")
                self.assertFalse(verified())
            _make_tlg(expected, ["ordinary output"])
            _make_log(actual, ["ordinary output"])
            self.assertFalse(verified())


class EngineTlgResolutionTests(unittest.TestCase):
    def test_prefers_engine_specific_then_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "sample.lvt"
            base.write_text("", encoding="utf-8")
            tlg = base.with_suffix(".tlg")
            lua_tlg = base.with_suffix(".luatex.tlg")
            xe_tlg = base.with_suffix(".xetex.tlg")
            etex_tlg = base.with_suffix(".etex.tlg")
            _make_tlg(tlg, ["default"])
            _make_tlg(lua_tlg, ["lua"])
            _make_tlg(xe_tlg, ["xe"])
            _make_tlg(etex_tlg, ["etex"])

            self.assertEqual(v.resolve_tlg_path(base, "lualatex.exe"), (lua_tlg, "luatex"))
            self.assertEqual(v.resolve_tlg_path(base, "luahbtex"), (lua_tlg, "luatex"))
            self.assertEqual(v.resolve_tlg_path(base, "xelatex.exe"), (xe_tlg, "xetex"))
            self.assertEqual(v.resolve_tlg_path(base, "etex"), (etex_tlg, "etex"))
            self.assertEqual(v.resolve_tlg_path(base, "pdflatex.exe"), (tlg, "default"))

            pdf_tlg = base.with_suffix(".pdftex.tlg")
            _make_tlg(pdf_tlg, ["pdf"])
            self.assertEqual(v.resolve_tlg_path(base, "pdflatex.exe"), (pdf_tlg, "pdftex"))

    def test_missing_tlg_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "missing.lvt"
            base.write_text("", encoding="utf-8")
            self.assertEqual(v.resolve_tlg_path(base, "pdflatex"), (None, ""))


class HeaderAndMarkerTests(unittest.TestCase):
    def test_accepts_all_upstream_headers_and_empty_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            for idx, header in enumerate([
                "This is a generated file for the l3build validation system.",
                "This is a generated file for the LaTeX2e validation system.",
                "This is a generated file for the LaTeX 2.09 validation system.",
            ]):
                p = Path(tmp) / f"h{idx}.tlg"
                _make_tlg(p, [], header=header)
                body, err = v.parse_upstream_tlg(p)
                self.assertEqual(err, "")
                self.assertEqual(body, [])

            empty = Path(tmp) / "empty.tlg"
            empty.write_text("", encoding="utf-8")
            self.assertEqual(v.parse_upstream_tlg(empty), (None, "upstream .tlg expectation is empty"))

            bad = Path(tmp) / "bad.tlg"
            bad.write_text("not a header\nline 2\n", encoding="utf-8")
            self.assertEqual(v.parse_upstream_tlg(bad), (None, "unrecognized upstream log header"))

    def test_supports_both_omit_conventions_and_strips_startmessage(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / "exp.tlg"
            actual = Path(tmp) / "act.log"
            _make_tlg(expected, ["A", "B"])

            _make_log(actual, ["OMIT", "noise", "TIMO", "A", "OMIT-TEST-LOG", "more", "TIMO-TEST-LOG", "B"], start_header=True)
            detail = v.compare_upstream_log_detailed(expected, actual)
            self.assertIs(detail["match"], True)
            self.assertEqual(detail["mode"], "exact")

            # Mismatched OMIT / TIMO-TEST-LOG must be rejected.
            _make_log(actual, ["OMIT", "noise", "TIMO-TEST-LOG", "A", "B"])
            self.assertIsNone(v.compare_upstream_log_detailed(expected, actual)["match"])

            # Nested OMIT must be rejected.
            _make_log(actual, ["OMIT", "OMIT", "TIMO", "TIMO", "A", "B"])
            self.assertIsNone(v.compare_upstream_log_detailed(expected, actual)["match"])

            # Unterminated OMIT must be rejected.
            _make_log(actual, ["OMIT", "A", "B"])
            self.assertIsNone(v.compare_upstream_log_detailed(expected, actual)["match"])


class NormalizationTests(unittest.TestCase):
    def test_dates_versions_registers_lines_and_paths(self):
        cases = [
            (
                "LaTeX2e <2025-11-01> patch level 1",
                "LaTeX2e <....-..-..>",
            ),
            (
                "L3 programming layer <2025-12-24>",
                "L3 programming layer <....-..-..>",
            ),
            (
                "Document Class: article 2025/01/22 v1.4n Standard LaTeX document class",
                "Document Class: article ....-..-.. v... Standard LaTeX document class",
            ),
            (
                "File: l3backend-pdftex.def 2025-10-09 L3 backend support: PDF output (pdfTeX)",
                "File: l3backend-pdftex.def ....-..-.. L3 backend support: PDF output (pdfTeX)",
            ),
            (
                "Applying: [2024-03-01] float order in 2-column on input line 42.",
                "Applying: [....-..-..] float order in 2-column on input line ....",
            ),
            (
                "Package: github-0052-test 2024/01/02 1.1 Teckids style",
                "Package: github-0052-test ....-..-.. 1.1 Teckids style",
            ),
            (
                "Overfull \\hbox (5.16669pt too wide) in paragraph at lines 10--12",
                "Overfull \\hbox (5.16669pt too wide) in paragraph at lines ...",
            ),
            (
                "l.42 \\undefined",
                "l. ...\\undefined",
            ),
            (
                "l.12\\ProcessOptions\\relax",
                "l. ...\\ProcessOptions\\relax",
            ),
            (
                "\\c@part=\\count275",
                "\\c@part=\\count...",
            ),
            (
                "\\abovecaptionskip=\\skip49",
                "\\abovecaptionskip=\\skip...",
            ),
            (
                "\\bibindent=\\dimen148",
                "\\bibindent=\\dimen...",
            ),
            (
                "\\mycat=\\catcodetable12",
                "\\mycat=\\catcodetable...",
            ),
            (
                "\\myread=\\read1",
                "\\myread=\\read...",
            ),
            (
                "Value is 42 and version v2 must stay",
                "Value is 42 and version v2 must stay",
            ),
            (
                r"(C:\Users\alice\AppData\Local\Programs\MiKTeX\tex/latex/l3backend\l3backend-pdftex.def",
                "(l3backend-pdftex.def",
            ),
            (
                "(../l3backend-pdftex.def",
                "(l3backend-pdftex.def",
            ),
            (
                "<C:/Users/alice/AppData/Local/MiKTeX/fonts/type1/public/amsfonts/cm/cmr10.pfb>",
                "<cmr10.pfb>",
            ),
            (
                ">     ../ -> ../",
                ">     ../ -> ../",
            ),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(v.normalize_l3build_line(raw), expected)

    def test_unwrap_79_col_and_paren_joining(self):
        wrapped_line = r"(C:\Users\alice\AppData\Local\Programs\MiKTeX\tex/latex/l3backend\l3backend-pdf"
        self.assertEqual(len(wrapped_line), 79)
        raw_lines = [
            ")",
            wrapped_line,
            "tex.def",
        ]
        norm = v.normalize_l3build_lines(raw_lines, unwrap=True)
        self.assertEqual(norm, [") (l3backend-pdftex.def"])

        # Natural 79-char record followed by a new record must NOT merge.
        nat_79 = "Already applied: [....-..-..] Spaces in file names and hooks on input line ...."
        self.assertEqual(len(nat_79), 79)
        kept = v._unwrap_tex_log_lines([nat_79, "Applying: [2024-01-01] Next on input line 1."])
        self.assertEqual(len(kept), 2)

        # 79-char line followed by blank line must keep blank line.
        fancy = "Package: fancyhdr 2025/02/07 v5.2 Extensive control of page headers and footers"
        self.assertEqual(len(fancy), 79)
        kept_blank = v._unwrap_tex_log_lines([fancy, "", "Next"])
        self.assertEqual(kept_blank, [fancy, "", "Next"])

    def test_concise_diff_is_actionable_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / "exp.tlg"
            actual = Path(tmp) / "act.log"
            _make_tlg(expected, [f"line {i}" for i in range(40)])
            _make_log(actual, [f"DIFF {i}" for i in range(40)])
            detail = v.compare_upstream_log_detailed(expected, actual)
            self.assertIs(detail["match"], False)
            self.assertEqual(detail["first_diff"]["line"], 1)
            self.assertEqual(detail["first_diff"]["expected"], "line 0")
            self.assertEqual(detail["first_diff"]["actual"], "DIFF 0")
            self.assertEqual(len(detail["diff"]), v.MAX_DIFF_LINES + 1)
            self.assertIn("more diff lines", detail["diff"][-1])

    def test_real_upstream_filehook_003_and_xmarks_008(self):
        if not UPSTREAM.is_dir():
            self.skipTest("upstream latex2e checkout not available")
        with tempfile.TemporaryDirectory() as tmp:
            tlg = UPSTREAM / "base" / "testfiles-lthooks" / "filehook-003.tlg"
            body, err = v.parse_upstream_tlg(tlg)
            self.assertEqual(err, "")
            actual = Path(tmp) / "filehook-003.log"
            # Construct a realistic MiKTeX-like log matching filehook-003.tlg body.
            real_like = [
                "(article.cls",
                "Document Class: article 2025/01/22 v1.4n Standard LaTeX document class",
                "(size10.clo",
                "File: size10.clo 2025/01/22 v1.4n Standard LaTeX file (size option)",
                ")",
                "\\c@part=\\count275",
                "\\c@section=\\count276",
                "\\c@subsection=\\count277",
                "\\c@subsubsection=\\count278",
                "\\c@paragraph=\\count279",
                "\\c@subparagraph=\\count280",
                "\\c@figure=\\count281",
                "\\c@table=\\count282",
                "\\abovecaptionskip=\\skip49",
                "\\belowcaptionskip=\\skip50",
                "\\bibindent=\\dimen148",
                ")",
                r"(C:\Users\alice\AppData\Local\Programs\MiKTeX\tex/latex/l3backend\l3backend-pdf",
                "tex.def",
                "File: l3backend-pdftex.def 2025-10-09 L3 backend support: PDF output (pdfTeX)",
                "\\l__color_backend_stack_int=\\count284",
                ")",
                "No file filehook-003.aux.",
            ] + [
                ln.replace("on input line ....", "on input line 13.")
                for ln in body[21:]
            ]
            _make_log(actual, real_like)
            detail = v.compare_upstream_log_detailed(tlg, actual)
            self.assertIs(detail["match"], True, detail["diff"])
            self.assertEqual(detail["mode"], "normalized")

            # Verify expected-diagnostic detection on an authentic upstream error test.
            err_tlg = UPSTREAM / "base" / "testfiles" / "github-0022.tlg"
            diag = v.inspect_expected_diagnostics(err_tlg)
            self.assertTrue(diag["has_error"])
            self.assertTrue(diag["has_latex_error"])
            self.assertGreaterEqual(diag["error_count"], 1)

            # Verify authentic xmarks-008 staging puts implicit \END AFTER \end{document}.
            xmarks_lvt = UPSTREAM / "base" / "testfiles-ltmarks" / "xmarks-008.lvt"
            staged, changed, reason = v.stage_text(xmarks_lvt.read_text(encoding="utf-8"))
            self.assertTrue(changed)
            self.assertEqual(reason, "insert_implicit_END_after_end_document")
            self.assertLess(staged.index("\\end{document}"), staged.index("\\END"))

            # Verify authentic github-0674 explicit \END is respected untouched.
            gh674_lvt = UPSTREAM / "base" / "testfiles-lthooks" / "github-0674.lvt"
            gh_src = gh674_lvt.read_text(encoding="utf-8")
            staged_gh, changed_gh, reason_gh = v.stage_text(gh_src)
            self.assertFalse(changed_gh)
            self.assertEqual(reason_gh, "")
            self.assertEqual(staged_gh, gh_src)


class EndStagingTests(unittest.TestCase):
    def test_implicit_end_after_end_document_and_comment_safety(self):
        src = (
            "\\documentclass{article}\n"
            "% \\END\n"
            "\\begin{filecontents}{x.tex}\n"
            "\\end{document}\n"
            "\\end{filecontents}\n"
            "\\begin{document}\n"
            "\\START\n"
            "hello\n"
            "  \\end{document}\n"
            "2000 x 10 dead timing note\n"
        )
        out, changed, reason = v.stage_text(src)
        self.assertTrue(changed)
        self.assertEqual(reason, "insert_implicit_END_after_end_document")
        # The \end{document} inside filecontents must remain intact and \END must
        # only be inserted after the real \end{document}.
        self.assertEqual(out.count("\\END"), 2)  # commented % \END + inserted \END
        real_doc_end = out.index("  \\end{document}")
        inserted_end = out.index("\n  \\END\n")
        self.assertLess(real_doc_end, inserted_end)
        self.assertNotIn("dead timing note", out)

    def test_explicit_end_without_end_document_appends_end_document(self):
        src = "\\documentclass{article}\n\\begin{document}\n\\START\n\\END\n\\show\\x\n"
        out, changed, reason = v.stage_text(src)
        self.assertTrue(changed)
        self.assertEqual(reason, "append_end_document_after_explicit_END")
        self.assertLess(out.index("\\END"), out.index("\\end{document}"))
        self.assertNotIn("\\show\\x", out)


class RunCaseAndReportTests(unittest.TestCase):
    def _setup_upstream(self, root, lvt_text, tlg_body, suffix=".tlg"):
        case_dir = root / "base" / "testfiles"
        case_dir.mkdir(parents=True, exist_ok=True)
        (root / "support").mkdir(parents=True, exist_ok=True)
        lvt = case_dir / "demo.lvt"
        lvt.write_text(lvt_text, encoding="utf-8")
        _make_tlg(lvt.with_suffix(suffix), tlg_body)
        return v.discover(root)[0]

    def _run_mocked(self, root, case, *, ref_ok=True, ref_timeout=False, bt_ok=True,
                    ref_pdf=None, bt_pdf=None, bt_log=None, reference="pdflatex"):
        def fake_run(engine, staged, is_ref, passes, timeout):
            if is_ref:
                if ref_pdf is not None:
                    staged["pdf"].write_bytes(b"%PDF")
                return {
                    "ok": ref_ok and not ref_timeout,
                    "passes": [{"pass": 1, "command": [], "exit_code": None if ref_timeout else (0 if ref_ok else 1), "timed_out": ref_timeout, "log": ""}],
                }
            if bt_pdf is not None:
                staged["pdf"].write_bytes(b"%PDF")
            if bt_log is not None:
                _make_log(staged["log"], bt_log)
            return {
                "ok": bt_ok,
                "passes": [{"pass": 1, "command": [], "exit_code": 0 if bt_ok else 1, "timed_out": False, "log": ""}],
            }

        def fake_inspect(path):
            if path.parent.parent.name == "reference":
                return ref_pdf if ref_pdf is not None else {"path": str(path), "exists": False, "valid": False, "page_count": None, "text": "", "error": "PDF was not produced"}
            return bt_pdf if bt_pdf is not None else {"path": str(path), "exists": False, "valid": False, "page_count": None, "text": "", "error": "PDF was not produced"}

        with mock.patch.object(v, "run_engine", side_effect=fake_run), \
             mock.patch.object(v, "inspect_pdf", side_effect=fake_inspect):
            return v.run_case(root, case, root.parent / "out", reference, "bloodtex.exe", 1, 5)

    def test_bloodtex_nonstop_exit_needs_an_exact_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "upstream"
            case = self._setup_upstream(
                root, "\\documentclass{article}\n\\begin{document}\n\\START\n\\END\n\\end{document}\n",
                ["! Expected diagnostic."],
            )
            good = self._run_mocked(root, case, bt_ok=False, bt_log=["! Expected diagnostic."])
            self.assertEqual(good["status"], "passed")
            self.assertFalse(good["bloodtex"]["run"]["ok"])
            self.assertTrue(good["bloodtex"]["verified_diagnostic_exit"])
            for actual in (None, ["! Different diagnostic."],
                           ["! Expected diagnostic.", "! Extra error."]):
                bad = self._run_mocked(root, case, bt_ok=False, bt_log=actual)
                self.assertEqual(bad["status"], "failed")
                self.assertFalse(bad["bloodtex"]["verified_diagnostic_exit"])

    def test_pdf_producing_case_checks_both_pdf_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "upstream"
            out = Path(tmp) / "out"
            case = self._setup_upstream(
                root,
                "\\documentclass{article}\n\\begin{document}\n\\START\nhi\n\\end{document}\n",
                ["hello log"],
            )
            good_pdf = {"path": "x.pdf", "exists": True, "valid": True, "page_count": 1, "text": "hi", "error": ""}
            bad_pdf = {"path": "x.pdf", "exists": True, "valid": True, "page_count": 1, "text": "bye", "error": ""}

            passed = self._run_mocked(root, case, ref_pdf=good_pdf, bt_pdf=good_pdf, bt_log=["hello log"])
            self.assertEqual(passed["status"], "passed")
            self.assertEqual(passed["comparison"]["mode"], "pdf_and_log")

            log_fail = self._run_mocked(root, case, ref_pdf=good_pdf, bt_pdf=good_pdf, bt_log=["wrong log"])
            self.assertEqual(log_fail["status"], "failed")
            self.assertIs(log_fail["comparison"]["pdf"]["match"], True)
            self.assertIs(log_fail["comparison"]["log"]["match"], False)
            self.assertTrue(any("log L1:" in e for e in log_fail["errors"]))

            pdf_fail = self._run_mocked(root, case, ref_pdf=good_pdf, bt_pdf=bad_pdf, bt_log=["hello log"])
            self.assertEqual(pdf_fail["status"], "failed")
            self.assertIs(pdf_fail["comparison"]["pdf"]["match"], False)
            self.assertIs(pdf_fail["comparison"]["log"]["match"], True)

            log_missing = self._run_mocked(root, case, ref_pdf=good_pdf, bt_pdf=good_pdf, bt_log=None)
            self.assertEqual(log_missing["status"], "not_comparable")

    def test_no_pdf_and_expected_error_and_report_accounting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "upstream"
            out = Path(tmp) / "out"
            case_nopdf = self._setup_upstream(
                root,
                "\\documentclass{article}\n\\begin{document}\n\\START\n\\END\n",
                ["ok line"],
                suffix=".luatex.tlg",
            )
            unexpected_pdf = {"path": "x.pdf", "exists": True, "valid": True, "page_count": 1, "text": "", "error": ""}
            res_nopdf = self._run_mocked(
                root, case_nopdf, ref_pdf=None, bt_pdf=unexpected_pdf,
                bt_log=["ok line"], reference="lualatex",
            )
            self.assertEqual(res_nopdf["status"], "passed")
            self.assertEqual(res_nopdf["expected_tlg_engine"], "luatex")
            self.assertTrue(res_nopdf["reference"]["no_pdf"])
            self.assertTrue(any("bloodtex produced a PDF" in w for w in res_nopdf["warnings"]))

            case_err = self._setup_upstream(
                root,
                "\\documentclass{article}\n\\begin{document}\n\\START\n\\END\n",
                ["! LaTeX Error: Boom."],
            )
            res_err = self._run_mocked(root, case_err, ref_ok=False)
            self.assertEqual(res_err["status"], "reference_failed")
            self.assertEqual(res_err["reference_failure_reason"], "expected_diagnostics_incomplete_or_different")

            res_to = self._run_mocked(root, case_err, ref_ok=False, ref_timeout=True)
            self.assertEqual(res_to["reference_failure_reason"], "timed_out")

            skipped = dict(case_nopdf, id="skip1", skipped=True, skip_reason="not_standalone_document")
            skip_res = v.run_case(root, skipped, out, "lualatex", "bloodtex.exe", 1, 5)

            report = v.make_report(
                [case_nopdf, case_err, skipped],
                [res_nopdf, res_err, skip_res],
                root, "lualatex", "bloodtex.exe", out, False,
            )
            self.assertFalse(report["parity_claimed"])
            summary = report["summary"]
            self.assertEqual(summary["selected"], 3)
            self.assertEqual(summary["executed"], 2)
            self.assertEqual(summary["passed"], 1)
            self.assertEqual(summary["reference_failed"], 1)
            self.assertEqual(summary["skipped"], 1)
            self.assertEqual(summary["log_comparable_cases"], 1)
            self.assertEqual(summary["log_passed"], 1)
            self.assertEqual(summary["reference_no_pdf_cases"], 1)
            self.assertEqual(summary["bloodtex_unexpected_pdf_cases"], 1)
            self.assertEqual(summary["expected_error_cases"], 1)
            self.assertEqual(summary["engine_specific_tlg_cases"], 1)
            self.assertEqual(
                summary["reference_failure_reasons"],
                {"expected_diagnostics_incomplete_or_different": 1},
            )
            md = v.markdown_report(report)
            self.assertIn("Parity claimed: false", md)
            self.assertIn("expected_diagnostics_incomplete_or_different", md)
            self.assertIn("ok (no-pdf)", md)


if __name__ == "__main__":
    unittest.main()
