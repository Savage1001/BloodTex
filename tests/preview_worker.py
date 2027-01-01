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
