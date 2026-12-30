<#
.SYNOPSIS
    Windows PowerShell 5.1-compatible verification script for a manually
    installed per-user QPDF executable (qpdf.exe).

.DESCRIPTION
    Accepts an explicit -QpdfExe path (with no fallback to PATH and no scanning
    or polling of extraction directories), records its SHA-256 and whether it
    resides under -ExpectedInstallRoot, optionally verifies the downloaded
    qpdf-12.4.4-msvc64.zip SHA-256, runs qpdf.exe --version to confirm the
    expected version, and optionally runs qpdf.exe --check on one or more PDF
    files.

    Does NOT install software, modify PATH/registry/system state, extract
    archives, run git commands, run corpus cases, or claim LaTeX parity.
    Note: qpdf --check validates PDF syntactic structure only, not page
    content semantics, rendering, text encoding correctness, or LaTeX parity.

    Exit codes:
      0 - --version matched, optional archive SHA-256 matched, and all
          requested --check PDFs returned qpdf exit 0 (or exit 3 only when
          -AllowWarnings is specified).
      1 - One or more qpdf --check runs failed (qpdf exit 2, unexpected exit
          code including 1, timeout, or launch error).
      2 - Preflight / input validation failure (missing/invalid -QpdfExe,
          non-.exe, outside -ExpectedInstallRoot when
          -RequireUnderInstallRoot is set, invalid -ExpectedArchiveSha256,
          missing or mismatched -ArchivePath, missing/invalid -PdfPath, or
          -LogDir creation failure).
      3 - qpdf --version failed, timed out, or did not match
          "qpdf version <ExpectedVersion>" (aborts before any --check run).
      4 - --version passed and no hard errors occurred, but at least one
          qpdf --check run returned warnings only (qpdf exit 3) without
          -AllowWarnings.

.PARAMETER QpdfExe
    Explicit path to qpdf.exe. Required at runtime; never falls back to PATH.

.PARAMETER ExpectedVersion
    Expected QPDF version string. Defaults to 12.4.4.

.PARAMETER PdfPath
    Optional PDF file path(s) to validate with qpdf --check after --version
    passes. Pass multiple files via -Command with @('a.pdf', 'b.pdf').

.PARAMETER ArchivePath
    Optional local path to qpdf-12.4.4-msvc64.zip for SHA-256 verification.
    If omitted, archive verification is recorded as skipped_not_provided.

.PARAMETER ExpectedArchiveSha256
    Expected 64-hex-character SHA-256 digest for -ArchivePath. Defaults to
    1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad.

.PARAMETER ExpectedInstallRoot
    Expected per-user install root directory recorded in the report. Defaults
    to $env:LOCALAPPDATA\Programs\QPDF\12.4.4.

.PARAMETER RequireUnderInstallRoot
    When set, rejects any -QpdfExe path located outside -ExpectedInstallRoot.

.PARAMETER AllowWarnings
    When set, allows warning-only qpdf --check results (qpdf exit 3) to exit
    0 while still reporting status=passed_with_warnings and
    clean_checks_only=false.

.PARAMETER Format
    Report format written to stdout: Text (default) or Json.

.PARAMETER LogDir
    Optional directory to save summary.json plus per-step stdout, stderr, and
    combined logs (UTF-8 without BOM). No files are written unless specified.

.PARAMETER TimeoutSeconds
    Per-invocation timeout in seconds (1..300). Defaults to 30.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify-qpdf-manual.ps1 -QpdfExe "$env:LOCALAPPDATA\Programs\QPDF\12.4.4\qpdf-12.4.4-msvc64\bin\qpdf.exe"

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify-qpdf-manual.ps1 -QpdfExe "$env:LOCALAPPDATA\Programs\QPDF\12.4.4\bin\qpdf.exe" -ArchivePath 'C:\path\qpdf-12.4.4-msvc64.zip' -PdfPath '.\out\parity\doc-01\doc-01.pdf' -Format Json -LogDir '.\out\qpdf-check'
#>
[CmdletBinding()]
param(
    [string]$QpdfExe = '',

    [string]$ExpectedVersion = '12.4.4',

    [string[]]$PdfPath = @(),

    [string]$ArchivePath = '',

    [string]$ExpectedArchiveSha256 = '1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad',

    [string]$ExpectedInstallRoot = "$env:LOCALAPPDATA\Programs\QPDF\12.4.4",

    [switch]$RequireUnderInstallRoot,

    [switch]$AllowWarnings,

    [ValidateSet('Text', 'Json')]
    [string]$Format = 'Text',

    [string]$LogDir = '',

    [ValidateRange(1, 300)]
    [int]$TimeoutSeconds = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:MaxCapturedTextChars = 65536
$script:StatusDllNotFound = -1073741515

function Write-InfoLine {
    param([AllowEmptyString()][string]$Message = '')
    if ($Format -ne 'Json') {
        Write-Host $Message
    }
}

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Content
    )
    [System.IO.File]::WriteAllText($Path, $Content, $script:Utf8NoBom)
}

function Resolve-AbsolutePath {
    param([Parameter(Mandatory = $true)][string]$PathValue)

    $trimmed = $PathValue.Trim()
    if ($trimmed.Length -ge 2 -and $trimmed.StartsWith('"') -and $trimmed.EndsWith('"')) {
        $trimmed = $trimmed.Substring(1, $trimmed.Length - 2)
    }
    if ([string]::IsNullOrWhiteSpace($trimmed)) {
        return ''
    }
    if ($trimmed.IndexOf([char]0) -ge 0) {
        throw 'Path contains a NUL character.'
    }
    if ([System.IO.Path]::IsPathRooted($trimmed)) {
        return [System.IO.Path]::GetFullPath($trimmed)
    }
    return [System.IO.Path]::GetFullPath((Join-Path -Path $PWD.ProviderPath -ChildPath $trimmed))
}

function Test-PathUnderDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$CandidateFullPath,
        [Parameter(Mandatory = $true)][string]$RootFullPath
    )

    $candidate = [System.IO.Path]::GetFullPath($CandidateFullPath)
    $root = [System.IO.Path]::GetFullPath($RootFullPath)
    $pathRoot = [System.IO.Path]::GetPathRoot($root)
    if ($root -ne $pathRoot) {
        $rootPrefix = $root.TrimEnd('\', '/') + '\'
    } else {
        $rootPrefix = $root
    }
    return $candidate.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)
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

function Limit-TextLength {
    param(
        [AllowEmptyString()][string]$Text,
        [int]$MaxChars
    )

    if ($null -eq $Text) {
        return [ordered]@{
            Text      = ''
            Truncated = $false
        }
    }
    if ($Text.Length -le $MaxChars) {
        return [ordered]@{
            Text      = $Text
            Truncated = $false
        }
    }
    return [ordered]@{
        Text      = $Text.Substring(0, $MaxChars)
        Truncated = $true
    }
}

function Get-FirstNonEmptyLine {
    param([AllowEmptyString()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) {
        return ''
    }
    $lines = @($Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
    if ($lines.Count -eq 0) {
        return ''
    }
    $line = [string]$lines[0]
    if ($line.Length -gt 240) {
        return $line.Substring(0, 240)
    }
    return $line
}

function Get-SafeWorkingDirectory {
    $tempDir = ''
    try {
        $tempDir = [System.IO.Path]::GetTempPath()
    } catch {
        $tempDir = [string]$env:TEMP
    }
    if (-not [string]::IsNullOrWhiteSpace($tempDir) -and
        (Test-Path -LiteralPath $tempDir -PathType Container -ErrorAction SilentlyContinue)) {
        return $tempDir
    }
    return $PWD.ProviderPath
}

function Invoke-QpdfCommand {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][int]$InvokeTimeoutSeconds,
        [string]$LogDirectory = '',
        [string]$LogPrefix = ''
    )

    $formattedArgs = ($Arguments | ForEach-Object { Format-WindowsArgument -Argument $_ }) -join ' '
    $displayCommand = (Format-WindowsArgument -Argument $Executable) + ' ' + $formattedArgs

    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $stdout = ''
    $stderr = ''
    $exitCode = $null
    $timedOut = $false
    $launchError = ''
    $diagnosticHint = ''

    $process = $null
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $Executable
        $psi.Arguments = $formattedArgs
        $psi.WorkingDirectory = $WorkingDirectory
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = $script:Utf8NoBom
        $psi.StandardErrorEncoding = $script:Utf8NoBom

        $process = New-Object System.Diagnostics.Process
        $process.StartInfo = $psi

        $started = $process.Start()
        if (-not $started) {
            throw 'Process.Start() returned false.'
        }

        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.StandardInput.Close()

        $exited = $process.WaitForExit($InvokeTimeoutSeconds * 1000)
        if (-not $exited) {
            $timedOut = $true
            try { $process.Kill() } catch { }
            try { $null = $process.WaitForExit(2000) } catch { }
            $launchError = 'Timed out after ' + $InvokeTimeoutSeconds + 's.'
        } else {
            $process.WaitForExit()
            $exitCode = [int]$process.ExitCode
            if ($exitCode -eq $script:StatusDllNotFound) {
                $diagnosticHint = 'Exit code -1073741515 (0xC0000135 / STATUS_DLL_NOT_FOUND): verify companion DLLs alongside qpdf.exe and Microsoft Visual C++ runtime DLL availability.'
            }
        }

        $null = $stdoutTask.Wait(2000)
        $null = $stderrTask.Wait(2000)
        if ($stdoutTask.IsCompleted -and -not $stdoutTask.IsFaulted) {
            $stdout = [string]$stdoutTask.Result
        }
        if ($stderrTask.IsCompleted -and -not $stderrTask.IsFaulted) {
            $stderr = [string]$stderrTask.Result
        }
    } catch {
        $launchError = $_.Exception.Message
    } finally {
        $stopwatch.Stop()
        if ($null -ne $process) {
            $process.Dispose()
        }
    }

    $durationMs = [int64]$stopwatch.ElapsedMilliseconds
    $stdoutPath = ''
    $stderrPath = ''
    $combinedPath = ''

    if (-not [string]::IsNullOrWhiteSpace($LogDirectory) -and -not [string]::IsNullOrWhiteSpace($LogPrefix)) {
        $stdoutPath = Join-Path -Path $LogDirectory -ChildPath ($LogPrefix + '.stdout.txt')
        $stderrPath = Join-Path -Path $LogDirectory -ChildPath ($LogPrefix + '.stderr.txt')
        $combinedPath = Join-Path -Path $LogDirectory -ChildPath ($LogPrefix + '.combined.txt')

        $exitText = if ($null -eq $exitCode) { 'n/a' } else { [string]$exitCode }
        $combinedLines = @(
            ('command: ' + $displayCommand),
            ('working_directory: ' + $WorkingDirectory),
            ('exit_code: ' + $exitText),
            ('timed_out: ' + [string]$timedOut),
            ('duration_ms: ' + [string]$durationMs),
            ('launch_error: ' + $launchError),
            ('diagnostic_hint: ' + $diagnosticHint),
            '--- stdout ---',
            $stdout,
            '--- stderr ---',
            $stderr
        )
        Write-Utf8NoBom -Path $stdoutPath -Content $stdout
        Write-Utf8NoBom -Path $stderrPath -Content $stderr
        Write-Utf8NoBom -Path $combinedPath -Content ($combinedLines -join "`r`n")
    }

    $stdoutLimited = Limit-TextLength -Text $stdout -MaxChars $script:MaxCapturedTextChars
    $stderrLimited = Limit-TextLength -Text $stderr -MaxChars $script:MaxCapturedTextChars

    return [ordered]@{
        command           = $displayCommand
        args              = @($Arguments)
        working_directory = $WorkingDirectory
        exit_code         = $exitCode
        timed_out         = $timedOut
        duration_ms       = $durationMs
        launch_error      = $launchError
        diagnostic_hint   = $diagnosticHint
        stdout_path       = $stdoutPath
        stderr_path       = $stderrPath
        combined_path     = $combinedPath
        stdout            = $stdoutLimited.Text
        stdout_truncated  = $stdoutLimited.Truncated
        stderr            = $stderrLimited.Text
        stderr_truncated  = $stderrLimited.Truncated
    }
}

function Complete-ReportAndExit {
    param(
        [Parameter(Mandatory = $true)][System.Collections.IDictionary]$Report,
        [Parameter(Mandatory = $true)][int]$ExitCode,
        [string]$SummaryFilePath = ''
    )

    $Report.exit_code = $ExitCode
    $json = $Report | ConvertTo-Json -Depth 6

    if (-not [string]::IsNullOrWhiteSpace($SummaryFilePath)) {
        try {
            Write-Utf8NoBom -Path $SummaryFilePath -Content $json
            $Report.summary_path = $SummaryFilePath
            $json = $Report | ConvertTo-Json -Depth 6
            Write-Utf8NoBom -Path $SummaryFilePath -Content $json
        } catch {
            Write-Error ('Failed to write summary.json: ' + $_.Exception.Message) -ErrorAction Continue
        }
    }

    if ($Format -eq 'Json') {
        Write-Output $json
    } else {
        Write-Output 'BloodTex Manual QPDF Verification (explicit path only; no installs, PATH edits, or parity claim)'
        Write-Output ('Timestamp: ' + $Report.timestamp_local)
        Write-Output ('PowerShell: ' + $Report.powershell_version)
        Write-Output ('Expected version: ' + $Report.expected_version)
        Write-Output ('Expected install root: ' + $Report.expected_install_root)
        Write-Output ('Explicit qpdf.exe: ' + $(if ($Report.qpdf_exe) { $Report.qpdf_exe } else { 'NOT_PROVIDED' }))
        Write-Output ('qpdf.exe SHA256: ' + $(if ($Report.qpdf_exe_sha256) { $Report.qpdf_exe_sha256 } else { 'NOT_COMPUTED' }))
        Write-Output ('Under expected install root: ' + $(if ($null -eq $Report.under_expected_install_root) { 'n/a' } else { [string]$Report.under_expected_install_root }))
        Write-Output ''
        Write-Output ('[archive] status=' + $Report.archive_check.status + ' expected=' + $Report.archive_check.expected_sha256)
        if (-not [string]::IsNullOrWhiteSpace($Report.archive_check.path)) {
            Write-Output ('  path=' + $Report.archive_check.path)
            Write-Output ('  actual=' + $(if ($Report.archive_check.actual_sha256) { $Report.archive_check.actual_sha256 } else { 'n/a' }))
        }
        Write-Output ('[version] status=' + $Report.version_check.status + ' matched=' + [string]$Report.version_matched + ' exit=' + $(if ($null -eq $Report.version_check.exit_code) { 'n/a' } else { [string]$Report.version_check.exit_code }))
        if (-not [string]::IsNullOrWhiteSpace($Report.version_check.reported_line)) {
            Write-Output ('  reported=' + $Report.version_check.reported_line)
        }
        if (-not [string]::IsNullOrWhiteSpace($Report.version_check.diagnostic_hint)) {
            Write-Output ('  hint=' + $Report.version_check.diagnostic_hint)
        }
        Write-Output ('[pdf_checks] status=' + $Report.pdf_checks_status + ' total=' + [string]$Report.pdf_check_summary.total + ' passed=' + [string]$Report.pdf_check_summary.passed + ' warnings=' + [string]$Report.pdf_check_summary.warnings + ' errors=' + [string]$Report.pdf_check_summary.errors)
        foreach ($item in @($Report.pdf_checks)) {
            $ec = if ($null -eq $item.qpdf_exit_code) { 'n/a' } else { [string]$item.qpdf_exit_code }
            Write-Output ('  [' + $item.status + '] exit=' + $ec + ' pdf=' + $item.pdf_path)
            if (-not [string]::IsNullOrWhiteSpace($item.note)) {
                Write-Output ('    note=' + $item.note)
            }
            if (-not [string]::IsNullOrWhiteSpace($item.diagnostic_hint)) {
                Write-Output ('    hint=' + $item.diagnostic_hint)
            }
        }
        Write-Output ''
        Write-Output ('STATUS=' + $Report.status)
        Write-Output ('EXIT_CODE=' + [string]$Report.exit_code)
        Write-Output ('CLEAN_CHECKS_ONLY=' + [string]$Report.clean_checks_only)
        if (-not [string]::IsNullOrWhiteSpace($Report.failure_reason)) {
            Write-Output ('FAILURE_REASON=' + $Report.failure_reason)
        }
        if (-not [string]::IsNullOrWhiteSpace($Report.summary_path)) {
            Write-Output ('SUMMARY_PATH=' + $Report.summary_path)
        }
        Write-Output 'QPDF_CHECK_SCOPE=syntactic_structure_only_not_semantics_or_parity'
        Write-Output 'PARITY_CLAIMED=false'
        Write-Output 'BLOOD_022_VERIFIED=false'
        Write-Output 'CORPUS_PARITY_VERIFIED=false'
    }

    exit $ExitCode
}

$timestampLocal = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
$normalizedExpectedHash = if ($null -eq $ExpectedArchiveSha256) { '' } else { $ExpectedArchiveSha256.Trim().ToLowerInvariant() }
$trimmedExpectedVersion = if ($null -eq $ExpectedVersion) { '' } else { $ExpectedVersion.Trim() }
$workingDir = Get-SafeWorkingDirectory

$report = [ordered]@{
    script                      = 'tests/verify-qpdf-manual.ps1'
    mode                        = 'explicit_qpdf_verification'
    timestamp_local             = $timestampLocal
    powershell_version          = $PSVersionTable.PSVersion.ToString()
    status                      = 'pending'
    exit_code                   = $null
    failure_reason              = ''
    expected_version            = $trimmedExpectedVersion
    expected_install_root       = $ExpectedInstallRoot
    require_under_install_root  = [bool]$RequireUnderInstallRoot
    allow_warnings              = [bool]$AllowWarnings
    qpdf_exe                    = ''
    qpdf_exe_sha256             = ''
    under_expected_install_root = $null
    version_matched             = $false
    archive_sha256_verified     = $null
    pgp_signature_verified      = $false
    sigstore_verified           = $false
    qpdf_check_scope            = 'syntactic_structure_only_not_semantics_or_parity'
    parity_claimed              = $false
    blood_022_verified          = $false
    corpus_parity_verified      = $false
    log_dir                     = ''
    summary_path                = ''
    clean_checks_only           = $false
    archive_check               = [ordered]@{
        status          = 'skipped_not_provided'
        path            = ''
        bytes           = $null
        expected_sha256 = $normalizedExpectedHash
        actual_sha256   = ''
        note            = 'No -ArchivePath supplied; local archive hash not verified by this run.'
    }
    version_check               = [ordered]@{
        status           = 'pending'
        command          = ''
        exit_code        = $null
        timed_out        = $false
        duration_ms      = $null
        stream           = 'none'
        reported_line    = ''
        launch_error     = ''
        diagnostic_hint  = ''
        stdout_path      = ''
        stderr_path      = ''
        combined_path    = ''
        stdout           = ''
        stdout_truncated = $false
        stderr           = ''
        stderr_truncated = $false
    }
    pdf_checks_status           = 'not_requested_pending_later_validation'
    pdf_check_summary           = [ordered]@{
        total    = 0
        passed   = 0
        warnings = 0
        errors   = 0
    }
    pdf_checks                  = @()
}

# Optional log directory setup (read-only by default when omitted).
$resolvedLogDir = ''
$summaryPath = ''
if (-not [string]::IsNullOrWhiteSpace($LogDir)) {
    try {
        $resolvedLogDir = Resolve-AbsolutePath -PathValue $LogDir
        $null = [System.IO.Directory]::CreateDirectory($resolvedLogDir)
        $report.log_dir = $resolvedLogDir
        $summaryPath = Join-Path -Path $resolvedLogDir -ChildPath 'summary.json'
    } catch {
        $report.status = 'failed_preflight'
        $report.failure_reason = 'Failed to prepare -LogDir: ' + $_.Exception.Message
        Complete-ReportAndExit -Report $report -ExitCode 2
    }
}

# Preflight 1: expected version and expected archive SHA-256 format.
if ([string]::IsNullOrWhiteSpace($trimmedExpectedVersion) -or $trimmedExpectedVersion -match '[\x00-\x1f\x7f]') {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Invalid -ExpectedVersion value.'
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

if ($normalizedExpectedHash -notmatch '^[0-9a-f]{64}$') {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Invalid -ExpectedArchiveSha256 format; expected 64 hexadecimal characters.'
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

$resolvedInstallRoot = ''
try {
    $resolvedInstallRoot = Resolve-AbsolutePath -PathValue $ExpectedInstallRoot
    $report.expected_install_root = $resolvedInstallRoot
} catch {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Invalid -ExpectedInstallRoot path: ' + $_.Exception.Message
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

# Preflight 2: explicit -QpdfExe path (no PATH fallback, no polling).
if ([string]::IsNullOrWhiteSpace($QpdfExe)) {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Explicit -QpdfExe path is required. No PATH fallback and no scanning or polling of unfinished extractions is performed.'
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

$resolvedQpdf = ''
try {
    $resolvedQpdf = Resolve-AbsolutePath -PathValue $QpdfExe
} catch {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Invalid -QpdfExe path: ' + $_.Exception.Message
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}
$report.qpdf_exe = $resolvedQpdf

if (-not (Test-Path -LiteralPath $resolvedQpdf -PathType Leaf -ErrorAction SilentlyContinue)) {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Explicit -QpdfExe file not found: ' + $resolvedQpdf + '. No PATH fallback or polling performed.'
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

$qpdfExt = [System.IO.Path]::GetExtension($resolvedQpdf)
if ($qpdfExt -ine '.exe') {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Explicit -QpdfExe must point to a .exe file; refusing non-executable extension: ' + $qpdfExt
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

$underInstallRoot = Test-PathUnderDirectory -CandidateFullPath $resolvedQpdf -RootFullPath $resolvedInstallRoot
$report.under_expected_install_root = $underInstallRoot
if ($RequireUnderInstallRoot -and -not $underInstallRoot) {
    $report.status = 'failed_preflight'
    $report.failure_reason = '-RequireUnderInstallRoot was set, but -QpdfExe is outside ' + $resolvedInstallRoot + ': ' + $resolvedQpdf
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

# Preflight 3: optional local archive SHA-256 check (before running qpdf.exe).
if (-not [string]::IsNullOrWhiteSpace($ArchivePath)) {
    $resolvedArchive = ''
    try {
        $resolvedArchive = Resolve-AbsolutePath -PathValue $ArchivePath
    } catch {
        $report.archive_check.status = 'invalid_path'
        $report.archive_check.note = $_.Exception.Message
        $report.archive_sha256_verified = $false
        $report.status = 'failed_preflight'
        $report.failure_reason = 'Invalid -ArchivePath: ' + $_.Exception.Message
        Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
    }
    $report.archive_check.path = $resolvedArchive

    if (-not (Test-Path -LiteralPath $resolvedArchive -PathType Leaf -ErrorAction SilentlyContinue)) {
        $report.archive_check.status = 'missing'
        $report.archive_check.note = 'Archive file not found.'
        $report.archive_sha256_verified = $false
        $report.status = 'failed_preflight'
        $report.failure_reason = 'Explicit -ArchivePath not found: ' + $resolvedArchive
        Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
    }

    $archiveItem = Get-Item -LiteralPath $resolvedArchive -ErrorAction Stop
    $archiveHash = (Get-FileHash -LiteralPath $resolvedArchive -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $report.archive_check.bytes = [int64]$archiveItem.Length
    $report.archive_check.actual_sha256 = $archiveHash

    if ($archiveHash -ne $normalizedExpectedHash) {
        $report.archive_check.status = 'mismatch'
        $report.archive_check.note = 'Computed archive SHA-256 does not match expected digest; aborting before executing qpdf.exe.'
        $report.archive_sha256_verified = $false
        $report.status = 'failed_preflight'
        $report.failure_reason = 'Archive SHA-256 mismatch for ' + $resolvedArchive + ' (actual=' + $archiveHash + ', expected=' + $normalizedExpectedHash + ').'
        Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
    }

    $report.archive_check.status = 'passed'
    $report.archive_check.note = 'Archive SHA-256 matched expected digest. PGP clearsign and Sigstore signatures were not checked.'
    $report.archive_sha256_verified = $true
}

# Preflight 4: validate all requested -PdfPath inputs before running qpdf.exe.
$resolvedPdfs = New-Object 'System.Collections.Generic.List[string]'
$rawPdfPaths = @($PdfPath)
if ($rawPdfPaths.Count -gt 0) {
    foreach ($candidatePdf in $rawPdfPaths) {
        if ([string]::IsNullOrWhiteSpace($candidatePdf)) {
            $report.pdf_checks_status = 'failed_preflight'
            $report.status = 'failed_preflight'
            $report.failure_reason = 'One of the supplied -PdfPath entries is blank.'
            Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
        }
        $fullPdf = ''
        try {
            $fullPdf = Resolve-AbsolutePath -PathValue $candidatePdf
        } catch {
            $report.pdf_checks_status = 'failed_preflight'
            $report.status = 'failed_preflight'
            $report.failure_reason = 'Invalid -PdfPath entry "' + $candidatePdf + '": ' + $_.Exception.Message
            Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
        }
        if ($fullPdf.StartsWith('-')) {
            $report.pdf_checks_status = 'failed_preflight'
            $report.status = 'failed_preflight'
            $report.failure_reason = 'Refusing resolved -PdfPath starting with "-": ' + $fullPdf
            Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
        }
        if (-not (Test-Path -LiteralPath $fullPdf -PathType Leaf -ErrorAction SilentlyContinue)) {
            $report.pdf_checks_status = 'failed_preflight'
            $report.status = 'failed_preflight'
            $report.failure_reason = 'Requested -PdfPath file not found: ' + $fullPdf
            Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
        }
        $null = $resolvedPdfs.Add($fullPdf)
    }
}

# Record SHA-256 of the explicit qpdf.exe before invoking it.
try {
    $qpdfHash = (Get-FileHash -LiteralPath $resolvedQpdf -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $report.qpdf_exe_sha256 = $qpdfHash
} catch {
    $report.status = 'failed_preflight'
    $report.failure_reason = 'Failed to hash -QpdfExe: ' + $_.Exception.Message
    Complete-ReportAndExit -Report $report -ExitCode 2 -SummaryFilePath $summaryPath
}

Write-InfoLine ('Running qpdf --version: ' + $resolvedQpdf)

# Step 1: verify exact qpdf --version output before any --check run.
$versionRun = Invoke-QpdfCommand -Executable $resolvedQpdf -Arguments @('--version') -WorkingDirectory $workingDir -InvokeTimeoutSeconds $TimeoutSeconds -LogDirectory $resolvedLogDir -LogPrefix '01-version'
$versionStream = 'none'
$reportedLine = ''
if (-not [string]::IsNullOrWhiteSpace($versionRun.stdout)) {
    $versionStream = 'stdout'
    $reportedLine = Get-FirstNonEmptyLine -Text $versionRun.stdout
} elseif (-not [string]::IsNullOrWhiteSpace($versionRun.stderr)) {
    $versionStream = 'stderr'
    $reportedLine = Get-FirstNonEmptyLine -Text $versionRun.stderr
}

$versionPattern = '(?im)^\s*qpdf\s+version\s+' + [regex]::Escape($trimmedExpectedVersion) + '(?![0-9.A-Za-z-])'
$versionMatched = ($versionRun.exit_code -eq 0) -and (-not $versionRun.timed_out) -and ($versionRun.launch_error.Length -eq 0) -and ($versionRun.stdout -match $versionPattern)

$report.version_matched = [bool]$versionMatched
$report.version_check = [ordered]@{
    status           = if ($versionMatched) { 'passed' } else { 'failed' }
    command          = $versionRun.command
    exit_code        = $versionRun.exit_code
    timed_out        = $versionRun.timed_out
    duration_ms      = $versionRun.duration_ms
    stream           = $versionStream
    reported_line    = $reportedLine
    launch_error     = $versionRun.launch_error
    diagnostic_hint  = $versionRun.diagnostic_hint
    stdout_path      = $versionRun.stdout_path
    stderr_path      = $versionRun.stderr_path
    combined_path    = $versionRun.combined_path
    stdout           = $versionRun.stdout
    stdout_truncated = $versionRun.stdout_truncated
    stderr           = $versionRun.stderr
    stderr_truncated = $versionRun.stderr_truncated
}

if (-not $versionMatched) {
    $exitNote = if ($null -eq $versionRun.exit_code) { 'n/a' } else { [string]$versionRun.exit_code }
    $report.status = 'failed_version'
    $report.failure_reason = 'qpdf --version did not exit 0 with stdout matching "qpdf version ' + $trimmedExpectedVersion + '" (exit=' + $exitNote + '). Aborting before any --check validation.'
    Complete-ReportAndExit -Report $report -ExitCode 3 -SummaryFilePath $summaryPath
}

# Step 2: optional qpdf --check validation for each requested PDF.
$pdfResults = New-Object 'System.Collections.Generic.List[object]'
$passedCount = 0
$warningCount = 0
$errorCount = 0

for ($i = 0; $i -lt $resolvedPdfs.Count; $i++) {
    $pdfItem = $resolvedPdfs[$i]
    $stepIndex = $i + 2
    $prefix = ('{0:D2}-check' -f $stepIndex)
    Write-InfoLine ('Running qpdf --check: ' + $pdfItem)

    $checkRun = Invoke-QpdfCommand -Executable $resolvedQpdf -Arguments @('--check', $pdfItem) -WorkingDirectory $workingDir -InvokeTimeoutSeconds $TimeoutSeconds -LogDirectory $resolvedLogDir -LogPrefix $prefix

    $checkStatus = 'error'
    $checkNote = ''
    if ($checkRun.timed_out) {
        $checkStatus = 'timed_out'
        $checkNote = $checkRun.launch_error
        $errorCount++
    } elseif ($checkRun.launch_error.Length -gt 0 -or $null -eq $checkRun.exit_code) {
        $checkStatus = 'launch_error'
        $checkNote = $checkRun.launch_error
        $errorCount++
    } elseif ($checkRun.exit_code -eq 0) {
        $checkStatus = 'passed'
        $checkNote = 'Syntactically valid per qpdf --check (no errors or warnings). Does not validate content semantics, rendering, or LaTeX parity.'
        $passedCount++
    } elseif ($checkRun.exit_code -eq 3) {
        $checkStatus = 'warning'
        $checkNote = 'Recoverable warnings detected without errors (qpdf exit 3).'
        $warningCount++
    } elseif ($checkRun.exit_code -eq 2) {
        $checkStatus = 'failed'
        $checkNote = 'PDF structural/syntax errors detected (qpdf exit 2).'
        $errorCount++
    } elseif ($checkRun.exit_code -eq 1) {
        $checkStatus = 'error'
        $checkNote = 'Exit code 1 is not used by qpdf itself; indicates host/invocation failure.'
        $errorCount++
    } else {
        $checkStatus = 'error'
        $checkNote = 'Unexpected qpdf exit code: ' + [string]$checkRun.exit_code
        $errorCount++
    }

    $null = $pdfResults.Add([ordered]@{
        pdf_path         = $pdfItem
        status           = $checkStatus
        qpdf_exit_code   = $checkRun.exit_code
        timed_out        = $checkRun.timed_out
        duration_ms      = $checkRun.duration_ms
        note             = $checkNote
        diagnostic_hint  = $checkRun.diagnostic_hint
        command          = $checkRun.command
        stdout_path      = $checkRun.stdout_path
        stderr_path      = $checkRun.stderr_path
        combined_path    = $checkRun.combined_path
        stdout           = $checkRun.stdout
        stdout_truncated = $checkRun.stdout_truncated
        stderr           = $checkRun.stderr
        stderr_truncated = $checkRun.stderr_truncated
    })
}

$report.pdf_checks = @($pdfResults.ToArray())
$report.pdf_check_summary = [ordered]@{
    total    = $resolvedPdfs.Count
    passed   = $passedCount
    warnings = $warningCount
    errors   = $errorCount
}

if ($resolvedPdfs.Count -eq 0) {
    $report.pdf_checks_status = 'not_requested_pending_later_validation'
    $report.status = 'version_passed_no_pdfs_checked'
    $report.clean_checks_only = $true
    Complete-ReportAndExit -Report $report -ExitCode 0 -SummaryFilePath $summaryPath
}

if ($errorCount -gt 0) {
    $report.pdf_checks_status = 'failed'
    $report.status = 'failed_pdf_check'
    $report.clean_checks_only = $false
    $report.failure_reason = 'One or more PDFs failed qpdf --check (errors=' + [string]$errorCount + ', warnings=' + [string]$warningCount + ').'
    Complete-ReportAndExit -Report $report -ExitCode 1 -SummaryFilePath $summaryPath
}

if ($warningCount -gt 0) {
    $report.clean_checks_only = $false
    if ($AllowWarnings) {
        $report.pdf_checks_status = 'warnings_allowed'
        $report.status = 'passed_with_warnings'
        $report.failure_reason = ''
        Complete-ReportAndExit -Report $report -ExitCode 0 -SummaryFilePath $summaryPath
    }
    $report.pdf_checks_status = 'warnings'
    $report.status = 'warning_pdf_check'
    $report.failure_reason = 'One or more PDFs returned qpdf --check warnings without errors (warnings=' + [string]$warningCount + ').'
    Complete-ReportAndExit -Report $report -ExitCode 4 -SummaryFilePath $summaryPath
}

$report.pdf_checks_status = 'passed'
$report.status = 'passed'
$report.clean_checks_only = $true
Complete-ReportAndExit -Report $report -ExitCode 0 -SummaryFilePath $summaryPath
