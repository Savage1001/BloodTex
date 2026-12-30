<#
.SYNOPSIS
    Read-only Windows PowerShell 5.1-compatible discovery script for external
    reference LaTeX and PDF inspection tools used by BloodTex verification.

.DESCRIPTION
    Searches PATH and common local Windows program directories for:
      - pdflatex
      - xelatex
      - pdfinfo
      - qpdf
      - pdftotext
      - pdftoppm

    Does NOT install software, modify PATH/registry/system state, execute
    non-executable scripts, run corpus cases, or claim LaTeX parity.
    When an executable (.exe) is found, probes its version using a hardcoded
    read-only version flag with closed stdin, redirected stdout/stderr, and a
    bounded timeout.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1 -Format Json
#>
[CmdletBinding()]
param(
    [ValidateSet('Text', 'Json')]
    [string]$Format = 'Text',

    [string[]]$AdditionalSearchPaths = @(),

    [ValidateRange(1, 60)]
    [int]$TimeoutSeconds = 10,

    [switch]$SkipVersionProbe,

    [switch]$FailIfMissing
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-NormalizedFullPath {
    param([string]$PathValue)

    if ([string]::IsNullOrWhiteSpace($PathValue)) {
        return $null
    }
    try {
        $expanded = [System.Environment]::ExpandEnvironmentVariables($PathValue.Trim().Trim('"'))
        if ([string]::IsNullOrWhiteSpace($expanded)) {
            return $null
        }
        return [System.IO.Path]::GetFullPath($expanded)
    } catch {
        return $null
    }
}

function Add-UniqueDirectory {
    param(
        [System.Collections.Generic.List[string]]$TargetList,
        [System.Collections.Generic.HashSet[string]]$SeenSet,
        [string]$CandidatePath
    )

    $full = Get-NormalizedFullPath -PathValue $CandidatePath
    if ([string]::IsNullOrWhiteSpace($full)) {
        return
    }
    if (-not (Test-Path -LiteralPath $full -PathType Container -ErrorAction SilentlyContinue)) {
        return
    }
    if ($SeenSet.Add($full)) {
        $null = $TargetList.Add($full)
    }
}

function Add-MatchingChildDirectories {
    param(
        [System.Collections.Generic.List[string]]$TargetList,
        [System.Collections.Generic.HashSet[string]]$SeenSet,
        [string]$BaseDir,
        [string]$ChildFilter,
        [string[]]$RelativeSubDirs
    )

    $baseFull = Get-NormalizedFullPath -PathValue $BaseDir
    if ([string]::IsNullOrWhiteSpace($baseFull)) {
        return
    }
    if (-not (Test-Path -LiteralPath $baseFull -PathType Container -ErrorAction SilentlyContinue)) {
        return
    }

    $matchedDirs = @(Get-ChildItem -LiteralPath $baseFull -Directory -Filter $ChildFilter -ErrorAction SilentlyContinue)
    foreach ($dir in $matchedDirs) {
        if ($null -eq $RelativeSubDirs -or $RelativeSubDirs.Count -eq 0) {
            Add-UniqueDirectory -TargetList $TargetList -SeenSet $SeenSet -CandidatePath $dir.FullName
        } else {
            foreach ($rel in $RelativeSubDirs) {
                if ([string]::IsNullOrWhiteSpace($rel)) {
                    Add-UniqueDirectory -TargetList $TargetList -SeenSet $SeenSet -CandidatePath $dir.FullName
                } else {
                    $sub = Join-Path -Path $dir.FullName -ChildPath $rel
                    Add-UniqueDirectory -TargetList $TargetList -SeenSet $SeenSet -CandidatePath $sub
                }
            }
        }
    }
}

function Get-LocalCandidateDirectories {
    param([string[]]$ExtraDirs)

    $dirs = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $programFiles = $env:ProgramFiles
    $programFilesX86 = ${env:ProgramFiles(x86)}
    $localAppData = $env:LOCALAPPDATA
    $appData = $env:APPDATA
    $userProfile = $env:USERPROFILE
    $programData = $env:ProgramData
    $scoopEnv = $env:SCOOP
    $chocoEnv = $env:ChocolateyInstall
    $condaPrefix = $env:CONDA_PREFIX

    # Explicit user-supplied directories (read-only lookup)
    foreach ($extra in @($ExtraDirs)) {
        if (-not [string]::IsNullOrWhiteSpace($extra)) {
            Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath $extra
        }
    }

    # Optional tool-specific environment variables (read-only lookup)
    foreach ($envDir in @($env:TEXLIVE_BIN, $env:MIKTEX_BIN, $env:POPPLER_PATH, $env:QPDF_HOME)) {
        if (-not [string]::IsNullOrWhiteSpace($envDir)) {
            Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath $envDir
            Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $envDir 'bin')
            Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $envDir 'Library\bin')
        }
    }

    # Collect ready fixed drive roots (e.g. C:\, E:\) for standard root-level installs
    $driveRoots = New-Object 'System.Collections.Generic.List[string]'
    try {
        $fixedDrives = @([System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [System.IO.DriveType]::Fixed -and $_.IsReady })
        foreach ($d in $fixedDrives) {
            $null = $driveRoots.Add($d.RootDirectory.FullName)
        }
    } catch {
        if (-not [string]::IsNullOrWhiteSpace($env:SystemDrive)) {
            $null = $driveRoots.Add(($env:SystemDrive + '\'))
        }
    }

    # Root-level common installs across fixed drives (bounded shallow checks only)
    foreach ($root in $driveRoots) {
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir (Join-Path $root 'texlive') -ChildFilter '*' -RelativeSubDirs @('bin\windows', 'bin\win64', 'bin\win32')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $root -ChildFilter 'MiKTeX*' -RelativeSubDirs @('miktex\bin\x64', 'miktex\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'TinyTeX\bin\windows')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'TinyTeX\bin\win32')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $root -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $root -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $root -ChildFilter 'xpdf*' -RelativeSubDirs @('bin64', 'bin32', 'bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'msys64\ucrt64\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'msys64\mingw64\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'msys64\usr\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'cygwin64\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $root 'cygwin\bin')

        $toolsRoot = Join-Path $root 'tools'
        if (Test-Path -LiteralPath $toolsRoot -PathType Container -ErrorAction SilentlyContinue) {
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $toolsRoot -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $toolsRoot -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $toolsRoot -ChildFilter 'xpdf*' -RelativeSubDirs @('bin64', 'bin32', 'bin')
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $toolsRoot -ChildFilter 'MiKTeX*' -RelativeSubDirs @('miktex\bin\x64', 'miktex\bin')
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir (Join-Path $toolsRoot 'texlive') -ChildFilter '*' -RelativeSubDirs @('bin\windows', 'bin\win64', 'bin\win32')
        }
    }

    # Program Files / Program Files (x86)
    foreach ($pf in @($programFiles, $programFilesX86)) {
        if ([string]::IsNullOrWhiteSpace($pf)) { continue }
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir (Join-Path $pf 'texlive') -ChildFilter '*' -RelativeSubDirs @('bin\windows', 'bin\win64', 'bin\win32')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pf -ChildFilter 'MiKTeX*' -RelativeSubDirs @('miktex\bin\x64', 'miktex\bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pf -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pf -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pf -ChildFilter 'xpdf*' -RelativeSubDirs @('bin64', 'bin32', 'bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pf 'Git\mingw64\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pf 'Git\usr\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pf 'Calibre2')
    }

    # Per-user program locations
    if (-not [string]::IsNullOrWhiteSpace($localAppData)) {
        $localPrograms = Join-Path $localAppData 'Programs'
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localPrograms -ChildFilter 'MiKTeX*' -RelativeSubDirs @('miktex\bin\x64', 'miktex\bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localPrograms -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localPrograms -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localPrograms -ChildFilter 'xpdf*' -RelativeSubDirs @('bin64', 'bin32', 'bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $localPrograms 'bin')

        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localAppData -ChildFilter 'MiKTeX*' -RelativeSubDirs @('miktex\bin\x64', 'miktex\bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localAppData -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
        Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $localAppData -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $localAppData 'TinyTeX\bin\windows')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $localAppData 'TinyTeX\bin\win32')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $localAppData 'Microsoft\WinGet\Links')

        $wingetPkgs = Join-Path $localAppData 'Microsoft\WinGet\Packages'
        if (Test-Path -LiteralPath $wingetPkgs -PathType Container -ErrorAction SilentlyContinue) {
            foreach ($pat in @('*poppler*', '*qpdf*', '*miktex*', '*texlive*', '*tinytex*', '*xpdf*')) {
                $pkgDirs = @(Get-ChildItem -LiteralPath $wingetPkgs -Directory -Filter $pat -ErrorAction SilentlyContinue)
                foreach ($pd in $pkgDirs) {
                    Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath $pd.FullName
                    Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pd.FullName 'bin')
                    Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pd.FullName 'Library\bin')
                    Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $pd.FullName 'miktex\bin\x64')
                    Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pd.FullName -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
                    Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $pd.FullName -ChildFilter 'qpdf*' -RelativeSubDirs @('bin')
                }
            }
        }
    }

    # TinyTeX and user-scoped bins
    if (-not [string]::IsNullOrWhiteSpace($appData)) {
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $appData 'TinyTeX\bin\windows')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $appData 'TinyTeX\bin\win32')
    }
    if (-not [string]::IsNullOrWhiteSpace($userProfile)) {
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $userProfile 'TinyTeX\bin\windows')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $userProfile 'TinyTeX\bin\win32')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $userProfile '.local\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $userProfile 'bin')
    }

    # Scoop
    $scoopRoots = New-Object 'System.Collections.Generic.List[string]'
    if (-not [string]::IsNullOrWhiteSpace($scoopEnv)) { $null = $scoopRoots.Add($scoopEnv) }
    if (-not [string]::IsNullOrWhiteSpace($userProfile)) { $null = $scoopRoots.Add((Join-Path $userProfile 'scoop')) }
    if (-not [string]::IsNullOrWhiteSpace($programData)) { $null = $scoopRoots.Add((Join-Path $programData 'scoop')) }
    foreach ($sr in $scoopRoots) {
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'shims')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'apps\poppler\current\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'apps\poppler\current\Library\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'apps\qpdf\current\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'apps\miktex\current\texmfs\install\miktex\bin\x64')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $sr 'apps\texlive\current\bin\windows')
    }

    # Chocolatey
    $chocoRoots = New-Object 'System.Collections.Generic.List[string]'
    if (-not [string]::IsNullOrWhiteSpace($chocoEnv)) { $null = $chocoRoots.Add($chocoEnv) }
    if (-not [string]::IsNullOrWhiteSpace($programData)) { $null = $chocoRoots.Add((Join-Path $programData 'chocolatey')) }
    foreach ($cr in $chocoRoots) {
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $cr 'bin')
        $popplerLib = Join-Path $cr 'lib\poppler\tools'
        if (Test-Path -LiteralPath $popplerLib -PathType Container -ErrorAction SilentlyContinue) {
            Add-MatchingChildDirectories -TargetList $dirs -SeenSet $seen -BaseDir $popplerLib -ChildFilter '*' -RelativeSubDirs @('Library\bin', 'bin')
        }
    }

    # Conda / Miniforge environments
    $condaRoots = New-Object 'System.Collections.Generic.List[string]'
    if (-not [string]::IsNullOrWhiteSpace($condaPrefix)) { $null = $condaRoots.Add($condaPrefix) }
    foreach ($base in @($userProfile, $localAppData, $programData)) {
        if ([string]::IsNullOrWhiteSpace($base)) { continue }
        foreach ($name in @('miniconda3', 'anaconda3', 'miniforge3', 'mambaforge')) {
            $null = $condaRoots.Add((Join-Path $base $name))
        }
    }
    foreach ($condar in $condaRoots) {
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $condar 'Library\bin')
        Add-UniqueDirectory -TargetList $dirs -SeenSet $seen -CandidatePath (Join-Path $condar 'bin')
    }

    return @($dirs.ToArray())
}

function Get-PathDirectoryList {
    $list = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $rawPath = [string]$env:PATH
    if ([string]::IsNullOrWhiteSpace($rawPath)) {
        return @()
    }
    foreach ($entry in ($rawPath -split ';')) {
        $full = Get-NormalizedFullPath -PathValue $entry
        if (-not [string]::IsNullOrWhiteSpace($full) -and $seen.Add($full)) {
            $null = $list.Add($full)
        }
    }
    return @($list.ToArray())
}

function Find-PopplerNestedBinDirectories {
    param([string[]]$ExistingDirs)

    # Some Windows Poppler zip extractions use poppler-<ver>\poppler-<ver>\Library\bin
    $extra = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($d in @($ExistingDirs)) {
        $null = $seen.Add($d)
    }

    $rootsToCheck = New-Object 'System.Collections.Generic.List[string]'
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA, (Join-Path $env:LOCALAPPDATA 'Programs'))) {
        if (-not [string]::IsNullOrWhiteSpace($base)) {
            $null = $rootsToCheck.Add($base)
        }
    }
    foreach ($r in $rootsToCheck) {
        if (-not (Test-Path -LiteralPath $r -PathType Container -ErrorAction SilentlyContinue)) { continue }
        $popDirs = @(Get-ChildItem -LiteralPath $r -Directory -Filter 'poppler*' -ErrorAction SilentlyContinue)
        foreach ($pd in $popDirs) {
            Add-MatchingChildDirectories -TargetList $extra -SeenSet $seen -BaseDir $pd.FullName -ChildFilter 'poppler*' -RelativeSubDirs @('Library\bin', 'bin')
        }
    }
    return @($extra.ToArray())
}

function Invoke-SafeVersionProbe {
    param(
        [string]$ExePath,
        [string]$VersionArgs,
        [int]$ProbeTimeoutSeconds
    )

    $ext = [System.IO.Path]::GetExtension($ExePath)
    if ($ext -ine '.exe') {
        return [PSCustomObject]@{
            Version  = 'SKIPPED_NON_EXE'
            ExitCode = $null
            Stream   = 'none'
            RawLine  = ''
        }
    }

    $proc = $null
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $ExePath
        $psi.Arguments = $VersionArgs
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.WorkingDirectory = $env:TEMP

        $proc = New-Object System.Diagnostics.Process
        $proc.StartInfo = $psi

        $started = $proc.Start()
        if (-not $started) {
            return [PSCustomObject]@{
                Version  = 'PROBE_START_FAILED'
                ExitCode = $null
                Stream   = 'none'
                RawLine  = ''
            }
        }

        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        $proc.StandardInput.Close()

        $exited = $proc.WaitForExit($ProbeTimeoutSeconds * 1000)
        if (-not $exited) {
            try { $proc.Kill() } catch { }
            return [PSCustomObject]@{
                Version  = ('TIMED_OUT_AFTER_' + $ProbeTimeoutSeconds + 'S')
                ExitCode = $null
                Stream   = 'none'
                RawLine  = ''
            }
        }

        $proc.WaitForExit()
        $null = $stdoutTask.Wait(2000)
        $null = $stderrTask.Wait(2000)

        $stdoutText = if ($stdoutTask.IsCompleted -and -not $stdoutTask.IsFaulted) { [string]$stdoutTask.Result } else { '' }
        $stderrText = if ($stderrTask.IsCompleted -and -not $stderrTask.IsFaulted) { [string]$stderrTask.Result } else { '' }

        $stream = 'none'
        $chosenText = ''
        if (-not [string]::IsNullOrWhiteSpace($stdoutText)) {
            $stream = 'stdout'
            $chosenText = $stdoutText
        } elseif (-not [string]::IsNullOrWhiteSpace($stderrText)) {
            $stream = 'stderr'
            $chosenText = $stderrText
        }

        $firstLine = ''
        if (-not [string]::IsNullOrWhiteSpace($chosenText)) {
            $lines = @($chosenText -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
            if ($lines.Count -gt 0) {
                $firstLine = $lines[0]
                if ($firstLine.Length -gt 200) {
                    $firstLine = $firstLine.Substring(0, 200)
                }
            }
        }

        $versionLabel = if ($firstLine.Length -gt 0) { $firstLine } else { 'NO_VERSION_OUTPUT' }
        return [PSCustomObject]@{
            Version  = $versionLabel
            ExitCode = [int]$proc.ExitCode
            Stream   = $stream
            RawLine  = $firstLine
        }
    } catch {
        $msg = $_.Exception.Message
        if ($null -ne $msg -and $msg.Length -gt 160) {
            $msg = $msg.Substring(0, 160)
        }
        return [PSCustomObject]@{
            Version  = ('PROBE_ERROR: ' + $msg)
            ExitCode = $null
            Stream   = 'none'
            RawLine  = ''
        }
    } finally {
        if ($null -ne $proc) {
            $proc.Dispose()
        }
    }
}

$toolSpecs = @(
    [PSCustomObject]@{ Name = 'pdflatex';  VersionArgs = '--version'; Role = 'Reference LaTeX PDF oracle (non-Unicode cases)' },
    [PSCustomObject]@{ Name = 'xelatex';   VersionArgs = '--version'; Role = 'Reference LaTeX UTF-8 oracle (uni-01..uni-04)' },
    [PSCustomObject]@{ Name = 'pdfinfo';   VersionArgs = '-v';        Role = 'PDF metadata, page count, and media-box check' },
    [PSCustomObject]@{ Name = 'qpdf';      VersionArgs = '--version'; Role = 'PDF structural syntax and XRef stream check' },
    [PSCustomObject]@{ Name = 'pdftotext'; VersionArgs = '-v';        Role = 'Independent UTF-8 / ToUnicode text extraction' },
    [PSCustomObject]@{ Name = 'pdftoppm';  VersionArgs = '-v';        Role = 'PDF page rasterization for visual inspection' }
)

$pathEntries = @(Get-PathDirectoryList)
$localDirs = @(Get-LocalCandidateDirectories -ExtraDirs $AdditionalSearchPaths)
$nestedPopplerDirs = @(Find-PopplerNestedBinDirectories -ExistingDirs $localDirs)
$allLocalDirs = New-Object 'System.Collections.Generic.List[string]'
$localSeen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($d in ($localDirs + $nestedPopplerDirs)) {
    if (-not [string]::IsNullOrWhiteSpace($d) -and $localSeen.Add($d)) {
        $null = $allLocalDirs.Add($d)
    }
}

$results = New-Object 'System.Collections.Generic.List[object]'
$missingTools = New-Object 'System.Collections.Generic.List[string]'

foreach ($spec in $toolSpecs) {
    $matches = New-Object 'System.Collections.Generic.List[object]'
    $seenMatches = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    # 1. Check PATH via Get-Command (applications only; never invokes scripts)
    $pathCmds = @(Get-Command -Name $spec.Name -CommandType Application -All -ErrorAction SilentlyContinue)
    foreach ($cmd in $pathCmds) {
        $candidate = $cmd.Source
        if ([string]::IsNullOrWhiteSpace($candidate)) {
            $candidate = $cmd.Path
        }
        $full = Get-NormalizedFullPath -PathValue $candidate
        if (-not [string]::IsNullOrWhiteSpace($full) -and
            (Test-Path -LiteralPath $full -PathType Leaf -ErrorAction SilentlyContinue) -and
            $seenMatches.Add($full)) {
            $null = $matches.Add([PSCustomObject]@{
                Path   = $full
                Source = 'PATH'
            })
        }
    }

    # 2. Check existing common local Windows directories for <tool>.exe
    foreach ($dir in $allLocalDirs) {
        $exeCandidate = Join-Path -Path $dir -ChildPath ($spec.Name + '.exe')
        $full = Get-NormalizedFullPath -PathValue $exeCandidate
        if (-not [string]::IsNullOrWhiteSpace($full) -and
            (Test-Path -LiteralPath $full -PathType Leaf -ErrorAction SilentlyContinue) -and
            $seenMatches.Add($full)) {
            $null = $matches.Add([PSCustomObject]@{
                Path   = $full
                Source = 'LOCAL_DIR'
            })
        }
    }

    if ($matches.Count -eq 0) {
        $null = $missingTools.Add($spec.Name)
        $null = $results.Add([PSCustomObject]@{
            tool             = $spec.Name
            role             = $spec.Role
            status           = 'NOT_FOUND'
            resolved_path    = 'NOT_FOUND'
            discovery_source = 'NONE'
            version          = 'NOT_FOUND'
            version_args     = $spec.VersionArgs
            version_exit_code = $null
            version_stream   = 'none'
            additional_paths = @()
        })
    } else {
        $primary = $matches[0]
        $extras = @()
        if ($matches.Count -gt 1) {
            $extras = @($matches[1..($matches.Count - 1)] | ForEach-Object { [string]$_.Path })
        }

        if ($SkipVersionProbe) {
            $probe = [PSCustomObject]@{
                Version  = 'SKIPPED_BY_FLAG'
                ExitCode = $null
                Stream   = 'none'
            }
        } else {
            $probe = Invoke-SafeVersionProbe -ExePath $primary.Path -VersionArgs $spec.VersionArgs -ProbeTimeoutSeconds $TimeoutSeconds
        }

        $null = $results.Add([PSCustomObject]@{
            tool             = $spec.Name
            role             = $spec.Role
            status           = 'FOUND'
            resolved_path    = [string]$primary.Path
            discovery_source = [string]$primary.Source
            version          = [string]$probe.Version
            version_args     = $spec.VersionArgs
            version_exit_code = $probe.ExitCode
            version_stream   = [string]$probe.Stream
            additional_paths = @($extras)
        })
    }
}

$foundCount = @($results | Where-Object { $_.status -eq 'FOUND' }).Count
$totalCount = $results.Count
$missingArray = @($missingTools.ToArray())
$blocker = if ($missingArray.Count -gt 0) {
    'Missing reference/PDF tools: ' + ($missingArray -join ', ') + '. Provide paths to existing installations or explicit approval to install TeX Live/MiKTeX, Poppler, and qpdf.'
} else {
    'NONE'
}

$report = [PSCustomObject]@{
    script                    = 'tests/find-reference-tools.ps1'
    mode                      = 'read_only_discovery'
    timestamp_local           = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
    powershell_version        = $PSVersionTable.PSVersion.ToString()
    searched_path_entries     = $pathEntries.Count
    existing_local_dirs_count = $allLocalDirs.Count
    existing_local_dirs       = @($allLocalDirs.ToArray())
    found_count               = $foundCount
    total_count               = $totalCount
    missing_count             = $missingArray.Count
    missing_tools             = $missingArray
    blocker                   = $blocker
    parity_claimed            = $false
    blood_022_verified        = $false
    tools                     = @($results.ToArray())
}

if ($Format -eq 'Json') {
    $report | ConvertTo-Json -Depth 6
} else {
    Write-Output 'BloodTex Reference Tool Discovery (read-only; no installs or PATH/state changes)'
    Write-Output ('Timestamp: ' + $report.timestamp_local)
    Write-Output ('PowerShell: ' + $report.powershell_version)
    Write-Output ('PATH entries checked: ' + $report.searched_path_entries)
    Write-Output ('Existing common local dirs checked: ' + $report.existing_local_dirs_count)
    if ($report.existing_local_dirs_count -gt 0) {
        foreach ($d in $report.existing_local_dirs) {
            Write-Output ('  [local_dir] ' + $d)
        }
    }
    Write-Output ''
    foreach ($t in $report.tools) {
        Write-Output ('[' + $t.tool + '] status=' + $t.status + ' source=' + $t.discovery_source)
        Write-Output ('  path=' + $t.resolved_path)
        $exitText = if ($null -eq $t.version_exit_code) { 'n/a' } else { [string]$t.version_exit_code }
        Write-Output ('  version=' + $t.version + ' (args=' + $t.version_args + ', exit=' + $exitText + ', stream=' + $t.version_stream + ')')
        if (@($t.additional_paths).Count -gt 0) {
            Write-Output ('  additional_paths=' + ($t.additional_paths -join '; '))
        }
    }
    Write-Output ''
    Write-Output ('SUMMARY: FOUND=' + $report.found_count + '/' + $report.total_count + ' MISSING=' + $report.missing_count + '/' + $report.total_count)
    Write-Output ('MISSING_TOOLS=' + $(if ($missingArray.Count -gt 0) { $missingArray -join ',' } else { 'NONE' }))
    Write-Output ('BLOCKER=' + $report.blocker)
    Write-Output 'PARITY_CLAIMED=false'
    Write-Output 'BLOOD_022_VERIFIED=false'
}

if ($FailIfMissing -and $missingArray.Count -gt 0) {
    exit 1
}
exit 0
