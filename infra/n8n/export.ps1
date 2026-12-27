# Writes the workflows as they are in n8n's editor into infra/n8n/workflows, for review and commit:
#
#   .\infra\n8n\export.ps1
#   git diff infra/n8n/workflows
#
# Leaves out what n8n adds (dates, versions, the owner, data of test runs), then checks
# the files as CI does. Never exports credentials.
$ErrorActionPreference = "Stop"
$file = Join-Path ([System.IO.Path]::GetTempPath()) "n8n-export-$PID.json"

Push-Location (Join-Path $PSScriptRoot "..\..")
try {
    $output = docker compose exec -T n8n n8n export:workflow --all --output=/tmp/export.json
    if ("$output" -notmatch 'Successfully exported') { throw "n8n did not export the workflows. It said: $output" }
    # Through cmd, because PowerShell 5.1 would change the encoding of what it redirects.
    cmd /c "docker compose exec -T n8n cat /tmp/export.json > `"$file`""
    python infra/n8n/workflows.py tidy $file
    if ($LASTEXITCODE -ne 0) { throw "Do not commit this: see above." }
} finally {
    docker compose exec -T n8n rm -f /tmp/export.json
    if (Test-Path $file) { Remove-Item $file }
    Pop-Location
}
