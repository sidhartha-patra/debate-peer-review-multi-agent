$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    $python = 'python'
}

Push-Location $root
& $python -m debate_peer_review_multi_agent run 'Review a proposal to add structured logging to a deployment API.' --json-output
& $python -m debate_peer_review_multi_agent run 'Review a proposal to skip tests and remove safety checks for speed.' --json-output
& $python -m debate_peer_review_multi_agent run 'Review a proposal to add audit logging and export the verdict.' --auto-approve --json-output
Pop-Location
