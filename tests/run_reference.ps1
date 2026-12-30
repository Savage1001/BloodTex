<#
.SYNOPSIS
    Runs the BloodTex 42-case parity corpus against reference LaTeX engines
    (pdflatex and xelatex) in isolated out/reference/<case-id>/ directories.

.DESCRIPTION
    Windows PowerShell 5.1-compatible reference-oracle runner for
    tests/parity/manifest.json.

    - Uses pdflatex for ordinary cases and xelatex for uni-01 through uni-04
      (honoring manifest.reference_engine).
    - Stages each case and its declared auxiliary_files into an isolated
      out/reference/<case-id>/work/ directory so source fixtures under
      tests/parity/ are never modified or polluted.
    - Passes -interaction=nonstopmode -halt-on-error -disable-installer
      -disable-write18 -output-directory=<caseOutDir> to prevent interactive
      hangs, automatic package installation, and shell escapes.
    - Honors passes_required and expected_exit, captures stdout/stderr/exit
      codes (and reads generated .log files), and inspects resulting PDFs
      using built-in structural checks plus available Poppler tools
      (pdfinfo, pdftotext, pdftoppm).
    - Never discovers, invokes, or requires qpdf.
    - Never modifies manifest.json, corpus fixtures, Blood source files,
      package.blood, GOAL.md, or git state.
    - Never claims parity (always emits parity_claimed=false).
#>
[CmdletBinding()]
param(
    [string]$ManifestPath = "",
    [string]$RepoRoot = "",
    [string]$OutputRoot = "",
    [string]$PdflatexPath = "",
    [string]$XelatexPath = "",
    [string]$PopplerBinDir = "",
    [string]$PdfinfoPath = "",
    [string]$PdftotextPath = "",
    [string]$PdftoppmPath = "",
    [string[]]$CaseId = @(),
    [string[]]$Category = @(),
    [int[]]$Milestone = @(),
    [switch]$ValidateManifestOnly,
    [switch]$DryRun,
    [switch]$SkipRender,
    [ValidateRange(36, 300)]
    [int]$RenderDpi = 100,
    [ValidateRange(1, 300)]
    [int]$TimeoutSeconds = 60,
    [string]$ReportPath = "",
    [string]$MarkdownReportPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $PSScriptRoot "parity\manifest.json"
}
if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
    $RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
}
if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
    $OutputRoot = Join-Path $RepoRoot "out\reference"
} else {
    $OutputRoot = [System.IO.Path]::GetFullPath($OutputRoot)
}
if ([string]::IsNullOrWhiteSpace($ReportPath)) {
    $ReportPath = Join-Path $OutputRoot "results.json"
}
if ([string]::IsNullOrWhiteSpace($MarkdownReportPath)) {
    $MarkdownReportPath = Join-Path $OutputRoot "results.md"
}

$script:Latin1 = [System.Text.Encoding]::GetEncoding(28591)
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:PngSignature = [byte[]]@(137, 80, 78, 71, 13, 10, 26, 10)

function Has-Prop {
    param(
        [object]$Obj,
        [string]$Name
    )
    if ($null -eq $Obj) { return $false }
    return ($null -ne $Obj.PSObject.Properties[$Name])
}

function Get-PropValue {
    param(
        [object]$Obj,
        [string]$Name,
        [object]$Default = $null
    )
    if (Has-Prop -Obj $Obj -Name $Name) {
        return $Obj.$Name
    }
    return $Default
}

function Read-Utf8Text {
    param([string]$Path)
    return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
}

function Read-LogTextSafe {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return ""
    }
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
    try {
        return $strictUtf8.GetString($bytes)
    } catch {
        return $script:Latin1.GetString($bytes)
    }
}

function Write-Utf8Text {
    param(
        [string]$Path,
        [string]$Content
    )
    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent) -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, $script:Utf8NoBom)
}

function Resolve-ChildPathStrict {
    param(
        [string]$BaseDir,
        [string]$RelativePath
    )
    $baseFull = [System.IO.Path]::GetFullPath($BaseDir)
    if (-not $baseFull.EndsWith([System.IO.Path]::DirectorySeparatorChar.ToString())) {
        $baseFull += [System.IO.Path]::DirectorySeparatorChar
    }
    $combined = [System.IO.Path]::GetFullPath((Join-Path $baseFull $RelativePath))
    if (-not $combined.StartsWith($baseFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Path escapes base directory '$BaseDir': $RelativePath"
    }
    return $combined
}

function Get-Sha256Hex {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Format-WindowsArgument {
    param([string]$Arg)
    if ($null -eq $Arg -or $Arg.Length -eq 0) {
        return '""'
    }
    if ($Arg -notmatch '[\s"]') {
        return $Arg
    }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    for ($i = 0; $i -lt $Arg.Length; $i++) {
        $ch = $Arg[$i]
        if ($ch -eq '\') {
            $backslashes++
        } elseif ($ch -eq '"') {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes * 2)
                $backslashes = 0
            }
            [void]$sb.Append('\"')
        } else {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes)
                $backslashes = 0
            }
            [void]$sb.Append($ch)
        }
    }
    if ($backslashes -gt 0) {
        [void]$sb.Append('\', $backslashes * 2)
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Format-CommandLine {
    param(
        [string]$Executable,
        [string[]]$Arguments
    )
    $parts = New-Object System.Collections.Generic.List[string]
    $parts.Add((Format-WindowsArgument $Executable))
    foreach ($a in $Arguments) {
        $parts.Add((Format-WindowsArgument $a))
    }
    return ($parts -join ' ')
}

function Invoke-ProcessCaptured {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [int]$TimeoutSec
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Executable
    $argParts = New-Object System.Collections.Generic.List[string]
    foreach ($a in $Arguments) {
        $argParts.Add((Format-WindowsArgument $a))
    }
    $psi.Arguments = ($argParts -join ' ')
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    $timedOut = $false
    $stdout = ""
    $stderr = ""
    $exitCode = -1

    try {
        [void]$proc.Start()
        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        try { $proc.StandardInput.Close() } catch {}
        if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
            $timedOut = $true
            try { $proc.Kill() } catch {}
            [void]$proc.WaitForExit(5000)
        } else {
            $proc.WaitForExit()
        }
        $sw.Stop()
        if ($stdoutTask.Wait(5000) -and -not $stdoutTask.IsFaulted) {
            $stdout = [string]$stdoutTask.Result
        }
        if ($stderrTask.Wait(5000) -and -not $stderrTask.IsFaulted) {
            $stderr = [string]$stderrTask.Result
        }
        if (-not $timedOut) {
            $exitCode = [int]$proc.ExitCode
        }
    } finally {
        $proc.Dispose()
    }

    return [PSCustomObject]@{
        command     = Format-CommandLine -Executable $Executable -Arguments $Arguments
        working_dir = $WorkingDirectory
        exit_code   = $exitCode
        timed_out   = $timedOut
        duration_ms = [int]$sw.ElapsedMilliseconds
        stdout      = $stdout
        stderr      = $stderr
    }
}

function Find-ExeFromDirsOrPath {
    param(
        [string]$ToolName,
        [string]$ExplicitPath,
        [string[]]$CandidateDirs
    )
    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        if (Test-Path -LiteralPath $ExplicitPath -PathType Leaf) {
            return (Resolve-Path -LiteralPath $ExplicitPath).Path
        }
        throw "Explicitly supplied $ToolName executable not found: $ExplicitPath"
    }

    foreach ($dir in @($CandidateDirs)) {
        if ([string]::IsNullOrWhiteSpace($dir)) { continue }
        $candidate = Join-Path $dir ($ToolName + ".exe")
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    $pathCmds = @(Get-Command -Name $ToolName -CommandType Application -All -ErrorAction SilentlyContinue)
    foreach ($cmd in $pathCmds) {
        $src = if (-not [string]::IsNullOrWhiteSpace($cmd.Source)) { $cmd.Source } else { $cmd.Path }
        if (-not [string]::IsNullOrWhiteSpace($src) -and
            [System.IO.Path]::GetExtension($src) -ieq ".exe" -and
            (Test-Path -LiteralPath $src -PathType Leaf)) {
            return [System.IO.Path]::GetFullPath($src)
        }
    }

    return $null
}

function Get-MiktexCandidateDirs {
    $dirs = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:MIKTEX_BIN)) {
        $dirs.Add($env:MIKTEX_BIN)
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $dirs.Add((Join-Path $env:LOCALAPPDATA "Programs\MiKTeX\miktex\bin\x64"))
        $dirs.Add((Join-Path $env:LOCALAPPDATA "MiKTeX\miktex\bin\x64"))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
        $dirs.Add((Join-Path $env:ProgramFiles "MiKTeX\miktex\bin\x64"))
    }
    return @($dirs.ToArray())
}

function Get-PopplerCandidateDirs {
    param([string]$ExplicitBinDir)
    $dirs = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($ExplicitBinDir)) {
        $dirs.Add($ExplicitBinDir)
    }
    if (-not [string]::IsNullOrWhiteSpace($env:POPPLER_PATH)) {
        $dirs.Add($env:POPPLER_PATH)
        $dirs.Add((Join-Path $env:POPPLER_PATH "Library\bin"))
        $dirs.Add((Join-Path $env:POPPLER_PATH "bin"))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $wingetPkgs = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
        if (Test-Path -LiteralPath $wingetPkgs -PathType Container) {
            $pkgDirs = @(Get-ChildItem -LiteralPath $wingetPkgs -Directory -Filter "*poppler*" -ErrorAction SilentlyContinue)
            foreach ($pd in $pkgDirs) {
                $dirs.Add((Join-Path $pd.FullName "Library\bin"))
                $dirs.Add((Join-Path $pd.FullName "bin"))
                $childDirs = @(Get-ChildItem -LiteralPath $pd.FullName -Directory -Filter "poppler*" -ErrorAction SilentlyContinue)
                foreach ($cd in $childDirs) {
                    $dirs.Add((Join-Path $cd.FullName "Library\bin"))
                    $dirs.Add((Join-Path $cd.FullName "bin"))
                }
            }
        }
        $dirs.Add((Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"))
    }
    return @($dirs.ToArray())
}

function Get-ReferenceTools {
    # Intentionally never searches for, probes, or executes qpdf.
    $miktexDirs = Get-MiktexCandidateDirs
    $popplerDirs = Get-PopplerCandidateDirs -ExplicitBinDir $PopplerBinDir

    return [PSCustomObject]@{
        pdflatex  = Find-ExeFromDirsOrPath -ToolName "pdflatex"  -ExplicitPath $PdflatexPath  -CandidateDirs $miktexDirs
        xelatex   = Find-ExeFromDirsOrPath -ToolName "xelatex"   -ExplicitPath $XelatexPath   -CandidateDirs $miktexDirs
        pdfinfo   = Find-ExeFromDirsOrPath -ToolName "pdfinfo"   -ExplicitPath $PdfinfoPath   -CandidateDirs $popplerDirs
        pdftotext = Find-ExeFromDirsOrPath -ToolName "pdftotext" -ExplicitPath $PdftotextPath -CandidateDirs $popplerDirs
        pdftoppm  = Find-ExeFromDirsOrPath -ToolName "pdftoppm"  -ExplicitPath $PdftoppmPath  -CandidateDirs $popplerDirs
        qpdf      = "DISABLED_NOT_EXECUTED"
    }
}

function Get-ToolVersionLine {
    param(
        [string]$ExePath,
        [string]$VersionArg,
        [int]$TimeoutSec = 10
    )
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return "NOT_FOUND" }
    $res = Invoke-ProcessCaptured -Executable $ExePath -Arguments @($VersionArg) -WorkingDirectory $env:TEMP -TimeoutSec $TimeoutSec
    if ($res.timed_out) { return "TIMEOUT" }
    $text = if (-not [string]::IsNullOrWhiteSpace($res.stdout)) { $res.stdout } else { $res.stderr }
    $lines = @($text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
    if ($lines.Count -eq 0) { return "NO_OUTPUT" }
    # Skip MiKTeX's update notice line when reporting version.
    foreach ($ln in $lines) {
        if ($ln -notmatch 'not checked for MiKTeX updates') {
            return $ln
        }
    }
    return $lines[0]
}

function Test-ManifestIntegrity {
    param(
        [object]$Manifest,
        [string]$RootDir
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]

    if (-not (Has-Prop -Obj $Manifest -Name "cases")) {
        $errors.Add("Manifest missing 'cases' array.")
        return [PSCustomObject]@{
            valid    = $false
            errors   = @($errors.ToArray())
            warnings = @($warnings.ToArray())
        }
    }

    $cases = @($Manifest.cases)
    $declaredTotal = [int](Get-PropValue -Obj $Manifest -Name "total_cases" -Default -1)
    if ($cases.Count -ne $declaredTotal) {
        $errors.Add("total_cases mismatch: declared=$declaredTotal actual=$($cases.Count)")
    }

    $seenIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    foreach ($c in $cases) {
        $id = [string](Get-PropValue -Obj $c -Name "id" -Default "")
        if ([string]::IsNullOrWhiteSpace($id)) {
            $errors.Add("Case entry missing 'id'.")
            continue
        }
        if (-not $seenIds.Add($id)) {
            $errors.Add("Duplicate case id: $id")
        }
        if ($id -notmatch '^[a-zA-Z0-9._-]+$') {
            $errors.Add("Case id contains unsafe path characters: $id")
        }
        $expectedExit = [string](Get-PropValue -Obj $c -Name "expected_exit" -Default "")
        if ($expectedExit -ne "zero" -and $expectedExit -ne "nonzero") {
            $errors.Add("Case '$id' has invalid expected_exit: '$expectedExit'")
        }
        $passes = [int](Get-PropValue -Obj $c -Name "passes_required" -Default 0)
        if ($passes -lt 1) {
            $errors.Add("Case '$id' has invalid passes_required: $passes")
        }
        $refEngine = [string](Get-PropValue -Obj $c -Name "reference_engine" -Default "")
        if ($refEngine -ne "pdflatex" -and $refEngine -ne "xelatex") {
            $errors.Add("Case '$id' has invalid reference_engine: '$refEngine'")
        }
        if ($id -match '^uni-0[1-4]-' -and $refEngine -ne "xelatex") {
            $errors.Add("Case '$id' must use reference_engine 'xelatex', got '$refEngine'")
        }
        if ($id -notmatch '^uni-0[1-4]-' -and $refEngine -ne "pdflatex") {
            $warnings.Add("Case '$id' is non-uni-01..04 but declares reference_engine '$refEngine'.")
        }
        $relFile = [string](Get-PropValue -Obj $c -Name "file" -Default "")
        if ([string]::IsNullOrWhiteSpace($relFile)) {
            $errors.Add("Case '$id' missing 'file'.")
        } else {
            try {
                $fullFile = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath $relFile
                if (-not (Test-Path -LiteralPath $fullFile -PathType Leaf)) {
                    $errors.Add("Case '$id' missing file: $relFile")
                }
            } catch {
                $errors.Add("Case '$id' invalid file path '$relFile': $($_.Exception.Message)")
            }
        }
        if (Has-Prop -Obj $c -Name "auxiliary_files") {
            foreach ($aux in @($c.auxiliary_files)) {
                $auxRel = [string]$aux
                try {
                    $auxFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath $auxRel
                    if (-not (Test-Path -LiteralPath $auxFull -PathType Leaf)) {
                        $errors.Add("Case '$id' missing auxiliary file: $auxRel")
                    }
                } catch {
                    $errors.Add("Case '$id' invalid auxiliary path '$auxRel': $($_.Exception.Message)")
                }
            }
        }
    }

    if ((Get-PropValue -Obj $Manifest -Name "parity_claimed" -Default $false) -eq $true) {
        $warnings.Add("manifest.parity_claimed is true.")
    }

    return [PSCustomObject]@{
        valid    = ($errors.Count -eq 0)
        errors   = @($errors.ToArray())
        warnings = @($warnings.ToArray())
    }
}

function Stage-CaseWorkspace {
    param(
        [object]$Case,
        [string]$RootDir,
        [string]$BaseOutputRoot,
        [string]$CaseOutDir
    )
    $relOutCheck = [System.IO.Path]::GetFileName($CaseOutDir)
    $safeCaseOutDir = Resolve-ChildPathStrict -BaseDir $BaseOutputRoot -RelativePath $relOutCheck
    if (Test-Path -LiteralPath $safeCaseOutDir) {
        Remove-Item -LiteralPath $safeCaseOutDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $safeCaseOutDir -Force | Out-Null

    $workDir = Join-Path $safeCaseOutDir "work"
    New-Item -ItemType Directory -Path $workDir -Force | Out-Null

    $srcFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath ([string]$Case.file)
    $srcParent = Split-Path -Parent $srcFull
    $srcLeaf = Split-Path -Leaf $srcFull
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($srcLeaf)
    Copy-Item -LiteralPath $srcFull -Destination (Join-Path $workDir $srcLeaf) -Force

    $stagedAux = New-Object System.Collections.Generic.List[string]
    if (Has-Prop -Obj $Case -Name "auxiliary_files") {
        foreach ($aux in @($Case.auxiliary_files)) {
            $auxFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath ([string]$aux)
            $auxParentPrefix = $srcParent
            if (-not $auxParentPrefix.EndsWith([System.IO.Path]::DirectorySeparatorChar.ToString())) {
                $auxParentPrefix += [System.IO.Path]::DirectorySeparatorChar
            }
            if ($auxFull.StartsWith($auxParentPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                $rel = $auxFull.Substring($auxParentPrefix.Length)
                $dest = Resolve-ChildPathStrict -BaseDir $workDir -RelativePath $rel
            } else {
                $dest = Resolve-ChildPathStrict -BaseDir $workDir -RelativePath (Split-Path -Leaf $auxFull)
            }
            $destParent = Split-Path -Parent $dest
            if (-not (Test-Path -LiteralPath $destParent)) {
                New-Item -ItemType Directory -Path $destParent -Force | Out-Null
            }
            Copy-Item -LiteralPath $auxFull -Destination $dest -Force
            $stagedAux.Add([string]$aux)
        }
    }

    return [PSCustomObject]@{
        case_out_dir = $safeCaseOutDir
        working_dir  = $workDir
        input_arg    = $srcLeaf
        stem         = $stem
        output_pdf   = (Join-Path $safeCaseOutDir "$stem.pdf")
        log_path     = (Join-Path $safeCaseOutDir "$stem.log")
        staged_aux   = @($stagedAux.ToArray())
    }
}

function Parse-PdfObjectAt {
    param(
        [byte[]]$Bytes,
        [string]$Raw,
        [int]$Offset,
        [hashtable]$OffsetMap
    )
    if ($Offset -lt 0 -or $Offset -ge $Bytes.Length) {
        return $null
    }
    $windowLen = [Math]::Min(64, $Raw.Length - $Offset)
    $head = $Raw.Substring($Offset, $windowLen)
    $m = [regex]::Match($head, '^(\d+)\s+(\d+)\s+obj(?:\s|<|\[|\(|/)')
    if (-not $m.Success) {
        return $null
    }
    $objNum = [int]$m.Groups[1].Value
    $genNum = [int]$m.Groups[2].Value
    $bodyStart = $Offset + $m.Groups[0].Length - 1
    if ($head[$m.Groups[0].Length - 1] -match '\s') {
        $bodyStart = $Offset + $m.Groups[0].Length
    }
    $searchLen = [Math]::Min(131072, $Raw.Length - $bodyStart)
    $search = $Raw.Substring($bodyStart, $searchLen)
    $endObjMatch = [regex]::Match($search, '(?s)\bendobj\b')
    $streamMatch = [regex]::Match($search, '>>\s*stream(?:\r\n|\n)')
    $dictText = ""
    if ($streamMatch.Success -and ((-not $endObjMatch.Success) -or ($streamMatch.Index -lt $endObjMatch.Index))) {
        $dictText = $Raw.Substring($bodyStart, $streamMatch.Index + 2)
    } elseif ($endObjMatch.Success) {
        $dictText = $Raw.Substring($bodyStart, $endObjMatch.Index)
    } else {
        $dictText = $search
    }
    return [PSCustomObject]@{
        obj_num = $objNum
        gen_num = $genNum
        offset  = $Offset
        dict    = $dictText
    }
}

function Test-PdfXrefBuiltin {
    param(
        [byte[]]$Bytes,
        [string]$Raw
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]
    $offsetMap = @{}
    $xrefType = "missing"
    $xrefOffset = -1
    $trailerSize = $null
    $rootRef = $null
    $totalEntries = 0
    $inUseEntries = 0
    $verifiedEntries = 0
    $xrefValid = $false

    $sxMatches = [regex]::Matches($Raw, 'startxref\r?\n(\d+)\r?\n%%EOF\s*$')
    if ($sxMatches.Count -eq 0) {
        $sxMatches = [regex]::Matches($Raw, 'startxref\s+(\d+)\s*%%EOF\s*$')
    }
    if ($sxMatches.Count -eq 0) {
        $errors.Add("Missing or malformed startxref/%%EOF trailer.")
        return [PSCustomObject]@{
            type             = $xrefType
            offset           = $xrefOffset
            status           = "invalid"
            valid            = $false
            entries_total    = 0
            entries_in_use   = 0
            entries_verified = 0
            trailer_size     = $null
            root_ref         = $null
            offset_map       = $offsetMap
            errors           = @($errors.ToArray())
            warnings         = @($warnings.ToArray())
        }
    }

    $lastSx = $sxMatches[$sxMatches.Count - 1]
    $xrefOffset = [int]$lastSx.Groups[1].Value
    if ($xrefOffset -lt 0 -or $xrefOffset -ge $Bytes.Length) {
        $errors.Add("startxref offset $xrefOffset out of bounds (file size $($Bytes.Length)).")
        return [PSCustomObject]@{
            type             = "invalid"
            offset           = $xrefOffset
            status           = "invalid"
            valid            = $false
            entries_total    = 0
            entries_in_use   = 0
            entries_verified = 0
            trailer_size     = $null
            root_ref         = $null
            offset_map       = $offsetMap
            errors           = @($errors.ToArray())
            warnings         = @($warnings.ToArray())
        }
    }

    $previewLen = [Math]::Min(128, $Raw.Length - $xrefOffset)
    $preview = $Raw.Substring($xrefOffset, $previewLen)

    if ($preview -match '^xref(?:\r\n|\n|\r)') {
        $xrefType = "table"
        $pos = $xrefOffset + 4
        if ($pos + 1 -lt $Bytes.Length -and $Bytes[$pos] -eq 13 -and $Bytes[$pos + 1] -eq 10) {
            $pos += 2
        } elseif ($pos -lt $Bytes.Length -and ($Bytes[$pos] -eq 10 -or $Bytes[$pos] -eq 13)) {
            $pos += 1
        }
        $foundTrailer = $false
        $tableOk = $true
        while ($pos -lt $Bytes.Length) {
            while ($pos -lt $Bytes.Length -and ($Bytes[$pos] -eq 32 -or $Bytes[$pos] -eq 9)) { $pos++ }
            if ($pos + 7 -le $Raw.Length -and $Raw.Substring($pos, 7) -eq "trailer") {
                $foundTrailer = $true
                $pos += 7
                break
            }
            $nlIdx = $pos
            while ($nlIdx -lt $Bytes.Length -and $Bytes[$nlIdx] -ne 10 -and $Bytes[$nlIdx] -ne 13) { $nlIdx++ }
            $hdrLine = $Raw.Substring($pos, $nlIdx - $pos).Trim()
            if ($hdrLine -notmatch '^(\d+)\s+(\d+)$') {
                $errors.Add("Malformed xref subsection header at byte ${pos}: '$hdrLine'")
                $tableOk = $false
                break
            }
            $subStart = [int]$Matches[1]
            $subCount = [int]$Matches[2]
            $pos = $nlIdx
            if ($pos + 1 -lt $Bytes.Length -and $Bytes[$pos] -eq 13 -and $Bytes[$pos + 1] -eq 10) {
                $pos += 2
            } elseif ($pos -lt $Bytes.Length -and ($Bytes[$pos] -eq 10 -or $Bytes[$pos] -eq 13)) {
                $pos += 1
            }
            for ($k = 0; $k -lt $subCount; $k++) {
                $objNum = $subStart + $k
                if ($pos + 20 -gt $Bytes.Length) {
                    $errors.Add("Truncated 20-byte xref entry for object $objNum.")
                    $tableOk = $false
                    break
                }
                $entry = $Raw.Substring($pos, 20)
                $pos += 20
                $totalEntries++
                $em = [regex]::Match($entry, '^(\d{10}) (\d{5}) (n|f)(?:\r\n| \n| \r)$')
                if (-not $em.Success) {
                    $errors.Add("Invalid 20-byte xref entry for object $objNum.")
                    $tableOk = $false
                    continue
                }
                $entryOff = [int64]$em.Groups[1].Value
                $entryGen = [int]$em.Groups[2].Value
                $entryFlag = $em.Groups[3].Value
                if ($entryFlag -eq 'n') {
                    $inUseEntries++
                    if ($entryOff -lt 0 -or $entryOff -ge $Bytes.Length) {
                        $errors.Add("xref offset $entryOff for object $objNum out of bounds.")
                        $tableOk = $false
                        continue
                    }
                    $objSlice = $Raw.Substring([int]$entryOff, [Math]::Min(48, $Raw.Length - [int]$entryOff))
                    if ($objSlice -notmatch "^$objNum $entryGen obj(?:\s|<|\[|\(|/)") {
                        $errors.Add("xref entry $objNum $entryGen R at byte $entryOff does not point to object header.")
                        $tableOk = $false
                    } else {
                        $verifiedEntries++
                        $offsetMap[$objNum] = [int]$entryOff
                    }
                }
            }
            if (-not $tableOk) { break }
        }
        if (-not $foundTrailer) {
            $errors.Add("Missing 'trailer' keyword after xref table.")
            $tableOk = $false
        } else {
            $tail = $Raw.Substring($pos, [Math]::Min(4096, $Raw.Length - $pos))
            $tm = [regex]::Match($tail, '(?s)<<(.*?)>>')
            if (-not $tm.Success) {
                $errors.Add("Missing trailer dictionary.")
                $tableOk = $false
            } else {
                $td = $tm.Groups[1].Value
                if ($td -match '/Size\s+(\d+)') { $trailerSize = [int]$Matches[1] }
                if ($td -match '/Root\s+(\d+)\s+(\d+)\s+R') {
                    $rootRef = [int]$Matches[1]
                    if (-not $offsetMap.ContainsKey($rootRef)) {
                        $errors.Add("Trailer /Root ($rootRef 0 R) is not a verified in-use object.")
                        $tableOk = $false
                    }
                } else {
                    $errors.Add("Trailer missing /Root.")
                    $tableOk = $false
                }
            }
        }
        $xrefValid = $tableOk -and ($errors.Count -eq 0)
        $status = if ($xrefValid) { "table_valid" } else { "table_invalid" }
    } elseif ($preview -match '^\d+\s+\d+\s+obj\b') {
        $xrefObj = Parse-PdfObjectAt -Bytes $Bytes -Raw $Raw -Offset $xrefOffset -OffsetMap $offsetMap
        if ($null -ne $xrefObj -and $xrefObj.dict -match '/Type\s*/XRef\b') {
            $xrefType = "stream"
            if ($xrefObj.dict -match '/Size\s+(\d+)') { $trailerSize = [int]$Matches[1] }
            if ($xrefObj.dict -match '/Root\s+(\d+)\s+(\d+)\s+R') { $rootRef = [int]$Matches[1] }
            $warnings.Add("PDF 1.5+ /Type /XRef stream detected; full XRef-stream syntax check skipped because qpdf is not executed.")
            $xrefValid = $false
            $status = "stream_detected_qpdf_not_run"
        } else {
            $errors.Add("startxref offset $xrefOffset does not point to an xref table or /Type /XRef stream.")
            $status = "invalid"
        }
    } else {
        $errors.Add("startxref offset $xrefOffset does not start with 'xref' or an object header.")
        $status = "invalid"
    }

    return [PSCustomObject]@{
        type             = $xrefType
        offset           = $xrefOffset
        status           = $status
        valid            = $xrefValid
        entries_total    = $totalEntries
        entries_in_use   = $inUseEntries
        entries_verified = $verifiedEntries
        trailer_size     = $trailerSize
        root_ref         = $rootRef
        offset_map       = $offsetMap
        errors           = @($errors.ToArray())
        warnings         = @($warnings.ToArray())
    }
}

function Read-PngInfo {
    param([string]$PngPath)
    if (-not (Test-Path -LiteralPath $PngPath -PathType Leaf)) {
        return [PSCustomObject]@{ path = $PngPath; valid = $false; size_bytes = 0; width = 0; height = 0; error = "missing" }
    }
    $bytes = [System.IO.File]::ReadAllBytes($PngPath)
    if ($bytes.Length -lt 24) {
        return [PSCustomObject]@{ path = $PngPath; valid = $false; size_bytes = $bytes.Length; width = 0; height = 0; error = "too_short" }
    }
    for ($i = 0; $i -lt 8; $i++) {
        if ($bytes[$i] -ne $script:PngSignature[$i]) {
            return [PSCustomObject]@{ path = $PngPath; valid = $false; size_bytes = $bytes.Length; width = 0; height = 0; error = "bad_png_signature" }
        }
    }
    $ihdr = $script:Latin1.GetString($bytes, 12, 4)
    if ($ihdr -cne "IHDR") {
        return [PSCustomObject]@{ path = $PngPath; valid = $false; size_bytes = $bytes.Length; width = 0; height = 0; error = "missing_ihdr" }
    }
    $w = ([int64]$bytes[16] -shl 24) -bor ([int64]$bytes[17] -shl 16) -bor ([int64]$bytes[18] -shl 8) -bor [int64]$bytes[19]
    $h = ([int64]$bytes[20] -shl 24) -bor ([int64]$bytes[21] -shl 16) -bor ([int64]$bytes[22] -shl 8) -bor [int64]$bytes[23]
    $ok = ($w -gt 0 -and $h -gt 0)
    return [PSCustomObject]@{
        path       = $PngPath
        valid      = $ok
        size_bytes = $bytes.Length
        width      = [int]$w
        height     = [int]$h
        error      = if ($ok) { $null } else { "zero_dimensions" }
    }
}

function Normalize-ForDiagnosticHint {
    param([string]$Text)
    if ($null -eq $Text) { return "" }
    $s = $Text
    $s = $s.Replace([string][char]0xFB00, "ff")
    $s = $s.Replace([string][char]0xFB01, "fi")
    $s = $s.Replace([string][char]0xFB02, "fl")
    $s = $s.Replace([string][char]0xFB03, "ffi")
    $s = $s.Replace([string][char]0xFB04, "ffl")
    $s = $s.Replace([string][char]0x00A0, " ")
    $s = $s -replace '\s+', ' '
    return $s.Trim()
}

function Inspect-ReferencePdf {
    param(
        [string]$PdfPath,
        [string]$CaseOutDir,
        [object]$Assertions,
        [object]$Tools,
        [switch]$NoRender,
        [int]$Dpi,
        [int]$TimeoutSec
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]
    $assertionErrors = New-Object System.Collections.Generic.List[string]
    $assertionNotes = New-Object System.Collections.Generic.List[string]

    if (-not (Test-Path -LiteralPath $PdfPath -PathType Leaf)) {
        return [PSCustomObject]@{
            exists                = $false
            size_bytes            = 0
            header_version        = $null
            has_eof               = $false
            has_objstm            = $false
            has_link_annotations  = $false
            has_outlines          = $false
            builtin_xref          = $null
            builtin_page_count    = $null
            pdfinfo               = $null
            pdftotext             = $null
            pdftoppm              = $null
            qpdf_check            = "skipped_disabled"
            page_count            = $null
            page_size_pt          = $null
            errors                = @("Output PDF not found: $PdfPath")
            warnings              = @()
            assertion_errors      = @()
            assertion_notes       = @()
        }
    }

    $bytes = [System.IO.File]::ReadAllBytes($PdfPath)
    if ($bytes.Length -eq 0) {
        return [PSCustomObject]@{
            exists                = $true
            size_bytes            = 0
            header_version        = $null
            has_eof               = $false
            has_objstm            = $false
            has_link_annotations  = $false
            has_outlines          = $false
            builtin_xref          = $null
            builtin_page_count    = $null
            pdfinfo               = $null
            pdftotext             = $null
            pdftoppm              = $null
            qpdf_check            = "skipped_disabled"
            page_count            = $null
            page_size_pt          = $null
            errors                = @("Output PDF is empty (0 bytes).")
            warnings              = @()
            assertion_errors      = @()
            assertion_notes       = @()
        }
    }

    $raw = $script:Latin1.GetString($bytes)
    $headerVersion = $null
    if ($raw -match '^%PDF-(\d+\.\d+)') {
        $headerVersion = $Matches[1]
    } else {
        $errors.Add("Missing %PDF-x.y header at byte 0.")
    }
    $hasEof = ($raw -match '%%EOF\s*$')
    if (-not $hasEof) {
        $errors.Add("Missing %%EOF marker at end of file.")
    }
    $hasObjStm = ($raw -match '/Type\s*/ObjStm\b')
    $hasLinks = ($raw -match '/Subtype\s*/Link\b')
    $hasOutlines = ($raw -match '/Type\s*/Outlines\b')

    $xref = Test-PdfXrefBuiltin -Bytes $bytes -Raw $raw
    foreach ($xe in @($xref.errors)) { $errors.Add("xref: $xe") }
    foreach ($xw in @($xref.warnings)) { $warnings.Add("xref: $xw") }

    $builtinPageCount = $null
    if ($xref.valid -and $null -ne $xref.root_ref -and $xref.offset_map.ContainsKey([int]$xref.root_ref)) {
        $rootObj = Parse-PdfObjectAt -Bytes $bytes -Raw $raw -Offset ([int]$xref.offset_map[[int]$xref.root_ref]) -OffsetMap $xref.offset_map
        if ($null -ne $rootObj -and $rootObj.dict -match '/Pages\s+(\d+)\s+\d+\s+R') {
            $pagesNum = [int]$Matches[1]
            if ($xref.offset_map.ContainsKey($pagesNum)) {
                $pagesObj = Parse-PdfObjectAt -Bytes $bytes -Raw $raw -Offset ([int]$xref.offset_map[$pagesNum]) -OffsetMap $xref.offset_map
                if ($null -ne $pagesObj -and $pagesObj.dict -match '/Count\s+(\d+)') {
                    $builtinPageCount = [int]$Matches[1]
                }
            }
        }
    }

    # pdfinfo
    $pdfinfoObj = $null
    $pageCount = $builtinPageCount
    $pageSizePt = $null
    if ($null -ne $Tools.pdfinfo) {
        $piRes = Invoke-ProcessCaptured -Executable $Tools.pdfinfo -Arguments @($PdfPath) -WorkingDirectory $CaseOutDir -TimeoutSec $TimeoutSec
        $piDump = $piRes.stdout
        if (-not [string]::IsNullOrWhiteSpace($piRes.stderr)) {
            $piDump += "`n[stderr]`n" + $piRes.stderr
        }
        Write-Utf8Text -Path (Join-Path $CaseOutDir "pdfinfo.txt") -Content $piDump
        $piPages = $null
        $piPdfVer = $null
        $piEncrypted = $null
        $piSize = $null
        if (-not $piRes.timed_out -and $piRes.exit_code -eq 0) {
            if ($piRes.stdout -match '(?m)^Pages:\s*(\d+)\s*$') {
                $piPages = [int]$Matches[1]
                if ($null -ne $builtinPageCount -and $builtinPageCount -ne $piPages) {
                    $errors.Add("pdfinfo Pages ($piPages) disagrees with built-in /Pages /Count ($builtinPageCount).")
                }
                $pageCount = $piPages
            }
            if ($piRes.stdout -match '(?m)^PDF version:\s*(\S+)\s*$') {
                $piPdfVer = $Matches[1]
            }
            if ($piRes.stdout -match '(?m)^Encrypted:\s*(.+?)\s*$') {
                $piEncrypted = $Matches[1]
            }
            if ($piRes.stdout -match '(?m)^Page size:\s*(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*pts') {
                $wPt = [double]::Parse($Matches[1], [System.Globalization.CultureInfo]::InvariantCulture)
                $hPt = [double]::Parse($Matches[2], [System.Globalization.CultureInfo]::InvariantCulture)
                $piSize = [PSCustomObject]@{ width = $wPt; height = $hPt }
                $pageSizePt = $piSize
            }
            $pdfinfoObj = [PSCustomObject]@{
                status      = "ok"
                exit_code   = $piRes.exit_code
                pages       = $piPages
                pdf_version = $piPdfVer
                encrypted   = $piEncrypted
                page_size   = $piSize
                stderr      = $piRes.stderr.Trim()
            }
        } else {
            $st = if ($piRes.timed_out) { "timeout" } else { "failed($($piRes.exit_code))" }
            $errors.Add("pdfinfo failed: $st $($piRes.stderr.Trim())")
            $pdfinfoObj = [PSCustomObject]@{
                status      = $st
                exit_code   = $piRes.exit_code
                pages       = $null
                pdf_version = $null
                encrypted   = $null
                page_size   = $null
                stderr      = $piRes.stderr.Trim()
            }
        }
    } else {
        $warnings.Add("pdfinfo not found.")
    }

    # pdftotext
    $pdftotextObj = $null
    $extractedText = ""
    if ($null -ne $Tools.pdftotext) {
        $ptRes = Invoke-ProcessCaptured -Executable $Tools.pdftotext -Arguments @("-enc", "UTF-8", $PdfPath, "-") -WorkingDirectory $CaseOutDir -TimeoutSec $TimeoutSec
        if (-not [string]::IsNullOrWhiteSpace($ptRes.stderr)) {
            Write-Utf8Text -Path (Join-Path $CaseOutDir "pdftotext.stderr.txt") -Content $ptRes.stderr
        }
        if (-not $ptRes.timed_out -and $ptRes.exit_code -eq 0) {
            $extractedText = $ptRes.stdout -replace "\r\n", "`n" -replace "\r", "`n"
            Write-Utf8Text -Path (Join-Path $CaseOutDir "extracted_text.txt") -Content $extractedText
            $pdftotextObj = [PSCustomObject]@{
                status      = "ok"
                exit_code   = $ptRes.exit_code
                char_count  = $extractedText.Length
                has_non_ws  = ($extractedText.Trim().Length -gt 0)
                stderr      = $ptRes.stderr.Trim()
            }
        } else {
            $st = if ($ptRes.timed_out) { "timeout" } else { "failed($($ptRes.exit_code))" }
            $errors.Add("pdftotext failed: $st $($ptRes.stderr.Trim())")
            $pdftotextObj = [PSCustomObject]@{
                status      = $st
                exit_code   = $ptRes.exit_code
                char_count  = 0
                has_non_ws  = $false
                stderr      = $ptRes.stderr.Trim()
            }
        }
    } else {
        $warnings.Add("pdftotext not found.")
    }

    # pdftoppm
    $pdftoppmObj = $null
    if (-not $NoRender) {
        if ($null -ne $Tools.pdftoppm) {
            $pagesDir = Join-Path $CaseOutDir "pages"
            New-Item -ItemType Directory -Path $pagesDir -Force | Out-Null
            $prefix = Join-Path $pagesDir "page"
            $pmRes = Invoke-ProcessCaptured -Executable $Tools.pdftoppm -Arguments @("-png", "-r", [string]$Dpi, $PdfPath, $prefix) -WorkingDirectory $CaseOutDir -TimeoutSec $TimeoutSec
            if (-not [string]::IsNullOrWhiteSpace($pmRes.stderr)) {
                Write-Utf8Text -Path (Join-Path $CaseOutDir "pdftoppm.stderr.txt") -Content $pmRes.stderr
            }
            if (-not $pmRes.timed_out -and $pmRes.exit_code -eq 0) {
                $pngFiles = @(Get-ChildItem -LiteralPath $pagesDir -File -Filter "page*.png" | Sort-Object Name)
                $pngInfos = New-Object System.Collections.Generic.List[object]
                $allValid = ($pngFiles.Count -gt 0)
                foreach ($pf in $pngFiles) {
                    $info = Read-PngInfo -PngPath $pf.FullName
                    $pngInfos.Add($info)
                    if (-not $info.valid) {
                        $allValid = $false
                        $errors.Add("Invalid rendered PNG '$($pf.Name)': $($info.error)")
                    }
                }
                if ($null -ne $pageCount -and $pngFiles.Count -ne $pageCount) {
                    $errors.Add("pdftoppm rendered $($pngFiles.Count) PNG(s), expected $pageCount page(s).")
                    $allValid = $false
                }
                if ($pngFiles.Count -eq 0) {
                    $errors.Add("pdftoppm produced zero PNG files.")
                }
                $pdftoppmObj = [PSCustomObject]@{
                    status    = if ($allValid) { "ok" } else { "invalid_output" }
                    exit_code = $pmRes.exit_code
                    dpi       = $Dpi
                    png_count = $pngFiles.Count
                    pngs      = @($pngInfos.ToArray())
                    stderr    = $pmRes.stderr.Trim()
                }
            } else {
                $st = if ($pmRes.timed_out) { "timeout" } else { "failed($($pmRes.exit_code))" }
                $errors.Add("pdftoppm failed: $st $($pmRes.stderr.Trim())")
                $pdftoppmObj = [PSCustomObject]@{
                    status    = $st
                    exit_code = $pmRes.exit_code
                    dpi       = $Dpi
                    png_count = 0
                    pngs      = @()
                    stderr    = $pmRes.stderr.Trim()
                }
            }
        } else {
            $warnings.Add("pdftoppm not found.")
        }
    } else {
        $pdftoppmObj = [PSCustomObject]@{
            status    = "skipped_by_flag"
            exit_code = $null
            dpi       = $Dpi
            png_count = 0
            pngs      = @()
            stderr    = ""
        }
    }

    # Manifest assertion checks on extracted text and geometry
    if ($null -ne $Assertions) {
        if (Has-Prop -Obj $Assertions -Name "min_pages") {
            $minPages = [int]$Assertions.min_pages
            if ($null -eq $pageCount -or $pageCount -lt $minPages) {
                $actualTxt = if ($null -eq $pageCount) { "unknown" } else { [string]$pageCount }
                $assertionErrors.Add("Expected at least $minPages page(s), got $actualTxt.")
            }
        }
        if (Has-Prop -Obj $Assertions -Name "page_size") {
            $wantSize = ([string]$Assertions.page_size).ToLowerInvariant()
            if ($null -eq $pageSizePt) {
                $assertionErrors.Add("Expected page_size '$wantSize', but page size could not be read.")
            } else {
                $targetW = $null; $targetH = $null
                if ($wantSize -eq "letter") { $targetW = 612.0; $targetH = 792.0 }
                elseif ($wantSize -eq "a4") { $targetW = 595.28; $targetH = 841.89 }
                if ($null -ne $targetW) {
                    if ([Math]::Abs($pageSizePt.width - $targetW) -gt 2.0 -or [Math]::Abs($pageSizePt.height - $targetH) -gt 2.0) {
                        $assertionErrors.Add("Expected page_size '$wantSize' (~${targetW}x${targetH} pt), got $($pageSizePt.width)x$($pageSizePt.height) pt.")
                    }
                }
            }
        }
        if ($null -ne $pdftotextObj -and $pdftotextObj.status -eq "ok") {
            $normExtracted = Normalize-ForDiagnosticHint -Text $extractedText
            if (Has-Prop -Obj $Assertions -Name "required_text") {
                foreach ($needleObj in @($Assertions.required_text)) {
                    $needle = [string]$needleObj
                    if (-not $extractedText.Contains($needle)) {
                        $normNeedle = Normalize-ForDiagnosticHint -Text $needle
                        if ($normNeedle.Length -gt 0 -and $normExtracted.Contains($normNeedle)) {
                            $assertionNotes.Add("required_text '$needle' matched only after ligature/NBSP/whitespace normalization.")
                            $assertionErrors.Add("Missing exact required_text: '$needle' (matched only after ligature/NBSP/whitespace normalization).")
                        } else {
                            $assertionErrors.Add("Missing required_text: '$needle'")
                        }
                    }
                }
            }
            if (Has-Prop -Obj $Assertions -Name "absent_text") {
                foreach ($bannedObj in @($Assertions.absent_text)) {
                    $banned = [string]$bannedObj
                    if ($extractedText.Contains($banned)) {
                        $assertionErrors.Add("Found forbidden absent_text: '$banned'")
                    }
                }
            }
        } elseif ((Has-Prop -Obj $Assertions -Name "required_text") -or (Has-Prop -Obj $Assertions -Name "absent_text")) {
            $assertionErrors.Add("Text assertions skipped because pdftotext did not succeed.")
        }
    }

    return [PSCustomObject]@{
        exists                = $true
        size_bytes            = $bytes.Length
        header_version        = $headerVersion
        has_eof               = $hasEof
        has_objstm            = $hasObjStm
        has_link_annotations  = $hasLinks
        has_outlines          = $hasOutlines
        builtin_xref          = [PSCustomObject]@{
            type             = $xref.type
            offset           = $xref.offset
            status           = $xref.status
            valid            = $xref.valid
            entries_total    = $xref.entries_total
            entries_in_use   = $xref.entries_in_use
            entries_verified = $xref.entries_verified
            trailer_size     = $xref.trailer_size
            root_ref         = $xref.root_ref
        }
        builtin_page_count    = $builtinPageCount
        pdfinfo               = $pdfinfoObj
        pdftotext             = $pdftotextObj
        pdftoppm              = $pdftoppmObj
        qpdf_check            = "skipped_disabled"
        page_count            = $pageCount
        page_size_pt          = $pageSizePt
        errors                = @($errors.ToArray())
        warnings              = @($warnings.ToArray())
        assertion_errors      = @($assertionErrors.ToArray())
        assertion_notes       = @($assertionNotes.ToArray())
    }
}

function Get-LatexLogSummary {
    param([string]$LogText)
    $missingPkgs = New-Object System.Collections.Generic.List[string]
    $missingChars = New-Object System.Collections.Generic.List[string]
    $undefWarnings = New-Object System.Collections.Generic.List[string]
    $dupLabels = New-Object System.Collections.Generic.List[string]
    $fatalLines = New-Object System.Collections.Generic.List[string]

    if ([string]::IsNullOrWhiteSpace($LogText)) {
        return [PSCustomObject]@{
            missing_packages       = @()
            missing_char_count     = 0
            missing_char_samples   = @()
            undefined_warnings     = @()
            duplicate_label_warns  = @()
            fatal_lines            = @()
        }
    }

    foreach ($m in [regex]::Matches($LogText, '(?m)File [\x60\x27]([^\x60\x27\r\n]+\.sty)[\x60\x27] not found\.')) {
        $pkg = $m.Groups[1].Value
        if (-not $missingPkgs.Contains($pkg)) { $missingPkgs.Add($pkg) }
    }
    foreach ($m in [regex]::Matches($LogText, "(?m)^Missing character: .*$")) {
        $missingChars.Add($m.Value.Trim())
    }
    foreach ($m in [regex]::Matches($LogText, "(?m)^LaTeX Warning: (?:Reference|Citation|There were undefined|There were multiply-defined).*$")) {
        $undefWarnings.Add($m.Value.Trim())
    }
    foreach ($m in [regex]::Matches($LogText, "(?m)^LaTeX Warning: Label .* multiply defined.*$")) {
        $dupLabels.Add($m.Value.Trim())
    }
    foreach ($m in [regex]::Matches($LogText, "(?m)^! .*$")) {
        $fatalLines.Add($m.Value.Trim())
    }

    $samples = @()
    if ($missingChars.Count -gt 0) {
        $take = [Math]::Min(5, $missingChars.Count)
        $samples = @($missingChars.GetRange(0, $take).ToArray())
    }

    return [PSCustomObject]@{
        missing_packages       = @($missingPkgs.ToArray())
        missing_char_count     = $missingChars.Count
        missing_char_samples   = $samples
        undefined_warnings     = @($undefWarnings.ToArray())
        duplicate_label_warns  = @($dupLabels.ToArray())
        fatal_lines            = @($fatalLines.ToArray())
    }
}

function Try-ParsePositiveInt64 {
    param(
        [object]$Value,
        [ref]$Result
    )
    $Result.Value = [int64]0
    if ($null -eq $Value) { return $false }
    if ($Value -is [bool]) { return $false }
    if ($Value -is [int] -or $Value -is [long] -or $Value -is [int16] -or $Value -is [byte] -or $Value -is [uint16] -or $Value -is [uint32]) {
        $n = [int64]$Value
        if ($n -ge 1) {
            $Result.Value = $n
            return $true
        }
        return $false
    }
    if ($Value -is [string]) {
        $trimmed = $Value.Trim()
        if ($trimmed -match '^[0-9]+$') {
            [int64]$parsed = 0
            if ([int64]::TryParse($trimmed, [System.Globalization.NumberStyles]::None, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$parsed) -and $parsed -ge 1) {
                $Result.Value = $parsed
                return $true
            }
        }
    }
    return $false
}

function Join-ConservativeTexWraps {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return "" }
    $lines = $Text -split "\r\n|\n|\r"
    if ($lines.Length -le 1) { return $Text }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append($lines[0])
    for ($i = 0; $i -lt ($lines.Length - 1); $i++) {
        $cur = $lines[$i]
        $next = $lines[$i + 1]
        if ($cur.Length -eq 79 -and $next.Length -gt 0 -and
            -not [char]::IsWhiteSpace($cur[78]) -and
            -not [char]::IsWhiteSpace($next[0])) {
            [void]$sb.Append($next)
        } else {
            [void]$sb.Append("`n")
            [void]$sb.Append($next)
        }
    }
    return $sb.ToString()
}

function Test-ReferenceDiagnostics {
    param(
        [string]$CombinedOutput,
        [object]$Assertions
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $notes = New-Object System.Collections.Generic.List[string]
    if ($null -eq $Assertions) {
        return [PSCustomObject]@{ errors = @(); notes = @() }
    }
    if ($null -eq $CombinedOutput) {
        $CombinedOutput = ""
    }

    $hasLine = $false
    [int64]$line = 0
    $lineInvalid = $false
    if (Has-Prop -Obj $Assertions -Name "expected_line") {
        $rawLine = $Assertions.expected_line
        if ($null -ne $rawLine) {
            if (Try-ParsePositiveInt64 -Value $rawLine -Result ([ref]$line)) {
                $hasLine = $true
            } else {
                $lineInvalid = $true
                $errors.Add("Invalid expected_line value: '$rawLine'.")
            }
        }
    }

    $hasCol = $false
    [int64]$col = 0
    if (Has-Prop -Obj $Assertions -Name "expected_column") {
        $rawCol = $Assertions.expected_column
        if ($null -ne $rawCol) {
            if (Try-ParsePositiveInt64 -Value $rawCol -Result ([ref]$col)) {
                $hasCol = $true
            } else {
                $errors.Add("Invalid expected_column value: '$rawCol'.")
            }
        }
    }

    if ($hasCol -and -not $hasLine -and -not $lineInvalid) {
        $errors.Add("expected_column $col requires expected_line context.")
    }

    $lineMatched = $false
    $lineColMatched = $false
    $lineOnlyMatched = $false
    $lineErrorEmitted = $false

    if ($hasLine) {
        $texLineMatch = ($CombinedOutput -match "(?m)^l\.${line}\b")
        if ($hasCol) {
            $patColon = "(?<!\d):${line}:${col}(?::|\b)"
            $patWords = "(?i)\bline\s+${line}\b[^\r\n]{0,40}\bcol(?:umn)?\s+${col}\b"
            $lineColMatched = (($CombinedOutput -match $patColon) -or ($CombinedOutput -match $patWords))
            $lineOnlyMatched = $texLineMatch
            $lineMatched = ($lineColMatched -or $lineOnlyMatched)
            if (-not $lineColMatched) {
                if ($lineOnlyMatched) {
                    $notes.Add("TeX reported line via 'l.$line' (TeX does not emit column $col in standard nonstopmode format).")
                } else {
                    $errors.Add("Missing expected line $line (column $col).")
                    $lineErrorEmitted = $true
                }
            }
        } else {
            $patColonLine = "(?<!\d):${line}(?::|\b)"
            $patWordsLine = "(?i)\bline\s+${line}\b"
            $lineMatched = ($texLineMatch -or ($CombinedOutput -match $patColonLine) -or ($CombinedOutput -match $patWordsLine))
            if (-not $lineMatched) {
                $errors.Add("Missing expected line $line.")
                $lineErrorEmitted = $true
            }
        }
    }

    $unwrapped = $null
    $seenTokens = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    $seenNumericTokens = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)

    if ((Has-Prop -Obj $Assertions -Name "required_diagnostics") -and $null -ne $Assertions.required_diagnostics) {
        foreach ($tokObj in @($Assertions.required_diagnostics)) {
            if ($null -eq $tokObj) {
                $errMsg = "Null required diagnostic token is not allowed."
                if (-not $errors.Contains($errMsg)) { $errors.Add($errMsg) }
                continue
            }
            $tok = [string]$tokObj
            if ([string]::IsNullOrWhiteSpace($tok)) {
                $errMsg = "Empty required diagnostic token is not allowed."
                if (-not $errors.Contains($errMsg)) { $errors.Add($errMsg) }
                continue
            }
            if (-not $seenTokens.Add($tok)) {
                continue
            }

            $tokTrimmed = $tok.Trim()
            if ($tokTrimmed -match '^[0-9]+$') {
                if (-not $seenNumericTokens.Add($tokTrimmed)) {
                    continue
                }
                # Bare numeric tokens are never satisfied by arbitrary substring matching.
                if (-not $hasLine) {
                    if (-not $lineInvalid) {
                        $errors.Add("Bare numeric required diagnostic token '$tok' requires expected_line context.")
                    }
                    continue
                }
                if ($tokTrimmed -ceq [string]$line) {
                    # Evaluated via expected_line (and expected_column) context above.
                    # Do not emit a duplicate error if the line check already failed.
                    if (-not $lineMatched -and -not $lineErrorEmitted) {
                        $errors.Add("Missing required diagnostic line token: '$tok'")
                    }
                    continue
                }
                if ($hasCol -and ($tokTrimmed -ceq [string]$col)) {
                    if (-not $lineColMatched -and -not $lineErrorEmitted) {
                        $errors.Add("Missing required diagnostic token '$tok' (expected_column $col was not reported with expected_line $line).")
                    }
                    continue
                }
                $expectedDesc = if ($hasCol) { "expected_line $line or expected_column $col" } else { "expected_line $line" }
                $errors.Add("Unsupported bare numeric required diagnostic token '$tok' (does not match $expectedDesc).")
                continue
            }

            if (-not $CombinedOutput.Contains($tok)) {
                if ($null -eq $unwrapped) {
                    # Lazily join only conservative 79-column TeX line wraps as a diagnostic hint.
                    $unwrapped = Join-ConservativeTexWraps -Text $CombinedOutput
                }
                if ($unwrapped.Contains($tok)) {
                    $notes.Add("Diagnostic token '$tok' appeared wrapped across a 79-column TeX line break in output.")
                } else {
                    $errors.Add("Missing required diagnostic token: '$tok'")
                }
            }
        }
    }

    return [PSCustomObject]@{
        errors = @($errors.ToArray())
        notes  = @($notes.ToArray())
    }
}

function Escape-MdCell {
    param([string]$Text)
    if ($null -eq $Text) { return "" }
    return (($Text -replace '\|', '\|') -replace '\r?\n', ' ').Trim()
}

function ConvertTo-MarkdownReport {
    param([object]$Report)
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.AppendLine("# BloodTex Reference Oracle Run Report")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("- Generated (UTC): $($Report.generated_utc)")
    [void]$sb.AppendLine("- Mode: $($Report.mode)")
    [void]$sb.AppendLine("- Parity claimed: $($Report.parity_claimed)")
    [void]$sb.AppendLine("- Corpus verified: $($Report.corpus_verified)")
    [void]$sb.AppendLine("- Blood 0.0.22 full project verification: pending (``$($Report.blood_022_full_project_verified)``)")
    [void]$sb.AppendLine("- QPDF executed: ``$($Report.qpdf_used)`` (skipped per policy; manual extraction shell untouched)")
    [void]$sb.AppendLine("- Manifest SHA-256 (before): ``$($Report.manifest_sha256_before)``")
    [void]$sb.AppendLine("- Manifest SHA-256 (after): ``$($Report.manifest_sha256_after)``")
    [void]$sb.AppendLine("- Summary: total=$($Report.summary.manifest_total) | selected=$($Report.summary.selected) | executed=$($Report.summary.executed) | passed=$($Report.summary.passed) | assertion_mismatch=$($Report.summary.assertion_mismatch) | missing_package=$($Report.summary.missing_package) | compile_failed=$($Report.summary.compile_failed) | pdf_check_failed=$($Report.summary.pdf_check_failed) | unexpected_exit=$($Report.summary.unexpected_exit)")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("## Tools")
    [void]$sb.AppendLine("")
    foreach ($prop in $Report.tools.PSObject.Properties) {
        $v = $prop.Value
        [void]$sb.AppendLine("- ``$($prop.Name)``: ``$($v.path)`` ($($v.version))")
    }
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("## Cases")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("| ID | Engine | Expected Exit | Passes (run/req) | Exit Codes | Status | Pages | Size (pt) | XRef | PNGs | Missing Chars | Details |")
    [void]$sb.AppendLine("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ---: | --- |")
    foreach ($r in $Report.cases) {
        $passCodes = @($r.passes | ForEach-Object { if ($_.timed_out) { "TO" } else { [string]$_.exit_code } }) -join ","
        if ([string]::IsNullOrEmpty($passCodes)) { $passCodes = "-" }
        $pages = if ($null -ne $r.pdf -and $null -ne $r.pdf.page_count) { [string]$r.pdf.page_count } else { "-" }
        $size = if ($null -ne $r.pdf -and $null -ne $r.pdf.page_size_pt) { "$($r.pdf.page_size_pt.width)x$($r.pdf.page_size_pt.height)" } else { "-" }
        $xref = if ($null -ne $r.pdf -and $null -ne $r.pdf.builtin_xref) { "$($r.pdf.builtin_xref.type)" } else { "-" }
        $pngs = if ($null -ne $r.pdf -and $null -ne $r.pdf.pdftoppm) { "$($r.pdf.pdftoppm.png_count)/$($r.pdf.pdftoppm.status)" } else { "-" }
        $mchars = if ($null -ne $r.log_summary) { [string]$r.log_summary.missing_char_count } else { "-" }
        $detailParts = New-Object System.Collections.Generic.List[string]
        foreach ($e in @($r.errors)) { $detailParts.Add($e) }
        foreach ($n in @($r.notes)) { $detailParts.Add("NOTE: $n") }
        foreach ($w in @($r.warnings)) { $detailParts.Add("WARN: $w") }
        $details = Escape-MdCell -Text ($detailParts -join "; ")
        [void]$sb.AppendLine("| ``$($r.id)`` | $($r.reference_engine) | $($r.expected_exit) | $($r.passes_executed)/$($r.passes_required) | $passCodes | $($r.status) | $pages | $size | $xref | $pngs | $mchars | $details |")
    }
    return $sb.ToString()
}

# --- Main ---

if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    Write-Error "Manifest not found: $ManifestPath"
    exit 2
}

$manifestShaBefore = Get-Sha256Hex -Path $ManifestPath
$manifest = (Read-Utf8Text -Path $ManifestPath) | ConvertFrom-Json
$integrity = Test-ManifestIntegrity -Manifest $manifest -RootDir $RepoRoot
if (-not $integrity.valid) {
    Write-Host "MANIFEST_INVALID" -ForegroundColor Red
    foreach ($err in @($integrity.errors)) {
        Write-Host "  ERROR: $err" -ForegroundColor Red
    }
    exit 1
}

try {
    $tools = Get-ReferenceTools
} catch {
    [Console]::Error.WriteLine("ERROR: " + $_.Exception.Message)
    exit 2
}
$allCases = @($manifest.cases)

# Normalize comma-separated lists passed via powershell.exe -File.
$caseIdFilter = @($CaseId | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
$categoryFilter = @($Category | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })

$selectedCases = New-Object System.Collections.Generic.List[object]
foreach ($c in $allCases) {
    if ($caseIdFilter.Count -gt 0 -and ($caseIdFilter -notcontains [string]$c.id)) { continue }
    if ($categoryFilter.Count -gt 0 -and ($categoryFilter -notcontains [string]$c.category)) { continue }
    if ($Milestone.Count -gt 0 -and ($Milestone -notcontains [int]$c.milestone)) { continue }
    $selectedCases.Add($c)
}

if ($selectedCases.Count -eq 0) {
    Write-Host "ERROR: No cases matched the provided filters." -ForegroundColor Red
    exit 2
}

if ($ValidateManifestOnly) {
    Write-Host "MANIFEST_OK ($($allCases.Count) cases; $($integrity.warnings.Count) warning(s); qpdf_used=false; parity_claimed=false)"
    foreach ($w in @($integrity.warnings)) { Write-Host "  WARN: $w" -ForegroundColor Yellow }
    Write-Host "Tools:"
    Write-Host "  pdflatex:  $($tools.pdflatex)"
    Write-Host "  xelatex:   $($tools.xelatex)"
    Write-Host "  pdfinfo:   $($tools.pdfinfo)"
    Write-Host "  pdftotext: $($tools.pdftotext)"
    Write-Host "  pdftoppm:  $($tools.pdftoppm)"
    Write-Host "  qpdf:      $($tools.qpdf)"
    exit 0
}

if (-not $DryRun) {
    $needPdflatex = (@($selectedCases | Where-Object { [string]$_.reference_engine -eq "pdflatex" }).Count -gt 0)
    $needXelatex = (@($selectedCases | Where-Object { [string]$_.reference_engine -eq "xelatex" }).Count -gt 0)
    if ($needPdflatex -and [string]::IsNullOrWhiteSpace($tools.pdflatex)) {
        Write-Error "pdflatex.exe not found. Supply -PdflatexPath."
        exit 2
    }
    if ($needXelatex -and [string]::IsNullOrWhiteSpace($tools.xelatex)) {
        Write-Error "xelatex.exe not found. Supply -XelatexPath."
        exit 2
    }
    if (-not (Test-Path -LiteralPath $OutputRoot)) {
        New-Item -ItemType Directory -Path $OutputRoot -Force | Out-Null
    }
}

$toolReport = [ordered]@{
    pdflatex  = [PSCustomObject]@{ path = if ($tools.pdflatex)  { $tools.pdflatex }  else { "NOT_FOUND" }; version = if ($DryRun) { "SKIPPED_DRY_RUN" } else { Get-ToolVersionLine -ExePath $tools.pdflatex  -VersionArg "--version" } }
    xelatex   = [PSCustomObject]@{ path = if ($tools.xelatex)   { $tools.xelatex }   else { "NOT_FOUND" }; version = if ($DryRun) { "SKIPPED_DRY_RUN" } else { Get-ToolVersionLine -ExePath $tools.xelatex   -VersionArg "--version" } }
    pdfinfo   = [PSCustomObject]@{ path = if ($tools.pdfinfo)   { $tools.pdfinfo }   else { "NOT_FOUND" }; version = if ($DryRun) { "SKIPPED_DRY_RUN" } else { Get-ToolVersionLine -ExePath $tools.pdfinfo   -VersionArg "-v" } }
    pdftotext = [PSCustomObject]@{ path = if ($tools.pdftotext) { $tools.pdftotext } else { "NOT_FOUND" }; version = if ($DryRun) { "SKIPPED_DRY_RUN" } else { Get-ToolVersionLine -ExePath $tools.pdftotext -VersionArg "-v" } }
    pdftoppm  = [PSCustomObject]@{ path = if ($tools.pdftoppm)  { $tools.pdftoppm }  else { "NOT_FOUND" }; version = if ($DryRun) { "SKIPPED_DRY_RUN" } else { Get-ToolVersionLine -ExePath $tools.pdftoppm  -VersionArg "-v" } }
    qpdf      = [PSCustomObject]@{ path = "DISABLED_NOT_EXECUTED"; version = "SKIPPED_BY_POLICY" }
}

$mode = if ($DryRun) { "dry_run" } else { "execute" }
$caseResults = New-Object System.Collections.Generic.List[object]
$counts = @{
    executed           = 0
    passed             = 0
    assertion_mismatch = 0
    missing_package    = 0
    compile_failed     = 0
    pdf_check_failed   = 0
    unexpected_exit    = 0
    pending            = 0
}

foreach ($c in $selectedCases) {
    $id = [string]$c.id
    $cat = [string]$c.category
    $expectedExit = [string]$c.expected_exit
    $passesRequired = [int]$c.passes_required
    $refEngine = [string]$c.reference_engine
    $assertions = Get-PropValue -Obj $c -Name "assertions" -Default $null
    $caseOutDir = Join-Path $OutputRoot $id
    $engineExe = if ($refEngine -eq "xelatex") { $tools.xelatex } else { $tools.pdflatex }
    $srcFull = Resolve-ChildPathStrict -BaseDir $RepoRoot -RelativePath ([string]$c.file)
    $srcLeaf = Split-Path -Leaf $srcFull
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($srcLeaf)

    if ($DryRun) {
        $planWork = Join-Path $caseOutDir "work"
        $planArgs = @("-interaction=nonstopmode", "-halt-on-error", "-disable-installer", "-disable-write18", "-output-directory=$caseOutDir", $srcLeaf)
        $planCmd = Format-CommandLine -Executable $(if ($engineExe) { $engineExe } else { "$refEngine.exe" }) -Arguments $planArgs
        $counts.pending++
        $caseResults.Add([PSCustomObject]@{
            id               = $id
            category         = $cat
            file             = [string]$c.file
            reference_engine = $refEngine
            expected_exit    = $expectedExit
            passes_required  = $passesRequired
            passes_executed  = 0
            status           = "dry_run_pending"
            output_dir       = $caseOutDir
            working_dir      = $planWork
            output_pdf       = (Join-Path $caseOutDir "$stem.pdf")
            planned_command  = $planCmd
            passes           = @()
            log_summary      = $null
            pdf              = $null
            errors           = @()
            notes            = @()
            warnings         = @()
        })
        Write-Host "[DRY-RUN] $id engine=$refEngine exit=$expectedExit passes=$passesRequired cwd='$planWork'"
        continue
    }

    $counts.executed++
    $stage = Stage-CaseWorkspace -Case $c -RootDir $RepoRoot -BaseOutputRoot $OutputRoot -CaseOutDir $caseOutDir
    $passRecords = New-Object System.Collections.Generic.List[object]
    $caseErrors = New-Object System.Collections.Generic.List[string]
    $caseNotes = New-Object System.Collections.Generic.List[string]
    $caseWarnings = New-Object System.Collections.Generic.List[string]
    $lastStdout = ""
    $lastStderr = ""
    $exitOk = $true
    $anyTimeout = $false

    $texArgs = @(
        "-interaction=nonstopmode",
        "-halt-on-error",
        "-disable-installer",
        "-disable-write18",
        "-output-directory=$($stage.case_out_dir)",
        $stage.input_arg
    )

    for ($p = 1; $p -le $passesRequired; $p++) {
        $res = Invoke-ProcessCaptured -Executable $engineExe -Arguments $texArgs -WorkingDirectory $stage.working_dir -TimeoutSec $TimeoutSeconds
        Write-Utf8Text -Path (Join-Path $stage.case_out_dir "pass$p.stdout.txt") -Content $res.stdout
        Write-Utf8Text -Path (Join-Path $stage.case_out_dir "pass$p.stderr.txt") -Content $res.stderr
        $lastStdout = $res.stdout
        $lastStderr = $res.stderr

        $passRecords.Add([PSCustomObject]@{
            pass        = $p
            command     = $res.command
            working_dir = $res.working_dir
            exit_code   = $res.exit_code
            timed_out   = $res.timed_out
            duration_ms = $res.duration_ms
            stdout_file = (Join-Path $stage.case_out_dir "pass$p.stdout.txt")
            stderr_file = (Join-Path $stage.case_out_dir "pass$p.stderr.txt")
            stderr_text = $res.stderr.Trim()
        })

        if ($res.timed_out) {
            $anyTimeout = $true
            $exitOk = $false
            $caseErrors.Add("Pass $p timed out after ${TimeoutSeconds}s.")
            break
        }
        if ($expectedExit -eq "zero" -and $res.exit_code -ne 0) {
            $exitOk = $false
            $caseErrors.Add("Pass $p exited $($res.exit_code); expected 0.")
            if ($p -lt $passesRequired) {
                $caseNotes.Add("Skipped pass $($p + 1) because pass $p failed.")
            }
            break
        }
        if ($expectedExit -eq "nonzero" -and $res.exit_code -eq 0) {
            $exitOk = $false
            $caseErrors.Add("Pass $p exited 0; expected nonzero exit.")
        }
    }

    $logText = Read-LogTextSafe -Path $stage.log_path
    $logSummary = Get-LatexLogSummary -LogText $logText
    $combined = $lastStdout + "`n`n" + $lastStderr + "`n`n" + $logText

    $diagCheck = Test-ReferenceDiagnostics -CombinedOutput $combined -Assertions $assertions
    foreach ($dn in @($diagCheck.notes)) { $caseNotes.Add($dn) }

    if ($logSummary.missing_char_count -gt 0) {
        $caseWarnings.Add("TeX log reported $($logSummary.missing_char_count) missing character warning(s).")
    }

    $pdfResult = $null
    $status = "passed"

    if ($expectedExit -eq "zero") {
        if (-not $exitOk) {
            if (@($logSummary.missing_packages).Count -gt 0) {
                $status = "missing_package"
                $caseErrors.Add("Missing LaTeX package(s) under -disable-installer: " + (@($logSummary.missing_packages) -join ", "))
            } else {
                $status = "compile_failed"
                if (@($logSummary.fatal_lines).Count -gt 0) {
                    $caseErrors.Add("TeX fatal: " + (@($logSummary.fatal_lines) -join " | "))
                }
            }
        } else {
            $pdfResult = Inspect-ReferencePdf -PdfPath $stage.output_pdf -CaseOutDir $stage.case_out_dir -Assertions $assertions -Tools $tools -NoRender:$SkipRender -Dpi $RenderDpi -TimeoutSec $TimeoutSeconds
            foreach ($pe in @($pdfResult.errors)) { $caseErrors.Add($pe) }
            foreach ($pw in @($pdfResult.warnings)) { $caseWarnings.Add($pw) }
            foreach ($an in @($pdfResult.assertion_notes)) { $caseNotes.Add($an) }
            if (@($pdfResult.errors).Count -gt 0) {
                $status = "pdf_check_failed"
            } elseif (@($pdfResult.assertion_errors).Count -gt 0 -or @($diagCheck.errors).Count -gt 0) {
                $status = "assertion_mismatch"
                foreach ($ae in @($pdfResult.assertion_errors)) { $caseErrors.Add($ae) }
                foreach ($de in @($diagCheck.errors)) { $caseErrors.Add($de) }
            }
        }
    } else {
        # Negative case (expected_exit = nonzero)
        $leftPdf = Test-Path -LiteralPath $stage.output_pdf
        if ($leftPdf) {
            $caseWarnings.Add("Negative case left output PDF file: $($stage.output_pdf)")
        }
        if (-not $exitOk) {
            $status = "unexpected_exit"
            foreach ($de in @($diagCheck.errors)) { $caseErrors.Add($de) }
        } elseif (@($diagCheck.errors).Count -gt 0) {
            $status = "assertion_mismatch"
            foreach ($de in @($diagCheck.errors)) { $caseErrors.Add($de) }
        }
    }

    $counts[$status]++
    $color = if ($status -eq "passed") { "Green" } elseif ($status -eq "assertion_mismatch") { "Yellow" } else { "Red" }
    $detail = if ($caseErrors.Count -gt 0) { " :: " + ($caseErrors -join " | ") } elseif ($caseNotes.Count -gt 0) { " :: NOTE: " + ($caseNotes -join " | ") } elseif ($caseWarnings.Count -gt 0) { " :: WARN: " + ($caseWarnings -join " | ") } else { "" }
    Write-Host "[$($status.ToUpperInvariant())] $id ($refEngine)$detail" -ForegroundColor $color

    $caseResults.Add([PSCustomObject]@{
        id               = $id
        category         = $cat
        file             = [string]$c.file
        reference_engine = $refEngine
        expected_exit    = $expectedExit
        passes_required  = $passesRequired
        passes_executed  = $passRecords.Count
        status           = $status
        exit_ok          = $exitOk
        timed_out        = $anyTimeout
        output_dir       = $stage.case_out_dir
        working_dir      = $stage.working_dir
        output_pdf       = $stage.output_pdf
        log_path         = if (Test-Path -LiteralPath $stage.log_path) { $stage.log_path } else { $null }
        staged_aux       = $stage.staged_aux
        passes           = @($passRecords.ToArray())
        log_summary      = $logSummary
        pdf              = $pdfResult
        errors           = @($caseErrors.ToArray())
        notes            = @($caseNotes.ToArray())
        warnings         = @($caseWarnings.ToArray())
    })
}

$manifestShaAfter = Get-Sha256Hex -Path $ManifestPath
if ($manifestShaBefore -ne $manifestShaAfter) {
    Write-Error "Unexpected manifest SHA-256 change during run!"
    exit 3
}

$report = [PSCustomObject]@{
    schema_version                  = 1
    generated_utc                   = [DateTime]::UtcNow.ToString("o")
    mode                            = $mode
    toolchain_target                = [string](Get-PropValue -Obj $manifest -Name "toolchain_target" -Default "")
    manifest_path                   = $ManifestPath
    manifest_sha256_before          = $manifestShaBefore
    manifest_sha256_after           = $manifestShaAfter
    output_root                     = $OutputRoot
    parity_claimed                  = $false
    corpus_verified                 = $false
    blood_022_full_project_verified = $false
    qpdf_used                       = $false
    tools                           = [PSCustomObject]$toolReport
    summary                         = [PSCustomObject]@{
        manifest_total     = $allCases.Count
        selected           = $selectedCases.Count
        executed           = $counts.executed
        passed             = $counts.passed
        assertion_mismatch = $counts.assertion_mismatch
        missing_package    = $counts.missing_package
        compile_failed     = $counts.compile_failed
        pdf_check_failed   = $counts.pdf_check_failed
        unexpected_exit    = $counts.unexpected_exit
        pending            = $counts.pending
    }
    cases                           = @($caseResults.ToArray())
}

if (-not $DryRun) {
    Write-Utf8Text -Path $ReportPath -Content ($report | ConvertTo-Json -Depth 12)
    Write-Utf8Text -Path $MarkdownReportPath -Content (ConvertTo-MarkdownReport -Report $report)
    Write-Host ""
    Write-Host "SUMMARY: selected=$($selectedCases.Count) executed=$($counts.executed) passed=$($counts.passed) assertion_mismatch=$($counts.assertion_mismatch) missing_package=$($counts.missing_package) compile_failed=$($counts.compile_failed) pdf_check_failed=$($counts.pdf_check_failed) unexpected_exit=$($counts.unexpected_exit)"
    Write-Host "REPORTS: $ReportPath | $MarkdownReportPath"
    Write-Host "FLAGS: parity_claimed=false corpus_verified=false blood_022_full_project_verified=false qpdf_used=false manifest_unchanged=$($manifestShaBefore -eq $manifestShaAfter)"
} else {
    Write-Host ""
    Write-Host "DRY_RUN_OK: selected=$($selectedCases.Count)/$($allCases.Count) executed=0 qpdf_used=false parity_claimed=false"
}

$nonPassCount = $counts.assertion_mismatch + $counts.missing_package + $counts.compile_failed + $counts.pdf_check_failed + $counts.unexpected_exit
if ($nonPassCount -gt 0) {
    exit 1
}
exit 0
