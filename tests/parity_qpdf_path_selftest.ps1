<#
.SYNOPSIS
    Self-test for optional -QpdfPath hardening in tests/parity/run_parity.ps1.

.DESCRIPTION
    Windows PowerShell 5.1-compatible, pure-ASCII self-test.
    Verifies ASCII purity and AST parsing of tests/parity/run_parity.ps1 without
    executing any Blood binary or parity corpus, loads only the narrow helper
    functions from the parsed AST to test explicit qpdf.exe path validation,
    PATH shadowing via -CommandType Application, -NoExternalTools precedence,
    and Markdown/report metadata wiring, and executes read-only subprocess
    checks for -ValidateManifestOnly and -DryRun using an isolated temporary
    directory that is deleted on exit.

    Note: Synthetic placeholder qpdf.exe files created in the temp directory
    are intentional and are never executed. Symlink/PE binary validation and
    mapped-drive/extended-path support are deferred.
#>
[CmdletBinding()]
param(
    [string]$RunnerPath = "",
    [string]$QpdfPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($RunnerPath)) {
    $RunnerPath = Join-Path $PSScriptRoot "parity\run_parity.ps1"
} else {
    $RunnerPath = (Resolve-Path -LiteralPath $RunnerPath).Path
}

if (-not (Test-Path -LiteralPath $RunnerPath -PathType Leaf)) {
    Write-Host "FAIL: Runner script not found: $RunnerPath" -ForegroundColor Red
    exit 2
}

$runnerBytes = [System.IO.File]::ReadAllBytes($RunnerPath)
$runnerNonAscii = 0
foreach ($b in $runnerBytes) {
    if ($b -gt 127) { $runnerNonAscii++ }
}
if ($runnerNonAscii -ne 0) {
    Write-Host "FAIL: Runner script contains $runnerNonAscii non-ASCII byte(s): $RunnerPath" -ForegroundColor Red
    exit 1
}

$selfBytes = [System.IO.File]::ReadAllBytes($PSCommandPath)
$selfNonAscii = 0
foreach ($b in $selfBytes) {
    if ($b -gt 127) { $selfNonAscii++ }
}
if ($selfNonAscii -ne 0) {
    Write-Host "FAIL: Self-test script contains $selfNonAscii non-ASCII byte(s): $PSCommandPath" -ForegroundColor Red
    exit 1
}

$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($RunnerPath, [ref]$tokens, [ref]$parseErrors)
if ($null -ne $parseErrors -and $parseErrors.Count -gt 0) {
    Write-Host "FAIL: AST parse errors in ${RunnerPath}:" -ForegroundColor Red
    foreach ($pe in $parseErrors) {
        Write-Host "  $($pe.Message)" -ForegroundColor Red
    }
    exit 1
}

$selfTokens = $null
$selfParseErrors = $null
[void][System.Management.Automation.Language.Parser]::ParseFile($PSCommandPath, [ref]$selfTokens, [ref]$selfParseErrors)
if ($null -ne $selfParseErrors -and $selfParseErrors.Count -gt 0) {
    Write-Host "FAIL: AST parse errors in ${PSCommandPath}:" -ForegroundColor Red
    foreach ($pe in $selfParseErrors) {
        Write-Host "  $($pe.Message)" -ForegroundColor Red
    }
    exit 1
}

$passed = 0
$failed = 0
$failures = New-Object System.Collections.Generic.List[string]

function Record-Result {
    param(
        [string]$Name,
        [bool]$Ok,
        [string]$Detail = ""
    )
    if ($Ok) {
        $script:passed++
        Write-Host "[PASS] $Name" -ForegroundColor Green
    } else {
        $script:failed++
        $msg = if ([string]::IsNullOrEmpty($Detail)) { $Name } else { "$Name :: $Detail" }
        $script:failures.Add($msg)
        Write-Host "[FAIL] $msg" -ForegroundColor Red
    }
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

function Invoke-RunnerSubprocess {
    param(
        [string]$ScriptPath,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [switch]$OverridePath,
        [string]$PathValue = ""
    )
    $psExe = Join-Path $PSHOME "powershell.exe"
    $fullArgs = New-Object System.Collections.Generic.List[string]
    $fullArgs.Add("-NoProfile")
    $fullArgs.Add("-ExecutionPolicy")
    $fullArgs.Add("Bypass")
    $fullArgs.Add("-File")
    $fullArgs.Add($ScriptPath)
    foreach ($a in $Arguments) {
        $fullArgs.Add($a)
    }

    $quotedArgs = New-Object System.Collections.Generic.List[string]
    foreach ($a in $fullArgs) {
        $quotedArgs.Add((Format-WindowsArgument $a))
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $psExe
    $psi.Arguments = ($quotedArgs -join ' ')
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    if ($OverridePath) {
        $psi.EnvironmentVariables["PATH"] = $PathValue
    }

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    try {
        [void]$proc.Start()
        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(30000)) {
            try { $proc.Kill() } catch {}
            return [PSCustomObject]@{
                exit_code = -1
                timed_out = $true
                stdout    = ""
                stderr    = "Timed out after 30s"
            }
        }
        $stdout = if ($stdoutTask.Wait(5000)) { $stdoutTask.Result } else { "" }
        $stderr = if ($stderrTask.Wait(5000)) { $stderrTask.Result } else { "" }
        return [PSCustomObject]@{
            exit_code = [int]$proc.ExitCode
            timed_out = $false
            stdout    = $stdout
            stderr    = $stderr
        }
    } finally {
        $proc.Dispose()
    }
}

function Invoke-PowerShellCommandSubprocess {
    param(
        [string]$Command,
        [string]$WorkingDirectory,
        [switch]$OverridePath,
        [string]$PathValue = ""
    )
    $psExe = Join-Path $PSHOME "powershell.exe"
    $quotedArgs = @(
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        (Format-WindowsArgument $Command)
    )

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $psExe
    $psi.Arguments = ($quotedArgs -join ' ')
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    if ($OverridePath) {
        $psi.EnvironmentVariables["PATH"] = $PathValue
    }

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    try {
        [void]$proc.Start()
        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(30000)) {
            try { $proc.Kill() } catch {}
            return [PSCustomObject]@{
                exit_code = -1
                timed_out = $true
                stdout    = ""
                stderr    = "Timed out after 30s"
            }
        }
        $stdout = if ($stdoutTask.Wait(5000)) { $stdoutTask.Result } else { "" }
        $stderr = if ($stderrTask.Wait(5000)) { $stderrTask.Result } else { "" }
        return [PSCustomObject]@{
            exit_code = [int]$proc.ExitCode
            timed_out = $false
            stdout    = $stdout
            stderr    = $stderr
        }
    } finally {
        $proc.Dispose()
    }
}

function Assert-ThrowsContaining {
    param(
        [string]$Name,
        [scriptblock]$Action,
        [string]$ExpectedText
    )
    $threw = $false
    $msg = ""
    try {
        [void](& $Action)
    } catch {
        $threw = $true
        $msg = $_.Exception.Message
    }
    if (-not $threw) {
        Record-Result -Name $Name -Ok $false -Detail "expected exception containing '$ExpectedText', but call succeeded"
        return
    }
    if ($msg -notlike "*$ExpectedText*") {
        Record-Result -Name $Name -Ok $false -Detail "exception message '$msg' did not contain '$ExpectedText'"
        return
    }
    Record-Result -Name $Name -Ok $true
}

# Verify expected param block entries exist.
$paramNames = @()
if ($null -ne $ast.ParamBlock) {
    foreach ($p in $ast.ParamBlock.Parameters) {
        $paramNames += $p.Name.VariablePath.UserPath
    }
}
Record-Result -Name "ast_has_QpdfPath_param" -Ok ($paramNames -contains "QpdfPath") -Detail ("params=" + ($paramNames -join ","))
Record-Result -Name "ast_has_NoExternalTools_param" -Ok ($paramNames -contains "NoExternalTools") -Detail ("params=" + ($paramNames -join ","))

$requiredFunctions = @(
    "Has-Prop",
    "Resolve-ExplicitQpdfPath",
    "Find-ExternalTools",
    "ConvertTo-MarkdownSummary"
)
$funcDefs = $ast.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
}, $false)

$loaded = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
foreach ($fn in $funcDefs) {
    if ($requiredFunctions -contains $fn.Name) {
        Invoke-Expression $fn.Extent.Text
        [void]$loaded.Add($fn.Name)
    }
}
foreach ($name in $requiredFunctions) {
    if (-not $loaded.Contains($name)) {
        Record-Result -Name "ast_loaded_$name" -Ok $false -Detail "function not found in AST"
        Write-Host "SELFTEST_SUMMARY: passed=$passed failed=$failed ast_errors=0"
        exit 1
    }
}
Record-Result -Name "ast_loaded_required_helpers" -Ok $true

# Safe AST invariants for single resolution, CommandType Application, and report metadata wiring.
$findToolsAst = @($funcDefs | Where-Object { $_.Name -eq "Find-ExternalTools" })[0]
$findResolveCalls = @($findToolsAst.FindAll({
    param($node)
    ($node -is [System.Management.Automation.Language.CommandAst]) -and
    ($node.GetCommandName() -eq "Resolve-ExplicitQpdfPath")
}, $true))
Record-Result -Name "ast_find_tools_calls_resolve_once" -Ok ($findResolveCalls.Count -eq 1) -Detail "count=$($findResolveCalls.Count)"

$findGetCmdCalls = @($findToolsAst.FindAll({
    param($node)
    ($node -is [System.Management.Automation.Language.CommandAst]) -and
    ($node.GetCommandName() -eq "Get-Command")
}, $true))
$hasCmdTypeApp = $false
if ($findGetCmdCalls.Count -eq 1) {
    $cmdText = $findGetCmdCalls[0].Extent.Text
    $hasCmdTypeApp = ($cmdText -match '-CommandType\s+Application\b')
}
Record-Result -Name "ast_find_tools_uses_commandtype_application" -Ok $hasCmdTypeApp -Detail "getCommandCount=$($findGetCmdCalls.Count)"

$mainResolveCalls = @($ast.EndBlock.FindAll({
    param($node)
    if (-not ($node -is [System.Management.Automation.Language.CommandAst])) { return $false }
    if ($node.GetCommandName() -ne "Resolve-ExplicitQpdfPath") { return $false }
    $p = $node.Parent
    while ($null -ne $p) {
        if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $false }
        $p = $p.Parent
    }
    return $true
}, $true))
Record-Result -Name "ast_main_does_not_double_resolve_qpdf" -Ok ($mainResolveCalls.Count -eq 0) -Detail "mainResolveCount=$($mainResolveCalls.Count)"

$mainFindTryCatch = @($ast.EndBlock.FindAll({
    param($node)
    if (-not ($node -is [System.Management.Automation.Language.TryStatementAst])) { return $false }
    $p = $node.Parent
    while ($null -ne $p) {
        if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $false }
        $p = $p.Parent
    }
    $callsFind = $node.Body.Extent.Text -match '\bFind-ExternalTools\b'
    $catchExits2 = $false
    foreach ($cc in $node.CatchClauses) {
        if ($cc.Body.Extent.Text -match '\bexit\s+2\b') { $catchExits2 = $true }
    }
    return ($callsFind -and $catchExits2)
}, $true))
Record-Result -Name "ast_main_catches_find_tools_exit_2" -Ok ($mainFindTryCatch.Count -eq 1) -Detail "count=$($mainFindTryCatch.Count)"

$mdFuncAst = @($funcDefs | Where-Object { $_.Name -eq "ConvertTo-MarkdownSummary" })[0]
$mdText = $mdFuncAst.Extent.Text
Record-Result -Name "ast_markdown_references_qpdf_path_and_source" -Ok (($mdText -match '"qpdf_path"') -and ($mdText -match '\.qpdf_path\b') -and ($mdText -match '"qpdf_source"') -and ($mdText -match '\.qpdf_source\b')) -Detail "ConvertTo-MarkdownSummary missing qpdf_path/qpdf_source wiring"

$reportAssign = @($ast.EndBlock.FindAll({
    param($node)
    if (-not ($node -is [System.Management.Automation.Language.AssignmentStatementAst])) { return $false }
    $p = $node.Parent
    while ($null -ne $p) {
        if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $false }
        $p = $p.Parent
    }
    return ($node.Left.Extent.Text -eq '$report')
}, $true))
$reportMetaOk = $false
$reportMetaDetail = "assignment not found"
if ($reportAssign.Count -eq 1) {
    $rt = $reportAssign[0].Right.Extent.Text
    $reportMetaOk = ($rt -match 'qpdf_path\s*=\s*\$resolvedQpdfPath\b') -and
        ($rt -match 'qpdf_source\s*=\s*\$qpdfSource\b') -and
        ($rt -match 'external_tools\s*=\s*\$tools\b') -and
        ($rt -match 'parity_claimed\s*=\s*\$false\b') -and
        ($rt -match 'corpus_verified\s*=\s*\$false\b')
    $reportMetaDetail = "missing expected report metadata fields"
}
Record-Result -Name "ast_report_metadata_wiring" -Ok $reportMetaOk -Detail $reportMetaDetail

$manifestPath = Join-Path (Split-Path -Parent $RunnerPath) "manifest.json"
$manifestHashBefore = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("bloodtex-qpdf-selftest-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null

try {
    # Synthetic placeholder qpdf.exe files are intentional and are never executed.
    $fakeBinDir = Join-Path $tempRoot "bin"
    New-Item -ItemType Directory -Path $fakeBinDir -Force | Out-Null
    $fakeQpdf = Join-Path $fakeBinDir "qpdf.exe"
    [System.IO.File]::WriteAllText($fakeQpdf, "placeholder-not-executed", [System.Text.Encoding]::ASCII)

    $pathBinDir = Join-Path $tempRoot "pathbin"
    New-Item -ItemType Directory -Path $pathBinDir -Force | Out-Null
    $pathQpdf = Join-Path $pathBinDir "qpdf.exe"
    [System.IO.File]::WriteAllText($pathQpdf, "placeholder-path-not-executed", [System.Text.Encoding]::ASCII)
    $expectedPathQpdf = [System.IO.Path]::GetFullPath($pathQpdf)

    $secondPathBinDir = Join-Path $tempRoot "pathbin2"
    New-Item -ItemType Directory -Path $secondPathBinDir -Force | Out-Null
    $secondPathQpdf = Join-Path $secondPathBinDir "qpdf.exe"
    [System.IO.File]::WriteAllText($secondPathQpdf, "placeholder-path2-not-executed", [System.Text.Encoding]::ASCII)

    $emptyBinDir = Join-Path $tempRoot "emptybin"
    New-Item -ItemType Directory -Path $emptyBinDir -Force | Out-Null

    $upperBinDir = Join-Path $tempRoot "upperbin"
    New-Item -ItemType Directory -Path $upperBinDir -Force | Out-Null
    $upperQpdf = Join-Path $upperBinDir "QPDF.EXE"
    [System.IO.File]::WriteAllText($upperQpdf, "placeholder-upper-not-executed", [System.Text.Encoding]::ASCII)
    $expectedUpperQpdf = [System.IO.Path]::GetFullPath($upperQpdf)

    $specialBinDir = Join-Path $tempRoot "dir with spaces [v1]"
    New-Item -ItemType Directory -Path $specialBinDir -Force | Out-Null
    $specialQpdf = Join-Path $specialBinDir "qpdf.exe"
    [System.IO.File]::WriteAllText($specialQpdf, "placeholder-special-not-executed", [System.Text.Encoding]::ASCII)
    $expectedSpecialQpdf = [System.IO.Path]::GetFullPath($specialQpdf)

    $wrongNameExe = Join-Path $fakeBinDir "other.exe"
    [System.IO.File]::WriteAllText($wrongNameExe, "placeholder", [System.Text.Encoding]::ASCII)

    $wrongExtFile = Join-Path $fakeBinDir "qpdf.bat"
    [System.IO.File]::WriteAllText($wrongExtFile, "@echo off", [System.Text.Encoding]::ASCII)

    $dirNamedQpdf = Join-Path (Join-Path $tempRoot "dircase") "qpdf.exe"
    New-Item -ItemType Directory -Path $dirNamedQpdf -Force | Out-Null

    $missingQpdf = Join-Path $tempRoot "missing\qpdf.exe"
    $dryRunOut = Join-Path $tempRoot "dry-run-out"

    # 1. Direct helper tests for Resolve-ExplicitQpdfPath.
    Record-Result -Name "helper_empty_returns_null" -Ok ($null -eq (Resolve-ExplicitQpdfPath -Path ""))
    Record-Result -Name "helper_null_returns_null" -Ok ($null -eq (Resolve-ExplicitQpdfPath -Path $null))

    Assert-ThrowsContaining -Name "helper_rejects_whitespace_only" -ExpectedText "whitespace-only" -Action {
        Resolve-ExplicitQpdfPath -Path "   "
    }
    Assert-ThrowsContaining -Name "helper_rejects_leading_space" -ExpectedText "leading or trailing whitespace" -Action {
        Resolve-ExplicitQpdfPath -Path (" " + $fakeQpdf)
    }
    Assert-ThrowsContaining -Name "helper_rejects_trailing_space" -ExpectedText "leading or trailing whitespace" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeQpdf + " ")
    }
    Assert-ThrowsContaining -Name "helper_rejects_control_char" -ExpectedText "control characters" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeBinDir + "\qp`ndf.exe")
    }
    Assert-ThrowsContaining -Name "helper_rejects_nul_char" -ExpectedText "control characters" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeBinDir + "\qp`0df.exe")
    }
    Assert-ThrowsContaining -Name "helper_rejects_wildcard_star" -ExpectedText "wildcards" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeBinDir + "\qp*.exe")
    }
    Assert-ThrowsContaining -Name "helper_rejects_wildcard_qmark" -ExpectedText "wildcards" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeBinDir + "\qpd?.exe")
    }
    Assert-ThrowsContaining -Name "helper_rejects_drive_relative" -ExpectedText "drive-relative" -Action {
        Resolve-ExplicitQpdfPath -Path "C:qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_trailing_dot" -ExpectedText "period" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeQpdf + ".")
    }
    Assert-ThrowsContaining -Name "helper_rejects_ads" -ExpectedText "alternate data stream" -Action {
        Resolve-ExplicitQpdfPath -Path ($fakeQpdf + ":stream")
    }
    Assert-ThrowsContaining -Name "helper_rejects_unc" -ExpectedText "local Windows filesystem path" -Action {
        Resolve-ExplicitQpdfPath -Path "\\server\share\qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_unc_forward_slashes" -ExpectedText "local Windows filesystem path" -Action {
        Resolve-ExplicitQpdfPath -Path "//server/share/qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_mixed_double_leading_slashes" -ExpectedText "local Windows filesystem path" -Action {
        Resolve-ExplicitQpdfPath -Path "\/server\share\qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_extended_path_deferred" -ExpectedText "local Windows filesystem path" -Action {
        Resolve-ExplicitQpdfPath -Path "\\?\C:\bin\qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_root_relative_backslash" -ExpectedText "root-relative" -Action {
        Resolve-ExplicitQpdfPath -Path "\bin\qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_root_relative_forward_slash" -ExpectedText "root-relative" -Action {
        Resolve-ExplicitQpdfPath -Path "/bin/qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_root_relative_single_backslash_leaf" -ExpectedText "root-relative" -Action {
        Resolve-ExplicitQpdfPath -Path "\qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_root_relative_single_forward_leaf" -ExpectedText "root-relative" -Action {
        Resolve-ExplicitQpdfPath -Path "/qpdf.exe"
    }
    Assert-ThrowsContaining -Name "helper_rejects_wrong_exe_name" -ExpectedText "must be 'qpdf.exe'" -Action {
        Resolve-ExplicitQpdfPath -Path $wrongNameExe
    }
    Assert-ThrowsContaining -Name "helper_rejects_bat_extension" -ExpectedText "must be 'qpdf.exe'" -Action {
        Resolve-ExplicitQpdfPath -Path $wrongExtFile
    }
    Assert-ThrowsContaining -Name "helper_rejects_directory_named_qpdf" -ExpectedText "directory" -Action {
        Resolve-ExplicitQpdfPath -Path $dirNamedQpdf
    }
    Assert-ThrowsContaining -Name "helper_rejects_missing_file" -ExpectedText "not found" -Action {
        Resolve-ExplicitQpdfPath -Path $missingQpdf
    }

    $resolvedFake = Resolve-ExplicitQpdfPath -Path $fakeQpdf
    $expectedFake = [System.IO.Path]::GetFullPath($fakeQpdf)
    Record-Result -Name "helper_accepts_synthetic_qpdf_exe" -Ok ($resolvedFake -ceq $expectedFake) -Detail "got='$resolvedFake' expected='$expectedFake'"

    $resolvedUpper = Resolve-ExplicitQpdfPath -Path $upperQpdf
    Record-Result -Name "helper_accepts_uppercase_QPDF_EXE" -Ok ($resolvedUpper -ceq $expectedUpperQpdf) -Detail "got='$resolvedUpper' expected='$expectedUpperQpdf'"

    $resolvedSpecial = Resolve-ExplicitQpdfPath -Path $specialQpdf
    Record-Result -Name "helper_accepts_spaces_and_brackets_path" -Ok ($resolvedSpecial -ceq $expectedSpecialQpdf) -Detail "got='$resolvedSpecial' expected='$expectedSpecialQpdf'"

    $savedEnvCwd = [System.Environment]::CurrentDirectory
    Push-Location -LiteralPath $tempRoot
    try {
        [System.Environment]::CurrentDirectory = $emptyBinDir
        $resolvedRel = Resolve-ExplicitQpdfPath -Path ".\bin\qpdf.exe"
        Record-Result -Name "helper_accepts_relative_qpdf_exe_uses_pwd" -Ok ($resolvedRel -ceq $expectedFake) -Detail "got='$resolvedRel' expected='$expectedFake'"

        $resolvedSpecialRel = Resolve-ExplicitQpdfPath -Path ".\dir with spaces [v1]\qpdf.exe"
        Record-Result -Name "helper_accepts_relative_spaces_and_brackets" -Ok ($resolvedSpecialRel -ceq $expectedSpecialQpdf) -Detail "got='$resolvedSpecialRel' expected='$expectedSpecialQpdf'"

        Assert-ThrowsContaining -Name "helper_rejects_root_relative_even_when_env_cwd_differs" -ExpectedText "root-relative" -Action {
            Resolve-ExplicitQpdfPath -Path "\bin\qpdf.exe"
        }
    } finally {
        [System.Environment]::CurrentDirectory = $savedEnvCwd
        Pop-Location
    }

    # 2. Direct helper tests for Find-ExternalTools (including PATH shadowing) and report rendering.
    $toolsExplicit = Find-ExternalTools -QpdfPath $fakeQpdf
    Record-Result -Name "find_tools_uses_explicit_qpdf" -Ok ($toolsExplicit.qpdf -ceq $expectedFake) -Detail "got='$($toolsExplicit.qpdf)'"

    $toolsDisabledValid = Find-ExternalTools -Disabled -QpdfPath $fakeQpdf
    $allNullValid = $true
    foreach ($prop in $toolsDisabledValid.PSObject.Properties) {
        if ($null -ne $prop.Value) { $allNullValid = $false }
    }
    Record-Result -Name "find_tools_disabled_overrides_valid_qpdf" -Ok $allNullValid

    $toolsDisabledMissing = Find-ExternalTools -Disabled -QpdfPath $missingQpdf
    $allNullMissing = $true
    foreach ($prop in $toolsDisabledMissing.PSObject.Properties) {
        if ($null -ne $prop.Value) { $allNullMissing = $false }
    }
    Record-Result -Name "find_tools_disabled_ignores_missing_qpdf" -Ok $allNullMissing

    Assert-ThrowsContaining -Name "find_tools_rejects_invalid_qpdf_without_fallback" -ExpectedText "not found" -Action {
        Find-ExternalTools -QpdfPath $missingQpdf
    }

    $savedPath = $env:PATH
    try {
        $env:PATH = $emptyBinDir
        $toolsShadowFuncNone = & {
            function qpdf { return "shadow-func" }
            return (Find-ExternalTools)
        }
        Record-Result -Name "find_tools_ignores_function_shadow_when_not_on_path" -Ok ($null -eq $toolsShadowFuncNone.qpdf) -Detail "got='$($toolsShadowFuncNone.qpdf)'"

        $toolsShadowAliasNone = & {
            Set-Alias -Name qpdf -Value Write-Output
            return (Find-ExternalTools)
        }
        Record-Result -Name "find_tools_ignores_alias_shadow_when_not_on_path" -Ok ($null -eq $toolsShadowAliasNone.qpdf) -Detail "got='$($toolsShadowAliasNone.qpdf)'"

        $env:PATH = $pathBinDir
        $toolsShadowFuncReal = & {
            function qpdf { return "shadow-func" }
            return (Find-ExternalTools)
        }
        Record-Result -Name "find_tools_prefers_path_app_over_function_shadow" -Ok ($toolsShadowFuncReal.qpdf -ceq $expectedPathQpdf) -Detail "got='$($toolsShadowFuncReal.qpdf)' expected='$expectedPathQpdf'"

        $toolsShadowAliasReal = & {
            Set-Alias -Name qpdf -Value Write-Output
            return (Find-ExternalTools)
        }
        Record-Result -Name "find_tools_prefers_path_app_over_alias_shadow" -Ok ($toolsShadowAliasReal.qpdf -ceq $expectedPathQpdf) -Detail "got='$($toolsShadowAliasReal.qpdf)' expected='$expectedPathQpdf'"

        $env:PATH = "$pathBinDir;$secondPathBinDir"
        $toolsMultiPath = Find-ExternalTools
        Record-Result -Name "find_tools_returns_single_string_for_multiple_path_hits" -Ok (($toolsMultiPath.qpdf -is [string]) -and ($toolsMultiPath.qpdf -ceq $expectedPathQpdf)) -Detail "type=$($toolsMultiPath.qpdf.GetType().FullName) val='$($toolsMultiPath.qpdf)'"

        $env:PATH = $upperBinDir
        $toolsUpperPath = Find-ExternalTools
        Record-Result -Name "find_tools_discovers_uppercase_QPDF_EXE_on_path" -Ok ($toolsUpperPath.qpdf -ieq $expectedUpperQpdf) -Detail "got='$($toolsUpperPath.qpdf)' expected='$expectedUpperQpdf'"

        $env:PATH = $specialBinDir
        $toolsSpecialPath = Find-ExternalTools
        Record-Result -Name "find_tools_discovers_spaces_and_brackets_on_path" -Ok ($toolsSpecialPath.qpdf -ceq $expectedSpecialQpdf) -Detail "got='$($toolsSpecialPath.qpdf)' expected='$expectedSpecialQpdf'"
    } finally {
        $env:PATH = $savedPath
    }

    $sampleReport = [PSCustomObject]@{
        generated_utc  = "2026-01-01T00:00:00.0000000Z"
        mode           = "dry_run"
        parity_claimed = $false
        corpus_verified = $false
        toolchain_target = "0.0.22"
        bloodtex_path  = "<bloodtex.exe>"
        external_tools = [PSCustomObject]@{
            pdftotext = $null
            pdfinfo   = $null
            qpdf      = $expectedFake
            pdftoppm  = $null
            pdflatex  = $null
            xelatex   = $null
        }
        qpdf_path      = $expectedFake
        qpdf_source    = "explicit"
        summary        = [PSCustomObject]@{
            manifest_total     = 42
            selected           = 0
            executed           = 0
            passed             = 0
            failed             = 0
            pending_unverified = 0
        }
        cases          = @()
    }
    $md = ConvertTo-MarkdownSummary -Report $sampleReport
    $expectedMdLine = "- ``qpdf``: $expectedFake"
    $expectedSrcLine = "- ``qpdf`` source: explicit"
    Record-Result -Name "markdown_records_qpdf_path_and_source" -Ok ($md.Contains($expectedMdLine) -and $md.Contains($expectedSrcLine)) -Detail "missing qpdf path or source line in markdown output"

    $overrideReport = [PSCustomObject]@{
        generated_utc    = "2026-01-01T00:00:00.0000000Z"
        mode             = "execute"
        parity_claimed   = $false
        corpus_verified  = $false
        toolchain_target = "0.0.22"
        bloodtex_path    = "<bloodtex.exe>"
        external_tools   = [PSCustomObject]@{
            pdftotext = $null
            pdfinfo   = $null
            qpdf      = $expectedPathQpdf
            pdftoppm  = $null
            pdflatex  = $null
            xelatex   = $null
        }
        qpdf_path        = $expectedFake
        qpdf_source      = "explicit"
        summary          = [PSCustomObject]@{
            manifest_total     = 42
            selected           = 0
            executed           = 0
            passed             = 0
            failed             = 0
            pending_unverified = 0
        }
        cases            = @()
    }
    $mdOverride = ConvertTo-MarkdownSummary -Report $overrideReport
    Record-Result -Name "markdown_prefers_qpdf_path_over_external_tools" -Ok ($mdOverride.Contains("- ``qpdf``: $expectedFake") -and (-not $mdOverride.Contains($expectedPathQpdf)) -and $mdOverride.Contains("- ``qpdf`` source: explicit")) -Detail "markdown did not prefer report.qpdf_path"

    $nullQpdfPathReport = [PSCustomObject]@{
        generated_utc    = "2026-01-01T00:00:00.0000000Z"
        mode             = "execute"
        parity_claimed   = $false
        corpus_verified  = $false
        toolchain_target = "0.0.22"
        bloodtex_path    = "<bloodtex.exe>"
        external_tools   = [PSCustomObject]@{
            pdftotext = $null
            pdfinfo   = $null
            qpdf      = $expectedPathQpdf
            pdftoppm  = $null
            pdflatex  = $null
            xelatex   = $null
        }
        qpdf_path        = $null
        qpdf_source      = "disabled"
        summary          = [PSCustomObject]@{
            manifest_total     = 42
            selected           = 0
            executed           = 0
            passed             = 0
            failed             = 0
            pending_unverified = 0
        }
        cases            = @()
    }
    $mdNull = ConvertTo-MarkdownSummary -Report $nullQpdfPathReport
    Record-Result -Name "markdown_uses_null_qpdf_path_as_not_found" -Ok ($mdNull.Contains("- ``qpdf``: NOT_FOUND") -and (-not $mdNull.Contains($expectedPathQpdf)) -and $mdNull.Contains("- ``qpdf`` source: disabled")) -Detail "markdown did not render null qpdf_path as NOT_FOUND"

    $missingExtQpdfReport = [PSCustomObject]@{
        generated_utc    = "2026-01-01T00:00:00.0000000Z"
        mode             = "execute"
        parity_claimed   = $false
        corpus_verified  = $false
        toolchain_target = "0.0.22"
        bloodtex_path    = "<bloodtex.exe>"
        external_tools   = [PSCustomObject]@{
            pdftotext = $null
        }
        qpdf_path        = $expectedSpecialQpdf
        qpdf_source      = "path"
        summary          = [PSCustomObject]@{
            manifest_total     = 42
            selected           = 0
            executed           = 0
            passed             = 0
            failed             = 0
            pending_unverified = 0
        }
        cases            = @()
    }
    $mdMissingExt = ConvertTo-MarkdownSummary -Report $missingExtQpdfReport
    Record-Result -Name "markdown_emits_qpdf_path_when_absent_from_external_tools" -Ok ($mdMissingExt.Contains("- ``qpdf``: $expectedSpecialQpdf") -and $mdMissingExt.Contains("- ``qpdf`` source: path")) -Detail "markdown omitted qpdf_path when absent from external_tools"

    $legacyReport = [PSCustomObject]@{
        generated_utc    = "2026-01-01T00:00:00.0000000Z"
        mode             = "execute"
        parity_claimed   = $false
        corpus_verified  = $false
        toolchain_target = "0.0.22"
        bloodtex_path    = "<bloodtex.exe>"
        external_tools   = [PSCustomObject]@{
            qpdf = $expectedPathQpdf
        }
        summary          = [PSCustomObject]@{
            manifest_total     = 42
            selected           = 0
            executed           = 0
            passed             = 0
            failed             = 0
            pending_unverified = 0
        }
        cases            = @()
    }
    $mdLegacy = ConvertTo-MarkdownSummary -Report $legacyReport
    Record-Result -Name "markdown_legacy_report_falls_back_to_external_tools" -Ok ($mdLegacy.Contains("- ``qpdf``: $expectedPathQpdf") -and (-not $mdLegacy.Contains("qpdf`` source:"))) -Detail "markdown legacy fallback failed"

    # Optional real verified qpdf path check (does not execute qpdf).
    $subprocessQpdf = $fakeQpdf
    $subprocessQpdfExpected = $expectedFake
    if (-not [string]::IsNullOrEmpty($QpdfPath)) {
        $resolvedReal = Resolve-ExplicitQpdfPath -Path $QpdfPath
        $expectedReal = [System.IO.Path]::GetFullPath($QpdfPath)
        Record-Result -Name "helper_accepts_supplied_verified_qpdf" -Ok ($resolvedReal -ieq $expectedReal) -Detail "got='$resolvedReal' expected='$expectedReal'"
        $subprocessQpdf = $QpdfPath
        $subprocessQpdfExpected = $resolvedReal
    }

    $repoRoot = Split-Path -Parent (Split-Path -Parent $RunnerPath)

    # 3. Subprocess checks: -ValidateManifestOnly and -DryRun.
    $r1 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $subprocessQpdf
    )
    $r1Ok = ($r1.exit_code -eq 0) -and
        $r1.stdout.Contains("MANIFEST_OK (42 cases;") -and
        $r1.stdout.Contains("  qpdf: $subprocessQpdfExpected") -and
        $r1.stdout.Contains("  qpdf_source: explicit")
    Record-Result -Name "cli_validate_manifest_explicit_qpdf" -Ok $r1Ok -Detail "exit=$($r1.exit_code) stdout=$($r1.stdout.Trim()) stderr=$($r1.stderr.Trim())"

    $r2 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-NoExternalTools"
    )
    $r2Ok = ($r2.exit_code -eq 0) -and
        $r2.stdout.Contains("MANIFEST_OK (42 cases;") -and
        $r2.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r2.stdout.Contains("  qpdf_source: disabled")
    Record-Result -Name "cli_validate_manifest_no_external_tools" -Ok $r2Ok -Detail "exit=$($r2.exit_code) stdout=$($r2.stdout.Trim()) stderr=$($r2.stderr.Trim())"

    $r3 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-NoExternalTools", "-QpdfPath", $subprocessQpdf
    )
    $r3Combined = $r3.stdout + "`n" + $r3.stderr
    $r3Ok = ($r3.exit_code -eq 0) -and
        $r3.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r3.stdout.Contains("  qpdf_source: disabled") -and
        $r3Combined.Contains("Ignoring -QpdfPath because -NoExternalTools")
    Record-Result -Name "cli_validate_no_external_tools_ignores_valid_qpdf" -Ok $r3Ok -Detail "exit=$($r3.exit_code) combined=$($r3Combined.Trim())"

    $r4 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-NoExternalTools", "-QpdfPath", $missingQpdf
    )
    $r4Ok = ($r4.exit_code -eq 0) -and
        $r4.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r4.stdout.Contains("  qpdf_source: disabled")
    Record-Result -Name "cli_validate_no_external_tools_ignores_missing_qpdf" -Ok $r4Ok -Detail "exit=$($r4.exit_code) stdout=$($r4.stdout.Trim()) stderr=$($r4.stderr.Trim())"

    $r5 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $missingQpdf
    )
    $r5Combined = $r5.stdout + "`n" + $r5.stderr
    Record-Result -Name "cli_validate_rejects_missing_qpdf" -Ok (($r5.exit_code -eq 2) -and $r5Combined.Contains("not found")) -Detail "exit=$($r5.exit_code) combined=$($r5Combined.Trim())"

    $r6 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $wrongNameExe
    )
    $r6Combined = $r6.stdout + "`n" + $r6.stderr
    Record-Result -Name "cli_validate_rejects_wrong_name" -Ok (($r6.exit_code -eq 2) -and $r6Combined.Contains("must be 'qpdf.exe'")) -Detail "exit=$($r6.exit_code) combined=$($r6Combined.Trim())"

    $r7 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $dirNamedQpdf
    )
    $r7Combined = $r7.stdout + "`n" + $r7.stderr
    Record-Result -Name "cli_validate_rejects_directory" -Ok (($r7.exit_code -eq 2) -and $r7Combined.Contains("directory")) -Detail "exit=$($r7.exit_code) combined=$($r7Combined.Trim())"

    $r8 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", "   "
    )
    $r8Combined = $r8.stdout + "`n" + $r8.stderr
    Record-Result -Name "cli_validate_rejects_whitespace_qpdf" -Ok (($r8.exit_code -eq 2) -and $r8Combined.Contains("whitespace-only")) -Detail "exit=$($r8.exit_code) combined=$($r8Combined.Trim())"

    $r9 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-DryRun", "-QpdfPath", $subprocessQpdf, "-OutputRoot", $dryRunOut
    )
    $r9Ok = ($r9.exit_code -eq 0) -and
        $r9.stdout.Contains("[DRY-RUN] doc-01-minimal-article") -and
        $r9.stdout.Contains("External tool qpdf: $subprocessQpdfExpected (source=explicit)") -and
        $r9.stdout.Contains("DRY_RUN_OK: selected=42/42 cases; executed=0; pending_unverified=42; parity_claimed=false") -and
        (-not (Test-Path -LiteralPath $dryRunOut))
    Record-Result -Name "cli_dry_run_explicit_qpdf_no_side_effects" -Ok $r9Ok -Detail "exit=$($r9.exit_code) outExists=$(Test-Path -LiteralPath $dryRunOut) stderr=$($r9.stderr.Trim())"

    $r10 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-DryRun", "-NoExternalTools", "-OutputRoot", $dryRunOut
    )
    $r10Ok = ($r10.exit_code -eq 0) -and
        $r10.stdout.Contains("External tool qpdf: NOT_FOUND (source=disabled)") -and
        $r10.stdout.Contains("DRY_RUN_OK: selected=42/42 cases; executed=0; pending_unverified=42; parity_claimed=false") -and
        (-not (Test-Path -LiteralPath $dryRunOut))
    Record-Result -Name "cli_dry_run_no_external_tools" -Ok $r10Ok -Detail "exit=$($r10.exit_code) stderr=$($r10.stderr.Trim())"

    $r11 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-DryRun", "-QpdfPath", $missingQpdf, "-OutputRoot", $dryRunOut
    )
    Record-Result -Name "cli_dry_run_rejects_missing_qpdf" -Ok (($r11.exit_code -eq 2) -and (-not (Test-Path -LiteralPath $dryRunOut))) -Detail "exit=$($r11.exit_code) outExists=$(Test-Path -LiteralPath $dryRunOut)"

    $r12 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", "\bin\qpdf.exe"
    )
    $r12Combined = $r12.stdout + "`n" + $r12.stderr
    Record-Result -Name "cli_validate_rejects_root_relative_backslash" -Ok (($r12.exit_code -eq 2) -and $r12Combined.Contains("root-relative")) -Detail "exit=$($r12.exit_code) combined=$($r12Combined.Trim())"

    $r13 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", "/bin/qpdf.exe"
    )
    $r13Combined = $r13.stdout + "`n" + $r13.stderr
    Record-Result -Name "cli_validate_rejects_root_relative_forward_slash" -Ok (($r13.exit_code -eq 2) -and $r13Combined.Contains("root-relative")) -Detail "exit=$($r13.exit_code) combined=$($r13Combined.Trim())"

    $r14 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $fakeQpdf
    )
    $r14Ok = ($r14.exit_code -eq 0) -and
        $r14.stdout.Contains("  qpdf: $expectedFake") -and
        $r14.stdout.Contains("  qpdf_source: explicit") -and
        (-not $r14.stdout.Contains($expectedPathQpdf))
    Record-Result -Name "cli_validate_explicit_overrides_path_qpdf" -Ok $r14Ok -Detail "exit=$($r14.exit_code) stdout=$($r14.stdout.Trim()) stderr=$($r14.stderr.Trim())"

    $r15 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $missingQpdf
    )
    $r15Combined = $r15.stdout + "`n" + $r15.stderr
    $r15Ok = ($r15.exit_code -eq 2) -and
        $r15Combined.Contains("not found") -and
        (-not $r15Combined.Contains($expectedPathQpdf))
    Record-Result -Name "cli_validate_invalid_explicit_no_fallback_to_path" -Ok $r15Ok -Detail "exit=$($r15.exit_code) combined=$($r15Combined.Trim())"

    $r16 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Arguments @(
        "-ValidateManifestOnly", "-NoExternalTools"
    )
    $r16Ok = ($r16.exit_code -eq 0) -and
        $r16.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r16.stdout.Contains("  qpdf_source: disabled") -and
        (-not $r16.stdout.Contains($expectedPathQpdf))
    Record-Result -Name "cli_validate_no_external_tools_disables_path_qpdf" -Ok $r16Ok -Detail "exit=$($r16.exit_code) stdout=$($r16.stdout.Trim()) stderr=$($r16.stderr.Trim())"

    $r17 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Arguments @(
        "-ValidateManifestOnly"
    )
    $r17Ok = ($r17.exit_code -eq 0) -and
        $r17.stdout.Contains("  qpdf: $expectedPathQpdf") -and
        $r17.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_omitted_qpdf_source_path" -Ok $r17Ok -Detail "exit=$($r17.exit_code) stdout=$($r17.stdout.Trim()) stderr=$($r17.stderr.Trim())"

    $r18 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $emptyBinDir -Arguments @(
        "-ValidateManifestOnly"
    )
    $r18Ok = ($r18.exit_code -eq 0) -and
        $r18.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r18.stdout.Contains("  qpdf_source: not_found")
    Record-Result -Name "cli_validate_omitted_qpdf_source_not_found" -Ok $r18Ok -Detail "exit=$($r18.exit_code) stdout=$($r18.stdout.Trim()) stderr=$($r18.stderr.Trim())"

    $escapedRunner = $RunnerPath.Replace("'", "''")
    $r19 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $emptyBinDir -Command "function qpdf { 'shadow-fn' }; & '$escapedRunner' -ValidateManifestOnly"
    $r19Ok = ($r19.exit_code -eq 0) -and
        $r19.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r19.stdout.Contains("  qpdf_source: not_found")
    Record-Result -Name "cli_validate_ignores_function_shadow_empty_path" -Ok $r19Ok -Detail "exit=$($r19.exit_code) stdout=$($r19.stdout.Trim()) stderr=$($r19.stderr.Trim())"

    $r20 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Command "function qpdf { 'shadow-fn' }; & '$escapedRunner' -ValidateManifestOnly"
    $r20Ok = ($r20.exit_code -eq 0) -and
        $r20.stdout.Contains("  qpdf: $expectedPathQpdf") -and
        $r20.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_ignores_function_shadow_uses_path_app" -Ok $r20Ok -Detail "exit=$($r20.exit_code) stdout=$($r20.stdout.Trim()) stderr=$($r20.stderr.Trim())"

    $r21 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $emptyBinDir -Command "Set-Alias -Name qpdf -Value Write-Output; & '$escapedRunner' -ValidateManifestOnly"
    $r21Ok = ($r21.exit_code -eq 0) -and
        $r21.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r21.stdout.Contains("  qpdf_source: not_found")
    Record-Result -Name "cli_validate_ignores_alias_shadow_empty_path" -Ok $r21Ok -Detail "exit=$($r21.exit_code) stdout=$($r21.stdout.Trim()) stderr=$($r21.stderr.Trim())"

    $r22 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Command "Set-Alias -Name qpdf -Value Write-Output; & '$escapedRunner' -ValidateManifestOnly"
    $r22Ok = ($r22.exit_code -eq 0) -and
        $r22.stdout.Contains("  qpdf: $expectedPathQpdf") -and
        $r22.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_ignores_alias_shadow_uses_path_app" -Ok $r22Ok -Detail "exit=$($r22.exit_code) stdout=$($r22.stdout.Trim()) stderr=$($r22.stderr.Trim())"

    $r23 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $upperQpdf
    )
    $r23Ok = ($r23.exit_code -eq 0) -and
        $r23.stdout.Contains("  qpdf: $expectedUpperQpdf") -and
        $r23.stdout.Contains("  qpdf_source: explicit")
    Record-Result -Name "cli_validate_explicit_uppercase_QPDF_EXE" -Ok $r23Ok -Detail "exit=$($r23.exit_code) stdout=$($r23.stdout.Trim()) stderr=$($r23.stderr.Trim())"

    $r24 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $upperBinDir -Arguments @(
        "-ValidateManifestOnly"
    )
    $r24Ok = ($r24.exit_code -eq 0) -and
        $r24.stdout.Contains("  qpdf: $expectedUpperQpdf") -and
        $r24.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_path_uppercase_QPDF_EXE" -Ok $r24Ok -Detail "exit=$($r24.exit_code) stdout=$($r24.stdout.Trim()) stderr=$($r24.stderr.Trim())"

    $r25 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly", "-QpdfPath", $specialQpdf
    )
    $r25Ok = ($r25.exit_code -eq 0) -and
        $r25.stdout.Contains("  qpdf: $expectedSpecialQpdf") -and
        $r25.stdout.Contains("  qpdf_source: explicit")
    Record-Result -Name "cli_validate_explicit_spaces_and_brackets" -Ok $r25Ok -Detail "exit=$($r25.exit_code) stdout=$($r25.stdout.Trim()) stderr=$($r25.stderr.Trim())"

    $r26 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $specialBinDir -Arguments @(
        "-ValidateManifestOnly"
    )
    $r26Ok = ($r26.exit_code -eq 0) -and
        $r26.stdout.Contains("  qpdf: $expectedSpecialQpdf") -and
        $r26.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_path_spaces_and_brackets" -Ok $r26Ok -Detail "exit=$($r26.exit_code) stdout=$($r26.stdout.Trim()) stderr=$($r26.stderr.Trim())"

    $r27 = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-DryRun", "-QpdfPath", $specialQpdf, "-OutputRoot", $dryRunOut
    )
    $r27Ok = ($r27.exit_code -eq 0) -and
        $r27.stdout.Contains("External tool qpdf: $expectedSpecialQpdf (source=explicit)") -and
        (-not (Test-Path -LiteralPath $dryRunOut))
    Record-Result -Name "cli_dry_run_spaces_and_brackets_no_side_effects" -Ok $r27Ok -Detail "exit=$($r27.exit_code) stdout=$($r27.stdout.Trim()) stderr=$($r27.stderr.Trim())"

    # Explicit empty -QpdfPath "" is treated identically to omitting -QpdfPath.
    $r28 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Command "& '$escapedRunner' -ValidateManifestOnly -QpdfPath ''"
    $r28Ok = ($r28.exit_code -eq 0) -and
        $r28.stdout.Contains("  qpdf: $expectedPathQpdf") -and
        $r28.stdout.Contains("  qpdf_source: path")
    Record-Result -Name "cli_validate_explicit_empty_qpdf_uses_path" -Ok $r28Ok -Detail "exit=$($r28.exit_code) stdout=$($r28.stdout.Trim()) stderr=$($r28.stderr.Trim())"

    $r29 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $emptyBinDir -Command "& '$escapedRunner' -ValidateManifestOnly -QpdfPath ''"
    $r29Ok = ($r29.exit_code -eq 0) -and
        $r29.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r29.stdout.Contains("  qpdf_source: not_found")
    Record-Result -Name "cli_validate_explicit_empty_qpdf_not_found" -Ok $r29Ok -Detail "exit=$($r29.exit_code) stdout=$($r29.stdout.Trim()) stderr=$($r29.stderr.Trim())"

    $r30 = Invoke-PowerShellCommandSubprocess -WorkingDirectory $repoRoot -OverridePath -PathValue $pathBinDir -Command "& '$escapedRunner' -ValidateManifestOnly -NoExternalTools -QpdfPath ''"
    $r30Combined = $r30.stdout + "`n" + $r30.stderr
    $r30Ok = ($r30.exit_code -eq 0) -and
        $r30.stdout.Contains("  qpdf: NOT_FOUND") -and
        $r30.stdout.Contains("  qpdf_source: disabled") -and
        (-not $r30Combined.Contains("Ignoring -QpdfPath"))
    Record-Result -Name "cli_validate_explicit_empty_qpdf_no_external_tools" -Ok $r30Ok -Detail "exit=$($r30.exit_code) combined=$($r30Combined.Trim())"

    $manifestHashAfter = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Record-Result -Name "manifest_unchanged" -Ok ($manifestHashBefore -ceq $manifestHashAfter) -Detail "before=$manifestHashBefore after=$manifestHashAfter"
} finally {
    if (Test-Path -LiteralPath $tempRoot) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ""
Write-Host "SELFTEST_SUMMARY: passed=$passed failed=$failed runner_ascii_clean=true selftest_ascii_clean=true ast_errors=0"
if ($failed -gt 0) {
    exit 1
}
exit 0
