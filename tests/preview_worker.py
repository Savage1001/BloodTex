from pathlib import Path
import os, subprocess, tempfile
import sys
exe=Path(sys.argv[1]).resolve()
env=dict(os.environ, REFRACT_PDF_STDOUT="1", REFRACT_PREVIEW_WORKER="1", REFRACT_IMMUTABLE_INPUTS="0")
with tempfile.TemporaryDirectory() as tmp:
    work=Path(tmp)
    included=work/"chapter.tex"
    p=subprocess.Popen([exe,"missing-root.tex","-o","preview.pdf","-synctex=0"],cwd=work,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        for number in (1,2):
            phrase=f"Unchanged input file version {number}."
            included.write_text(phrase,encoding="ascii")
            description=f"Memory preview revision {number}."
            source=f"\\documentclass{{article}}\n\\begin{{document}}\n{description}\n\\input{{chapter.tex}}\n\\end{{document}}\n".encode("ascii")
            p.stdin.write(f"{len(source):08d}".encode("ascii")+source)
            p.stdin.flush()
            size=int(p.stdout.readline())
            pdf=p.stdout.read(size)
            text=subprocess.check_output(["pdftotext","-","-"],input=pdf)
            assert description.encode("ascii") in text and phrase.encode("ascii") in text
            assert list(work.iterdir()) == [included]
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None: p.kill()
print("Two PDFs from a single process, source streamed via stdin, saved dependency re-read, no preview files written.")

# Immutable snapshots still need to handle reordered, inserted and removed inputs.
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    for name in ('Alpha', 'Beta', 'Gamma'):
        (work / (name + '.tex')).write_text(name + ' chapter.', encoding='ascii')
    env['REFRACT_IMMUTABLE_INPUTS'] = '1'
    p = subprocess.Popen([exe, 'main.tex', '-synctex=0', '-o', 'main.pdf'],
                         cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for names in [('Alpha', 'Beta'), ('Alpha', 'Beta'), ('Gamma', 'Alpha'), ('Beta',)]:
            body = ' '.join('\\input{' + name + '}' for name in names)
            source = ('\\documentclass{article}\n\\begin{document}\n' + body + '\n\\end{document}\n').encode()
            p.stdin.write(f'{len(source):08d}'.encode() + source)
            p.stdin.flush()
            pdf = p.stdout.read(int(p.stdout.readline()))
            text = subprocess.check_output(['pdftotext', '-', '-'], input=pdf).decode()
            assert ' '.join(name + ' chapter.' for name in names) in ' '.join(text.split()), text
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()

# Persistent CM font cache must preserve byte-identical PDFs when toggling Greek math
# (per-document greek flag on cached fonts) and when BLOODTEX_CM_FONT_DIR is set.
def _send_and_read(proc, source: bytes) -> bytes:
    proc.stdin.write(f'{len(source):08d}'.encode('ascii') + source)
    proc.stdin.flush()
    size = int(proc.stdout.readline())
    return proc.stdout.read(size)

def _compile_sequence(work: Path, extra_env: dict, sources: list[bytes]) -> list[bytes]:
    run_env = dict(os.environ, REFRACT_PDF_STDOUT='1', REFRACT_PREVIEW_WORKER='1', REFRACT_IMMUTABLE_INPUTS='1')
    run_env.update(extra_env)
    proc = subprocess.Popen([exe, 'main.tex', '-synctex=0', '-o', 'main.pdf'],
                            cwd=work, env=run_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        out = [_send_and_read(proc, src) for src in sources]
        proc.stdin.close()
        assert proc.wait(timeout=5) == 0
        return out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    with_greek = b'\\documentclass{article}\n\\begin{document}\nGreek $\\Gamma + \\Delta = 1$.\n\\end{document}\n'
    without_greek = b'\\documentclass{article}\n\\begin{document}\nPlain $x + y = 1$.\n\\end{document}\n'
    fresh_greek = _compile_sequence(work, {}, [with_greek])[0]
    fresh_plain = _compile_sequence(work, {}, [without_greek])[0]
    cached_seq = _compile_sequence(work, {}, [with_greek, without_greek, with_greek])
    assert cached_seq[0] == fresh_greek
    assert cached_seq[1] == fresh_plain
    assert cached_seq[2] == fresh_greek
    empty_override = work / 'empty-cm'
    empty_override.mkdir()
    override_seq = _compile_sequence(work, {'BLOODTEX_CM_FONT_DIR': str(empty_override)}, [with_greek, without_greek])
    assert override_seq[0] == fresh_greek
    assert override_seq[1] == fresh_plain
print("Greek math toggle and BLOODTEX_CM_FONT_DIR override produce byte-identical PDFs.")

# Cross-frame word_cache, MathAst cache, and MathBox cache must produce byte-identical PDFs
# across hyphenation changes, single-equation edits, macro/font switches, and cache eviction.
def _compile_with_profiles(work: Path, extra_env: dict, sources: list[bytes]) -> tuple[list[bytes], list[str]]:
    run_env = dict(
        os.environ,
        REFRACT_PDF_STDOUT='1',
        REFRACT_PREVIEW_WORKER='1',
        REFRACT_IMMUTABLE_INPUTS='1',
        REFRACT_PDF_DELTA='0',
        BLOODTEX_PROFILE='1',
    )
    run_env.update(extra_env)
    proc = subprocess.Popen(
        [exe, 'main.tex', '-synctex=0', '-o', 'main.pdf'],
        cwd=work, env=run_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        pdfs = []
        profs = []
        for src in sources:
            pdfs.append(_send_and_read(proc, src))
            profs.append(proc.stderr.readline().decode('utf-8', errors='replace').strip())
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
        return pdfs, profs
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    # 1. Hyphenation settings change (\hyphenation{...}, \lefthyphenmin, language switch)
    base_prose = (
        '\\documentclass{article}\n\\begin{document}\n'
        'Comprehensive algorithmic investigations demonstrate remarkable performance characteristics '
        'for documentation and notation across extraordinary computational configurations.\n'
        '\\end{document}\n'
    ).encode('ascii')
    custom_hyph = (
        '\\documentclass{article}\n\\hyphenation{no-ta-tion algo-rith-mic}\n\\begin{document}\n'
        'Comprehensive algorithmic investigations demonstrate remarkable performance characteristics '
        'for documentation and notation across extraordinary computational configurations.\n'
        '\\end{document}\n'
    ).encode('ascii')
    min_hyph = (
        '\\documentclass{article}\n\\lefthyphenmin=5\n\\righthyphenmin=5\n\\begin{document}\n'
        'Comprehensive algorithmic investigations demonstrate remarkable performance characteristics '
        'for documentation and notation across extraordinary computational configurations.\n'
        '\\end{document}\n'
    ).encode('ascii')
    lang_hyph = (
        '\\documentclass{article}\n\\usepackage[nohyphenation]{babel}\n\\begin{document}\n'
        'Comprehensive algorithmic investigations demonstrate remarkable performance characteristics '
        'for documentation and notation across extraordinary computational configurations.\n'
        '\\end{document}\n'
    ).encode('ascii')
    hyph_docs = [base_prose, custom_hyph, min_hyph, lang_hyph]
    fresh_hyph = [_compile_sequence(work, {}, [d])[0] for d in hyph_docs]
    cached_hyph, hyph_profs = _compile_with_profiles(work, {}, [*hyph_docs, base_prose])
    for idx, d in enumerate(hyph_docs):
        assert cached_hyph[idx] == fresh_hyph[idx], f'hyphenation mismatch at index {idx}'
    assert cached_hyph[-1] == fresh_hyph[0], 'hyphenation mismatch after returning to defaults'

    # 2. Editing 1 of 60 equations in math_60eq (verifies cache hits + byte-identical PDF)
    def _math60(val: int) -> bytes:
        lines = ['\\documentclass[11pt]{article}', '\\usepackage{amsmath}', '\\begin{document}']
        for i in range(1, 60):
            lines.append(
                f'\\noindent Eq {i}: $f_{{{i}}}(x) = \\frac{{x^2 + {i}}}{{\\sqrt{{x + 1}}}} + '
                f'\\sum_{{k=1}}^{{n}} \\alpha_k \\beta_{{{i}}}$.\\par'
            )
        lines.append(f'\\[ g(x) = \\frac{{x^2 + {val}}}{{\\sqrt{{x + 1}}}} + \\int_0^\\infty e^{{-t^2}}\\,dt \\]')
        lines.append('\\end{document}\n')
        return '\n'.join(lines).encode('ascii')

    m1, m2 = _math60(101), _math60(202)
    fresh_m1 = _compile_sequence(work, {}, [m1])[0]
    fresh_m2 = _compile_sequence(work, {}, [m2])[0]
    cached_m, m_profs = _compile_with_profiles(work, {}, [m1, m2, m1])
    assert cached_m[0] == fresh_m1
    assert cached_m[1] == fresh_m2
    assert cached_m[2] == fresh_m1
    assert 'mah=59 mam=1' in m_profs[1], m_profs[1]
    assert 'mbh=0 mbm=1' in m_profs[1], m_profs[1]
    assert 'ps=1/' in m_profs[1] and 'ps=1/0' not in m_profs[1], m_profs[1]

    # 3. Changing math macros (\newcommand / \renewcommand) and times/mathptmx/fontspec across frames
    macro_v1 = (
        '\\documentclass{article}\n\\newcommand{\\myop}{\\alpha}\n'
        '\\begin{document}\nFormula $f(x) = \\myop + x^2$.\n\\end{document}\n'
    ).encode('ascii')
    macro_v2 = (
        '\\documentclass{article}\n\\newcommand{\\myop}{\\beta}\n'
        '\\begin{document}\nFormula $f(x) = \\myop + x^2$.\n\\end{document}\n'
    ).encode('ascii')
    macro_redef = (
        '\\documentclass{article}\n\\newcommand{\\myop}{\\alpha}\n'
        '\\renewcommand{\\myop}{\\gamma}\n'
        '\\begin{document}\nFormula $f(x) = \\myop + x^2$.\n\\end{document}\n'
    ).encode('ascii')
    times_v = (
        '\\documentclass{article}\n\\usepackage{times}\n'
        '\\begin{document}\nFormula $f(x) = \\alpha + x^2$.\n\\end{document}\n'
    ).encode('ascii')
    mathptmx_v = (
        '\\documentclass{article}\n\\usepackage{mathptmx}\n'
        '\\begin{document}\nFormula $f(x) = \\alpha + x^2$.\n\\end{document}\n'
    ).encode('ascii')
    macro_docs = [macro_v1, macro_v2, macro_redef, times_v, mathptmx_v]
    fresh_macro = [_compile_sequence(work, {}, [d])[0] for d in macro_docs]
    cached_macro, _ = _compile_with_profiles(work, {}, [*macro_docs, macro_v1])
    for idx in range(len(macro_docs)):
        assert cached_macro[idx] == fresh_macro[idx], f'macro/times mismatch at index {idx}'
    assert cached_macro[-1] == fresh_macro[0]

    # 4. Cache eviction / size-bound check (>1021 distinct equations + oversized >1024-byte formula)
    evict_a = ('\\documentclass{article}\n\\begin{document}\n' + ' '.join(f'$a_{{{i}}}=1$' for i in range(600)) + '\n\\end{document}\n').encode('ascii')
    evict_b = ('\\documentclass{article}\n\\begin{document}\n' + ' '.join(f'$b_{{{i}}}=2$' for i in range(600)) + '\n\\end{document}\n').encode('ascii')
    huge_terms = ' + '.join(f'x_{{{i}}}' for i in range(220))
    assert len(huge_terms) > 1024
    huge_eq = f'\\documentclass{{article}}\n\\begin{{document}}\n${huge_terms}$\n\\end{{document}}\n'.encode('ascii')
    evict_docs = [evict_a, evict_b, huge_eq]
    fresh_evict = [_compile_sequence(work, {}, [d])[0] for d in evict_docs]
    cached_evict, _ = _compile_with_profiles(work, {}, [*evict_docs, evict_a, huge_eq])
    assert cached_evict[0] == fresh_evict[0]
    assert cached_evict[1] == fresh_evict[1]
    assert cached_evict[2] == fresh_evict[2]
    assert cached_evict[3] == fresh_evict[0]
    assert cached_evict[4] == fresh_evict[2]

    # 5. Table cell word_cache/math_box_cache reuse produces byte-identical PDFs
    tab_v1 = (
        '\\documentclass{article}\n\\begin{document}\n'
        '\\begin{tabular}{ll}\nAlgorithmic & $x^2 + 1$ \\\\\nRepresentation & $\\alpha + \\beta$ \\\\\n\\end{tabular}\n'
        'Revision one.\n\\end{document}\n'
    ).encode('ascii')
    tab_v2 = (
        '\\documentclass{article}\n\\begin{document}\n'
        '\\begin{tabular}{ll}\nAlgorithmic & $x^2 + 1$ \\\\\nRepresentation & $\\alpha + \\beta$ \\\\\n\\end{tabular}\n'
        'Revision two.\n\\end{document}\n'
    ).encode('ascii')
    fresh_t1 = _compile_sequence(work, {}, [tab_v1])[0]
    fresh_t2 = _compile_sequence(work, {}, [tab_v2])[0]
    cached_t, _ = _compile_with_profiles(work, {}, [tab_v1, tab_v2, tab_v1])
    assert cached_t[0] == fresh_t1
    assert cached_t[1] == fresh_t2
    assert cached_t[2] == fresh_t1
print("Hyphenation, math_60eq, macro/times, cache eviction, and table cache tests produce byte-identical PDFs.")

# Prefix block-snapshot reuse must produce byte-identical PDFs across edits at end,
# middle, and line 1, reflow (line/page add/remove), structural/global switches,
# open environments, and footnotes.
def _assert_seq_parity(work: Path, label: str, sources: list[bytes], expect_hit_indices=(), expect_bail_indices=(), extra_env=None):
    fresh = [_compile_sequence(work, extra_env or {}, [s])[0] for s in sources]
    cached, profs = _compile_with_profiles(work, extra_env or {}, sources)
    for idx, (f_pdf, c_pdf) in enumerate(zip(fresh, cached)):
        assert c_pdf == f_pdf, f'{label}: byte mismatch at index {idx} (prof={profs[idx]})'
    for idx in expect_hit_indices:
        assert ' ps=1/' in profs[idx] and ' ps=1/0' not in profs[idx], f'{label}: expected snapshot hit at {idx}, got {profs[idx]}'
    for idx in expect_bail_indices:
        assert ' ps=0/0' in profs[idx], f'{label}: expected snapshot bail at {idx}, got {profs[idx]}'
    return profs

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    # large_150s: 80%, 50%, line 1, section rename, add/remove lines & page reflow
    def _large150(edits=None, extra_tail=""):
        edits = edits or {}
        parts = ['\\documentclass[11pt]{article}', '\\begin{document}']
        for i in range(1, 151):
            sec = edits.get(('sec', i), f'Section {i}: Performance Analysis')
            body = edits.get(('body', i),
                f'Paragraph {i} examines algorithmic efficiency, memory locality, and deterministic '
                f'typesetting behavior across multi-page technical manuscripts for revision {i}.')
            parts.append(f'\\section{{{sec}}}')
            parts.append(body)
            parts.append('')
        if extra_tail:
            parts.append(extra_tail)
        parts.append('\\end{document}\n')
        return '\n'.join(parts).encode('ascii')

    l_base = _large150()
    l_end = _large150({('body', 120): 'Edited paragraph 120 with updated phrasing and extra words to shift lines.'})
    l_mid = _large150({('body', 75): 'Edited paragraph 75 right in the middle of the manuscript.'})
    l_start = _large150({('body', 1): 'Edited paragraph 1 on the first page must bail cleanly.'})
    l_sec = _large150({('sec', 120): 'Section 120: Renamed Heading'})
    l_reflow_grow = _large150(extra_tail='\n\n'.join(f'Extra reflow paragraph {k} forcing new page output.' for k in range(25)))
    l_reflow_shrink = _large150({('body', 120): 'Short.'})
    _assert_seq_parity(
        work, 'large_150s',
        [l_base, l_end, l_mid, l_sec, l_reflow_grow, l_reflow_shrink, l_start, l_base],
        expect_hit_indices=(1, 2, 3, 4, 5),
        expect_bail_indices=(0, 6, 7),
    )

    # math_60eq: 80%, 50%, line 1
    def _math60_full(edits=None):
        edits = edits or {}
        parts = ['\\documentclass[11pt]{article}', '\\usepackage{amsmath}', '\\begin{document}']
        for i in range(1, 61):
            val = edits.get(i, i)
            parts.append(f'\\noindent Eq {i}: $f_{{{i}}}(x) = \\frac{{x^2 + {val}}}{{\\sqrt{{x + 1}}}} + \\sum_{{k=1}}^{{n}} \\alpha_k \\beta_{{{i}}}$.\\par')
            parts.append(f'\\[ g_{{{i}}}(x) = \\frac{{x^2 + {val}}}{{\\sqrt{{x + 1}}}} + \\int_0^\\infty e^{{-t^2}}\\,dt \\]')
            parts.append('')
        parts.append('\\end{document}\n')
        return '\n'.join(parts).encode('ascii')

    _assert_seq_parity(
        work, 'math_60eq',
        [_math60_full(), _math60_full({48: 999}), _math60_full({30: 888}), _math60_full({1: 777}), _math60_full()],
        expect_hit_indices=(1, 2),
        expect_bail_indices=(0, 3, 4),
    )

    # tables_25: 80%, 50%, line 1
    def _tables25(edits=None):
        edits = edits or {}
        parts = ['\\documentclass[11pt]{article}', '\\begin{document}']
        for i in range(1, 26):
            val = edits.get(i, f'ColA {i}')
            parts.append(f'\\section{{Table Section {i}}}')
            rows = [f'Row {r} & {val}-{r} & {i*r} & $x_{{{r}}}^{{2}} + {i}$ \\\\' for r in range(1, 9)]
            parts.append('\\begin{tabular}{llrr}\n\\hline\n' + '\n'.join(rows) + '\n\\hline\n\\end{tabular}')
            parts.append('')
        parts.append('\\end{document}\n')
        return '\n'.join(parts).encode('ascii')

    _assert_seq_parity(
        work, 'tables_25',
        [_tables25(), _tables25({20: 'EditedA'}), _tables25({13: 'MiddleA'}), _tables25({1: 'StartA'}), _tables25()],
        expect_hit_indices=(1, 2),
        expect_bail_indices=(0, 3, 4),
    )

    # Labels, refs, macros, preamble, twocolumn, twoside, geometry, open envs, footnotes
    def _make_ref_doc(sec_title="Alpha", ref_target="sec:one", macro="one", doc_opts="11pt", extra_pkg="", body_extra="", use_newgeo=False, use_fn=False, open_item=False, open_table=False):
        geo = '\\newgeometry{margin=2cm}\n' if use_newgeo else ''
        fn = 'Note here\\footnote{Footnote text one.}.\n\n' if use_fn else ''
        item = '\\begin{itemize}\n\\item First item\n\\item Second item edited\n\\end{itemize}\n\n' if open_item else ''
        tab = '\\begin{table}[h]\n\\begin{tabular}{ll}\nA & B \\\\\nC & D \\\\\n\\end{tabular}\n\\caption{Tab}\n\\end{table}\n\n' if open_table else ''
        blocks = '\n\n'.join(f'Padding paragraph {k} with enough text to cross snapshot boundaries cleanly.' for k in range(1, 16))
        return (
            f'\\documentclass[{doc_opts}]{{article}}\n{extra_pkg}\\newcommand{{\\myword}}{{{macro}}}\n'
            f'\\begin{{document}}\n\\section{{{sec_title}}}\\label{{sec:one}}\nSee Section~\\ref{{{ref_target}}} and \\myword.\n\n'
            f'{blocks}\n\n{geo}{fn}{item}{tab}\\section{{Tail}}\\label{{sec:two}}\nTail text {body_extra} referring to \\ref{{sec:one}} and \\ref{{sec:two}}.\n'
            f'\\end{{document}}\n'
        ).encode('ascii')

    _assert_seq_parity(
        work, 'guards_and_switches',
        [
            _make_ref_doc(),
            _make_ref_doc(body_extra='updated'),
            _make_ref_doc(sec_title='Alpha Renamed', body_extra='updated'),
            _make_ref_doc(ref_target='sec:two', body_extra='updated'),
            _make_ref_doc(macro='two', body_extra='updated'),
            _make_ref_doc(doc_opts='12pt', body_extra='updated'),
            _make_ref_doc(doc_opts='11pt,twocolumn', body_extra='updated'),
            _make_ref_doc(doc_opts='11pt,twoside', body_extra='updated'),
            _make_ref_doc(extra_pkg='\\usepackage[margin=1.5in]{geometry}\n', body_extra='updated'),
            _make_ref_doc(extra_pkg='\\usepackage{geometry}\n', use_newgeo=True, body_extra='updated'),
            _make_ref_doc(use_fn=True, body_extra='updated'),
            _make_ref_doc(use_fn=True, body_extra='updated again'),
            _make_ref_doc(open_item=True, body_extra='updated'),
            _make_ref_doc(open_item=True, body_extra='updated twice'),
            _make_ref_doc(open_table=True, body_extra='updated'),
            _make_ref_doc(open_table=True, body_extra='updated thrice'),
            _make_ref_doc(),
        ],
    )
    # Footnote on page 1 followed by edits on page 2 and page 3
    def _multi_page_fn(tail_word="one", fn_word="alpha"):
        p1 = ' '.join(f'Intro sentence {k} with a footnote\\footnote{{Note {fn_word}.}}.' if k == 1 else f'Intro sentence {k} filling page one cleanly.' for k in range(1, 20))
        p2 = '\n\n'.join(f'Page two paragraph {k} describing layout details clearly.' for k in range(1, 25))
        return f'\\documentclass[11pt]{{article}}\n\\begin{{document}}\n{p1}\n\\clearpage\n{p2}\n\nTail {tail_word}.\n\\end{{document}}\n'.encode('ascii')

    _assert_seq_parity(
        work, 'footnotes_multipage',
        [_multi_page_fn('one', 'alpha'), _multi_page_fn('two', 'alpha'), _multi_page_fn('two', 'beta'), _multi_page_fn('three', 'beta')],
    )

    # tikz_15 and images_60 byte-parity across 80%, 50%, and line 1 edits
    def _tikz15(edits=None):
        edits = edits or {}
        parts = ['\\documentclass[11pt]{article}', '\\usepackage{tikz}', '\\begin{document}']
        for i in range(1, 16):
            lbl = edits.get(i, f'Label {i}')
            parts.append(f'\\section{{Diagram {i}}}')
            parts.append(
                '\\begin{tikzpicture}\n'
                f'\\draw[->] (0,0) -- (4,0) node[right] {{x{i}}};\n'
                '\\draw[->] (0,0) -- (0,2) node[above] {y};\n'
                f'\\node at (2,0.3) {{{lbl}}};\n'
                '\\end{tikzpicture}\n'
            )
        parts.append('\\end{document}\n')
        return '\n'.join(parts).encode('ascii')

    _assert_seq_parity(
        work, 'tikz_15',
        [_tikz15(), _tikz15({12: 'Edit 12'}), _tikz15({8: 'Edit 8'}), _tikz15({1: 'Edit 1'}), _tikz15()],
        expect_hit_indices=(1, 2),
        expect_bail_indices=(0, 3, 4),
    )

    # Minimal valid 1x1 RGB PNG (67 bytes) so test has no extra dependency.
    png_1x1 = (
        b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
        b'\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0'
        b'\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82'
    )
    (work / 'px.png').write_bytes(png_1x1)
    def _images60(edits=None):
        edits = edits or {}
        parts = ['\\documentclass[11pt]{article}', '\\usepackage{graphicx}', '\\begin{document}']
        for i in range(1, 61):
            cap = edits.get(i, f'Caption text for image {i} describing output.')
            parts.append(cap)
            parts.append('\\includegraphics[width=2cm]{px.png}')
            parts.append('')
        parts.append('\\end{document}\n')
        return '\n'.join(parts).encode('ascii')

    _assert_seq_parity(
        work, 'images_60',
        [_images60(), _images60({48: 'Edited caption 48.'}), _images60({30: 'Edited caption 30.'}), _images60({1: 'Edited caption 1.'}), _images60()],
        expect_hit_indices=(1, 2),
        expect_bail_indices=(0, 3, 4),
    )
print("Prefix block-snapshot byte-parity tests passed across large_150s, math_60eq, tables_25, tikz_15, images_60, reflow, switches, open envs, and footnotes.")

# Regression tests for v0.0.17 audit fixes:
# 1. UTF-8 multi-byte chars near ls-12 / ls-18 in lp_is_standalone_start (no exit 101 crash)
# 2. Commented / trailing % \maketitle and % \begin{document} (must emit FULL, exact byte-parity)
# 3. PREFIX_SNAP preserving .page/.y (/Dest & /Dests) for \chapter, \part, empty \section{}, longtable \caption
# 4. Missing main.aux -> created main.aux updates \ref{missing:lbl} from ?? to 42
def _send_with_status(proc, source: bytes) -> tuple[str, bytes]:
    proc.stdin.write(f'{len(source):08d}'.encode('ascii') + source)
    proc.stdin.flush()
    header = proc.stdout.readline().decode('ascii').strip()
    if header.startswith('D'):
        return 'DELTA', b''
    return 'FULL', proc.stdout.read(int(header))

def _run_delta_seq(work: Path, sources: list[bytes]) -> list[tuple[str, bytes]]:
    run_env = dict(
        os.environ,
        REFRACT_PDF_STDOUT='1',
        REFRACT_PREVIEW_WORKER='1',
        REFRACT_IMMUTABLE_INPUTS='1',
        REFRACT_PDF_DELTA='1',
    )
    proc = subprocess.Popen(
        [exe, 'main.tex', '-synctex=0', '-o', 'main.pdf'],
        cwd=work, env=run_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        out = [_send_with_status(proc, src) for src in sources]
        proc.stdin.close()
        rc = proc.wait(timeout=10)
        stderr = proc.stderr.read().decode('utf-8', errors='replace')
        assert rc == 0, f'preview worker exited {rc}: {stderr}'
        return out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    # 1. Multi-byte UTF-8 right at ls-12 and ls-18 (previously panicked with exit 101)
    for prefix_a, prefix_b in [
        ('ééééé\\maketitle', 'ééééé\\maketitle'),
        ('% é\\begin{document}', '% é\\begin{document}'),
        ('é\\maketitle', 'é\\maketitle'),
    ]:
        # Place valid \begin{document} first, then a line ending with the multi-byte pattern
        d1 = (
            f'\\documentclass{{article}}\n\\begin{{document}}\n'
            f'{prefix_a}\nHello world\n\nTail.\n\\end{{document}}\n'
        ).encode('utf-8')
        d2 = (
            f'\\documentclass{{article}}\n\\begin{{document}}\n'
            f'{prefix_b}\nHello there\n\nTail.\n\\end{{document}}\n'
        ).encode('utf-8')
        fresh1 = _compile_sequence(work, {}, [d1])[0]
        fresh2 = _compile_sequence(work, {}, [d2])[0]
        out = _run_delta_seq(work, [d1, d2])
        assert out[0] == ('FULL', fresh1)
        assert out[1] == ('FULL', fresh2), f'expected exact FULL parity for {prefix_a!r}, got {out[1][0]}'

    # 2. Commented % \maketitle and % \begin{document} preceding lines must emit FULL with byte-parity
    for comment_line in ['% \\maketitle', '  % \\maketitle', '% \\begin{document}', '  % \\begin{document}', 'text \\maketitle']:
        c1 = (
            f'\\documentclass{{article}}\n\\begin{{document}}\n'
            f'{comment_line}\nAlpha one\n\nTail.\n\\end{{document}}\n'
        ).encode('utf-8')
        c2 = (
            f'\\documentclass{{article}}\n\\begin{{document}}\n'
            f'{comment_line}\nAlpha two\n\nTail.\n\\end{{document}}\n'
        ).encode('utf-8')
        fresh1 = _compile_sequence(work, {}, [c1])[0]
        fresh2 = _compile_sequence(work, {}, [c2])[0]
        out = _run_delta_seq(work, [c1, c2])
        assert out[0] == ('FULL', fresh1)
        assert out[1] == ('FULL', fresh2), f'expected FULL parity for comment line {comment_line!r}, got {out[1][0]}'

    # 3. PREFIX_SNAP must preserve /Dest & /Dests for \part, \chapter, empty \section{}, and longtable \caption
    def _report_doc(tail_word: str) -> bytes:
        pad = '\n\n'.join(f'Filler paragraph {i} with enough prose to cross snapshot spacing easily.' for i in range(1, 14))
        return (
            '\\documentclass{report}\n\\usepackage{hyperref}\n\\usepackage{longtable}\n'
            '\\begin{document}\n'
            '\\part{Part One}\n\\chapter{One}\\label{ch:one}\nIntro text citing Chapter~\\ref{ch:two} (p.~\\pageref{ch:two}) and Table~\\ref{tab:lt}.\n\n'
            '\\part{Part Two}\\label{pt:two}\n'
            '\\chapter{Two}\\label{ch:two}\n'
            '\\section{}\n'
            '\\begin{longtable}{ll}\n\\caption{Long table caption}\\label{tab:lt} \\\\\nA & B \\\\\n\\end{longtable}\n\n'
            f'{pad}\n\nTail {tail_word} referencing \\ref{{ch:two}} on page \\pageref{{ch:two}} and \\ref{{tab:lt}}.\n'
            '\\end{document}\n'
        ).encode('ascii')

    b1, b2 = _report_doc('alpha'), _report_doc('beta')
    _assert_seq_parity(work, 'report_dests_snapshot', [b1, b2, b1], expect_hit_indices=(1,), expect_bail_indices=(0,))

    # 4. Missing main.aux must NOT be cached as permanently missing across preview frames
    aux_doc = (
        '\\documentclass{article}\n\\begin{document}\n'
        'Missing label ref: \\ref{missing:lbl}.\n\\end{document}\n'
    ).encode('ascii')
    aux_path = work / 'main.aux'
    if aux_path.exists():
        aux_path.unlink()
    run_env = dict(os.environ, REFRACT_PDF_STDOUT='1', REFRACT_PREVIEW_WORKER='1', REFRACT_IMMUTABLE_INPUTS='1')
    proc = subprocess.Popen(
        [exe, 'main.tex', '-synctex=0', '-o', 'main.pdf'],
        cwd=work, env=run_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        pdf_missing = _send_and_read(proc, aux_doc)
        text_missing = subprocess.check_output(['pdftotext', '-', '-'], input=pdf_missing).decode()
        assert '??' in text_missing, text_missing
        aux_path.write_text('\\relax\n\\newlabel{missing:lbl}{{42}{1}}\n', encoding='ascii')
        pdf_found = _send_and_read(proc, aux_doc)
        text_found = subprocess.check_output(['pdftotext', '-', '-'], input=pdf_found).decode()
        assert '42' in text_found and '??' not in text_found, text_found
        # With immutable inputs enabled, caching valid aux labels still works on subsequent frames.
        pdf_cached = _send_and_read(proc, aux_doc)
        assert pdf_cached == pdf_found
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
print("v0.0.17 stability regression tests passed (UTF-8 boundary, comment guards, book/longtable destinations, aux retry).")
