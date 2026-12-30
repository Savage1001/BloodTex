[CmdletBinding()]
param(
    [string]$BloodTexPath = '',
    [string]$QpdfPath = '',
    [string]$PythonPath = '',
    [string]$PopplerDir = '',
    [string]$OutputRoot = ''
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$exe = if ($BloodTexPath) { (Resolve-Path -LiteralPath $BloodTexPath).Path } else { Join-Path $repo "bloodtex.exe" }
if ($PopplerDir) { $env:PATH = "$PopplerDir;$env:PATH" }

function Find-VerificationTool([string]$Name, [string]$ExplicitPath, [string]$Fallback) {
    if ($ExplicitPath) { return (Resolve-Path -LiteralPath $ExplicitPath).Path }
    $found = Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    if ($Fallback) {
        $file = Get-ChildItem -Path $Fallback -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($file) { return $file.FullName }
    }
    throw "Missing $Name. Install it on PATH or pass an explicit tool location."
}

$qpdf = Find-VerificationTool 'qpdf.exe' $QpdfPath "$env:LOCALAPPDATA\Programs\QPDF\*\*\bin\qpdf.exe"
$py = Find-VerificationTool 'python.exe' $PythonPath ''
$pdfTextTool = Find-VerificationTool 'pdftotext.exe' '' ''
$pdfInfoTool = Find-VerificationTool 'pdfinfo.exe' '' ''
function Read-PdfText([string]$Path) {
    $out = [System.IO.Path]::GetTempFileName()
    try {
        & $pdfTextTool -enc UTF-8 $Path $out | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Text extraction failed for $Path" }
        [System.IO.File]::ReadAllText($out, [System.Text.Encoding]::UTF8)
    } finally {
        Remove-Item -LiteralPath $out -ErrorAction SilentlyContinue
    }
}
$work = if ($OutputRoot) { [System.IO.Path]::GetFullPath($OutputRoot) } else { Join-Path $repo "out\extended" }
New-Item -ItemType Directory -Force -Path $work | Out-Null
$enc = [System.Text.Encoding]::GetEncoding("iso-8859-1")
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
$utf8Bom = New-Object System.Text.UTF8Encoding $true
$pass = 0
$fail = 0

function Check([string]$name, [bool]$cond, [string]$detail = "") {
    if ($cond) {
        Write-Host "[PASS] $name"
        $script:pass++
    } else {
        Write-Host "[FAIL] $name $detail"
        $script:fail++
    }
}

# 1. Build a 64x48 RGB PNG + JPEG for real XObject embedding tests.
& $py -c @"
import struct, zlib, sys
from pathlib import Path
root = Path(sys.argv[1])
w, h = 64, 48
raw = bytearray()
for y in range(h):
    raw.append(0)
    for x in range(w):
        raw.extend([int(x*255/w), int(y*255/h), 180])
def chunk(t, d):
    return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(bytes(raw))) + chunk(b'IEND', b'')
open(root / 'grad.png', 'wb').write(png)
from PIL import Image
im = Image.frombytes('RGB', (w, h), bytes([b for row in range(h) for b in raw[row*(1+w*3)+1:(row+1)*(1+w*3)]]))
im.save(root / 'grad.jpg', 'JPEG', quality=90)
"@ $work
if ($LASTEXITCODE -ne 0) { throw "Image fixture generation failed." }

# 2. Multi-feature showcase (metadata, TOC GoTo, justification Tw, PNG+JPEG, minipage, align, hyperref).
$showcase = @'
\documentclass[11pt]{article}
\usepackage{amsmath}
\usepackage{amssymb}
\usepackage{graphicx}
\usepackage{hyperref}
\setlength{\parskip}{6pt}
\title{Extended Feature Verification}
\author{Ada Lovelace \and Alan Turing}
\date{December 25, 2026}
\begin{document}
\maketitle
\tableofcontents
\section{Typography and Justification}\label{sec:typo}
This paragraph deliberately contains enough words to wrap cleanly across multiple lines inside the page margins so that PDF word-spacing justification aligns both the left and right edges of interior lines while leaving the final line ragged right.
\section{Images and Minipages}
\noindent
\begin{minipage}[t]{0.45\textwidth}
Left PNG:
\includegraphics[width=100pt]{grad.png}
\end{minipage}\hfill
\begin{minipage}[t]{0.45\textwidth}
Right JPEG:
\includegraphics[width=100pt]{grad.jpg}
\end{minipage}
\section{Mathematics and References}
Inline fraction $\frac{1}{2}$ and $\sqrt{x}$ with $x \in \mathbb{R}$.
\begin{align}
  a &= b + c \label{eq:one} \\
    &= d + e \nonumber \\
  f &= \frac{1}{x} \tag{$\ast$}
\end{align}
See Section~\ref{sec:typo}, Equation~\eqref{eq:one}, \hyperref[sec:target]{Jump to Page 2}, and \href{https://example.org}{Example}.
\clearpage
\section{Target Section}\label{sec:target}
Arrived on page 2.
\end{document}
'@
[System.IO.File]::WriteAllText("$work\ext.tex", $showcase, $utf8NoBom)
& $exe "$work\ext.tex" -o "$work\ext.pdf" | Out-Null
Check "ext compiles exit 0" ($LASTEXITCODE -eq 0)
& $qpdf --check "$work\ext.pdf" | Out-Null
Check "ext passes qpdf --check" ($LASTEXITCODE -eq 0)
$info = (& $pdfInfoTool "$work\ext.pdf") -join "`n"
Check "pdfinfo Title" ($info -match "Title:\s+Extended Feature Verification")
Check "pdfinfo Author" ($info -match "Author:\s+Ada Lovelace, Alan Turing")
Check "pdfinfo Creator" ($info -match "Creator:\s+BloodTex")
# Two pdfLaTeX passes place the equation on sheet 2 and the target on 3.
Check "pdfinfo 3 pages" ($info -match "Pages:\s+3\b")
$raw = [System.IO.File]::ReadAllText("$work\ext.pdf", $enc)
Check "PNG FlateDecode XObject" ($raw -match "/Subtype /Image" -and $raw -match "/Filter /FlateDecode")
Check "JPEG DCTDecode XObject" ($raw -match "/Filter /DCTDecode")
Check "PDF Tw justification emitted" ($raw -match "[0-9]+\.[0-9]{2} Tw")
$links = & $py -c @"
import pymupdf as mu, sys
with mu.open(sys.argv[1]) as doc:
    for page in doc:
        for link in page.get_links():
            if link['kind'] in (mu.LINK_GOTO, mu.LINK_NAMED) and link.get('page', -1) >= 0:
                print(str(page.number + 1) + '->' + str(link['page'] + 1))
"@ "$work\ext.pdf"
Check "GoTo link to page 1" ($links -contains '1->1')
Check "GoTo link to page 2" ($links -contains '1->2')
Check "GoTo links from the contents and text to page 3" ($links -contains '1->3' -and $links -contains '2->3')
Check "External URI link" ($raw -match "/URI \(https://example\.org\)")
$aux = Get-Content "$work\ext.aux" -Raw
Check "aux has eq:one = 1 on page 2" ($aux.Contains('\newlabel{eq:one}{{1}{2}{Mathematics and References}{equation.1}{}}'))
Check "aux has sec:target page 3" ($aux.Contains('\newlabel{sec:target}{{4}{3}{Target Section}{section.4}{}}'))
$txt = Read-PdfText "$work\ext.pdf"
Check "placeholder filename suppressed" (-not ($txt -match "grad\.png|grad\.jpg"))
Check "inline vulgar half rendered" ($txt -match "½")
$log = Get-Content "$work\ext.log" -Raw
Check "log file written with banner" ($log -match "This is BloodTex")

# Also exercise two-sheet navigation including a redundant trailing clearpage.
$twoPage = @'
\documentclass{article}
\usepackage{hyperref}
\begin{document}
\tableofcontents
\section{Opening}
\hyperref[dest]{Go to the conclusion} on page~\pageref{dest}.
\clearpage
\section{Conclusion}\label{dest}
Done.
\clearpage
\end{document}
'@
[System.IO.File]::WriteAllText("$work\two.tex", $twoPage, $utf8NoBom)
& $exe "$work\two.tex" -o "$work\two.pdf" | Out-Null
Check "two-sheet navigation compiles" ($LASTEXITCODE -eq 0)
$twoInfo = (& $pdfInfoTool "$work\two.pdf") -join [Environment]::NewLine
Check "pdfinfo 2 pages" ($twoInfo -match "Pages:\s+2\b")
$twoText = Read-PdfText "$work\two.pdf"
Check "forward pageref selects sheet 2" ($twoText -match "on page 2\.")
$twoAux = Get-Content "$work\two.aux" -Raw
Check "aux selects sheet 2 without a trailing blank" ($twoAux.Contains('\newlabel{dest}{{2}{2}{Conclusion}{section.2}{}}'))
$goToCount = & $py -c "import pymupdf as m, sys; d=m.open(sys.argv[1]); print(sum(l.get('page')==1 for l in d[0].get_links()))" "$work\two.pdf"
Check "contents and forward link select sheet 2" ([int]$goToCount -ge 2)

# 3. CRLF + UTF-8 BOM handling.
$bomTex = "\documentclass{article}`r`n\begin{document}`r`nHello BOM CRLF.`r`n\end{document}`r`n"
[System.IO.File]::WriteAllText("$work\bom.tex", $bomTex, $utf8Bom)
& $exe "$work\bom.tex" -o "$work\bom.pdf" | Out-Null
Check "CRLF+BOM compiles exit 0" ($LASTEXITCODE -eq 0)
$bomTxt = Read-PdfText "$work\bom.pdf"
Check "CRLF+BOM text extracted" ($bomTxt -match "Hello BOM CRLF")

# 4. Cyclic \input rejection.
[System.IO.File]::WriteAllText("$work\cyc_a.tex", "\input{cyc_b}", $utf8NoBom)
[System.IO.File]::WriteAllText("$work\cyc_b.tex", "\input{cyc_a}", $utf8NoBom)
[System.IO.File]::WriteAllText("$work\cyc_main.tex", "\documentclass{article}\begin{document}\input{cyc_a}\end{document}", $utf8NoBom)
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$cycOut = (& $exe "$work\cyc_main.tex" -o "$work\cyc_main.pdf" 2>&1) -join "`n"
$cycCode = $LASTEXITCODE
$ErrorActionPreference = $prevEap
Check "cyclic input rejected non-zero" ($cycCode -ne 0)
Check "cyclic input diagnostic message" ($cycOut -match "cyclic input")

# 5. \includeonly filtering.
[System.IO.File]::WriteAllText("$work\inc_yes.tex", "Included Chapter Alpha", $utf8NoBom)
[System.IO.File]::WriteAllText("$work\inc_no.tex", "Excluded Chapter Beta", $utf8NoBom)
$incMain = "\documentclass{article}`n\includeonly{inc_yes}`n\begin{document}`n\include{inc_yes}`n\include{inc_no}`n\end{document}`n"
[System.IO.File]::WriteAllText("$work\inc_main.tex", $incMain, $utf8NoBom)
& $exe "$work\inc_main.tex" -o "$work\inc_main.pdf" | Out-Null
Check "includeonly compiles exit 0" ($LASTEXITCODE -eq 0)
$incTxt = Read-PdfText "$work\inc_main.pdf"
Check "includeonly keeps allowed file" ($incTxt -match "Included Chapter Alpha")
Check "includeonly drops excluded file" (-not ($incTxt -match "Excluded Chapter Beta"))

# 6. Arabic shaping + logical ToUnicode extraction.
$arTex = "\documentclass{article}`n\begin{document}`nArabic: مرحبا بالعالم`n\end{document}`n"
[System.IO.File]::WriteAllText("$work\ar.tex", $arTex, $utf8NoBom)
& $exe "$work\ar.tex" -o "$work\ar.pdf" | Out-Null
Check "arabic compiles exit 0" ($LASTEXITCODE -eq 0)
$arTxt = Read-PdfText "$work\ar.pdf"
Check "arabic logical extraction preserved" ($arTxt -match "مرحبا")

# 7. Pure-Blood BibTeX .bib expansion.
$bibContent = @'
@book{lamport1994,
  author = {Leslie Lamport},
  title = {LaTeX: A Document Preparation System},
  publisher = {Addison-Wesley},
  year = {1994}
}
'@
$bibDoc = @'
\documentclass{article}
\begin{document}
See \cite{lamport1994}.
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
'@
[System.IO.File]::WriteAllText("$work\refs.bib", $bibContent, $utf8NoBom)
[System.IO.File]::WriteAllText("$work\bib_test.tex", $bibDoc, $utf8NoBom)
$prevEap2 = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$bibStderr = (& $exe "$work\bib_test.tex" -o "$work\bib_test.pdf" 2>&1) -join "`n"
$bibCode = $LASTEXITCODE
$ErrorActionPreference = $prevEap2
Check "bibtex compiles exit 0" ($bibCode -eq 0)
Check "bibtex emits no undefined citation warning" (-not ($bibStderr -match "Citation.*undefined"))
$bibTxt = Read-PdfText "$work\bib_test.pdf"
Check "bibtex resolves cite key" ($bibTxt -match "\[1\]")
Check "bibtex renders author and title" ($bibTxt -match "Leslie Lamport" -and $bibTxt -match "Document Preparation System")

# 8. First-line \parindent after heading vs subsequent paragraph.
$piDoc = @'
\documentclass{article}
\begin{document}
\section{Indent Test}
First paragraph right after heading.

Second paragraph should be indented.\par
\noindent Third paragraph suppressed with noindent.
\end{document}
'@
[System.IO.File]::WriteAllText("$work\pi.tex", $piDoc, $utf8NoBom)
& $exe "$work\pi.tex" -o "$work\pi.pdf" | Out-Null
Check "parindent doc compiles exit 0" ($LASTEXITCODE -eq 0)
$piRaw = [System.IO.File]::ReadAllText("$work\pi.pdf", $enc)
$firstX = [regex]::Match($piRaw, '1 0 0 1 (\d+) \d+ Tm\s*\(First paragraph')
$secondX = [regex]::Match($piRaw, '1 0 0 1 (\d+) \d+ Tm\s*\(Second paragraph')
$thirdX = [regex]::Match($piRaw, '1 0 0 1 (\d+) \d+ Tm\s*\(Third paragraph')
Check "parindent indents second paragraph (+15pt)" ($firstX.Success -and $secondX.Success -and $thirdX.Success -and
    [int]$firstX.Groups[1].Value -eq 134 -and [int]$secondX.Groups[1].Value -eq 149 -and [int]$thirdX.Groups[1].Value -eq 134)

# 9. Two-pass .aux fallback for \includeonly-excluded chapters.
[System.IO.File]::WriteAllText("$work\mp_ch1.tex", "\section{One}\label{ch1:sec}`nSee Chapter~\ref{ch2:sec}.`n", $utf8NoBom)
[System.IO.File]::WriteAllText("$work\mp_ch2.tex", "\section{Two}\label{ch2:sec}`nSecond chapter body.`n", $utf8NoBom)
$mpFull = "\documentclass{article}`n\begin{document}`n\include{mp_ch1}`n\include{mp_ch2}`n\end{document}`n"
[System.IO.File]::WriteAllText("$work\mp.tex", $mpFull, $utf8NoBom)
& $exe "$work\mp.tex" -o "$work\mp.pdf" | Out-Null
Check "two-pass aux pass 1 compiles exit 0" ($LASTEXITCODE -eq 0)
$mpOnly = "\documentclass{article}`n\includeonly{mp_ch1}`n\begin{document}`n\include{mp_ch1}`n\include{mp_ch2}`n\end{document}`n"
[System.IO.File]::WriteAllText("$work\mp.tex", $mpOnly, $utf8NoBom)
& $exe "$work\mp.tex" -o "$work\mp.pdf" | Out-Null
Check "two-pass aux pass 2 compiles exit 0" ($LASTEXITCODE -eq 0)
$mpTxt = Read-PdfText "$work\mp.pdf"
Check "two-pass aux resolves excluded chapter ref" ($mpTxt -match "Chapter 2" -and -not ($mpTxt -match "Chapter \?\?"))

# 10. TikZ vector diagram rendering (rectangles, diagonal arrow, Bézier circle, nodes).
$tkDoc = @'
\documentclass{article}
\usepackage{xcolor}
\usepackage{tikz}
\begin{document}
Diagram:
\begin{tikzpicture}
  \fill[blue!15] (0,0) rectangle (2,1);
  \draw[blue] (0,0) rectangle (2,1);
  \draw[->] (2,0.5) -- (3,0.5);
  \draw[red, thick] (3,0.5) -- (4.2,1.4);
  \fill[green!20] (5,0.5) circle (0.6);
  \draw[green] (5,0.5) circle (0.6);
  \draw[purple] (6.8,0.5) ellipse (0.7 and 0.4);
  \node at (1,0.5) {Start};
  \node at (5,0.5) {Circle};
\end{tikzpicture}
\end{document}
'@
[System.IO.File]::WriteAllText("$work\tk.tex", $tkDoc, $utf8NoBom)
& $exe "$work\tk.tex" -o "$work\tk.pdf" | Out-Null
Check "tikz compiles exit 0" ($LASTEXITCODE -eq 0)
& $qpdf --check "$work\tk.pdf" | Out-Null
Check "tikz passes qpdf --check" ($LASTEXITCODE -eq 0)
$tkRaw = [System.IO.File]::ReadAllText("$work\tk.pdf", $enc)
Check "tikz emits vector line and bezier ops" ($tkRaw -match " l S" -and $tkRaw -match " c")
$tkTxt = Read-PdfText "$work\tk.pdf"
Check "tikz renders Start and Circle nodes" ($tkTxt -match "Start" -and $tkTxt -match "Circle")
& pdftoppm -png -r 144 "$work\tk.pdf" "$work\tk" | Out-Null

# 11. Discretionary hyphenation (\-) & DP balanced paragraphs.
$hyDoc = @'
\documentclass{article}
\begin{document}
Demonstrating soft hy\-phen\-a\-tion inside a paragraph with enough words so that the dynamic programming line breaker balances interior lines cleanly without creating a lonely orphan word at the very end.
\end{document}
'@
[System.IO.File]::WriteAllText("$work\hy.tex", $hyDoc, $utf8NoBom)
& $exe "$work\hy.tex" -o "$work\hy.pdf" | Out-Null
Check "hyphenation doc compiles exit 0" ($LASTEXITCODE -eq 0)
$hyTxt = Read-PdfText "$work\hy.pdf"
Check "soft hyphen suppressed cleanly" ($hyTxt -match "hyphenation" -and -not ($hyTxt -match "hy-phen-a-tion"))

# 12. LaTeX counters (\newcounter/\stepcounter/\addtocounter/\Roman/\alph) & TeX expansion (\def/\edef/\csname/\expandafter).
$regDoc = @'
\documentclass{article}
\newcounter{ex}
\def\who{World}
\edef\banner{Hello \who}
\begin{document}
\stepcounter{ex}\stepcounter{ex}\addtocounter{ex}{2}
Counter: \arabic{ex}, Roman: \Roman{ex}, Alpha: \alph{ex}, Banner: \csname banner\endcsname.
\end{document}
'@
[System.IO.File]::WriteAllText("$work\reg.tex", $regDoc, $utf8NoBom)
& $exe "$work\reg.tex" -o "$work\reg.pdf" | Out-Null
Check "registers doc compiles exit 0" ($LASTEXITCODE -eq 0)
$regTxt = Read-PdfText "$work\reg.pdf"
Check "counters and csname expand cleanly" ($regTxt -match "Counter: 4" -and $regTxt -match "Roman: IV" -and $regTxt -match "Alpha: d" -and $regTxt -match "Hello World")

# 13. Parameterized \def, \let alias, and \ifnum conditional.
$paramDoc = @'
\documentclass{article}
\newcounter{n}
\setcounter{n}{3}
\def\pair#1#2{(#1, #2)}
\let\pt=\pair
\begin{document}
Point \pt{x}{y}; Check: \ifnum\value{n}>2 BIG\else SMALL\fi.
\end{document}
'@
[System.IO.File]::WriteAllText("$work\param.tex", $paramDoc, $utf8NoBom)
& $exe "$work\param.tex" -o "$work\param.pdf" | Out-Null
Check "param def and ifnum compile exit 0" ($LASTEXITCODE -eq 0)
$paramTxt = Read-PdfText "$work\param.pdf"
Check "param def let and ifnum expand cleanly" ($paramTxt -match "\(x, y\)" -and $paramTxt -match "BIG" -and -not ($paramTxt -match "SMALL"))

# 14. Unicode CID fonts must embed a TrueType FontFile2 and a CID-to-GID map.
$arRaw = [System.IO.File]::ReadAllText("$work\ar.pdf", $enc)
Check "unicode pdf embeds TrueType FontFile2" ($arRaw -match "/Type /FontDescriptor" -and $arRaw -match "/FontFile2 " -and $arRaw -match "/CIDToGIDMap ")

Write-Host "`nExtended verification summary: passed=$pass failed=$fail"
if ($fail -gt 0) { exit 1 }
