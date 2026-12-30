<#
.SYNOPSIS
    Self-test for explicit tool paths and application-only PATH discovery in
    tests/run_reference.ps1.

.DESCRIPTION
    Windows PowerShell 5.1-compatible, pure-ASCII synthetic self-test.
    Parses the runner with the PowerShell AST parser, loads only narrow helper
    functions, and uses placeholder qpdf/pdflatex/xelatex/Poppler files that are
    never executed. Also runs read-only -ValidateManifestOnly and -DryRun
    subprocesses with isolated environment and output paths. No Blood binary,
    reference compiler, qpdf, or parity corpus is executed.
#>
[CmdletBinding()]
param(
    [string]$RunnerPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($RunnerPath)) {
    $RunnerPath = Join-Path $PSScriptRoot "run_reference.ps1"
} else {
    $RunnerPath = (Resolve-Path -LiteralPath $RunnerPath).Path
}
if (-not (Test-Path -LiteralPath $RunnerPath -PathType Leaf)) {
    Write-Host "FAIL: Runner script not found: $RunnerPath" -ForegroundColor Red
    exit 2
}

$rawBytes = [System.IO.File]::ReadAllBytes($RunnerPath)
$nonAsciiCount = 0
foreach ($b in $rawBytes) {
    if ($b -gt 127) { $nonAsciiCount++ }
}
if ($nonAsciiCount -ne 0) {
    Write-Host "FAIL: Runner script contains $nonAsciiCount non-ASCII byte(s)." -ForegroundColor Red
    exit 1
}

$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($RunnerPath, [ref]$tokens, [ref]$parseErrors)
if ($null -ne $parseErrors -and $parseErrors.Count -gt 0) {
    Write-Host "FAIL: AST parse errors in $RunnerPath" -ForegroundColor Red
    exit 1
}

$requiredFunctions = @("Format-WindowsArgument", "Find-ExeFromDirsOrPath", "Get-PopplerCandidateDirs")
$funcDefs = $ast.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
}, $false)
foreach ($fn in $funcDefs) {
    if ($requiredFunctions -contains $fn.Name) {
        Invoke-Expression $fn.Extent.Text
    }
}

$passed = 0
$failed = 0
$failures = New-Object System.Collections.Generic.List[string]
function Record-Result {
    param([string]$Name, [bool]$Ok, [string]$Detail = "")
    if ($Ok) {
        $script:passed++
        Write-Host "[PASS] $Name" -ForegroundColor Green
    } else {
        $script:failed++
        $msg = "$Name :: $Detail"
        $script:failures.Add($msg)
        Write-Host "[FAIL] $msg" -ForegroundColor Red
    }
}
function Assert-ThrowsContaining {
    param([string]$Name, [string]$ExpectedText, [scriptblock]$Action)
    try {
        & $Action
        Record-Result -Name $Name -Ok $false -Detail "expected exception containing '$ExpectedText'"
    } catch {
        Record-Result -Name $Name -Ok ($_.Exception.Message.Contains($ExpectedText)) -Detail "exception=$($_.Exception.Message)"
    }
}

$findFn = @($funcDefs | Where-Object { $_.Name -eq "Find-ExeFromDirsOrPath" })[0]
Record-Result -Name "ast_find_tools_application_only" -Ok ($findFn.Extent.Text -match '-CommandType\s+Application\b') -Detail "missing CommandType Application"
$referenceFn = @($funcDefs | Where-Object { $_.Name -eq "Get-ReferenceTools" })[0]
$referenceText = $referenceFn.Extent.Text
Record-Result -Name "ast_reference_tools_qpdf_disabled" -Ok (($referenceText -match 'qpdf\s*=\s*"DISABLED_NOT_EXECUTED"') -and ($referenceText -match 'never searches for, probes, or executes qpdf'))
Record-Result -Name "ast_explicit_tool_paths_wired" -Ok (($referenceText -match '-ExplicitPath\s+\$PdflatexPath') -and ($referenceText -match '-ExplicitPath\s+\$XelatexPath') -and ($referenceText -match '-ExplicitPath\s+\$PdfinfoPath') -and ($requiredFunctions -contains "Find-ExeFromDirsOrPath"))

$manifestPath = Join-Path (Split-Path -Parent $RunnerPath) "parity\manifest.json"
$manifestHashBefore = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
$tempBase = [System.IO.Path]::GetTempPath()
if (-not (Test-Path -LiteralPath $tempBase -PathType Container)) {
    New-Item -ItemType Directory -Path $tempBase -Force | Out-Null
}
$tempRoot = Join-Path $tempBase ("bloodtex-reference-tools-selftest-" + [System.Guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null

try {
    $explicitDir = Join-Path $tempRoot "explicit"
    $pathDir = Join-Path $tempRoot "pathbin"
    $secondPathDir = Join-Path $tempRoot "pathbin2"
    $emptyDir = Join-Path $tempRoot "empty"
    $specialDir = Join-Path $tempRoot "dir with spaces [v1]"
    $upperDir = Join-Path $tempRoot "upper"
    foreach ($dir in @($explicitDir, $pathDir, $secondPathDir, $emptyDir, $specialDir, $upperDir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $toolNames = @("pdflatex", "xelatex", "pdfinfo", "pdftotext", "pdftoppm", "qpdf")
    foreach($toolName in $toolNames) {
        [System.IO.File]::WriteAllText((Join-Path $explicitDir ($toolName + ".exe")), "placeholder-explicit-not-executed", [System.Text.Encoding]::ASCII)
        [System.IO.File]::WriteAllText((Join-Path $pathDir ($toolName + ".exe")), "placeholder-path-not-executed", [System.Text.Encoding]::ASCII)
        [System.IO.File]::WriteAllText((Join-Path $secondPathDir ($toolName + ".exe")), "placeholder-path2-not-executed", [System.Text.Encoding]::ASCII)
        [System.IO.File]::WriteAllText((Join-Path $specialDir ($toolName + ".exe")), "placeholder-special-not-executed", [System.Text.Encoding]::ASCII)
    }
    [System.IO.File]::WriteAllText((Join-Path $upperDir "PDFLATEX.EXE"), "placeholder-upper-not-executed", [System.Text.Encoding]::ASCII)

    $explicitPdf = Join-Path $explicitDir "pdflatex.exe"
    $pathPdf = Join-Path $pathDir "pdflatex.exe"
    $expectedExplicitPdf = [System.IO.Path]::GetFullPath($explicitPdf)
    $expectedPathPdf = [System.IO.Path]::GetFullPath($pathPdf)
    $missingPdf = Join-Path $tempRoot "missing\pdflatex.exe"

    $resolvedExplicit = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath $explicitPdf -CandidateDirs @($pathDir)
    Record-Result -Name "helper_explicit_overrides_candidate_dir" -Ok ($resolvedExplicit -ceq $expectedExplicitPdf) -Detail "got=$resolvedExplicit"
    $resolvedCandidate = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @($pathDir)
    Record-Result -Name "helper_candidate_dir_discovery" -Ok ($resolvedCandidate -ceq $expectedPathPdf) -Detail "got=$resolvedCandidate"
    Assert-ThrowsContaining -Name "helper_missing_explicit_no_fallback" -ExpectedText "Explicitly supplied pdflatex executable not found" -Action {
        Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath $missingPdf -CandidateDirs @($pathDir)
    }
    Assert-ThrowsContaining -Name "helper_directory_explicit_rejected" -ExpectedText "Explicitly supplied pdflatex executable not found" -Action {
        Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath $explicitDir -CandidateDirs @($pathDir)
    }

    $savedEnvCwd = [System.Environment]::CurrentDirectory
    Push-Location -LiteralPath $tempRoot
    try {
        [System.Environment]::CurrentDirectory = $emptyDir
        $resolvedRelative = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath ".\explicit\pdflatex.exe" -CandidateDirs @($pathDir)
        Record-Result -Name "helper_relative_explicit_uses_pwd" -Ok ($resolvedRelative -ceq $expectedExplicitPdf) -Detail "got=$resolvedRelative"
    } finally {
        [System.Environment]::CurrentDirectory = $savedEnvCwd
        Pop-Location
    }

    $savedPath = $env:PATH
    try {
        $env:PATH = $emptyDir
        $toolsNoPath = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @()
        Record-Result -Name "helper_empty_path_not_found" -Ok ($null -eq $toolsNoPath) -Detail "got=$toolsNoPath"
        $env:PATH = $pathDir
        $toolsPath = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @()
        Record-Result -Name "helper_path_application_discovery" -Ok ($toolsPath -ceq $expectedPathPdf) -Detail "got=$toolsPath"
        $env:PATH = "$pathDir;$secondPathDir"
        $toolsMultiPath = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @()
        Record-Result -Name "helper_multiple_path_hits_return_string" -Ok (($toolsMultiPath -is [string]) -and ($toolsMultiPath -ceq $expectedPathPdf)) -Detail "type=$($toolsMultiPath.GetType().FullName) value=$toolsMultiPath"
        $env:PATH = $specialDir
        $toolsSpecial = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @()
        $expectedSpecial = [System.IO.Path]::GetFullPath((Join-Path $specialDir "pdflatex.exe"))
        Record-Result -Name "helper_path_spaces_and_brackets" -Ok ($toolsSpecial -ceq $expectedSpecial) -Detail "got=$toolsSpecial"
        $env:PATH = $upperDir
        $toolsUpper = Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @()
        $expectedUpper = [System.IO.Path]::GetFullPath((Join-Path $upperDir "PDFLATEX.EXE"))
        Record-Result -Name "helper_path_uppercase_exe" -Ok ($toolsUpper -ieq $expectedUpper) -Detail "got=$toolsUpper"
        $env:PATH = $emptyDir
        $toolsShadowFunc = & {
            function pdflatex { return "shadow-function" }
            return (Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @())
        }
        Record-Result -Name "helper_ignores_function_shadow" -Ok ($null -eq $toolsShadowFunc) -Detail "got=$toolsShadowFunc"
        $toolsShadowAlias = & {
            Set-Alias -Name pdflatex -Value Write-Output
            return (Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @())
        }
        Record-Result -Name "helper_ignores_alias_shadow" -Ok ($null -eq $toolsShadowAlias) -Detail "got=$toolsShadowAlias"
        $env:PATH = $pathDir
        $toolsShadowFuncReal = & {
            function pdflatex { return "shadow-function" }
            return (Find-ExeFromDirsOrPath -ToolName "pdflatex" -ExplicitPath "" -CandidateDirs @())
        }
        Record-Result -Name "helper_path_app_preferred_over_function" -Ok ($toolsShadowFuncReal -ceq $expectedPathPdf) -Detail "got=$toolsShadowFuncReal"
    } finally {
        $env:PATH = $savedPath
    }

    $popplerDirs = Get-PopplerCandidateDirs -ExplicitBinDir $specialDir
    Record-Result -Name "poppler_candidate_dirs_explicit_first" -Ok (($popplerDirs.Count -gt 0) -and ($popplerDirs[0] -ceq $specialDir))

    function Invoke-RunnerSubprocess {
        param(
            [string]$ScriptPath,
            [string[]]$Arguments,
            [string]$WorkingDirectory,
            [switch]$OverridePath,
            [string]$PathValue = "",
            [switch]$IsolateMachineDirs
        )
        $psExe = Join-Path $PSHOME "powershell.exe"
        $quotedArgs = New-Object System.Collections.Generic.List[string]
        $quotedArgs.Add("-NoProfile")
        $quotedArgs.Add("-ExecutionPolicy")
        $quotedArgs.Add("Bypass")
        $quotedArgs.Add("-File")
        $quotedArgs.Add((Format-WindowsArgument $ScriptPath))
        foreach ($arg in $Arguments) { $quotedArgs.Add((Format-WindowsArgument $arg)) }
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $psExe
        $psi.Arguments = ($quotedArgs.ToArray() -join ' ')
        $psi.WorkingDirectory = $WorkingDirectory
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
        if ($OverridePath) { $psi.EnvironmentVariables["PATH"] = $PathValue }
        if ($IsolateMachineDirs) {
            $psi.EnvironmentVariables["LOCALAPPDATA"] = $emptyDir
            $psi.EnvironmentVariables["ProgramFiles"] = $emptyDir
            $psi.EnvironmentVariables["MIKTEX_BIN"] = ""
            $psi.EnvironmentVariables["POPPLER_PATH"] = ""
        }
        $proc = New-Object System.Diagnostics.Process
        $proc.StartInfo = $psi
        try {
            [void]$proc.Start()
            $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
            $stderrTask = $proc.StandardError.ReadToEndAsync()
            if (-not $proc.WaitForExit(30000)) {
                try { $proc.Kill() } catch {}
                return [PSCustomObject]@{ exit_code = -1; timed_out = $true; stdout = ""; stderr = "Timed out after 30s" }
            }
            $stdout = if ($stdoutTask.Wait(5000)) { $stdoutTask.Result } else { "" }
            $stderr = if ($stderrTask.Wait(5000)) { $stderrTask.Result } else { "" }
            return [PSCustomObject]@{ exit_code = [int]$proc.ExitCode; timed_out = $false; stdout = $stdout; stderr = $stderr }
        } finally {
            $proc.Dispose()
        }
    }

    $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
    $explicitXe = Join-Path $explicitDir "xelatex.exe"
    $explicitInfo = Join-Path $explicitDir "pdfinfo.exe"
    $explicitText = Join-Path $explicitDir "pdftotext.exe"
    $explicitRoster = Join-Path $explicitDir "pdftoppm.exe"
    $rExplicit = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-ValidateManifestOnly",
        "-PdflatexPath", $explicitPdf,
        "-XelatexPath", $explicitXe,
        "-PopplerBinDir", $explicitDir,
        "-PdfinfoPath", $explicitInfo,
        "-PdftotextPath", $explicitText,
        "-PdftoppmPath", $explicitRoster
    )
    $rExplicitOk = ($rExplicit.exit_code -eq 0) -and
        $rExplicit.stdout.Contains("MANIFEST_OK (42 cases") -and
        $rExplicit.stdout.Contains("  pdflatex:  $expectedExplicitPdf") -and
        $rExplicit.stdout.Contains("  xelatex:   $explicitXe") -and
        $rExplicit.stdout.Contains("  pdfinfo:   $explicitInfo") -and
        $rExplicit.stdout.Contains("  pdftotext: $explicitText") -and
        $rExplicit.stdout.Contains("  pdftoppm:  $explicitRoster") -and
        $rExplicit.stdout.Contains("  qpdf:      DISABLED_NOT_EXECUTED") -and
        $rExplicit.stdout.Contains("parity_claimed=false")
    Record-Result -Name "cli_validate_explicit_tool_paths" -Ok $rExplicitOk -Detail "exit=$($rExplicit.exit_code) stdout=$($rExplicit.stdout.Trim()) stderr=$($rExplicit.stderr.Trim())"

    $rPath = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathDir -IsolateMachineDirs -Arguments @("-ValidateManifestOnly")
    $rPathOk = ($rPath.exit_code -eq 0) -and
        $rPath.stdout.Contains("  pdflatex:  $expectedPathPdf") -and
        $rPath.stdout.Contains("  qpdf:      DISABLED_NOT_EXECUTED") -and
        $rPath.stdout.Contains("parity_claimed=false")
    Record-Result -Name "cli_validate_path_discovery_qpdf_disabled" -Ok $rPathOk -Detail "exit=$($rPath.exit_code) stdout=$($rPath.stdout.Trim()) stderr=$($rPath.stderr.Trim())"

    $rMissing = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -OverridePath -PathValue $pathDir -IsolateMachineDirs -Arguments @("-ValidateManifestOnly", "-PdflatexPath", $missingPdf)
    $rMissingCombined = $rMissing.stdout + "`n" + $rMissing.stderr
    Record-Result -Name "cli_validate_missing_explicit_no_fallback" -Ok (($rMissing.exit_code -eq 2) -and $rMissingCombined.Contains("Explicitly supplied pdflatex executable not found") -and (-not $rMissingCombined.Contains("  pdflatex:  $expectedPathPdf"))) -Detail "exit=$($rMissing.exit_code) combined=$($rMissingCombined.Trim())"

    $dryRunOut = Join-Path $tempRoot "cli-dry-run-output"
    $rDry = Invoke-RunnerSubprocess -ScriptPath $RunnerPath -WorkingDirectory $repoRoot -Arguments @(
        "-DryRun",
        "-OutputRoot", $dryRunOut,
        "-PdflatexPath", $explicitPdf,
        "-XelatexPath", $explicitXe,
        "-PopplerBinDir", $explicitDir,
        "-PdfinfoPath", $explicitInfo,
        "-PdftotextPath", $explicitText,
        "-PdftoppmPath", $explicitRoster
    )
    Record-Result -Name "cli_dry_run_explicit_no_side_effects" -Ok (($rDry.exit_code -eq 0) -and (-not (Test-Path -LiteralPath $dryRunOut)) -and $rDry.stdout.Contains("DRY_RUN_OK")) -Detail "exit=$($rDry.exit_code) stdout=$($rDry.stdout.Trim()) stderr=$($rDry.stderr.Trim())"

    $manifestHashAfter = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Record-Result -Name "manifest_unchanged" -Ok ($manifestHashBefore -ceq $manifestHashAfter) -Detail "before=$manifestHashBefore after=$manifestHashAfter"
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "SELFTEST_SUMMARY: passed=$passed failed=$failed runner_ascii_clean=true ast_errors=0"
if ($failed -gt 0) { exit 1 }
exit 0
