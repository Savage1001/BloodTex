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
