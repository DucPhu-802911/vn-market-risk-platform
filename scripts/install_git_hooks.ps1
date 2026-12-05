# Installs the repository's versioned git hooks (.githooks/) for this clone.
# Usage (Windows PowerShell 5.1+):  powershell -ExecutionPolicy Bypass -File scripts/install_git_hooks.ps1
$ErrorActionPreference = 'Stop'
$repoRoot = (git rev-parse --show-toplevel).Trim()
if (-not $repoRoot) { throw 'Not inside a git repository.' }
Set-Location $repoRoot

if (-not (Test-Path '.githooks/pre-commit')) { throw '.githooks/pre-commit not found.' }

git config core.hooksPath .githooks
# Make sure the hook keeps its executable bit in the index (matters for Linux/macOS clones).
git update-index --chmod=+x .githooks/pre-commit 2>$null

$configured = (git config core.hooksPath).Trim()
Write-Host "core.hooksPath = $configured"
Write-Host 'Pre-commit secret scan is active. Test it with: python scripts/secret_scan.py --staged'
