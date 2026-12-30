<#
.SYNOPSIS
    Self-test for Test-ReferenceDiagnostics in tests/run_reference.ps1.

.DESCRIPTION
    Windows PowerShell 5.1-compatible, pure-ASCII synthetic self-test.
    Parses tests/run_reference.ps1 with the PowerShell AST parser (without
    executing the runner), verifies zero parse errors and ASCII purity, loads
    only the diagnostic helper functions from the parsed AST, and asserts
    behavior for bare numeric tokens, expected_line/expected_column context,
    deduplication, nonnumeric tokens, and conservative 79-column TeX wrap
    handling.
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
    Write-Host "FAIL: Runner script contains $nonAsciiCount non-ASCII byte(s): $RunnerPath" -ForegroundColor Red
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

$requiredFunctions = @(
    "Has-Prop",
    "Try-ParsePositiveInt64",
    "Join-ConservativeTexWraps",
    "Test-ReferenceDiagnostics"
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
        Write-Host "FAIL: Required function '$name' not found in $RunnerPath" -ForegroundColor Red
        exit 1
    }
}

$passed = 0
$failed = 0
$failures = New-Object System.Collections.Generic.List[string]

function Assert-DiagCase {
    param(
        [string]$Name,
        [string]$Output,
        [object]$Assertions,
        [int]$ExpectedErrors,
        [int]$ExpectedNotes = -1,
        [string]$ErrorMustContain = "",
        [string]$ErrorMustNotContain = "",
        [string]$NoteMustContain = ""
    )
    $res = Test-ReferenceDiagnostics -CombinedOutput $Output -Assertions $Assertions
    $errs = @($res.errors)
    $notes = @($res.notes)
    $problems = New-Object System.Collections.Generic.List[string]

    if ($errs.Count -ne $ExpectedErrors) {
        $problems.Add("expected $ExpectedErrors error(s), got $($errs.Count) [$($errs -join ' | ')]")
    }
    if ($ExpectedNotes -ge 0 -and $notes.Count -ne $ExpectedNotes) {
        $problems.Add("expected $ExpectedNotes note(s), got $($notes.Count) [$($notes -join ' | ')]")
    }
    if (-not [string]::IsNullOrEmpty($ErrorMustContain)) {
        $matched = (@($errs | Where-Object { $_.Contains($ErrorMustContain) }).Count -gt 0)
        if (-not $matched) {
            $problems.Add("no error contained '$ErrorMustContain' [$($errs -join ' | ')]")
        }
    }
    if (-not [string]::IsNullOrEmpty($ErrorMustNotContain)) {
        $matched = (@($errs | Where-Object { $_.Contains($ErrorMustNotContain) }).Count -gt 0)
        if ($matched) {
            $problems.Add("unexpected error contained '$ErrorMustNotContain' [$($errs -join ' | ')]")
        }
    }
    if (-not [string]::IsNullOrEmpty($NoteMustContain)) {
        $matched = (@($notes | Where-Object { $_.Contains($NoteMustContain) }).Count -gt 0)
        if (-not $matched) {
            $problems.Add("no note contained '$NoteMustContain' [$($notes -join ' | ')]")
        }
    }

    if ($problems.Count -eq 0) {
        $script:passed++
        Write-Host "[PASS] $Name" -ForegroundColor Green
    } else {
        $script:failed++
        $msg = "$Name :: " + ($problems -join "; ")
        $script:failures.Add($msg)
        Write-Host "[FAIL] $msg" -ForegroundColor Red
    }
}

# 1. Bare numeric tokens without expected_line must always fail.
Assert-DiagCase `
    -Name "bare_digit_no_expected_line_unrelated_version" `
    -Output "This is pdfTeX, Version 3.141592653 (MiKTeX 25.12)`n! Error occurred." `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

Assert-DiagCase `
    -Name "bare_digit_no_expected_line_even_with_l_dot" `
    -Output "l.4 something failed" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

Assert-DiagCase `
    -Name "padded_bare_digit_no_expected_line" `
    -Output "value=4" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @(" 4 ") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

# 2. Bare numeric tokens with expected_line must not match arbitrary substrings
#    and must not emit duplicate errors when expected_line fails.
Assert-DiagCase `
    -Name "bare_digit_with_line_only_unrelated_substring_single_error" `
    -Output "pdfTeX 3.14159`nMiKTeX 25.12`n! Missing $ inserted.`nl.5 \end{document}" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4." -ErrorMustNotContain "Missing required diagnostic"

Assert-DiagCase `
    -Name "bare_digit_with_line_and_col_err03_like_single_error" `
    -Output "This is pdfTeX 3.14159 (MiKTeX 25.12)`nunmatched_math_delimiter.tex`n! Missing $ inserted.`nl.5 \end{document}" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 22; required_diagnostics = @("unmatched_math_delimiter.tex", "4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4 (column 22)." -ErrorMustNotContain "Missing required diagnostic"

Assert-DiagCase `
    -Name "bare_digit_with_line_and_col_err06_like_single_error" `
    -Output "This is pdfTeX (MiKTeX 25.12)`nLaTeX2e <2025-11-01>`nFile 'bloodtex_nonexistent_package.sty' not found.`nl.3 ^^M" `
    -Assertions ([PSCustomObject]@{ expected_line = 2; expected_column = 1; required_diagnostics = @("bloodtex_nonexistent_package", "2") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 2 (column 1)."

Assert-DiagCase `
    -Name "bare_digit_duplicate_and_padded_deduped" `
    -Output "MiKTeX 25.12`n3.14159`nl.5 wrong" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; required_diagnostics = @("4", "4", " 4 ") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4."

# 3. Positive expected_line/expected_column context matches.
Assert-DiagCase `
    -Name "bare_digit_matches_tex_l_dot_with_column_note" `
    -Output "unexpected_close_brace.tex`n! Too many }'s.`nl.4 Stray close brace }" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 19; required_diagnostics = @("unexpected_close_brace.tex", "4") }) `
    -ExpectedErrors 0 -ExpectedNotes 1 -NoteMustContain "l.4"

Assert-DiagCase `
    -Name "bare_digit_matches_colon_line_col" `
    -Output "unclosed_brace.tex:4:16: error: unclosed group" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("unclosed_brace.tex", "4", "16") }) `
    -ExpectedErrors 0 -ExpectedNotes 0

Assert-DiagCase `
    -Name "bare_digit_matches_words_line_col" `
    -Output "unclosed_brace.tex: error at line 4, column 16" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("unclosed_brace.tex", "4", "16") }) `
    -ExpectedErrors 0 -ExpectedNotes 0

Assert-DiagCase `
    -Name "bare_digit_matches_colon_line_without_col" `
    -Output "foo.tex:4: error" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; required_diagnostics = @("4") }) `
    -ExpectedErrors 0 -ExpectedNotes 0

# 4. Boundary and column safety checks.
Assert-DiagCase `
    -Name "bare_digit_rejects_line_prefix_40_and_timestamp" `
    -Output "Timestamp 12:4:99`nfoo.tex:40: error`nError on line 40." `
    -Assertions ([PSCustomObject]@{ expected_line = 4; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4."

Assert-DiagCase `
    -Name "bare_digit_rejects_timestamp_and_col_prefix_and_newline_split" `
    -Output "12:4:16`nfoo.tex:4:160: error`nline 4`ncolumn 16" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4 (column 16)."

Assert-DiagCase `
    -Name "bare_digit_rejects_wrong_column_colon_format" `
    -Output "foo.tex:4:99: error" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4 (column 16)."

Assert-DiagCase `
    -Name "bare_column_digit_fails_when_tex_omits_column" `
    -Output "l.4 something`nMemory: 16384" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("16") }) `
    -ExpectedErrors 1 -ExpectedNotes 1 -ErrorMustContain "expected_column 16" -NoteMustContain "l.4"

Assert-DiagCase `
    -Name "bare_line_and_column_digits_single_error_when_neither_matches" `
    -Output "l.5 something`n4 16 16384" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("4", "16") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing expected line 4 (column 16)."

Assert-DiagCase `
    -Name "unrelated_bare_digit_rejected_even_with_valid_line_col" `
    -Output "foo.tex:4:16: error 7" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; expected_column = 16; required_diagnostics = @("7") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Unsupported bare numeric"

Assert-DiagCase `
    -Name "leading_zero_bare_digit_rejected" `
    -Output "l.4 something 04" `
    -Assertions ([PSCustomObject]@{ expected_line = 4; required_diagnostics = @("04") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Unsupported bare numeric"

Assert-DiagCase `
    -Name "invalid_expected_line_values_rejected_without_duplicate" `
    -Output "4 l.4" `
    -Assertions ([PSCustomObject]@{ expected_line = 0; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Invalid expected_line"

Assert-DiagCase `
    -Name "string_nonnumeric_expected_line_rejected" `
    -Output "4 l.4" `
    -Assertions ([PSCustomObject]@{ expected_line = "abc"; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Invalid expected_line"

Assert-DiagCase `
    -Name "bool_expected_line_rejected" `
    -Output "1 l.1" `
    -Assertions ([PSCustomObject]@{ expected_line = $true; required_diagnostics = @("1") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Invalid expected_line"

Assert-DiagCase `
    -Name "null_expected_line_treated_as_absent" `
    -Output "4 l.4" `
    -Assertions ([PSCustomObject]@{ expected_line = $null; required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

Assert-DiagCase `
    -Name "expected_column_without_expected_line_rejected" `
    -Output "foo.tex:4:16" `
    -Assertions ([PSCustomObject]@{ expected_column = 16 }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

# 5. Meaningful nonnumeric tokens and malformed token guards.
Assert-DiagCase `
    -Name "nonnumeric_tokens_pass_when_present" `
    -Output "LaTeX Warning: Reference ``missing:label' undefined.`nLabel ``dup:id' multiply defined.`nFile ``bloodtex_nonexistent_package.sty' not found.`nunclosed_brace.tex" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("missing:label", "dup:id", "bloodtex_nonexistent_package", "unclosed_brace.tex") }) `
    -ExpectedErrors 0 -ExpectedNotes 0

Assert-DiagCase `
    -Name "nonnumeric_token_missing_case_sensitive" `
    -Output "foobar" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("FooBar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'FooBar'"

Assert-DiagCase `
    -Name "nonnumeric_duplicate_missing_token_deduped" `
    -Output "nothing here" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("missing:label", "missing:label") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'missing:label'"

Assert-DiagCase `
    -Name "empty_and_whitespace_and_null_tokens_rejected" `
    -Output "anything" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("", "   ", $null) }) `
    -ExpectedErrors 2 -ExpectedNotes 0 -ErrorMustContain "Empty required diagnostic token"

Assert-DiagCase `
    -Name "null_assertions_and_null_output_safe" `
    -Output $null `
    -Assertions $null `
    -ExpectedErrors 0 -ExpectedNotes 0

Assert-DiagCase `
    -Name "null_required_diagnostics_property_safe" `
    -Output "anything" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = $null }) `
    -ExpectedErrors 0 -ExpectedNotes 0

# 6. Conservative 79-column TeX wrap handling (never join unrelated adjacent lines).
Assert-DiagCase `
    -Name "short_adjacent_lines_do_not_match_joined_token" `
    -Output "foo`nbar" `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foobar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'foobar'"

Assert-DiagCase `
    -Name "len78_adjacent_lines_do_not_match_joined_token" `
    -Output (("x" * 75) + "foo`nbar") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foobar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'foobar'"

Assert-DiagCase `
    -Name "len80_adjacent_lines_do_not_match_joined_token" `
    -Output (("x" * 77) + "foo`nbar") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foobar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'foobar'"

Assert-DiagCase `
    -Name "len79_with_trailing_space_does_not_join" `
    -Output (("x" * 75) + "foo `nbar") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foo bar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'foo bar'"

Assert-DiagCase `
    -Name "len79_with_leading_space_next_line_does_not_join" `
    -Output (("x" * 76) + "foo`n bar") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foobar") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "Missing required diagnostic token: 'foobar'"

Assert-DiagCase `
    -Name "len79_conservative_wrap_matches_as_note_only" `
    -Output (("x" * 76) + "foo`nbar") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("foobar") }) `
    -ExpectedErrors 0 -ExpectedNotes 1 -NoteMustContain "79-column TeX line break"

$lineA = ("a" * 75) + "tok1"
$lineB = "tok2" + ("b" * 71) + "tok3"
$lineC = "tok4"
$wrapped3 = $lineA + "`r`n" + $lineB + "`r`n" + $lineC
Assert-DiagCase `
    -Name "len79_three_line_crlf_wrap_matches_as_note" `
    -Output $wrapped3 `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @($lineA + $lineB + $lineC) }) `
    -ExpectedErrors 0 -ExpectedNotes 1 -NoteMustContain "79-column TeX line break"

Assert-DiagCase `
    -Name "bare_digit_never_falls_through_to_79col_wrap" `
    -Output (("a" * 78) + "1`n4") `
    -Assertions ([PSCustomObject]@{ required_diagnostics = @("4") }) `
    -ExpectedErrors 1 -ExpectedNotes 0 -ErrorMustContain "requires expected_line context"

Write-Host ""
Write-Host "SELFTEST_SUMMARY: passed=$passed failed=$failed runner_ascii_clean=true ast_errors=0"
if ($failed -gt 0) {
    exit 1
}
exit 0
