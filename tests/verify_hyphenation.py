"""Compare BloodTex breakpoints and narrow paragraphs with local TeX patterns."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


SAMPLES = {
    "english": (2, 3, """
        hyphenation algorithm document paragraph implementation jurisprudence retribution
        distribution mammal programmer probability through mathematics profile office difficult
        astronomy asynchronous typographic extraordinary programming compilation primitive
        multiplicative notation illustration characterize representation introduction
        internationalization antidisestablishmentarianism supercalifragilisticexpialidocious
        geometry alignment mathematics statistical intercontinental alignment determination
        associate associates declination obligatory philanthropic present presents project
        projects reciprocity recognizance reformation retribution table TeX Computer
        Computerization institutionalization phenomenology instrumentation definition
        consistently configurable optimization academic analysis grammar machines debug
        triangular enumeration abbreviations engineer architecture articulation
        punctuation compatibility discretionary weakness trigonometry generation
        competition perpendicular temperature demonstration delicious extraordinary
    """),
    "ukenglish": (2, 3, """
        aluminium organisation labour civilisation recognisable internationalisation
        behaviour colour favourite travelled programme literature hyphenation encyclopaedia
    """),
    "ngerman": (2, 2, """
        Donaudampfschifffahrt Bundesverfassungsgericht Abenteuer Wissenschaft
        Geschwindigkeit Entwicklung Forschungsprojekt Computerprogramm Bibliothek
        Eisenbahnfahrplan Sonnenuntergang Besonderheiten Geschwindigkeitstest Überraschung Häuser Mathematikvorlesung
    """),
    "german": (2, 2, """
        Silbentrennung Schiffahrt Geburtstag Hausaufgaben Arbeitszimmer Darstellung
        Beispielschule Sprache Schifffahrt Backen Zucker Besserung
    """),
    "french": (2, 2, """
        extraordinaire information constitution internationale extraordinaire
        ordinateur gouvernement programmation alphabet universelle distinction éducation révolutionnaire hyphénation
    """),
    "spanish": (2, 2, """
        computadora programa universidad internacional extraordinario electricidad
        tratamiento desarrollo conocimiento escuela ventana idioma palabra revolución corazón español
    """),
    "portuguese": (2, 3, """
        equipamento computador universidade brasileira trabalho desenvolvimento biblioteca
        ferroviário tecnologia instrumento personagem
    """),
    "italian": (2, 2, """
        italiano internazionale universale programmazione eccezionale istruzione
        informazione elaborazione matematica documento linguaggio macchina
    """),
    "dutch": (2, 2, """
        Nederlands ziekenhuis boekhandel regenboog onderwijs wetenschap computerprogramma
        aansprakelijkheid universiteit schaatswedstrijd zonderling taalgebruik
    """),
    "finnish": (2, 2, """
        tietokone suomalainen yliopisto ohjelmointi tutkimus matematiikka
        tietojenkäsittely kirjallisuus tapahtuma ongelma
    """),
    "swedish": (1, 2, """
        svenska vetenskap högtalare skola telefon programvara forskning utbildning universitet
        morgontidning datorprogram matematik
    """),
    "danish": (2, 2, """
        Danmark bibliotek dokument almindelig arbejde universitet
        medarbejder udvikling oplysninger automatisk
    """),
    "polish": (2, 2, """
        programowanie komputer dokumentacja matematyka astronomia
        informacja naukowy samochodem przygotowanie społeczeństwo
    """),
}


def documents(english_only):
    pairs = []
    blood, ref = [], []
    for name, (left, right, text) in SAMPLES.items():
        if english_only and name != "english":
            continue
        words = list(dict.fromkeys(text.split()))
        pairs.extend((name, word) for word in words)
        blood.append(r"\selectlanguage{" + name + "}")
        # The LaTeX format already has the language tables. Select the
        # numbered language directly to avoid a dependency on Babel modules.
        ref.append(r"\language=\l@" + name + r"\relax")
        ref.append(rf"\lefthyphenmin={left}\righthyphenmin={right}\relax")
        for word in words:
            for target in [ref, blood]:
                target.append(r"\showhyphens{" + word + "}")
    for target in [ref, blood]:
        if target is ref:
            target.append(r"\language=\l@english\lefthyphenmin=2\righthyphenmin=3\relax")
        else:
            target.append(r"\selectlanguage{english}")
        target.extend([r"\hyphenation{imple-menta-tion hyphenation}", r"\showhyphens{implementation}",
                       r"\showhyphens{hyphenation}", r"\showhyphens{algorithm}",
                       r"\lefthyphenmin=4\righthyphenmin=4", r"\showhyphens{distribution}"])
    pairs.extend(("overrides", word) for word in ["implementation", "hyphenation", "algorithm", "distribution"])
    preamble = r"\documentclass{article}" + "\n" + r"\begin{document}" + "\n"
    end = "\n" + r"Check.\end{document}"
    return pairs, preamble + "\n".join(blood) + end, preamble + "\\makeatletter\n" + "\n".join(ref) + end


def breakpoints(args, root):
    pairs, source, expected = documents(args.english_only)
    # Unicode engines use the same hyph-utf8 masters as BloodTex. Some
    # 8-bit formats still load historical dictionaries for German.
    engine = args.pdflatex if args.english_only else args.xelatex
    ref = compile_tex(engine, root / "reference", expected, reference=True)
    doc = compile_tex(args.bloodtex, root / "blood", source)
    log = ref.with_suffix(".log").read_text(encoding="utf-8", errors="replace")
    oracle = re.findall(r"^(?:\[\]\s*)?\\(?:OT1|TU)/\S+ ([\w-]+)\s*$", log, re.M)
    ours = [s.strip() for s in doc.with_suffix(".log").read_text(encoding="utf-8").splitlines()
            if re.fullmatch(r"[\w-]+", s.strip())]
    if len(ours) != len(pairs) or len(oracle) != len(pairs):
        raise ValueError(f"expected {len(pairs)} lines, BloodTex {len(ours)}, reference {len(oracle)}")
    errors = []
    for (name, word), a, b in zip(pairs, ours, oracle):
        if a != b or a.replace("-", "") != word:
            errors.append(f"{name} {word} {a} vs {b}")
    return {"name": "patterns", "count": len(pairs), "issues": errors}



def paragraphs():
    for size in (10, 11, 12):
        yield size, 60, "hyphenation algorithm document paragraph implementation."
    for width, text in [
        (38, r"abcdef\-ghijkl"), (43, r"abcdef\-ghijkl."),
        (30, "abcdefghij"), (60, "implementation"),
        (36, r"imple\-mentation"), (50, r"imple\-mentation"),
        (36, "hyphenation"), (40, "the hyphenation"), (55, "one Internationalization"),
        (44, "one-sentence"), (36, "one~two three"),
        (42, r"Hinterba\discretionary{k-}{k}{ck}en"),
        (75, r"Hinterba\discretionary{k-}{k}{ck}en"),
        (33, r"abc\allowbreak defghijk"),
        (35, r"short\discretionary{+}{!}{xy}word"),
        (70, r"short\discretionary{+}{!}{xy}word"),
    ]:
        yield 10, width, text


def read_lines(doc):
    with mu.open(doc) as pdf:
        if len(pdf) != 1:
            raise ValueError(f"expected one page in {doc}")
        return [s.strip() for s in pdf[0].get_text().splitlines() if s.strip() and s.strip() != "1"]


def run(args, root):
    results = [breakpoints(args, root / "patterns")]
    for n, (size, width, text) in enumerate(paragraphs()):
        source = (rf"\documentclass[{size}pt]{{article}}\begin{{document}}\begin{{minipage}}{{{width}pt}}"
                  + text + r"\end{minipage}\end{document}")
        folder = root / f"narrow-{n}"
        doc = compile_tex(args.bloodtex, folder / "blood", source)
        ref = compile_tex(args.pdflatex, folder / "reference", source, reference=True)
        a, b = read_lines(doc), read_lines(ref)
        errors = [] if a == b and b else [f"{text} {a} vs {b}"]
        results.append({"name": folder.name, "count": 1, "issues": errors})
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    failed, count = 0, 0
    for result in results:
        failed += len(result["issues"])
        count += result["count"]
        for line in result["issues"]:
            print(result["name"], line)
    print(f"Hyphenation passed={count - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--xelatex", default=shutil.which("xelatex"))
    parser.add_argument("--english-only", action="store_true",
                        help="Use only the built-in dictionary and pdfLaTeX")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep generated comparisons in a new directory")
    args = parser.parse_args()
    require_engines(parser, args)
    if not args.english_only and not (args.xelatex and shutil.which(args.xelatex)):
        parser.error("install XeLaTeX or use --english-only")
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-hyphens-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())

