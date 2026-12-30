<#
.SYNOPSIS
    Verifies BloodTex against the extracted Blood 0.0.22 Windows binary.

.DESCRIPTION
    Resolves the Blood executable strictly under -ToolsRoot (or from an explicit
    -BloodExe path) with no fallback to PATH, validates the package.blood toolchain
    pin, and runs:
        blood --version
        blood check
        blood lint
        blood test
        blood build
    Each command runs with WorkingDirectory set to -ProjectRoot and captures real
    stdout, stderr, exit code, and elapsed duration into individual log files plus
    summary.json. Does not poll or wait for archive extraction, and does not run
    git commands or modify repository sources.

.PARAMETER ProjectRoot
    Path to the BloodTex repository root. Defaults to the parent of tests\.

.PARAMETER ToolsRoot
    Directory containing the extracted Blood 0.0.22 toolchain.
    Defaults to $env:TEMP\opencode\bloodtex-tools.

.PARAMETER BloodExe
    Optional explicit path to blood.exe. If omitted, blood.exe is searched under
    -ToolsRoot (preferring a direct child blood.exe). Must exist; never falls back
    to PATH.

.PARAMETER ExpectedVersion
    Expected Blood toolchain version string. Defaults to 0.0.22.

.PARAMETER LogDir
    Directory where captured stdout, stderr, combined logs, and summary.json are
    written. Defaults to %TEMP%\opencode\bloodtex-verify\<timestamp>.

.PARAMETER StopOnFailure
    Stop running subsequent commands after the first failing step among check,
    lint, test, and build. (Preflight and --version mismatches always abort.)

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\tests\verify-blood-022.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\tests\verify-blood-022.ps1 `
        -BloodExe "$env:TEMP\opencode\bloodtex-tools\blood.exe" `
        -LogDir '.\out\verify-blood-022'
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = '',
    [string]$ToolsRoot = "$env:TEMP\opencode\bloodtex-tools",
    [string]$BloodExe = '',
    [string]$ExpectedVersion = '0.0.22',
    [string]$LogDir = '',
    [switch]$StopOnFailure
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Content
    )
    [System.IO.File]::WriteAllText($Path, $Content, $script:Utf8NoBom)
}

function Resolve-AbsolutePath {
    param([Parameter(Mandatory = $true)][string]$Path)
    if ([System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath($Path)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $PWD.ProviderPath $Path))
}

function Format-WindowsArgument {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Argument
    )
    if ($Argument.Length -eq 0) {
        return '""'
    }
    if ($Argument -notmatch '[\s"]') {
        return $Argument
    }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    for ($i = 0; $i -lt $Argument.Length; $i++) {
        $ch = $Argument[$i]
        if ($ch -eq '\') {
            $backslashes++
        }
        elseif ($ch -eq '"') {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes * 2)
                $backslashes = 0
            }
            [void]$sb.Append('\"')
        }
        else {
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

function Invoke-BloodStep {
    param(
        [Parameter(Mandatory = $true)][int]$Index,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$OutputDir
    )

    $prefix = ('{0:D2}-{1}' -f $Index, $Name)
    $stdoutPath = Join-Path $OutputDir "$prefix.stdout.txt"
    $stderrPath = Join-Path $OutputDir "$prefix.stderr.txt"
    $combinedPath = Join-Path $OutputDir "$prefix.combined.txt"

    $formattedArgs = ($Arguments | ForEach-Object { Format-WindowsArgument $_ }) -join ' '
    $displayCommand = "$(Format-WindowsArgument $Executable) $formattedArgs"

    Write-Host ''
    Write-Host "=== [$Index] blood $formattedArgs ==="
    Write-Host "CWD: $WorkingDirectory"
    Write-Host "CMD: $displayCommand"

    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $stdout = ''
    $stderr = ''
    $exitCode = -1
    $launchError = ''

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Executable
    $psi.Arguments = $formattedArgs
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = $script:Utf8NoBom
    $psi.StandardErrorEncoding = $script:Utf8NoBom

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    try {
        $started = $process.Start()
        if (-not $started) {
            throw "Process.Start() returned false for $Executable"
        }
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        $rawStdout = $stdoutTask.GetAwaiter().GetResult()
        $rawStderr = $stderrTask.GetAwaiter().GetResult()
        if ($null -ne $rawStdout) { $stdout = $rawStdout }
        if ($null -ne $rawStderr) { $stderr = $rawStderr }
        $exitCode = $process.ExitCode
    }
    catch {
        $launchError = $_.Exception.Message
        if ($stderr.Length -gt 0) {
            $stderr = "$stderr`r`nLaunch error: $launchError"
        }
        else {
            $stderr = "Launch error: $launchError"
        }
        $exitCode = -1
    }
    finally {
        $stopwatch.Stop()
        $process.Dispose()
    }

    $durationMs = [int64]$stopwatch.ElapsedMilliseconds

    $combinedLines = @(
        "command: $displayCommand",
        "working_directory: $WorkingDirectory",
        "exit_code: $exitCode",
        "duration_ms: $durationMs",
        "--- stdout ---",
        $stdout,
        "--- stderr ---",
        $stderr
    )
    $combined = $combinedLines -join "`r`n"

    Write-Utf8NoBom -Path $stdoutPath -Content $stdout
    Write-Utf8NoBom -Path $stderrPath -Content $stderr
    Write-Utf8NoBom -Path $combinedPath -Content $combined

    if ($stdout.Length -gt 0) {
        Write-Host '--- stdout ---'
        Write-Host $stdout.TrimEnd("`r", "`n")
    }
    else {
        Write-Host '--- stdout (empty) ---'
    }

    if ($stderr.Length -gt 0) {
        Write-Host '--- stderr ---'
        Write-Host $stderr.TrimEnd("`r", "`n")
    }
    else {
        Write-Host '--- stderr (empty) ---'
    }

    $status = if ($exitCode -eq 0 -and $launchError.Length -eq 0) { 'passed' } else { 'failed' }
    Write-Host "Result: $status (exit=$exitCode, duration=${durationMs}ms)"

    return [ordered]@{
        name              = $Name
        command           = $displayCommand
        args              = @($Arguments)
        working_directory = $WorkingDirectory
        exit_code         = $exitCode
        duration_ms       = $durationMs
        status            = $status
        launch_error      = $launchError
        stdout_path       = $stdoutPath
        stderr_path       = $stderrPath
        combined_path     = $combinedPath
        stdout            = $stdout
        stderr            = $stderr
    }
}

function Write-Summary {
    param(
        [Parameter(Mandatory = $true)][System.Collections.IDictionary]$Summary,
        [Parameter(Mandatory = $true)][string]$SummaryPath
    )
    $json = $Summary | ConvertTo-Json -Depth 6
    Write-Utf8NoBom -Path $SummaryPath -Content $json
    Write-Host ''
    Write-Host "Summary written to: $SummaryPath"
}

if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = Split-Path -Parent $PSScriptRoot
}
$ProjectRoot = Resolve-AbsolutePath -Path $ProjectRoot
$ToolsRoot = Resolve-AbsolutePath -Path $ToolsRoot

$timestamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
if ([string]::IsNullOrWhiteSpace($LogDir)) {
    $LogDir = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), 'opencode', 'bloodtex-verify', $timestamp)
}
$LogDir = Resolve-AbsolutePath -Path $LogDir
[void][System.IO.Directory]::CreateDirectory($LogDir)
$summaryPath = Join-Path $LogDir 'summary.json'

$stepResults = New-Object System.Collections.ArrayList
$builtArtifacts = New-Object System.Collections.ArrayList

$summary = [ordered]@{
    timestamp_utc     = $timestamp
    status            = 'failed'
    all_passed        = $false
    failure_reason    = ''
    project_root      = $ProjectRoot
    tools_root        = $ToolsRoot
    expected_version  = $ExpectedVersion
    manifest_version  = ''
    blood_exe         = ''
    blood_exe_sha256  = ''
    version_matched   = $false
    log_dir           = $LogDir
    steps             = @()
    built_artifacts   = @()
}

Write-Host "BloodTex Blood $ExpectedVersion Verification"
Write-Host "Project root : $ProjectRoot"
Write-Host "Tools root   : $ToolsRoot"
Write-Host "Log dir      : $LogDir"

# Preflight 1: project root and package.blood toolchain pin.
if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
    $summary.failure_reason = "Project root not found: $ProjectRoot"
    Write-Error $summary.failure_reason -ErrorAction Continue
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 2
}

$manifestPath = Join-Path $ProjectRoot 'package.blood'
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    $summary.failure_reason = "package.blood not found: $manifestPath"
    Write-Error $summary.failure_reason -ErrorAction Continue
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 2
}

$manifestText = [System.IO.File]::ReadAllText($manifestPath, $script:Utf8NoBom)
$toolchainMatch = [regex]::Match($manifestText, 'toolchain\s*:\s*"([^"]+)"')
if (-not $toolchainMatch.Success) {
    $summary.failure_reason = "Could not parse toolchain pin from $manifestPath"
    Write-Error $summary.failure_reason -ErrorAction Continue
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 2
}

$summary.manifest_version = $toolchainMatch.Groups[1].Value
Write-Host "Manifest pin : $($summary.manifest_version)"
if ($summary.manifest_version -ne $ExpectedVersion) {
    $summary.failure_reason = "package.blood pins toolchain '$($summary.manifest_version)', expected '$ExpectedVersion'."
    Write-Error $summary.failure_reason -ErrorAction Continue
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 2
}

# Preflight 2: resolve blood.exe strictly from -BloodExe or -ToolsRoot (never PATH).
$resolvedBlood = ''
if (-not [string]::IsNullOrWhiteSpace($BloodExe)) {
    $candidatePath = Resolve-AbsolutePath -Path $BloodExe
    if (-not (Test-Path -LiteralPath $candidatePath -PathType Leaf)) {
        $summary.failure_reason = "Explicit -BloodExe not found: $candidatePath"
        Write-Error $summary.failure_reason -ErrorAction Continue
        Write-Summary -Summary $summary -SummaryPath $summaryPath
        exit 2
    }
    $resolvedBlood = $candidatePath
}
else {
    if (-not (Test-Path -LiteralPath $ToolsRoot -PathType Container)) {
        $summary.failure_reason = "Tools root does not exist (extraction not present?): $ToolsRoot. No polling performed and no fallback to PATH."
        Write-Error $summary.failure_reason -ErrorAction Continue
        Write-Summary -Summary $summary -SummaryPath $summaryPath
        exit 2
    }
    $directCandidate = Join-Path $ToolsRoot 'blood.exe'
    if (Test-Path -LiteralPath $directCandidate -PathType Leaf) {
        $resolvedBlood = Resolve-AbsolutePath -Path $directCandidate
    }
    else {
        $bloodCandidates = @(Get-ChildItem -LiteralPath $ToolsRoot -Filter 'blood.exe' -File -Recurse -ErrorAction Stop)
        if ($bloodCandidates.Count -eq 0) {
            $summary.failure_reason = "No blood.exe found under $ToolsRoot. No polling performed and no fallback to PATH."
            Write-Error $summary.failure_reason -ErrorAction Continue
            Write-Summary -Summary $summary -SummaryPath $summaryPath
            exit 2
        }
        if ($bloodCandidates.Count -gt 1) {
            $pathsList = ($bloodCandidates | ForEach-Object { $_.FullName }) -join '; '
            $summary.failure_reason = "Multiple blood.exe binaries found under ${ToolsRoot}: $pathsList. Pass -BloodExe explicitly."
            Write-Error $summary.failure_reason -ErrorAction Continue
            Write-Summary -Summary $summary -SummaryPath $summaryPath
            exit 2
        }
        $resolvedBlood = $bloodCandidates[0].FullName
    }
}

$summary.blood_exe = $resolvedBlood
$summary.blood_exe_sha256 = (Get-FileHash -LiteralPath $resolvedBlood -Algorithm SHA256).Hash
Write-Host "Blood exe    : $($summary.blood_exe)"
Write-Host "Blood SHA256 : $($summary.blood_exe_sha256)"

# Step 1: verify exact toolchain version before running check/lint/test/build.
$versionStep = Invoke-BloodStep -Index 1 -Name 'version' -Executable $resolvedBlood -Arguments @('--version') -WorkingDirectory $ProjectRoot -OutputDir $LogDir
[void]$stepResults.Add($versionStep)

$versionText = (@($versionStep.stdout, $versionStep.stderr) | Where-Object { $_ -and $_.Trim().Length -gt 0 }) -join "`n"
$versionPattern = '(?<![0-9.])' + [regex]::Escape($ExpectedVersion) + '(?![0-9.A-Za-z-])'
$versionMatched = ($versionStep.exit_code -eq 0) -and ($versionStep.launch_error.Length -eq 0) -and ($versionText -match $versionPattern)
$summary.version_matched = $versionMatched

if (-not $versionMatched) {
    $versionStep.status = 'failed'
    $summary.steps = @($stepResults.ToArray())
    $summary.failure_reason = "blood --version did not exit 0 with version '$ExpectedVersion' (exit=$($versionStep.exit_code)). Aborting before check/lint/test/build."
    Write-Error $summary.failure_reason -ErrorAction Continue
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 3
}

# Steps 2-5: check, lint, test, build.
$commands = @(
    @{ Index = 2; Name = 'check'; Args = @('check') },
    @{ Index = 3; Name = 'lint';  Args = @('lint')  },
    @{ Index = 4; Name = 'test';  Args = @('test')  },
    @{ Index = 5; Name = 'build'; Args = @('build') }
)

$buildPassed = $false
$anyFailed = $false

foreach ($cmd in $commands) {
    $step = Invoke-BloodStep -Index $cmd.Index -Name $cmd.Name -Executable $resolvedBlood -Arguments $cmd.Args -WorkingDirectory $ProjectRoot -OutputDir $LogDir
    [void]$stepResults.Add($step)
    if ($step.status -ne 'passed') {
        $anyFailed = $true
        if ($StopOnFailure) {
            break
        }
    }
    elseif ($cmd.Name -eq 'build') {
        $buildPassed = $true
    }
}

if ($buildPassed) {
    $exeMatches = @(
        Get-ChildItem -LiteralPath $ProjectRoot -Filter 'bloodtex.exe' -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\\\.git(\\|$)' }
    )
    Write-Host ''
    if ($exeMatches.Count -eq 0) {
        Write-Host 'Built artifact discovery: no bloodtex.exe found under project root (check 05-build logs for output path).'
    }
    else {
        foreach ($artifact in $exeMatches) {
            $artifactHash = (Get-FileHash -LiteralPath $artifact.FullName -Algorithm SHA256).Hash
            [void]$builtArtifacts.Add([ordered]@{
                path   = $artifact.FullName
                bytes  = [int64]$artifact.Length
                sha256 = $artifactHash
            })
            Write-Host "Built artifact: $($artifact.FullName) ($($artifact.Length) bytes, SHA256=$artifactHash)"
        }
    }
}

$summary.steps = @($stepResults.ToArray())
$summary.built_artifacts = @($builtArtifacts.ToArray())

if ($anyFailed) {
    $failedNames = @($stepResults | Where-Object { $_.status -ne 'passed' } | ForEach-Object { $_.name }) -join ', '
    $summary.status = 'failed'
    $summary.all_passed = $false
    $summary.failure_reason = "One or more verification steps failed: $failedNames"
    Write-Summary -Summary $summary -SummaryPath $summaryPath
    exit 1
}

$summary.status = 'passed'
$summary.all_passed = $true
Write-Summary -Summary $summary -SummaryPath $summaryPath
Write-Host "ALL CHECKS PASSED for Blood $ExpectedVersion."
exit 0
