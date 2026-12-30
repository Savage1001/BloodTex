<#
.SYNOPSIS
    Runs the BloodTex parity corpus defined in tests/parity/manifest.json.

.DESCRIPTION
    Executes a built bloodtex CLI executable across the 42 parity corpus cases
    (or a filtered subset) using isolated per-case output and staging directories.
    Validates expected exit codes, required/absent extracted text, diagnostic
    tokens and source locations, and PDF markers/xref/page geometry.

    This script never modifies tests/parity/manifest.json, corpus fixtures,
    Blood sources, or git state, and never claims parity automatically.
    Compatible with Windows PowerShell 5.1 and PowerShell 7+.
#>
[CmdletBinding()]
param(
    [string]$BloodTexPath = "",
    [string]$ManifestPath = "",
    [string]$RepoRoot = "",
    [string]$OutputRoot = "",
    [string[]]$CaseId = @(),
    [string[]]$Category = @(),
    [int[]]$Milestone = @(),
    [switch]$ValidateManifestOnly,
    [switch]$DryRun,
    [switch]$UseSourceWorkingDir,
    [switch]$NoExternalTools,
    [string]$QpdfPath = "",
    [int]$TimeoutSeconds = 60,
    [string]$ReportPath = "",
    [string]$MarkdownReportPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $PSScriptRoot "manifest.json"
}
if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
} else {
    $RepoRoot = (Resolve-Path $RepoRoot).Path
}
if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
    $OutputRoot = Join-Path $RepoRoot "out\parity"
}
if ([string]::IsNullOrWhiteSpace($ReportPath)) {
    $ReportPath = Join-Path $OutputRoot "results.json"
}
if ([string]::IsNullOrWhiteSpace($MarkdownReportPath)) {
    $MarkdownReportPath = Join-Path $OutputRoot "results.md"
}
if ($TimeoutSeconds -lt 1) {
    throw "TimeoutSeconds must be >= 1."
}

$script:Latin1 = [System.Text.Encoding]::GetEncoding(28591)
$script:WinAnsi = [System.Text.Encoding]::GetEncoding(1252)
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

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
        if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
            $timedOut = $true
            try { $proc.Kill() } catch {}
            [void]$proc.WaitForExit(5000)
        }
        $sw.Stop()
        if ($stdoutTask.Wait(5000)) {
            $stdout = $stdoutTask.Result
        }
        if ($stderrTask.Wait(5000)) {
            $stderr = $stderrTask.Result
        }
        if (-not $timedOut) {
            $exitCode = $proc.ExitCode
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

function Resolve-ExplicitQpdfPath {
    param([string]$Path)
    # Note: Symlink/reparse-point and PE validation are intentionally omitted;
    # synthetic placeholder qpdf.exe files are valid for selftest checks.
    # Mapped-drive and extended-path (\\?\...) support is deferred.
    if ($null -eq $Path -or $Path.Length -eq 0) {
        return $null
    }
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "Invalid -QpdfPath: value cannot be whitespace-only."
    }
    if ($Path -ne $Path.Trim()) {
        throw "Invalid -QpdfPath: path must not have leading or trailing whitespace."
    }
    if ($Path -match '[\x00-\x1f\x7f]') {
        throw "Invalid -QpdfPath: path contains control characters."
    }
    $invalidChars = [System.IO.Path]::GetInvalidPathChars()
    if ($Path.IndexOfAny($invalidChars) -ge 0) {
        throw "Invalid -QpdfPath: path contains invalid path characters: $Path"
    }
    if ($Path -match '^[\\/]{2}') {
        throw "Invalid -QpdfPath: expected a local Windows filesystem path to qpdf.exe: $Path"
    }
    if ($Path.IndexOf('*') -ge 0 -or $Path.IndexOf('?') -ge 0) {
        throw "Invalid -QpdfPath: wildcards are not allowed: $Path"
    }
    if ($Path -match '^[\\/]') {
        throw "Invalid -QpdfPath: root-relative paths lacking a drive root are not allowed: $Path"
    }
    if ($Path -match '^[A-Za-z]:(?![\\/])') {
        throw "Invalid -QpdfPath: drive-relative paths are not allowed: $Path"
    }
    if ($Path.EndsWith('.')) {
        throw "Invalid -QpdfPath: path must not end with a period: $Path"
    }
    if ($Path -match '^[A-Za-z]:') {
        if ($Path.Length -ge 3 -and $Path.IndexOf(':', 2) -ge 0) {
            throw "Invalid -QpdfPath: alternate data stream or unexpected ':' is not allowed: $Path"
        }
    } elseif ($Path.IndexOf(':') -ge 0) {
        throw "Invalid -QpdfPath: alternate data stream or unexpected ':' is not allowed: $Path"
    }

    try {
        $candidate = if ($Path -match '^[A-Za-z]:[\\/]') {
            [System.IO.Path]::GetFullPath($Path)
        } elseif ([System.IO.Path]::IsPathRooted($Path)) {
            throw "root-relative paths lacking a drive root are not allowed."
        } else {
            [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($PWD.ProviderPath, $Path))
        }
    } catch {
        throw "Invalid -QpdfPath '$Path': $($_.Exception.Message)"
    }

    if ($candidate.Length -ge 3 -and $candidate.IndexOf(':', 2) -ge 0) {
        throw "Invalid -QpdfPath: alternate data stream or unexpected ':' is not allowed: $Path"
    }
    if ($candidate -notmatch '^[A-Za-z]:\\') {
        throw "Invalid -QpdfPath: expected a local Windows filesystem path to qpdf.exe: $Path"
    }
    $leaf = [System.IO.Path]::GetFileName($candidate)
    if ($leaf -ine "qpdf.exe") {
        throw "Invalid -QpdfPath: executable file name must be 'qpdf.exe', got '$leaf'."
    }
    if (Test-Path -LiteralPath $candidate -PathType Container) {
        throw "Invalid -QpdfPath: path is a directory, not a file: $candidate"
    }
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf) -or -not [System.IO.File]::Exists($candidate)) {
        throw "Explicit qpdf executable not found: $candidate"
    }
    $item = Get-Item -LiteralPath $candidate -Force -ErrorAction Stop
    if ($item.PSIsContainer) {
        throw "Invalid -QpdfPath: path is a directory, not a file: $candidate"
    }
    return [System.IO.Path]::GetFullPath($item.FullName)
}

function Find-ExternalTools {
    param(
        [switch]$Disabled,
        [string]$QpdfPath = ""
    )
    $names = @("pdftotext", "pdfinfo", "qpdf", "pdftoppm", "pdflatex", "xelatex")
    $result = [ordered]@{}
    foreach ($name in $names) {
        if ($Disabled) {
            $result[$name] = $null
        } elseif ($name -eq "qpdf" -and -not [string]::IsNullOrEmpty($QpdfPath)) {
            $result[$name] = Resolve-ExplicitQpdfPath -Path $QpdfPath
        } else {
            $cmd = Get-Command -Name $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($null -ne $cmd -and -not [string]::IsNullOrEmpty($cmd.Source)) {
                $result[$name] = $cmd.Source
            } else {
                $result[$name] = $null
            }
        }
    }
    return [PSCustomObject]$result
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
            errors   = $errors.ToArray()
            warnings = $warnings.ToArray()
        }
    }

    $cases = @($Manifest.cases)
    $declaredTotal = Get-PropValue -Obj $Manifest -Name "total_cases" -Default -1
    if ($cases.Count -ne $declaredTotal) {
        $errors.Add("total_cases mismatch: declared=$declaredTotal actual=$($cases.Count)")
    }

    $seenIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    $catCounts = @{}
    $nonPending = 0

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

        $cat = [string](Get-PropValue -Obj $c -Name "category" -Default "")
        if (-not $catCounts.ContainsKey($cat)) { $catCounts[$cat] = 0 }
        $catCounts[$cat]++

        $expectedExit = [string](Get-PropValue -Obj $c -Name "expected_exit" -Default "")
        if ($expectedExit -ne "zero" -and $expectedExit -ne "nonzero") {
            $errors.Add("Case '$id' has invalid expected_exit: '$expectedExit'")
        }

        $passes = [int](Get-PropValue -Obj $c -Name "passes_required" -Default 0)
        if ($passes -lt 1) {
            $errors.Add("Case '$id' has invalid passes_required: $passes")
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

        $status = [string](Get-PropValue -Obj $c -Name "status" -Default "")
        if ($status -ne "pending_unverified") {
            $nonPending++
        }
    }

    if (Has-Prop -Obj $Manifest -Name "auxiliary_fixtures") {
        foreach ($fx in @($Manifest.auxiliary_fixtures)) {
            $fxRel = [string]$fx
            try {
                $fxFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath $fxRel
                if (-not (Test-Path -LiteralPath $fxFull -PathType Leaf)) {
                    $errors.Add("Missing declared auxiliary_fixture: $fxRel")
                }
            } catch {
                $errors.Add("Invalid auxiliary_fixture path '$fxRel': $($_.Exception.Message)")
            }
        }
    }

    if (Has-Prop -Obj $Manifest -Name "categories") {
        foreach ($prop in $Manifest.categories.PSObject.Properties) {
            $actual = if ($catCounts.ContainsKey($prop.Name)) { $catCounts[$prop.Name] } else { 0 }
            if ($actual -ne [int]$prop.Value) {
                $errors.Add("Category count mismatch for '$($prop.Name)': declared=$($prop.Value) actual=$actual")
            }
        }
        foreach ($k in $catCounts.Keys) {
            if (-not (Has-Prop -Obj $Manifest.categories -Name $k)) {
                $errors.Add("Category '$k' present in cases but missing from manifest.categories")
            }
        }
    }

    if ($nonPending -gt 0) {
        $warnings.Add("$nonPending case(s) in manifest are no longer marked pending_unverified.")
    }
    if ((Get-PropValue -Obj $Manifest -Name "parity_claimed" -Default $false) -eq $true) {
        $warnings.Add("manifest.parity_claimed is true.")
    }

    return [PSCustomObject]@{
        valid    = ($errors.Count -eq 0)
        errors   = $errors.ToArray()
        warnings = $warnings.ToArray()
        counts   = $catCounts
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

    # Find endobj or stream without jumping past endobj of another object.
    $searchLen = [Math]::Min(131072, $Raw.Length - $bodyStart)
    $search = $Raw.Substring($bodyStart, $searchLen)
    $endObjMatch = [regex]::Match($search, '(?s)\bendobj\b')
    $streamMatch = [regex]::Match($search, '>>\s*stream(?:\r\n|\n)')

    $hasStream = $false
    $dictText = ""
    $streamStart = -1
    $streamEnd = -1

    if ($streamMatch.Success -and ((-not $endObjMatch.Success) -or ($streamMatch.Index -lt $endObjMatch.Index))) {
        $hasStream = $true
        $dictText = $Raw.Substring($bodyStart, $streamMatch.Index + 2)
        $streamStart = $bodyStart + $streamMatch.Index + $streamMatch.Length

        $declaredLen = $null
        $lenDirect = [regex]::Match($dictText, '/Length\s+(\d+)(?!\s+\d+\s+R)\b')
        if ($lenDirect.Success) {
            $declaredLen = [int64]$lenDirect.Groups[1].Value
        } else {
            $lenIndirect = [regex]::Match($dictText, '/Length\s+(\d+)\s+(\d+)\s+R\b')
            if ($lenIndirect.Success -and $null -ne $OffsetMap) {
                $lenObjNum = [int]$lenIndirect.Groups[1].Value
                if ($OffsetMap.ContainsKey($lenObjNum)) {
                    $lenOff = [int]$OffsetMap[$lenObjNum]
                    $lenSlice = $Raw.Substring($lenOff, [Math]::Min(80, $Raw.Length - $lenOff))
                    $lm = [regex]::Match($lenSlice, '^\d+\s+\d+\s+obj\s+(\d+)\s+endobj')
                    if ($lm.Success) {
                        $declaredLen = [int64]$lm.Groups[1].Value
                    }
                }
            }
        }

        if ($null -ne $declaredLen -and $declaredLen -ge 0 -and ($streamStart + $declaredLen) -le $Bytes.Length) {
            $streamEnd = [int]($streamStart + $declaredLen)
        } else {
            $esIdx = $Raw.IndexOf("endstream", $streamStart, [System.StringComparison]::Ordinal)
            if ($esIdx -ge $streamStart) {
                $trimEnd = $esIdx
                if ($trimEnd -ge $streamStart + 2 -and $Bytes[$trimEnd - 2] -eq 13 -and $Bytes[$trimEnd - 1] -eq 10) {
                    $trimEnd -= 2
                } elseif ($trimEnd -ge $streamStart + 1 -and ($Bytes[$trimEnd - 1] -eq 10 -or $Bytes[$trimEnd - 1] -eq 13)) {
                    $trimEnd -= 1
                }
                $streamEnd = $trimEnd
            }
        }
    } elseif ($endObjMatch.Success) {
        $dictText = $Raw.Substring($bodyStart, $endObjMatch.Index)
    } else {
        # Fallback for unusually large non-stream dictionary objects.
        $eoIdx = $Raw.IndexOf("endobj", $bodyStart, [System.StringComparison]::Ordinal)
        if ($eoIdx -ge $bodyStart) {
            $dictText = $Raw.Substring($bodyStart, $eoIdx - $bodyStart)
        } else {
            $dictText = $search
        }
    }

    return [PSCustomObject]@{
        obj_num      = $objNum
        gen_num      = $genNum
        offset       = $Offset
        dict         = $dictText
        has_stream   = $hasStream
        stream_start = $streamStart
        stream_end   = $streamEnd
    }
}

function Expand-PdfFlateStream {
    param(
        [byte[]]$Data,
        [string]$Dict
    )
    if ($Dict -match '/Predictor\s+(\d+)') {
        $pred = [int]$Matches[1]
        if ($pred -gt 1) {
            return [PSCustomObject]@{
                ok      = $false
                bytes   = [byte[]]@()
                warning = "Unsupported FlateDecode Predictor=$pred"
            }
        }
    }
    if ($Data.Length -lt 6) {
        return [PSCustomObject]@{
            ok      = $false
            bytes   = [byte[]]@()
            warning = "FlateDecode stream too short ($($Data.Length) bytes)"
        }
    }
    $cmf = $Data[0]
    $flg = $Data[1]
    $start = 0
    $end = $Data.Length
    if ((($cmf -band 0x0F) -eq 8) -and ((($cmf * 256 + $flg) % 31) -eq 0)) {
        $start = 2
        if (($flg -band 0x20) -ne 0) {
            $start = 6
        }
        $end = $Data.Length - 4
    }
    if ($end -le $start) {
        return [PSCustomObject]@{
            ok      = $false
            bytes   = [byte[]]@()
            warning = "Invalid FlateDecode zlib wrapper"
        }
    }

    try {
        $msIn = New-Object System.IO.MemoryStream($Data, $start, ($end - $start))
        $ds = New-Object System.IO.Compression.DeflateStream($msIn, [System.IO.Compression.CompressionMode]::Decompress)
        $msOut = New-Object System.IO.MemoryStream
        try {
            $ds.CopyTo($msOut)
            return [PSCustomObject]@{
                ok      = $true
                bytes   = $msOut.ToArray()
                warning = $null
            }
        } finally {
            $msOut.Dispose()
            $ds.Dispose()
            $msIn.Dispose()
        }
    } catch {
        return [PSCustomObject]@{
            ok      = $false
            bytes   = [byte[]]@()
            warning = "FlateDecode decompression failed: $($_.Exception.Message)"
        }
    }
}

function Decode-PdfStreamBytes {
    param(
        [byte[]]$Bytes,
        [object]$Obj
    )
    if (-not $Obj.has_stream -or $Obj.stream_start -lt 0 -or $Obj.stream_end -lt $Obj.stream_start) {
        return [PSCustomObject]@{
            ok      = $false
            bytes   = [byte[]]@()
            warning = "Stream bounds missing for object $($Obj.obj_num)"
        }
    }
    $len = $Obj.stream_end - $Obj.stream_start
    $slice = New-Object byte[] $len
    if ($len -gt 0) {
        [System.Buffer]::BlockCopy($Bytes, $Obj.stream_start, $slice, 0, $len)
    }

    $filterMatch = [regex]::Match($Obj.dict, '/Filter\s*(\[[^\]]*\]|/[A-Za-z0-9]+)')
    if (-not $filterMatch.Success) {
        return [PSCustomObject]@{
            ok      = $true
            bytes   = $slice
            warning = $null
        }
    }

    $filterSpec = $filterMatch.Groups[1].Value.Trim()
    if ($filterSpec -ceq '/FlateDecode' -or $filterSpec -ceq '/Fl' -or $filterSpec -cmatch '^\[\s*(/FlateDecode|/Fl)\s*\]$') {
        return (Expand-PdfFlateStream -Data $slice -Dict $Obj.dict)
    }

    return [PSCustomObject]@{
        ok      = $false
        bytes   = [byte[]]@()
        warning = "Unsupported PDF stream filter: $filterSpec"
    }
}

function Validate-PdfXref {
    param(
        [byte[]]$Bytes,
        [string]$Raw
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]
    $offsetMap = @{}
    $genMap = @{}
    $xrefType = "missing"
    $xrefOffset = -1
    $trailerDict = ""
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
            xref_type        = $xrefType
            xref_offset      = $xrefOffset
            xref_valid       = $false
            entries_total    = 0
            entries_in_use   = 0
            entries_verified = 0
            trailer_size     = $null
            root_ref         = $null
            trailer_dict     = ""
            offset_map       = $offsetMap
            gen_map          = $genMap
            errors           = $errors.ToArray()
            warnings         = $warnings.ToArray()
        }
    }

    $lastSx = $sxMatches[$sxMatches.Count - 1]
    $xrefOffset = [int]$lastSx.Groups[1].Value
    if ($xrefOffset -lt 0 -or $xrefOffset -ge $Bytes.Length) {
        $errors.Add("startxref offset $xrefOffset out of bounds (file size $($Bytes.Length)).")
        return [PSCustomObject]@{
            xref_type        = "invalid"
            xref_offset      = $xrefOffset
            xref_valid       = $false
            entries_total    = 0
            entries_in_use   = 0
            entries_verified = 0
            trailer_size     = $null
            root_ref         = $null
            trailer_dict     = ""
            offset_map       = $offsetMap
            gen_map          = $genMap
            errors           = $errors.ToArray()
            warnings         = $warnings.ToArray()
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
                    $errors.Add("Truncated 20-byte xref entry for object $objNum at byte $pos.")
                    $tableOk = $false
                    break
                }
                $entry = $Raw.Substring($pos, 20)
                $pos += 20
                $totalEntries++

                $em = [regex]::Match($entry, '^(\d{10}) (\d{5}) (n|f)(?:\r\n| \n| \r)$')
                if (-not $em.Success) {
                    $printable = $entry.Replace("`r", "\r").Replace("`n", "\n")
                    $errors.Add("Invalid 20-byte xref entry for object ${objNum}: '$printable'")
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
                    $expectedHdr = "^$objNum $entryGen obj(?:\s|<|\[|\(|/)"
                    if ($objSlice -notmatch $expectedHdr) {
                        $errors.Add("xref entry for object $objNum $entryGen R at byte $entryOff does not point to '$objNum $entryGen obj'.")
                        $tableOk = $false
                    } else {
                        $verifiedEntries++
                        $offsetMap[$objNum] = [int]$entryOff
                        $genMap[$objNum] = $entryGen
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
                $trailerDict = $tm.Groups[1].Value
                if ($trailerDict -match '/Size\s+(\d+)') {
                    $trailerSize = [int]$Matches[1]
                    if ($trailerSize -lt $totalEntries) {
                        $errors.Add("Trailer /Size ($trailerSize) is smaller than xref entry count ($totalEntries).")
                        $tableOk = $false
                    }
                } else {
                    $errors.Add("Trailer dictionary missing /Size.")
                    $tableOk = $false
                }
                if ($trailerDict -match '/Root\s+(\d+)\s+(\d+)\s+R') {
                    $rootRef = [int]$Matches[1]
                    if (-not $offsetMap.ContainsKey($rootRef)) {
                        $errors.Add("Trailer /Root ($rootRef 0 R) is not a verified in-use xref object.")
                        $tableOk = $false
                    }
                } else {
                    $errors.Add("Trailer dictionary missing /Root.")
                    $tableOk = $false
                }
                if ($trailerDict -match '/Prev\s+\d+') {
                    $warnings.Add("Incremental PDF (/Prev present); built-in validator checked latest xref section only.")
                }
            }
        }
        $xrefValid = $tableOk -and ($errors.Count -eq 0)
    } elseif ($preview -match '^\d+\s+\d+\s+obj\b') {
        $xrefObj = Parse-PdfObjectAt -Bytes $Bytes -Raw $Raw -Offset $xrefOffset -OffsetMap $offsetMap
        if ($null -ne $xrefObj -and $xrefObj.dict -match '/Type\s*/XRef\b') {
            $xrefType = "stream"
            $trailerDict = $xrefObj.dict
            if ($trailerDict -match '/Size\s+(\d+)') { $trailerSize = [int]$Matches[1] }
            if ($trailerDict -match '/Root\s+(\d+)\s+(\d+)\s+R') { $rootRef = [int]$Matches[1] }
            $warnings.Add("PDF 1.5+ cross-reference stream detected; install qpdf for full xref stream verification.")
            # Populate fallback object map by scanning top-level obj markers for geometry/text inspection.
            foreach ($om in [regex]::Matches($Raw, '(?m)^(\d+)\s+(\d+)\s+obj(?:\s|<|\[|\(|/)')) {
                $n = [int]$om.Groups[1].Value
                $offsetMap[$n] = $om.Index
                $genMap[$n] = [int]$om.Groups[2].Value
            }
            $xrefValid = $false
        } else {
            $errors.Add("startxref offset $xrefOffset does not point to an xref table or /Type /XRef stream.")
        }
    } else {
        $errors.Add("startxref offset $xrefOffset does not start with 'xref' or an object header.")
    }

    return [PSCustomObject]@{
        xref_type        = $xrefType
        xref_offset      = $xrefOffset
        xref_valid       = $xrefValid
        entries_total    = $totalEntries
        entries_in_use   = $inUseEntries
        entries_verified = $verifiedEntries
        trailer_size     = $trailerSize
        root_ref         = $rootRef
        trailer_dict     = $trailerDict
        offset_map       = $offsetMap
        gen_map          = $genMap
        errors           = $errors.ToArray()
        warnings         = $warnings.ToArray()
    }
}

function Decode-PdfStringBytes {
    param(
        [byte[]]$StringBytes,
        [string]$EncodingHint = "WinAnsiEncoding"
    )
    if ($null -eq $StringBytes -or $StringBytes.Length -eq 0) {
        return ""
    }
    if ($StringBytes.Length -ge 2 -and $StringBytes[0] -eq 0xFE -and $StringBytes[1] -eq 0xFF) {
        return [System.Text.Encoding]::BigEndianUnicode.GetString($StringBytes, 2, $StringBytes.Length - 2)
    }
    # Decode single-byte PDF strings strictly with WinAnsi (Windows-1252) by default
    # so raw UTF-8 accidentally written under /WinAnsiEncoding is exposed instead of hidden.
    return $script:WinAnsi.GetString($StringBytes)
}

function Read-PdfLiteralToken {
    param(
        [byte[]]$Stream,
        [ref]$Pos
    )
    $i = $Pos.Value + 1
    $depth = 1
    $out = New-Object System.Collections.Generic.List[byte]
    while ($i -lt $Stream.Length -and $depth -gt 0) {
        $b = $Stream[$i]
        if ($b -eq 92) {
            # Backslash escape.
            $i++
            if ($i -ge $Stream.Length) { break }
            $eb = $Stream[$i]
            if ($eb -eq 110) { $out.Add(10); $i++ }
            elseif ($eb -eq 114) { $out.Add(13); $i++ }
            elseif ($eb -eq 116) { $out.Add(9); $i++ }
            elseif ($eb -eq 98) { $out.Add(8); $i++ }
            elseif ($eb -eq 102) { $out.Add(12); $i++ }
            elseif ($eb -eq 40) { $out.Add(40); $i++ }
            elseif ($eb -eq 41) { $out.Add(41); $i++ }
            elseif ($eb -eq 92) { $out.Add(92); $i++ }
            elseif ($eb -eq 13) {
                $i++
                if ($i -lt $Stream.Length -and $Stream[$i] -eq 10) { $i++ }
            } elseif ($eb -eq 10) {
                $i++
            } elseif ($eb -ge 48 -and $eb -le 55) {
                $val = $eb - 48
                $digits = 1
                $i++
                while ($digits -lt 3 -and $i -lt $Stream.Length -and $Stream[$i] -ge 48 -and $Stream[$i] -le 55) {
                    $val = $val * 8 + ($Stream[$i] - 48)
                    $i++
                    $digits++
                }
                $out.Add([byte]($val -band 0xFF))
            } else {
                $out.Add($eb)
                $i++
            }
        } elseif ($b -eq 40) {
            $depth++
            $out.Add($b)
            $i++
        } elseif ($b -eq 41) {
            $depth--
            if ($depth -gt 0) {
                $out.Add($b)
            }
            $i++
        } else {
            $out.Add($b)
            $i++
        }
    }
    $Pos.Value = $i
    return ,$out.ToArray()
}

function Read-PdfHexToken {
    param(
        [byte[]]$Stream,
        [ref]$Pos
    )
    $i = $Pos.Value + 1
    $nibbles = New-Object System.Collections.Generic.List[int]
    while ($i -lt $Stream.Length) {
        $b = $Stream[$i]
        $i++
        if ($b -eq 62) { break }
        if ($b -ge 48 -and $b -le 57) { $nibbles.Add($b - 48) }
        elseif ($b -ge 65 -and $b -le 70) { $nibbles.Add($b - 55) }
        elseif ($b -ge 97 -and $b -le 102) { $nibbles.Add($b - 87) }
    }
    if (($nibbles.Count % 2) -eq 1) {
        $nibbles.Add(0)
    }
    $out = New-Object byte[] ($nibbles.Count / 2)
    for ($k = 0; $k -lt $out.Length; $k++) {
        $out[$k] = [byte](($nibbles[$k * 2] -shl 4) -bor $nibbles[$k * 2 + 1])
    }
    $Pos.Value = $i
    return ,$out
}

function Test-PdfDelimOrWs {
    param([byte]$B)
    return ($B -eq 0 -or $B -eq 9 -or $B -eq 10 -or $B -eq 12 -or $B -eq 13 -or $B -eq 32 -or
            $B -eq 40 -or $B -eq 41 -or $B -eq 60 -or $B -eq 62 -or $B -eq 91 -or $B -eq 93 -or
            $B -eq 123 -or $B -eq 125 -or $B -eq 47 -or $B -eq 37)
}

function Extract-TextFromContentStream {
    param(
        [byte[]]$Stream,
        [hashtable]$FontEncodings
    )
    $sb = New-Object System.Text.StringBuilder
    $inText = $false
    $activeFont = ""
    $operands = New-Object System.Collections.Generic.List[object]
    $pos = 0
    $hasNonEmptyText = $false
    $lastY = $null

    while ($pos -lt $Stream.Length) {
        $b = $Stream[$pos]
        # Whitespace.
        if ($b -eq 0 -or $b -eq 9 -or $b -eq 10 -or $b -eq 12 -or $b -eq 13 -or $b -eq 32) {
            $pos++
            continue
        }
        # Comment.
        if ($b -eq 37) {
            while ($pos -lt $Stream.Length -and $Stream[$pos] -ne 10 -and $Stream[$pos] -ne 13) { $pos++ }
            continue
        }
        # Literal string.
        if ($b -eq 40) {
            $refPos = [ref]$pos
            $strBytes = Read-PdfLiteralToken -Stream $Stream -Pos $refPos
            $pos = $refPos.Value
            $operands.Add([PSCustomObject]@{ kind = "str"; bytes = $strBytes })
            continue
        }
        # Hex string or dict delimiter.
        if ($b -eq 60) {
            if ($pos + 1 -lt $Stream.Length -and $Stream[$pos + 1] -eq 60) {
                $operands.Add([PSCustomObject]@{ kind = "tok"; value = "<<" })
                $pos += 2
                continue
            }
            $refPos = [ref]$pos
            $hexBytes = Read-PdfHexToken -Stream $Stream -Pos $refPos
            $pos = $refPos.Value
            $operands.Add([PSCustomObject]@{ kind = "str"; bytes = $hexBytes })
            continue
        }
        if ($b -eq 62 -and $pos + 1 -lt $Stream.Length -and $Stream[$pos + 1] -eq 62) {
            $operands.Add([PSCustomObject]@{ kind = "tok"; value = ">>" })
            $pos += 2
            continue
        }
        # Array.
        if ($b -eq 91) {
            $pos++
            $arr = New-Object System.Collections.Generic.List[object]
            while ($pos -lt $Stream.Length) {
                $ab = $Stream[$pos]
                if ($ab -eq 0 -or $ab -eq 9 -or $ab -eq 10 -or $ab -eq 12 -or $ab -eq 13 -or $ab -eq 32) {
                    $pos++; continue
                }
                if ($ab -eq 93) { $pos++; break }
                if ($ab -eq 37) {
                    while ($pos -lt $Stream.Length -and $Stream[$pos] -ne 10 -and $Stream[$pos] -ne 13) { $pos++ }
                    continue
                }
                if ($ab -eq 40) {
                    $refPos = [ref]$pos
                    $sb2 = Read-PdfLiteralToken -Stream $Stream -Pos $refPos
                    $pos = $refPos.Value
                    $arr.Add([PSCustomObject]@{ kind = "str"; bytes = $sb2 })
                    continue
                }
                if ($ab -eq 60) {
                    $refPos = [ref]$pos
                    $hb2 = Read-PdfHexToken -Stream $Stream -Pos $refPos
                    $pos = $refPos.Value
                    $arr.Add([PSCustomObject]@{ kind = "str"; bytes = $hb2 })
                    continue
                }
                $ns = $pos
                while ($pos -lt $Stream.Length -and -not (Test-PdfDelimOrWs $Stream[$pos])) { $pos++ }
                if ($pos -gt $ns) {
                    $numText = $script:Latin1.GetString($Stream, $ns, $pos - $ns)
                    $arr.Add([PSCustomObject]@{ kind = "num"; value = $numText })
                } else {
                    $pos++
                }
            }
            $operands.Add([PSCustomObject]@{ kind = "arr"; items = $arr })
            continue
        }
        # Name.
        if ($b -eq 47) {
            $ns = $pos
            $pos++
            while ($pos -lt $Stream.Length -and -not (Test-PdfDelimOrWs $Stream[$pos])) { $pos++ }
            $nameText = $script:Latin1.GetString($Stream, $ns, $pos - $ns)
            $operands.Add([PSCustomObject]@{ kind = "name"; value = $nameText })
            continue
        }
        # Operator or number.
        $ts = $pos
        while ($pos -lt $Stream.Length -and -not (Test-PdfDelimOrWs $Stream[$pos])) { $pos++ }
        if ($pos -eq $ts) { $pos++; continue }
        $tok = $script:Latin1.GetString($Stream, $ts, $pos - $ts)
        if ($tok -match '^[+\-]?(?:\d+\.?\d*|\.\d+)$') {
            $operands.Add([PSCustomObject]@{ kind = "num"; value = $tok })
            continue
        }

        if ($tok -ceq "BT") {
            $inText = $true
            $lastY = $null
        } elseif ($tok -ceq "ET") {
            if ($inText -and $hasNonEmptyText) {
                [void]$sb.Append("`n")
                $hasNonEmptyText = $false
            }
            $inText = $false
            $lastY = $null
        } elseif ($inText) {
            if ($tok -ceq "Tf" -and $operands.Count -ge 2) {
                $fontOp = $operands[$operands.Count - 2]
                if ($fontOp.kind -eq "name") { $activeFont = $fontOp.value }
            } elseif ($tok -ceq "Tm" -and $operands.Count -ge 6) {
                $yVal = 0.0
                if ([double]::TryParse($operands[$operands.Count - 1].value, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$yVal)) {
                    if ($null -ne $lastY -and [Math]::Abs($yVal - $lastY) -gt 1.0 -and $hasNonEmptyText) {
                        [void]$sb.Append("`n")
                        $hasNonEmptyText = $false
                    }
                    $lastY = $yVal
                }
            } elseif (($tok -ceq "Td" -or $tok -ceq "TD") -and $operands.Count -ge 2) {
                $dyVal = 0.0
                if ([double]::TryParse($operands[$operands.Count - 1].value, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$dyVal)) {
                    if ([Math]::Abs($dyVal) -gt 1.0 -and $hasNonEmptyText) {
                        [void]$sb.Append("`n")
                        $hasNonEmptyText = $false
                    }
                    if ($null -ne $lastY) { $lastY += $dyVal }
                }
            } elseif ($tok -ceq "T*") {
                if ($hasNonEmptyText) {
                    [void]$sb.Append("`n")
                    $hasNonEmptyText = $false
                }
            } elseif ($tok -ceq "Tj" -and $operands.Count -ge 1) {
                $op = $operands[$operands.Count - 1]
                if ($op.kind -eq "str") {
                    $enc = if ($FontEncodings.ContainsKey($activeFont)) { $FontEncodings[$activeFont] } else { "WinAnsiEncoding" }
                    $txt = Decode-PdfStringBytes -StringBytes $op.bytes -EncodingHint $enc
                    if ($txt.Length -gt 0) {
                        [void]$sb.Append($txt)
                        $hasNonEmptyText = $true
                    }
                }
            } elseif ($tok -ceq "TJ" -and $operands.Count -ge 1) {
                $op = $operands[$operands.Count - 1]
                if ($op.kind -eq "arr") {
                    $enc = if ($FontEncodings.ContainsKey($activeFont)) { $FontEncodings[$activeFont] } else { "WinAnsiEncoding" }
                    foreach ($item in $op.items) {
                        if ($item.kind -eq "str") {
                            $txt = Decode-PdfStringBytes -StringBytes $item.bytes -EncodingHint $enc
                            if ($txt.Length -gt 0) {
                                [void]$sb.Append($txt)
                                $hasNonEmptyText = $true
                            }
                        } elseif ($item.kind -eq "num") {
                            $kern = 0.0
                            if ([double]::TryParse($item.value, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$kern)) {
                                if ($kern -le -120.0) {
                                    [void]$sb.Append(' ')
                                }
                            }
                        }
                    }
                }
            } elseif ($tok -eq "'" -and $operands.Count -ge 1) {
                if ($hasNonEmptyText) {
                    [void]$sb.Append("`n")
                    $hasNonEmptyText = $false
                }
                $op = $operands[$operands.Count - 1]
                if ($op.kind -eq "str") {
                    $enc = if ($FontEncodings.ContainsKey($activeFont)) { $FontEncodings[$activeFont] } else { "WinAnsiEncoding" }
                    $txt = Decode-PdfStringBytes -StringBytes $op.bytes -EncodingHint $enc
                    if ($txt.Length -gt 0) {
                        [void]$sb.Append($txt)
                        $hasNonEmptyText = $true
                    }
                }
            } elseif ($tok -eq '"' -and $operands.Count -ge 3) {
                if ($hasNonEmptyText) {
                    [void]$sb.Append("`n")
                    $hasNonEmptyText = $false
                }
                $op = $operands[$operands.Count - 1]
                if ($op.kind -eq "str") {
                    $enc = if ($FontEncodings.ContainsKey($activeFont)) { $FontEncodings[$activeFont] } else { "WinAnsiEncoding" }
                    $txt = Decode-PdfStringBytes -StringBytes $op.bytes -EncodingHint $enc
                    if ($txt.Length -gt 0) {
                        [void]$sb.Append($txt)
                        $hasNonEmptyText = $true
                    }
                }
            }
        }
        $operands.Clear()
    }
    return $sb.ToString()
}

function Get-PdfPageList {
    param(
        [hashtable]$Objects,
        [int]$RootObjNum
    )
    $pages = New-Object System.Collections.Generic.List[object]
    $visited = New-Object 'System.Collections.Generic.HashSet[int]'

    function Walk-PagesNode {
        param(
            [int]$ObjNum,
            [double[]]$InheritedMediaBox,
            [hashtable]$InheritedFonts
        )
        if (-not $visited.Add($ObjNum)) { return }
        if (-not $Objects.ContainsKey($ObjNum)) { return }
        $obj = $Objects[$ObjNum]

        $mb = $InheritedMediaBox
        if ($obj.dict -match '/MediaBox\s*\[\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\]') {
            $mb = @(
                [double]::Parse($Matches[1], [System.Globalization.CultureInfo]::InvariantCulture),
                [double]::Parse($Matches[2], [System.Globalization.CultureInfo]::InvariantCulture),
                [double]::Parse($Matches[3], [System.Globalization.CultureInfo]::InvariantCulture),
                [double]::Parse($Matches[4], [System.Globalization.CultureInfo]::InvariantCulture)
            )
        }

        $fonts = @{}
        foreach ($fk in $InheritedFonts.Keys) { $fonts[$fk] = $InheritedFonts[$fk] }
        $fm = [regex]::Match($obj.dict, '(?s)/Font\s*<<(.*?)>>')
        if ($fm.Success) {
            foreach ($entry in [regex]::Matches($fm.Groups[1].Value, '(/[A-Za-z0-9._+\-]+)\s+(\d+)\s+\d+\s+R')) {
                $fonts[$entry.Groups[1].Value] = [int]$entry.Groups[2].Value
            }
        }

        if ($obj.dict -match '/Type\s*/Pages\b') {
            $km = [regex]::Match($obj.dict, '(?s)/Kids\s*\[(.*?)\]')
            if ($km.Success) {
                foreach ($rm in [regex]::Matches($km.Groups[1].Value, '(\d+)\s+\d+\s+R')) {
                    Walk-PagesNode -ObjNum ([int]$rm.Groups[1].Value) -InheritedMediaBox $mb -InheritedFonts $fonts
                }
            }
        } elseif ($obj.dict -match '/Type\s*/Page(?![A-Za-z])') {
            $pages.Add([PSCustomObject]@{
                obj_num   = $ObjNum
                dict      = $obj.dict
                media_box = $mb
                fonts     = $fonts
            })
        }
    }

    if ($RootObjNum -gt 0 -and $Objects.ContainsKey($RootObjNum)) {
        $root = $Objects[$RootObjNum]
        if ($root.dict -match '/Pages\s+(\d+)\s+\d+\s+R') {
            Walk-PagesNode -ObjNum ([int]$Matches[1]) -InheritedMediaBox $null -InheritedFonts @{}
        }
    }

    return ,$pages.ToArray()
}

function Inspect-PdfArtifact {
    param(
        [string]$PdfPath,
        [object]$Assertions,
        [object]$Tools
    )
    $errors = New-Object System.Collections.Generic.List[string]
    $warnings = New-Object System.Collections.Generic.List[string]

    if (-not (Test-Path -LiteralPath $PdfPath -PathType Leaf)) {
        return [PSCustomObject]@{
            exists               = $false
            size_bytes           = 0
            pdf_valid            = $false
            header_version       = $null
            has_eof              = $false
            xref                 = $null
            page_count           = $null
            declared_page_count  = $null
            media_box_pt         = $null
            text_extractor       = "none"
            extracted_text       = ""
            has_link_annotations = $false
            has_outlines         = $false
            qpdf_check           = "not_run"
            pdfinfo_check        = "not_run"
            errors               = @("Output PDF file does not exist: $PdfPath")
            warnings             = @()
        }
    }

    $bytes = [System.IO.File]::ReadAllBytes($PdfPath)
    if ($bytes.Length -eq 0) {
        return [PSCustomObject]@{
            exists               = $true
            size_bytes           = 0
            pdf_valid            = $false
            header_version       = $null
            has_eof              = $false
            xref                 = $null
            page_count           = $null
            declared_page_count  = $null
            media_box_pt         = $null
            text_extractor       = "none"
            extracted_text       = ""
            has_link_annotations = $false
            has_outlines         = $false
            qpdf_check           = "not_run"
            pdfinfo_check        = "not_run"
            errors               = @("Output PDF file is empty (0 bytes).")
            warnings             = @()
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

    $xref = Validate-PdfXref -Bytes $bytes -Raw $raw
    foreach ($xe in @($xref.errors)) { $errors.Add("xref: $xe") }
    foreach ($xw in @($xref.warnings)) { $warnings.Add("xref: $xw") }

    $objects = @{}
    foreach ($key in $xref.offset_map.Keys) {
        $parsedObj = Parse-PdfObjectAt -Bytes $bytes -Raw $raw -Offset ([int]$xref.offset_map[$key]) -OffsetMap $xref.offset_map
        if ($null -ne $parsedObj) {
            $objects[[int]$key] = $parsedObj
        }
    }

    $declaredPageCount = $null
    $rootObjNum = if ($null -ne $xref.root_ref) { [int]$xref.root_ref } else { -1 }
    if ($rootObjNum -gt 0 -and $objects.ContainsKey($rootObjNum)) {
        $catalog = $objects[$rootObjNum]
        if ($catalog.dict -notmatch '/Type\s*/Catalog\b') {
            $errors.Add("Root object $rootObjNum does not contain /Type /Catalog.")
        }
        if ($catalog.dict -match '/Pages\s+(\d+)\s+\d+\s+R') {
            $pagesRootNum = [int]$Matches[1]
            if ($objects.ContainsKey($pagesRootNum)) {
                if ($objects[$pagesRootNum].dict -match '/Count\s+(\d+)') {
                    $declaredPageCount = [int]$Matches[1]
                } else {
                    $errors.Add("Pages object $pagesRootNum missing /Count.")
                }
            } else {
                $errors.Add("Catalog /Pages object $pagesRootNum not found.")
            }
        } else {
            $errors.Add("Catalog object missing /Pages reference.")
        }
    }

    $pages = Get-PdfPageList -Objects $objects -RootObjNum $rootObjNum
    $pageCount = $pages.Count
    if ($null -ne $declaredPageCount -and $pageCount -ne $declaredPageCount -and $xref.xref_type -eq "table") {
        $errors.Add("Pages tree /Count ($declaredPageCount) does not match traversed /Page count ($pageCount).")
    }
    if ($pageCount -eq 0 -and $null -ne $declaredPageCount) {
        $pageCount = $declaredPageCount
    }

    $firstMediaBox = $null
    if ($pages.Count -gt 0 -and $null -ne $pages[0].media_box) {
        $mb = $pages[0].media_box
        $firstMediaBox = [PSCustomObject]@{
            x1     = $mb[0]
            y1     = $mb[1]
            x2     = $mb[2]
            y2     = $mb[3]
            width  = [Math]::Round(($mb[2] - $mb[0]), 2)
            height = [Math]::Round(($mb[3] - $mb[1]), 2)
        }
    }

    $hasLinkAnnotations = ($raw -match '/Subtype\s*/Link\b')
    $hasOutlines = ($raw -match '/Type\s*/Outlines\b')

    $qpdfStatus = "unavailable"
    if ($null -ne $Tools.qpdf) {
        $qp = Invoke-ProcessCaptured -Executable $Tools.qpdf -Arguments @("--check", $PdfPath) -WorkingDirectory (Split-Path -Parent $PdfPath) -TimeoutSec 30
        if ($qp.timed_out) {
            $qpdfStatus = "timeout"
            $errors.Add("qpdf --check timed out.")
        } elseif ($qp.exit_code -eq 0) {
            $qpdfStatus = "ok"
        } else {
            $qpdfStatus = "failed($($qp.exit_code))"
            $errors.Add("qpdf --check failed (exit $($qp.exit_code)): $($qp.stderr.Trim())")
        }
    }

    $pdfinfoStatus = "unavailable"
    if ($null -ne $Tools.pdfinfo) {
        $pi = Invoke-ProcessCaptured -Executable $Tools.pdfinfo -Arguments @($PdfPath) -WorkingDirectory (Split-Path -Parent $PdfPath) -TimeoutSec 30
        if ($pi.timed_out) {
            $pdfinfoStatus = "timeout"
            $warnings.Add("pdfinfo timed out.")
        } elseif ($pi.exit_code -eq 0) {
            $pdfinfoStatus = "ok"
            if ($pi.stdout -match '(?m)^Pages:\s*(\d+)\s*$') {
                $infoPages = [int]$Matches[1]
                if ($pageCount -gt 0 -and $infoPages -ne $pageCount) {
                    $errors.Add("pdfinfo Pages ($infoPages) differs from parsed page count ($pageCount).")
                } elseif ($pageCount -eq 0) {
                    $pageCount = $infoPages
                }
            }
            if ($null -eq $firstMediaBox -and $pi.stdout -match '(?m)^Page size:\s*(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*pts') {
                $firstMediaBox = [PSCustomObject]@{
                    x1     = 0
                    y1     = 0
                    x2     = [double]::Parse($Matches[1], [System.Globalization.CultureInfo]::InvariantCulture)
                    y2     = [double]::Parse($Matches[2], [System.Globalization.CultureInfo]::InvariantCulture)
                    width  = [double]::Parse($Matches[1], [System.Globalization.CultureInfo]::InvariantCulture)
                    height = [double]::Parse($Matches[2], [System.Globalization.CultureInfo]::InvariantCulture)
                }
            }
        } else {
            $pdfinfoStatus = "failed($($pi.exit_code))"
            $errors.Add("pdfinfo failed (exit $($pi.exit_code)): $($pi.stderr.Trim())")
        }
    }

    # Text extraction.
    $textExtractor = "builtin_pdf_stream"
    $extractedText = ""
    if ($null -ne $Tools.pdftotext) {
        $pt = Invoke-ProcessCaptured -Executable $Tools.pdftotext -Arguments @("-enc", "UTF-8", $PdfPath, "-") -WorkingDirectory (Split-Path -Parent $PdfPath) -TimeoutSec 30
        if ($pt.timed_out) {
            $warnings.Add("pdftotext timed out; fell back to built-in content stream extractor.")
        } elseif ($pt.exit_code -eq 0) {
            $textExtractor = "pdftotext"
            $extractedText = $pt.stdout -replace "\r\n", "`n" -replace "\r", "`n"
        } else {
            $warnings.Add("pdftotext failed (exit $($pt.exit_code)); fell back to built-in content stream extractor.")
        }
    }

    if ($textExtractor -eq "builtin_pdf_stream") {
        $pageTexts = New-Object System.Collections.Generic.List[string]
        $warnedToUnicode = $false
        foreach ($page in $pages) {
            $fontEncs = @{}
            foreach ($fname in $page.fonts.Keys) {
                $fObjNum = [int]$page.fonts[$fname]
                if ($objects.ContainsKey($fObjNum)) {
                    $fd = $objects[$fObjNum].dict
                    if ($fd -match '/ToUnicode\s+\d+\s+\d+\s+R' -and -not $warnedToUnicode) {
                        $warnings.Add("Font uses /ToUnicode CMap; built-in extractor lacks CMap decoding (install pdftotext for exact Unicode extraction).")
                        $warnedToUnicode = $true
                    }
                    if ($fd -match '/Encoding\s+/([A-Za-z0-9\-]+)') {
                        $fontEncs[$fname] = $Matches[1]
                    }
                }
            }

            $contentIds = New-Object System.Collections.Generic.List[int]
            if ($page.dict -match '/Contents\s+(\d+)\s+\d+\s+R') {
                $contentIds.Add([int]$Matches[1])
            } elseif ($page.dict -match '(?s)/Contents\s*\[(.*?)\]') {
                foreach ($cm in [regex]::Matches($Matches[1], '(\d+)\s+\d+\s+R')) {
                    $contentIds.Add([int]$cm.Groups[1].Value)
                }
            }

            $pageSb = New-Object System.Text.StringBuilder
            foreach ($cid in $contentIds) {
                if (-not $objects.ContainsKey($cid)) {
                    $warnings.Add("Page $($page.obj_num) references missing content stream object $cid.")
                    continue
                }
                $decoded = Decode-PdfStreamBytes -Bytes $bytes -Obj $objects[$cid]
                if (-not $decoded.ok) {
                    $warnings.Add("Content stream object ${cid}: $($decoded.warning)")
                    continue
                }
                $t = Extract-TextFromContentStream -Stream $decoded.bytes -FontEncodings $fontEncs
                if ($t.Length -gt 0) {
                    [void]$pageSb.Append($t)
                }
            }
            $pageTexts.Add($pageSb.ToString())
        }
        $extractedText = ($pageTexts -join "`n") -replace "\r\n", "`n" -replace "\r", "`n"
    }

    # Assertion checks driven by manifest.json.
    if ($null -ne $Assertions) {
        if (Has-Prop -Obj $Assertions -Name "min_pages") {
            $minPages = [int]$Assertions.min_pages
            if ($pageCount -lt $minPages) {
                $errors.Add("Expected at least $minPages page(s), found $pageCount.")
            }
        }
        if (Has-Prop -Obj $Assertions -Name "page_size") {
            $wantSize = ([string]$Assertions.page_size).ToLowerInvariant()
            if ($null -eq $firstMediaBox) {
                $errors.Add("Expected page_size '$wantSize', but no /MediaBox was found.")
            } else {
                $targetW = $null
                $targetH = $null
                if ($wantSize -eq "letter") {
                    $targetW = 612.0; $targetH = 792.0
                } elseif ($wantSize -eq "a4") {
                    $targetW = 595.28; $targetH = 841.89
                } else {
                    $warnings.Add("Unknown page_size assertion '$wantSize' (not checked).")
                }
                if ($null -ne $targetW) {
                    if ([Math]::Abs($firstMediaBox.width - $targetW) -gt 2.0 -or [Math]::Abs($firstMediaBox.height - $targetH) -gt 2.0) {
                        $errors.Add("Expected page_size '$wantSize' (~${targetW}x${targetH} pt), got $($firstMediaBox.width)x$($firstMediaBox.height) pt.")
                    }
                }
            }
        }
        if (Has-Prop -Obj $Assertions -Name "required_text") {
            $normExtracted = ($extractedText -replace '\s+', ' ').Trim()
            foreach ($needleObj in @($Assertions.required_text)) {
                $needle = [string]$needleObj
                if (-not $extractedText.Contains($needle)) {
                    $normNeedle = ($needle -replace '\s+', ' ').Trim()
                    if ($normNeedle.Length -gt 0 -and $normExtracted.Contains($normNeedle)) {
                        $errors.Add("Missing exact required_text: '$needle' (matched only after collapsing whitespace).")
                    } else {
                        $errors.Add("Missing required_text: '$needle'")
                    }
                }
            }
        }
        if (Has-Prop -Obj $Assertions -Name "absent_text") {
            foreach ($bannedObj in @($Assertions.absent_text)) {
                $banned = [string]$bannedObj
                if ($extractedText.Contains($banned)) {
                    $errors.Add("Found forbidden absent_text: '$banned'")
                }
            }
        }
    }

    $pdfStructValid = ($null -ne $headerVersion) -and $hasEof -and ($xref.xref_valid -or $qpdfStatus -eq "ok")
    if ($xref.xref_type -eq "stream" -and $qpdfStatus -eq "unavailable") {
        $warnings.Add("PDF structure uses XRef stream and qpdf is unavailable; structural xref check is incomplete.")
    }

    return [PSCustomObject]@{
        exists               = $true
        size_bytes           = $bytes.Length
        pdf_valid            = $pdfStructValid
        header_version       = $headerVersion
        has_eof              = $hasEof
        xref                 = [PSCustomObject]@{
            type             = $xref.xref_type
            offset           = $xref.xref_offset
            valid            = $xref.xref_valid
            entries_total    = $xref.entries_total
            entries_in_use   = $xref.entries_in_use
            entries_verified = $xref.entries_verified
            trailer_size     = $xref.trailer_size
            root_ref         = $xref.root_ref
        }
        page_count           = $pageCount
        declared_page_count  = $declaredPageCount
        media_box_pt         = $firstMediaBox
        text_extractor       = $textExtractor
        extracted_text       = $extractedText
        has_link_annotations = $hasLinkAnnotations
        has_outlines         = $hasOutlines
        qpdf_check           = $qpdfStatus
        pdfinfo_check        = $pdfinfoStatus
        errors               = $errors.ToArray()
        warnings             = $warnings.ToArray()
    }
}

function Test-DiagnosticsAssertions {
    param(
        [string]$CombinedOutput,
        [object]$Assertions
    )
    $errors = New-Object System.Collections.Generic.List[string]
    if ($null -eq $Assertions) {
        return [PSCustomObject]@{ errors = @() }
    }

    if (Has-Prop -Obj $Assertions -Name "required_diagnostics") {
        foreach ($tokObj in @($Assertions.required_diagnostics)) {
            $tok = [string]$tokObj
            if (-not $CombinedOutput.Contains($tok)) {
                $errors.Add("Missing required diagnostic token: '$tok'")
            }
        }
    }

    $hasLine = Has-Prop -Obj $Assertions -Name "expected_line"
    $hasCol = Has-Prop -Obj $Assertions -Name "expected_column"
    if ($hasLine -and $hasCol) {
        $line = [int]$Assertions.expected_line
        $col = [int]$Assertions.expected_column
        $patColon = ":${line}:${col}(?::|\b)"
        $patWords = "(?i)\bline\s+${line}\b[^\r\n]{0,40}\bcol(?:umn)?\s+${col}\b"
        if ($CombinedOutput -notmatch $patColon -and $CombinedOutput -notmatch $patWords) {
            $errors.Add("Diagnostic missing expected location line $line, column $col (expected ':${line}:${col}:' or 'line $line ... col $col').")
        }
    } elseif ($hasLine) {
        $line = [int]$Assertions.expected_line
        $patLine = ":${line}(?::|\b)"
        $patLineWords = "(?i)\bline\s+${line}\b"
        if ($CombinedOutput -notmatch $patLine -and $CombinedOutput -notmatch $patLineWords) {
            $errors.Add("Diagnostic missing expected line $line.")
        }
    }

    return [PSCustomObject]@{ errors = $errors.ToArray() }
}

function Stage-CaseWorkspace {
    param(
        [object]$Case,
        [string]$RootDir,
        [string]$CaseOutDir,
        [switch]$UseSourceDir
    )
    if (Test-Path -LiteralPath $CaseOutDir) {
        Remove-Item -LiteralPath $CaseOutDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $CaseOutDir -Force | Out-Null

    $srcFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath ([string]$Case.file)
    $srcParent = Split-Path -Parent $srcFull
    $srcLeaf = Split-Path -Leaf $srcFull
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($srcLeaf)
    $outputPdf = Join-Path $CaseOutDir "$stem.pdf"

    if ($UseSourceDir) {
        return [PSCustomObject]@{
            working_dir = $srcParent
            input_arg   = $srcLeaf
            output_pdf  = $outputPdf
            staged      = $false
        }
    }

    $workDir = Join-Path $CaseOutDir "work"
    New-Item -ItemType Directory -Path $workDir -Force | Out-Null
    Copy-Item -LiteralPath $srcFull -Destination (Join-Path $workDir $srcLeaf) -Force

    if (Has-Prop -Obj $Case -Name "auxiliary_files") {
        foreach ($aux in @($Case.auxiliary_files)) {
            $auxFull = Resolve-ChildPathStrict -BaseDir $RootDir -RelativePath ([string]$aux)
            $auxParentPrefix = $srcParent
            if (-not $auxParentPrefix.EndsWith([System.IO.Path]::DirectorySeparatorChar.ToString())) {
                $auxParentPrefix += [System.IO.Path]::DirectorySeparatorChar
            }
            if ($auxFull.StartsWith($auxParentPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                $rel = $auxFull.Substring($auxParentPrefix.Length)
                $dest = Join-Path $workDir $rel
            } else {
                $dest = Join-Path $workDir (Split-Path -Leaf $auxFull)
            }
            $destParent = Split-Path -Parent $dest
            if (-not (Test-Path -LiteralPath $destParent)) {
                New-Item -ItemType Directory -Path $destParent -Force | Out-Null
            }
            Copy-Item -LiteralPath $auxFull -Destination $dest -Force
        }
    }

    return [PSCustomObject]@{
        working_dir = $workDir
        input_arg   = $srcLeaf
        output_pdf  = $outputPdf
        staged      = $true
    }
}

function ConvertTo-MarkdownSummary {
    param([object]$Report)
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.AppendLine("# BloodTex Parity Runner Report")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("- Generated (UTC): $($Report.generated_utc)")
    [void]$sb.AppendLine("- Mode: $($Report.mode)")
    [void]$sb.AppendLine("- Parity claimed: $($Report.parity_claimed)")
    [void]$sb.AppendLine("- Corpus verified: $($Report.corpus_verified)")
    [void]$sb.AppendLine("- Toolchain target: $($Report.toolchain_target)")
    [void]$sb.AppendLine("- BloodTex executable: $($Report.bloodtex_path)")
    [void]$sb.AppendLine("- Manifest total: $($Report.summary.manifest_total) | Selected: $($Report.summary.selected) | Executed: $($Report.summary.executed) | Passed: $($Report.summary.passed) | Failed: $($Report.summary.failed) | Pending unverified: $($Report.summary.pending_unverified)")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("## External Tools")
    [void]$sb.AppendLine("")
    $hasQpdfPath = Has-Prop -Obj $Report -Name "qpdf_path"
    $qpdfPathVal = if ($hasQpdfPath) { $Report.qpdf_path } else { $null }
    $qpdfDisplay = if ($null -eq $qpdfPathVal -or [string]::IsNullOrEmpty([string]$qpdfPathVal)) { "NOT_FOUND" } else { [string]$qpdfPathVal }
    $wroteQpdf = $false
    foreach ($prop in $Report.external_tools.PSObject.Properties) {
        if ($prop.Name -eq "qpdf" -and $hasQpdfPath) {
            [void]$sb.AppendLine("- ``qpdf``: $qpdfDisplay")
            $wroteQpdf = $true
        } else {
            $val = if ($null -eq $prop.Value -or [string]::IsNullOrEmpty([string]$prop.Value)) { "NOT_FOUND" } else { [string]$prop.Value }
            [void]$sb.AppendLine("- ``$($prop.Name)``: $val")
        }
    }
    if ($hasQpdfPath -and -not $wroteQpdf) {
        [void]$sb.AppendLine("- ``qpdf``: $qpdfDisplay")
    }
    if (Has-Prop -Obj $Report -Name "qpdf_source") {
        $srcVal = if ($null -eq $Report.qpdf_source -or [string]::IsNullOrEmpty([string]$Report.qpdf_source)) { "not_found" } else { [string]$Report.qpdf_source }
        [void]$sb.AppendLine("- ``qpdf`` source: $srcVal")
    }
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("## Cases")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("| ID | Category | Exit | Passes | Manifest Status | Execution Status | Pages | XRef | Details |")
    [void]$sb.AppendLine("| --- | --- | --- | ---: | --- | --- | --- | --- | --- |")
    foreach ($r in $Report.cases) {
        $pages = if ($null -ne $r.pdf -and $null -ne $r.pdf.page_count) { [string]$r.pdf.page_count } else { "-" }
        $xrefInfo = if ($null -ne $r.pdf -and $null -ne $r.pdf.xref) { "$($r.pdf.xref.type)/$($r.pdf.xref.valid)" } else { "-" }
        $details = ""
        if (@($r.errors).Count -gt 0) {
            $details = ((@($r.errors) -join "; ") -replace '\|', '\|' -replace '\r?\n', ' ')
        } elseif (@($r.warnings).Count -gt 0) {
            $details = ("WARN: " + (@($r.warnings) -join "; ") -replace '\|', '\|' -replace '\r?\n', ' ')
        }
        [void]$sb.AppendLine("| ``$($r.id)`` | $($r.category) | $($r.expected_exit) | $($r.passes_required) | $($r.manifest_status) | $($r.execution_status) | $pages | $xrefInfo | $details |")
    }
    return $sb.ToString()
}

# --- Main ---

if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    Write-Error "Manifest file not found: $ManifestPath"
    exit 2
}

$manifestJson = Read-Utf8Text -Path $ManifestPath
$manifest = $manifestJson | ConvertFrom-Json
$integrity = Test-ManifestIntegrity -Manifest $manifest -RootDir $RepoRoot

if (-not $integrity.valid) {
    Write-Host "MANIFEST_INVALID" -ForegroundColor Red
    foreach ($err in $integrity.errors) {
        Write-Host "  ERROR: $err" -ForegroundColor Red
    }
    exit 1
}

$qpdfSource = "not_found"
if ($NoExternalTools) {
    $qpdfSource = "disabled"
    if (-not [string]::IsNullOrEmpty($QpdfPath)) {
        Write-Host "  WARN: Ignoring -QpdfPath because -NoExternalTools was specified." -ForegroundColor Yellow
    }
}

try {
    $tools = Find-ExternalTools -Disabled:$NoExternalTools -QpdfPath $QpdfPath
} catch {
    [Console]::Error.WriteLine("ERROR: " + $_.Exception.Message)
    exit 2
}

$resolvedQpdfPath = $tools.qpdf
if (-not $NoExternalTools) {
    if (-not [string]::IsNullOrEmpty($QpdfPath)) {
        $qpdfSource = "explicit"
    } elseif (-not [string]::IsNullOrEmpty([string]$resolvedQpdfPath)) {
        $qpdfSource = "path"
    }
}
$allCases = @($manifest.cases)

# Apply optional filters.
$selectedCases = New-Object System.Collections.Generic.List[object]
foreach ($c in $allCases) {
    if ($CaseId.Count -gt 0 -and ($CaseId -notcontains [string]$c.id)) { continue }
    if ($Category.Count -gt 0 -and ($Category -notcontains [string]$c.category)) { continue }
    if ($Milestone.Count -gt 0 -and ($Milestone -notcontains [int]$c.milestone)) { continue }
    $selectedCases.Add($c)
}

if ($selectedCases.Count -eq 0) {
    Write-Error "No cases matched the provided filters."
    exit 2
}

if ($ValidateManifestOnly) {
    Write-Host "MANIFEST_OK ($($allCases.Count) cases; $($integrity.warnings.Count) warning(s); parity_claimed=false; all cases remain pending_unverified unless previously updated)"
    foreach ($w in $integrity.warnings) {
        Write-Host "  WARN: $w" -ForegroundColor Yellow
    }
    Write-Host "External tools:"
    foreach ($prop in $tools.PSObject.Properties) {
        if ($prop.Name -eq "qpdf") {
            $val = if ([string]::IsNullOrEmpty([string]$resolvedQpdfPath)) { "NOT_FOUND" } else { [string]$resolvedQpdfPath }
        } else {
            $val = if ($null -eq $prop.Value) { "NOT_FOUND" } else { [string]$prop.Value }
        }
        Write-Host "  $($prop.Name): $val"
    }
    Write-Host "  qpdf_source: $qpdfSource"
    exit 0
}

$resolvedBloodTex = ""
if (-not $DryRun) {
    if ([string]::IsNullOrWhiteSpace($BloodTexPath)) {
        Write-Error "Specify -BloodTexPath <path\to\bloodtex.exe>, or pass -ValidateManifestOnly / -DryRun."
        exit 2
    }
    if (-not (Test-Path -LiteralPath $BloodTexPath -PathType Leaf)) {
        Write-Error "BloodTex executable not found: $BloodTexPath"
        exit 2
    }
    $resolvedBloodTex = (Resolve-Path -LiteralPath $BloodTexPath).Path
} else {
    $resolvedBloodTex = if ([string]::IsNullOrWhiteSpace($BloodTexPath)) { "<bloodtex.exe>" } else { $BloodTexPath }
}

$mode = if ($DryRun) { "dry_run" } else { "execute" }
$caseResults = New-Object System.Collections.Generic.List[object]
$executedCount = 0
$passedCount = 0
$failedCount = 0
$pendingCount = 0

if (-not $DryRun -and -not (Test-Path -LiteralPath $OutputRoot)) {
    New-Item -ItemType Directory -Path $OutputRoot -Force | Out-Null
}

foreach ($c in $selectedCases) {
    $id = [string]$c.id
    $cat = [string]$c.category
    $expectedExit = [string]$c.expected_exit
    $passesRequired = [int]$c.passes_required
    $manifestStatus = [string](Get-PropValue -Obj $c -Name "status" -Default "pending_unverified")
    $assertions = Get-PropValue -Obj $c -Name "assertions" -Default $null
    $caseOutDir = Join-Path $OutputRoot $id

    if ($DryRun) {
        $srcFull = Resolve-ChildPathStrict -BaseDir $RepoRoot -RelativePath ([string]$c.file)
        $srcLeaf = Split-Path -Leaf $srcFull
        $stem = [System.IO.Path]::GetFileNameWithoutExtension($srcLeaf)
        $planWork = if ($UseSourceWorkingDir) { Split-Path -Parent $srcFull } else { Join-Path $caseOutDir "work" }
        $planPdf = Join-Path $caseOutDir "$stem.pdf"
        $planCmd = Format-CommandLine -Executable $resolvedBloodTex -Arguments @($srcLeaf, "-o", $planPdf)
        $pendingCount++
        $caseResults.Add([PSCustomObject]@{
            id               = $id
            category         = $cat
            file             = [string]$c.file
            expected_exit    = $expectedExit
            passes_required  = $passesRequired
            manifest_status  = $manifestStatus
            execution_status = "pending_unverified"
            planned_work_dir = $planWork
            planned_pdf      = $planPdf
            planned_command  = $planCmd
            passes           = @()
            pdf              = $null
            errors           = @()
            warnings         = @()
        })
        Write-Host "[DRY-RUN] $id (exit=$expectedExit, passes=$passesRequired) cwd='$planWork' cmd='$planCmd'"
        continue
    }

    $executedCount++
    $stage = Stage-CaseWorkspace -Case $c -RootDir $RepoRoot -CaseOutDir $caseOutDir -UseSourceDir:$UseSourceWorkingDir
    $passRecords = New-Object System.Collections.Generic.List[object]
    $caseErrors = New-Object System.Collections.Generic.List[string]
    $caseWarnings = New-Object System.Collections.Generic.List[string]
    $lastCombined = ""

    for ($p = 1; $p -le $passesRequired; $p++) {
        $res = Invoke-ProcessCaptured -Executable $resolvedBloodTex -Arguments @($stage.input_arg, "-o", $stage.output_pdf) -WorkingDirectory $stage.working_dir -TimeoutSec $TimeoutSeconds
        $passRecords.Add([PSCustomObject]@{
            pass        = $p
            command     = $res.command
            working_dir = $res.working_dir
            exit_code   = $res.exit_code
            timed_out   = $res.timed_out
            duration_ms = $res.duration_ms
            stdout      = $res.stdout
            stderr      = $res.stderr
        })
        Write-Utf8Text -Path (Join-Path $caseOutDir "pass$p.stdout.txt") -Content $res.stdout
        Write-Utf8Text -Path (Join-Path $caseOutDir "pass$p.stderr.txt") -Content $res.stderr

        $lastCombined = ($res.stdout + "`n" + $res.stderr)
        if ($res.timed_out) {
            $caseErrors.Add("Pass $p timed out after ${TimeoutSeconds}s.")
            break
        }
        if ($expectedExit -eq "zero" -and $res.exit_code -ne 0) {
            $caseErrors.Add("Pass $p exited $($res.exit_code); expected 0.")
        }
        if ($expectedExit -eq "nonzero" -and $res.exit_code -eq 0) {
            $caseErrors.Add("Pass $p exited 0; expected nonzero exit.")
        }
    }

    $diagCheck = Test-DiagnosticsAssertions -CombinedOutput $lastCombined -Assertions $assertions
    foreach ($de in @($diagCheck.errors)) { $caseErrors.Add($de) }

    $pdfResult = $null
    if ($expectedExit -eq "zero") {
        $pdfResult = Inspect-PdfArtifact -PdfPath $stage.output_pdf -Assertions $assertions -Tools $tools
        foreach ($pe in @($pdfResult.errors)) { $caseErrors.Add($pe) }
        foreach ($pw in @($pdfResult.warnings)) { $caseWarnings.Add($pw) }
        if (-not $pdfResult.pdf_valid) {
            $caseErrors.Add("Output PDF failed structural validity checks.")
        }
        if ($null -ne $pdfResult.extracted_text) {
            Write-Utf8Text -Path (Join-Path $caseOutDir "extracted_text.txt") -Content $pdfResult.extracted_text
        }
    } else {
        if (Test-Path -LiteralPath $stage.output_pdf) {
            $caseErrors.Add("Negative test case unexpectedly left output PDF: $($stage.output_pdf)")
        }
    }

    $execStatus = if ($caseErrors.Count -eq 0) { "passed" } else { "failed" }
    if ($execStatus -eq "passed") {
        $passedCount++
        $color = "Green"
    } else {
        $failedCount++
        $color = "Red"
    }

    $caseResults.Add([PSCustomObject]@{
        id               = $id
        category         = $cat
        file             = [string]$c.file
        expected_exit    = $expectedExit
        passes_required  = $passesRequired
        manifest_status  = $manifestStatus
        execution_status = $execStatus
        output_dir       = $caseOutDir
        output_pdf       = $stage.output_pdf
        staged_isolation = $stage.staged
        passes           = $passRecords.ToArray()
        pdf              = $pdfResult
        errors           = $caseErrors.ToArray()
        warnings         = $caseWarnings.ToArray()
    })

    $suffix = if ($caseErrors.Count -gt 0) { " :: " + ($caseErrors -join " | ") } elseif ($caseWarnings.Count -gt 0) { " :: WARN: " + ($caseWarnings -join " | ") } else { "" }
    Write-Host "[$($execStatus.ToUpperInvariant())] $id$suffix" -ForegroundColor $color
}

$report = [PSCustomObject]@{
    schema_version   = 1
    generated_utc    = [DateTime]::UtcNow.ToString("o")
    mode             = $mode
    toolchain_target = [string](Get-PropValue -Obj $manifest -Name "toolchain_target" -Default "")
    bloodtex_path    = $resolvedBloodTex
    manifest_path    = $ManifestPath
    output_root      = $OutputRoot
    parity_claimed   = $false
    corpus_verified  = $false
    external_tools   = $tools
    qpdf_path        = $resolvedQpdfPath
    qpdf_source      = $qpdfSource
    summary          = [PSCustomObject]@{
        manifest_total     = $allCases.Count
        selected           = $selectedCases.Count
        executed           = $executedCount
        passed             = $passedCount
        failed             = $failedCount
        pending_unverified = $pendingCount
    }
    cases            = $caseResults.ToArray()
}

if (-not $DryRun) {
    $jsonOut = $report | ConvertTo-Json -Depth 12
    Write-Utf8Text -Path $ReportPath -Content $jsonOut
    Write-Utf8Text -Path $MarkdownReportPath -Content (ConvertTo-MarkdownSummary -Report $report)
    Write-Host ""
    Write-Host "Summary: selected=$($selectedCases.Count) executed=$executedCount passed=$passedCount failed=$failedCount pending_unverified=$pendingCount"
    Write-Host "Reports: $ReportPath | $MarkdownReportPath"
    Write-Host "Note: parity_claimed=false; manifest.json was not modified. Visual PDF inspection and reference LaTeX comparison remain required."
} else {
    Write-Host ""
    $qpdfDisplay = if ([string]::IsNullOrEmpty([string]$resolvedQpdfPath)) { "NOT_FOUND" } else { [string]$resolvedQpdfPath }
    Write-Host "External tool qpdf: $qpdfDisplay (source=$qpdfSource)"
    Write-Host "DRY_RUN_OK: selected=$($selectedCases.Count)/$($allCases.Count) cases; executed=0; pending_unverified=$pendingCount; parity_claimed=false"
}

if ($failedCount -gt 0) {
    exit 1
}
exit 0
