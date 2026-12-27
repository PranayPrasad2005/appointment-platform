# Loads the committed workflows (infra/n8n/workflows) into n8n and publishes them:
#
#   .\infra\n8n\import.ps1
#
# The first time and after every change of those files. It overwrites the same workflows
# in n8n, changes made in the editor included: run export.ps1 first to keep those.
$ErrorActionPreference = "Stop"
# The two that are called by the others come first: n8n does not publish a workflow
# before the ones it calls.
$ids = "autoSendDue00001", "autoOpAlert00001", "autoReminder0001", "autoReview000001", "autoNoShow000001", "autoSummary00001"

Push-Location (Join-Path $PSScriptRoot "..\..")
try {
    $output = docker compose exec -T n8n n8n import:workflow --separate --input=/workflows
    if ("$output" -notmatch "Successfully imported $($ids.Count) workflows") { throw "n8n did not import all $($ids.Count) workflows. Is it running, and does it have an owner account? It said: $output" }
    Write-Output "Imported $($ids.Count) workflows."
    foreach ($id in $ids) {
        $output = docker compose exec -T n8n n8n publish:workflow "--id=$id"
        if ("$output" -notmatch 'applies this change shortly') { throw "n8n did not publish ${id}. It said: $output" }
        Write-Output "Published $id."
    }
} finally { Pop-Location }
Write-Output "Done. n8n starts them within 15 seconds; the first run of each comes one interval (5 or 15 minutes) later."
