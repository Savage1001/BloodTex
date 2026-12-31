"""Focused tests for tests/latex2e_shim.py against pdfLaTeX and BloodTex.

Runs in isolated temporary directories. Set BLOODTEX to test a custom build.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from latex2e_shim import BOUNDARY_MARKERS, SHIM, UNSUPPORTED_FEATURES
from tex_oracle import DEFAULT_EXE, latex_options
from verify_latex2e import compare_upstream_log


BLOODTEX_HOOKS_EXE = Path(os.environ.get("BLOODTEX", DEFAULT_EXE)).resolve()
PDFLATEX = shutil.which("pdflatex")


def extract_between_markers(log_text):
    lines = log_text.splitlines()
    start = lines.index("START-TEST-LOG")
    end = lines.index("END-TEST-LOG")
    return lines[start + 1 : end]


def run_pdflatex(work, tex_name, extra_args=()):
    opts = latex_options(PDFLATEX)
    cmd = [PDFLATEX, *opts, *extra_args, f"-output-directory={work}", tex_name]
    proc = subprocess.run(
        cmd, cwd=work, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
    )
    log_path = work / (Path(tex_name).stem + ".log")
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    return proc.returncode, log_text, proc.stdout.decode("utf-8", errors="replace")


def run_bloodtex(work, tex_name):
    pdf_path = work / (Path(tex_name).stem + ".pdf")
    cmd = [str(BLOODTEX_HOOKS_EXE), tex_name, "-o", str(pdf_path)]
    proc = subprocess.run(
        cmd, cwd=work, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
    )
    log_path = pdf_path.with_suffix(".log")
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    return proc.returncode, log_text, proc.stdout.decode("utf-8", errors="replace")


COMMON_DOC = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\AUTHOR{Test Author}
\ADDRESS{test@example.invalid}
\CLASS{article}
\PACKAGE{graphicx}
\STYLE{article}
\STYLEOPTIONS{10pt}
\TYPE{hello-type}
\LONGTYPEOUT{wrapped \TYPE{inner} value}
\TEST{simple test}{
  \TYPE{inside-simple}
}
\TEST{nested grouping}{
  \def\localVal{inner}
  \TYPE{\localVal}
}
\TESTEXP{expandable test}{sum=\number\numexpr 2+3\relax}
\TRUE
\FALSE
\YES
\NO
\NEWLINE
\OMIT
\TYPE{omitted-line}
\TIMO
\ASSERT{abc}{abc}
\ASSERT{abc}{xyz}
\def\foo{hello}
\edef\bar{\foo}
\ASSERT{\bar}{hello}
\ASSERT{\number\numexpr 6*7\relax}{42}
\ASSERTSTR{abc}{abc}
\ASSERTSTR{abc}{xyz}
\SHOWFILE{sample.txt}
\SHOWFILE{missing.txt}
\SHOWPDFTAGS
\loggingoutput
\END
\end{document}
"""


class TestLatex2eShimStatic(unittest.TestCase):
    def test_contract_and_markers(self):
        self.assertIsInstance(SHIM, str)
        self.assertIn("BloodTex custom compatibility shim", SHIM)
        self.assertEqual(
            BOUNDARY_MARKERS,
            ("START-TEST-LOG", "END-TEST-LOG", "OMIT-TEST-LOG", "TIMO-TEST-LOG"),
        )
        for marker in BOUNDARY_MARKERS:
            self.assertIn(marker, SHIM)
        self.assertIn("UNSUPPORTED_FEATURES", globals())
        self.assertTrue(len(UNSUPPORTED_FEATURES) >= 5)

    def test_no_silent_swallow_stubs(self):
        for macro in ("ASSERT", "ASSERTSTR", "SHOWBOX", "SHOWFILE", "SHOWPDFTAGS"):
            self.assertIsNone(
                re.search(rf"\\def\\{macro}(?:#\d)*\{{\s*\}}", SHIM),
                f"{macro} must not be silently swallowed as an empty macro",
            )


@unittest.skipUnless(BLOODTEX_HOOKS_EXE.is_file(), "BloodTex hooks exe missing")
@unittest.skipUnless(PDFLATEX, "pdflatex missing")
class TestLatex2eShimEngines(unittest.TestCase):
    def _stage(self, tmp, tex_body, extra_files=None):
        work = Path(tmp)
        (work / "regression-test.tex").write_text(SHIM, encoding="utf-8", newline="\n")
        (work / "regression-test.cfg").write_text(
            "% empty test cfg\n", encoding="utf-8", newline="\n"
        )
        (work / "sample.txt").write_text("alpha\nbeta\n", encoding="utf-8", newline="\n")
        for name, content in (extra_files or {}).items():
            (work / name).write_text(content, encoding="utf-8", newline="\n")
        (work / "doc.tex").write_text(tex_body, encoding="utf-8", newline="\n")
        return work

    def test_common_macros_both_engines(self):
        with tempfile.TemporaryDirectory(prefix="shim-bt-") as bt_tmp, \
             tempfile.TemporaryDirectory(prefix="shim-pdf-") as pdf_tmp:
            bt_work = self._stage(bt_tmp, COMMON_DOC)
            pdf_work = self._stage(pdf_tmp, COMMON_DOC)

            bt_rc, bt_log, bt_out = run_bloodtex(bt_work, "doc.tex")
            self.assertEqual(bt_rc, 0, f"BloodTex failed:\n{bt_out}")
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(pdf_rc, 0, f"pdfLaTeX failed:\n{pdf_out[-1200:]}")

            bt_lines = extract_between_markers(bt_log)
            pdf_lines = extract_between_markers(pdf_log)

            sep = "=" * 60
            expected_shared = [
                "Author: Test Author",
                "Address: test@example.invalid",
                "Main Class: article",
                "Package: graphicx",
                "Main Style: article",
                "Style Options: 10pt",
                "hello-type",
                "wrapped inner value",
                sep,
                "TEST 1: simple test",
                sep,
                "inside-simple",
                sep,
                "",
                sep,
                "TEST 2: nested grouping",
                sep,
                "inner",
                sep,
                "",
                sep,
                "TEST 3: expandable test",
                sep,
                "sum=5",
                sep,
                "",
                "TRUE",
                "FALSE",
                "YES",
                "NO",
                "",
                "OMIT-TEST-LOG",
                "omitted-line",
                "TIMO-TEST-LOG",
                "PASSED",
                "FAILED",
                "PASSED",
                "PASSED",
            ]
            self.assertEqual(bt_lines[: len(expected_shared)], expected_shared)
            self.assertEqual(pdf_lines[: len(expected_shared)], expected_shared)

            # Both engines exercise the native meaning primitive.
            self.assertEqual(pdf_lines[len(expected_shared) : len(expected_shared) + 2], ["PASSED", "FAILED"])
            self.assertEqual(
                bt_lines[len(expected_shared) : len(expected_shared) + 2],
                ["PASSED", "FAILED"],
            )

            # SHOWFILE: real contents in pdfLaTeX, explicit unavailable in BloodTex.
            self.assertIn("alpha[nl]", pdf_log)
            self.assertIn("beta[nl]", pdf_log)
            self.assertIn("Not found", pdf_log)
            self.assertIn("FEATURE UNAVAILABLE: SHOWFILE (sample.txt) (requires everyeof and raw file input)", bt_lines)
            self.assertIn("FEATURE UNAVAILABLE: SHOWFILE (missing.txt) (requires everyeof and raw file input)", bt_lines)

            # SHOWPDFTAGS: explicit unavailable in both engines.
            self.assertIn("FEATURE UNAVAILABLE: SHOWPDFTAGS", bt_lines)
            self.assertIn("FEATURE UNAVAILABLE: SHOWPDFTAGS", pdf_lines)

            self.assertFalse(any("FEATURE UNAVAILABLE: loggingoutput" in line for line in bt_lines))

            # Check verify_latex2e.compare_upstream_log compatibility.
            tlg = bt_work / "expected.tlg"
            filtered = []
            omit = False
            for line in bt_lines:
                if line == "OMIT-TEST-LOG":
                    omit = True
                elif line == "TIMO-TEST-LOG":
                    omit = False
                elif not omit:
                    filtered.append(line)
            tlg.write_text(
                "This is a generated file for the l3build validation system.\n"
                "Don't change this file in any respect.\n"
                + "\n".join(filtered) + "\n",
                encoding="utf-8",
            )
            ok, note = compare_upstream_log(tlg, bt_work / "doc.log")
            self.assertTrue(ok, note)

    def test_catcode_restored_and_explsyntax_assert(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\typeout{ATCAT=\the\catcode`\@}
\ExplSyntaxOn
\TEST{expl~test}{
  \ASSERT{true}{true}
  \ASSERT{true}{false}
}
\ExplSyntaxOff
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-cat-bt-") as bt_tmp, \
             tempfile.TemporaryDirectory(prefix="shim-cat-pdf-") as pdf_tmp:
            bt_work = self._stage(bt_tmp, doc)
            pdf_work = self._stage(pdf_tmp, doc)
            bt_rc, bt_log, bt_out = run_bloodtex(bt_work, "doc.tex")
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(bt_rc, 0, bt_out)
            self.assertEqual(pdf_rc, 0, pdf_out[-1200:])
            bt_lines = extract_between_markers(bt_log)
            pdf_lines = extract_between_markers(pdf_log)
            # Both engines restore @ to catcode 12 and run ASSERT inside \ExplSyntaxOn.
            # pdfLaTeX turns catcode-10 '~' into a space in \detokenize; BloodTex keeps raw '~'.
            self.assertEqual(bt_lines[0], "ATCAT=12")
            self.assertEqual(pdf_lines[0], "ATCAT=12")
            self.assertIn("TEST 1: expl~test", bt_lines)
            self.assertIn("TEST 1: expl test", pdf_lines)
            self.assertEqual(bt_lines[3:], pdf_lines[3:])
            self.assertIn("PASSED", bt_lines)
            self.assertIn("FAILED", bt_lines)

    def test_box_tests_real_in_pdflatex_and_flagged_in_bloodtex(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\BEGINBOXTEST{hbox test}
  Hello
\ENDBOXTEST
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-box-bt-") as bt_tmp, \
             tempfile.TemporaryDirectory(prefix="shim-box-pdf-") as pdf_tmp:
            bt_work = self._stage(bt_tmp, doc)
            pdf_work = self._stage(pdf_tmp, doc)
            bt_rc, bt_log, bt_out = run_bloodtex(bt_work, "doc.tex")
            self.assertEqual(bt_rc, 0, bt_out)
            bt_lines = extract_between_markers(bt_log)
            self.assertIn("FEATURE UNAVAILABLE: BEGINBOXTEST (requires box primitives)", bt_lines)

            # In pdfLaTeX, \showbox dumps the box and sets exit code 1 (TeX history).
            # Without -halt-on-error, pdfLaTeX continues to END-TEST-LOG.
            cmd = [
                PDFLATEX, "-interaction=nonstopmode", "-disable-installer",
                "-disable-write18", f"-output-directory={pdf_work}", "doc.tex",
            ]
            proc = subprocess.run(
                cmd, cwd=pdf_work, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
            )
            pdf_log = (pdf_work / "doc.log").read_text(encoding="utf-8", errors="replace")
            self.assertEqual(proc.returncode, 1)
            self.assertIn(r"\hbox(", pdf_log)
            self.assertIn("END-TEST-LOG", pdf_log)

    def test_pdflatex_end_checks_and_optional_class_package_format(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\CLASS[a4paper]{article}
\PACKAGE[draft]{graphicx}
\FORMAT{LaTeX2e<1999-01-01>}
\FONTSELECTION{basefont}
\begingroup
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-meta-pdf-") as pdf_tmp:
            pdf_work = self._stage(pdf_tmp, doc)
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(pdf_rc, 0, pdf_out[-1200:])
            lines = extract_between_markers(pdf_log)
            self.assertIn("Main Class: article", lines)
            self.assertIn("    Options: a4paper", lines)
            self.assertIn("Package: graphicx", lines)
            self.assertIn("    Options: draft", lines)
            self.assertIn("Format: LaTeX2e<1999-01-01>", lines)
            self.assertTrue(any("WARNING: Declared format LaTeX2e<1999-01-01>" in l for l in lines))
            self.assertIn("Font Selection: basefont", lines)
            self.assertIn("Bad grouping: 1!", lines)

    def test_bloodtex_format_and_fontselection(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\FORMAT{LaTeX2e<2026-11-01>}
\FONTSELECTION{basefont}
\TESTEXP{newline in exp}{A\NEWLINE B}
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-meta-bt-") as bt_tmp, \
             tempfile.TemporaryDirectory(prefix="shim-meta-pdf2-") as pdf_tmp:
            bt_work = self._stage(bt_tmp, doc)
            pdf_work = self._stage(pdf_tmp, doc)
            bt_rc, bt_log, bt_out = run_bloodtex(bt_work, "doc.tex")
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(bt_rc, 0, bt_out)
            self.assertEqual(pdf_rc, 0, pdf_out[-1200:])
            bt_lines = extract_between_markers(bt_log)
            pdf_lines = extract_between_markers(pdf_log)
            self.assertIn("Format: LaTeX2e<2026-11-01>", bt_lines)
            self.assertIn("Font Selection: basefont", bt_lines)
            # In pdfLaTeX, \NEWLINE inside \TESTEXP splits lines via \newlinechar.
            self.assertIn("A", pdf_lines)
            self.assertIn("B", pdf_lines)
            # In BloodTex, \newlinechar is unsupported so literal ^^J is preserved (documented).
            self.assertTrue(any(l.replace(" ", "") == "A^^JB" for l in bt_lines), bt_lines)

    def test_assertstr_catcode_difference_pdflatex(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\ASSERT{\string a}{a}
\ASSERTSTR{\string a}{a}
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-astr-pdf-") as pdf_tmp:
            pdf_work = self._stage(pdf_tmp, doc)
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(pdf_rc, 0, pdf_out[-1200:])
            lines = extract_between_markers(pdf_log)
            # \ifx distinguishes catcode 12 'a' from catcode 11 'a'; \meaning agrees!
            self.assertEqual(lines, ["FAILED", "PASSED"])

    def test_pdflatex_no_incomplete_if_warning_on_end(self):
        doc = r"""\documentclass{article}
\input{regression-test}
\begin{document}
\START
\TYPE{ok}
\END
\end{document}
"""
        with tempfile.TemporaryDirectory(prefix="shim-end-pdf-") as pdf_tmp:
            pdf_work = self._stage(pdf_tmp, doc)
            pdf_rc, pdf_log, pdf_out = run_pdflatex(pdf_work, "doc.tex")
            self.assertEqual(pdf_rc, 0, pdf_out[-1200:])
            self.assertNotIn("incomplete", pdf_log.lower())
            self.assertNotIn("Bad conditionals", pdf_log)
            self.assertNotIn("Bad grouping", pdf_log)


if __name__ == "__main__":
    unittest.main()
