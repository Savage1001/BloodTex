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
    assert 'mbh=59 mbm=1' in m_profs[1], m_profs[1]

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
