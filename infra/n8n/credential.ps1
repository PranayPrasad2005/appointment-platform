# Puts the service token of the internal API into n8n, which stores it encrypted:
#
#   python -m app.automation.credential create | ..\infra\n8n\credential.ps1
#
# The first time and after every `rotate`. It gives the credential the id that our
# workflows name (one made by hand gets a random id), and allows it for the host
# internal-api only. The token is never shown, and never on a disk: it passes through
# the container's /tmp, which is memory, and is deleted there.
param([Parameter(ValueFromPipeline = $true)][string]$Token)
$ErrorActionPreference = "Stop"

$Token = "$Token".Trim()
if ($Token -notmatch '^[A-Za-z0-9_-]{43}$') { throw "That is not a service token. Pipe the output of 'python -m app.automation.credential create' (or rotate) into this script." }
$json = '[{"id":"autoInternalApi1","name":"internal-api","type":"httpBearerAuth","data":{"token":"' + $Token + '","allowedHttpRequestDomains":"domains","allowedDomains":"internal-api"}}]'

Push-Location (Join-Path $PSScriptRoot "..\..")
try {
    $OutputEncoding = [System.Text.Encoding]::ASCII
    $output = $json | docker compose exec -T n8n sh -c 'umask 077; cat > /tmp/credential; n8n import:credentials --input=/tmp/credential; rm -f /tmp/credential'
} finally { Pop-Location }
# n8n reports some failures in its output only, so the exit code is not enough.
if ("$output" -notmatch 'Successfully imported 1 credential') { throw "n8n did not store the credential. Is it running, and does it have an owner account? It said: $output" }
Write-Output "The credential 'internal-api' is stored in n8n."
