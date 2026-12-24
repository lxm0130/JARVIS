<#
.SYNOPSIS
    One-step helper to configure Git identity, authenticate GitHub CLI, and sync JARVIS to GitHub.
#>
param(
    [string]$RepoName = "JARVIS",
    [switch]$Public
)

$ErrorActionPreference = "Stop"

# Refresh PATH in current session in case Git / gh were freshly installed
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")

$name = git config --global user.name 2>$null
if (-not $name) {
    $name = Read-Host "Enter your Git user.name (e.g. your GitHub username)"
    git config --global user.name "$name"
}

$email = git config --global user.email 2>$null
if (-not $email) {
    $email = Read-Host "Enter your Git user.email (GitHub commit email)"
    git config --global user.email "$email"
}

git config --global init.defaultBranch main
git config --global core.autocrlf true
git config --global --add safe.directory D:/Project/JARVIS

Write-Host "`n[*] Checking GitHub CLI authentication..." -ForegroundColor Cyan
gh auth status 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[*] Launching interactive GitHub login (select GitHub.com -> HTTPS -> Login with a web browser)..." -ForegroundColor Yellow
    gh auth login --hostname github.com --git-protocol https --web
}

git status --short
$hasCommit = git rev-parse --verify HEAD 2>$null
if (-not $hasCommit) {
    Write-Host "`n[*] Creating initial commit (excluding .env, .venv, captures, logs)..." -ForegroundColor Cyan
    git add .
    git commit -m "feat: initial JARVIS decoupled Root Android MCP server and vision agent"
}

$remote = git remote get-url origin 2>$null
if (-not $remote) {
    $visibility = if ($Public) { "--public" } else { "--private" }
    Write-Host "`n[*] Creating GitHub repository '$RepoName' ($visibility) and pushing..." -ForegroundColor Cyan
    gh repo create $RepoName $visibility --source=. --remote=origin --push
} else {
    Write-Host "`n[*] Pushing to existing remote '$remote'..." -ForegroundColor Cyan
    git push -u origin main
}

Write-Host "`n[OK] GitHub sync complete!" -ForegroundColor Green
