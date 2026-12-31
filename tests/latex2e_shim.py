"""BloodTex compatibility shim for LaTeX2e / l3build regression-test.tex.

Exports:
    SHIM: TeX source string to write to regression-test.tex in isolated test
        workspaces. Keeps the exact four boundary markers expected by
        tests/verify_latex2e.py: START-TEST-LOG, END-TEST-LOG,
        OMIT-TEST-LOG, and TIMO-TEST-LOG.
    BOUNDARY_MARKERS: Tuple of the four runner boundary marker strings.
    UNSUPPORTED_FEATURES: Mapping of macro/feature names to short notes about
        engine primitives missing in BloodTex (or pdfLaTeX caveats).
"""

BOUNDARY_MARKERS = (
    "START-TEST-LOG",
    "END-TEST-LOG",
    "OMIT-TEST-LOG",
    "TIMO-TEST-LOG",
)

UNSUPPORTED_FEATURES = {
    "SHOWBOX": (
        "Works natively in pdfLaTeX via \\showbox (note: TeX's \\showbox "
        "sets history=error_message_issued so pdfLaTeX exits with status 1 "
        "even in \\scrollmode, and -halt-on-error stops before END-TEST-LOG); "
        "BloodTex lacks \\showbox, \\newbox, \\setbox, and \\tracingonline and logs "
        "'FEATURE UNAVAILABLE: SHOWBOX (requires showbox primitive)'."
    ),
    "BEGINBOXTEST/ENDBOXTEST": (
        "Works natively in pdfLaTeX using \\TESTBOX, \\hbox, \\ignorespaces, "
        "\\ifhmode, and \\unskip; BloodTex lacks box capture primitives and "
        "keeps the test group balanced while logging "
        "'FEATURE UNAVAILABLE: BEGINBOXTEST requires box primitives'."
    ),
    "SHOWFILE": (
        "Works natively in pdfLaTeX via \\everyeof, \\obeyspaces, \\@sanitize, "
        "and \\@@input; BloodTex lacks raw file reading and \\everyeof and logs "
        "'FEATURE UNAVAILABLE: SHOWFILE (<name>) requires \\everyeof and raw file input'."
    ),
    "SHOWPDFTAGS": (
        "Upstream regression-test.tex emits an '--INSERT-PDF-TAGS' sentinel "
        "for l3build's external Lua post-processor. Neither BloodTex nor "
        "verify_latex2e.py implements that extractor, so SHOWPDFTAGS logs "
        "'FEATURE UNAVAILABLE: SHOWPDFTAGS' rather than fake XML output."
    ),
    "loggingoutput": (
        "BloodTex renders native layout records, which omit some of TeX's "
        "intermediate boxes, penalties and glue."
    ),
    "END_checks": (
        "In pdfLaTeX, \\END checks \\currentgrouplevel and \\currentiflevel "
        "and terminates via saved \\@@end. BloodTex lacks \\currentgrouplevel, "
        "\\currentiflevel, and \\@@end, so \\END emits END-TEST-LOG and lets "
        "the following \\end{document} finish compilation."
    ),
    "NEWLINE_inside_LONGTYPEOUT": (
        "Outside \\LONGTYPEOUT, \\NEWLINE emits a blank line via \\typeout{} "
        "in both engines. Inside \\LONGTYPEOUT / \\TESTEXP, \\NEWLINE expands "
        "to ^^J: pdfLaTeX splits lines via \\newlinechar, while BloodTex lacks "
        "\\newlinechar and writes literal ^^J."
    ),
    "CLASS/PACKAGE_optional_args": (
        "In pdfLaTeX, \\CLASS[opts]{name} and \\PACKAGE[opts]{name} use "
        "\\@ifnextchar. BloodTex lacks \\@ifnextchar and only handles the "
        "mandatory {name} form."
    ),
    "FORMAT_mismatch_check": (
        "In pdfLaTeX, \\FORMAT compares against \\fmtname<\\fmtversion> and "
        "emits an OMIT/TIMO warning on mismatch. BloodTex lacks \\fmtname and "
        "\\fmtversion, so \\FORMAT logs 'Format: <arg>' without version checking."
    ),
    "pdf_reproducibility_hooks": (
        "Upstream l3build hooks (\\pdfcompresslevel, \\pdfinfo, \\pdfmapfile, "
        "\\pdfinfoomitdate, \\pdfsuppressptexinfo, \\pdftrailerid, "
        "\\AddToHook{enddocument/info}, \\LaTeXReleaseInfo, "
        "l_iow_line_count_int) are omitted from this portable shim."
    ),
    "detokenize_under_ExplSyntaxOn": (
        "BloodTex's \\detokenize returns raw source text rather than "
        "re-serializing tokenized catcodes, so '~' (catcode 10 under "
        "\\ExplSyntaxOn) appears as '~' in BloodTex TEST headers instead of "
        "a space as in pdfLaTeX."
    ),
    "per_file_custom_asserts": (
        "Test-local helpers such as \\AssertMathStyle, \\AssertIntEqual, and "
        "\\AssertDimEqual are defined inside individual upstream .lvt files, "
        "not in regression-test.tex, so they are intentionally absent here."
    ),
}

SHIM = r"""% BloodTex custom compatibility shim; not upstream regression-test.tex.
% This file is a modified replacement used only in isolated test workspaces.
\def\REGRESSIONTESTFILEDATE{2026-12-01}
\def\STARTMESSAGE{This is a generated file for the l3build validation system.}
\edef\btSavedAtCatcode{\catcode64=\the\catcode64\relax}
\catcode`\@=11 %
%
% Engine-level setup guarded for pdfLaTeX / e-TeX compatibility.
\ifdefined\interactionmode
  \ifnum\interactionmode>1 \scrollmode\fi
\fi
\ifdefined\newlinechar
  \newlinechar=`\^^J %
\fi
\ifdefined\errorcontextlines
  \errorcontextlines=-1 %
\fi
\ifdefined\showboxbreadth
  \showboxbreadth=\maxdimen
  \showboxdepth=\maxdimen
\fi
%
% Core logging macros. BloodTex supports \typeout (not \immediate\write128).
\long\def\LONGTYPEOUT#1{%
  \begingroup
    \long\def\TYPE##1{##1}%
    \def\NEWLINE{^^J}%
    \typeout{#1}%
  \endgroup
}
\let\TYPE\LONGTYPEOUT
\def\NEWLINE{\typeout{}}
\def\SEPARATOR{%
  \typeout{============================================================}%
}
%
% Exact Python runner boundary markers required by tests/verify_latex2e.py.
\def\START{\typeout{START-TEST-LOG}}
\def\OMIT{\typeout{OMIT-TEST-LOG}}
\def\TIMO{\typeout{TIMO-TEST-LOG}}
\ifdefined\@@end
  \let\btOrigEnd\@@end
\fi
\ifdefined\currentgrouplevel
  \def\END{%
    \ifnum\currentgrouplevel>0 %
      \edef\btBadGroup{\the\currentgrouplevel}%
      \typeout{Bad grouping: \btBadGroup!}%
    \fi
    \ifnum\currentiflevel>1 %
      \edef\btBadIf{\the\numexpr\currentiflevel-1\relax}%
      \typeout{Bad conditionals: \btBadIf!}%
    \fi
    \typeout{END-TEST-LOG}%
    \ifdefined\btOrigEnd
      \expandafter\btOrigEnd\fi
  }
\else
  \def\END{\typeout{END-TEST-LOG}}
\fi
%
% Test structure and boolean/value reporting macros.
% \btColon keeps : separate from \gTESTint when called under \ExplSyntaxOn in BloodTex.
\def\btColon{:}
\newcount\gTESTint
\csname protected\endcsname\long\def\TESTTITLE#1{%
  \global\advance\gTESTint by 1 %
  \SEPARATOR
  \LONGTYPEOUT{TEST\space\the\gTESTint\btColon\space\detokenize{#1}}%
  \SEPARATOR
}
\csname protected\endcsname\long\def\BEGINTEST#1{%
  \TESTTITLE{#1}%
  \begingroup
    \let\TYPE\LONGTYPEOUT
}
\csname protected\endcsname\long\def\ENDTEST{%
  \endgroup
  \SEPARATOR
  \typeout{}%
}
\long\def\TEST#1#2{%
  \BEGINTEST{#1}%
  #2%
  \ENDTEST
}
\long\def\TESTEXP#1#2{%
  \BEGINTEST{#1}%
  \LONGTYPEOUT{#2}%
  \ENDTEST
}
\def\TRUE{\TYPE{TRUE}}
\def\FALSE{\TYPE{FALSE}}
\def\YES{\TYPE{YES}}
\def\NO{\TYPE{NO}}
%
% Assertion macros. Pure ASCII-letter temp names stay safe even if @ is catcode 12.
\csname protected\endcsname\long\def\ASSERT#1#2{%
  \begingroup
    \edef\btAssertA{#1}%
    \edef\btAssertB{#2}%
    \ifx\btAssertA\btAssertB
      \TYPE{PASSED}%
    \else
      \TYPE{FAILED}%
    \fi
  \endgroup
}
\ifdefined\meaning
  \csname protected\endcsname\long\def\ASSERTSTR#1#2{%
    \begingroup
      \edef\btAssertA{#1}%
      \edef\btAssertB{#2}%
      \edef\btAssertA{\meaning\btAssertA}%
      \edef\btAssertB{\meaning\btAssertB}%
      \ifx\btAssertA\btAssertB
        \TYPE{PASSED}%
      \else
        \TYPE{FAILED}%
      \fi
    \endgroup
  }
\else
  \csname protected\endcsname\long\def\ASSERTSTR#1#2{%
    \TYPE{FEATURE UNAVAILABLE: ASSERTSTR (requires meaning primitive)}%
  }
\fi
%
% Box test macros. Helper avoids \ifhmode inside \ifdefined for BloodTex's
% conditional-nesting scanner.
\def\btDefineBoxTests{%
  \csname newbox\endcsname\TESTBOX
  \csname protected\endcsname\long\def\BEGINBOXTEST##1{%
    \BEGINTEST{##1}%
      \setbox\TESTBOX=\hbox\bgroup
        \ignorespaces
  }%
  \csname protected\endcsname\long\def\ENDBOXTEST{%
        \ifhmode\unskip\fi
      \egroup
      \SHOWBOX{\TESTBOX}%
    \ENDTEST
  }%
  \long\def\SHOWBOX##1{%
    \begingroup
      \long\def\btUse####1{####1}%
      \showboxbreadth=\maxdimen
      \showboxdepth=\maxdimen
      \tracingonline=0 %
      \errorcontextlines=-1 %
      \showbox\btUse{##1}%
    \endgroup
  }%
}
\ifdefined\showbox
  \btDefineBoxTests
\else
  \csname protected\endcsname\long\def\BEGINBOXTEST#1{%
    \BEGINTEST{#1}%
    \TYPE{FEATURE UNAVAILABLE: BEGINBOXTEST (requires box primitives)}%
  }
  \csname protected\endcsname\long\def\ENDBOXTEST{%
    \ENDTEST
  }
  \long\def\SHOWBOX#1{%
    \TYPE{FEATURE UNAVAILABLE: SHOWBOX (requires showbox primitive)}%
  }
\fi
%
% Output tracing helper.
\ifdefined\tracingoutput
  \def\loggingoutput{%
    \tracingoutput=1 %
    \showboxbreadth=\maxdimen
    \showboxdepth=\maxdimen
  }
\else
  \def\loggingoutput{%
    \TYPE{FEATURE UNAVAILABLE: loggingoutput (requires tracingoutput primitive)}%
  }
\fi
%
% File inspection helper. Uses \csname IfFileExists\endcsname so BloodTex's
% include pre-pass does not parse #1 as a literal file name.
\ifdefined\everyeof
  \begingroup
  \catcode`\^^M\active
  \gdef\SHOWFILE#1{%
    \TYPE{-------- #1 (start) ---------}%
    \csname IfFileExists\endcsname{#1}%
      {\begingroup
         \catcode`\^^M\active
         \edef^^M{[nl]^^J}%
         \everyeof{\noexpand}%
         \obeyspaces
         \@sanitize
         \TYPE{^^J\@@input #1 }%
       \endgroup}%
      {\TYPE{Not found}}%
    \TYPE{-------- #1 (end) -----------}%
  }%
  \endgroup
\else
  \long\def\SHOWFILE#1{%
    \TYPE{-------- #1 (start) ---------}%
    \TYPE{FEATURE UNAVAILABLE: SHOWFILE (\detokenize{#1}) (requires everyeof and raw file input)}%
    \TYPE{-------- #1 (end) -----------}%
  }
\fi
%
% PDF tag dumping requires l3build's external Lua extractor.
\long\def\SHOWPDFTAGS{%
  \BEGINTEST{Show PDF Tags}%
  \TYPE{FEATURE UNAVAILABLE: SHOWPDFTAGS}%
  \ENDTEST
}
%
% Common regression-test.cfg compatibility macros (verify_latex2e.py stages
% an empty regression-test.cfg).
\def\btOptClass[#1]#2{%
  \TYPE{Main Class: #2}%
  \TYPE{\space\space\space\space Options: #1}%
}
\def\btPlainClass#1{%
  \TYPE{Main Class: #1}%
}
\def\btOptPackage[#1]#2{%
  \TYPE{Package: #2}%
  \TYPE{\space\space\space\space Options: #1}%
}
\def\btPlainPackage#1{%
  \TYPE{Package: #1}%
}
\ifdefined\@ifnextchar
  \def\CLASS{\@ifnextchar[\btOptClass\btPlainClass}
  \def\PACKAGE{\@ifnextchar[\btOptPackage\btPlainPackage}
\else
  \let\CLASS\btPlainClass
  \let\PACKAGE\btPlainPackage
\fi
\long\def\AUTHOR#1{\LONGTYPEOUT{Author: #1}}
\long\def\ADDRESS#1{\TYPE{Address: #1}}
\ifdefined\fmtname
  \edef\btExpectedFormat{\fmtname<\fmtversion>}
  \def\FORMAT#1{%
    \LONGTYPEOUT{Format: #1}%
    \def\btDeclaredFormat{#1}%
    \ifx\btDeclaredFormat\btExpectedFormat
    \else
      \OMIT
      \TYPE{WARNING: Declared format #1, actual format \btExpectedFormat}%
      \TIMO
    \fi
  }
\else
  \def\FORMAT#1{\LONGTYPEOUT{Format: #1}}
\fi
\def\STYLE#1{\TYPE{Main Style: #1}}
\def\STYLEOPTIONS#1{\TYPE{Style Options: #1}}
\def\FONTSELECTION#1{%
  \OMIT
  \TYPE{WARNING: FONTSELECTION obsolete; LaTeX2e always uses NFSS2}%
  \TIMO
  \TYPE{Font Selection: #1}%
}
\btSavedAtCatcode
"""
