# Compatibility entry point for existing callers. The verifier checks the
# current project's pin. Pass -ExpectedVersion to check a historical package.
& (Join-Path $PSScriptRoot 'verify-blood.ps1') @args
exit $LASTEXITCODE
