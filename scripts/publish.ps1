# Publishes this repository to GitHub.
# Token: $env:GITHUB_TOKEN, or .github-token file in the repo (or one level above).
param([string]$Name = "tg-claude-userbot")
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$token = $env:GITHUB_TOKEN
if (-not $token) {
    foreach ($f in @((Join-Path $repo ".github-token"), (Join-Path (Split-Path $repo -Parent) ".github-token"))) {
        if (Test-Path $f) { $token = (Get-Content -Raw $f).Trim(); break }
    }
}
if (-not $token) { throw "Set GITHUB_TOKEN or put the token into .github-token" }

$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = "C:\Program Files\Git\cmd\git.exe" }
$headers = @{ Authorization = "Bearer $token"; "User-Agent" = "tg-claude-userbot" }
$owner = (Invoke-RestMethod -Uri "https://api.github.com/user" -Headers $headers).login

$repoUrl = "https://api.github.com/repos/$owner/$Name"
$exists = $true
try { Invoke-RestMethod -Uri $repoUrl -Headers $headers | Out-Null } catch { $exists = $false }
if (-not $exists) {
    $body = @{
        name = $Name; private = $false; auto_init = $false
        description = "Telegram bot with Claude brain + userbot executor: natural-language commands, scheduled commenting"
    } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "https://api.github.com/user/repos" -Headers $headers -Body $body -ContentType "application/json" | Out-Null
}

if (-not (Test-Path (Join-Path $repo ".git"))) { & $git init -b main | Out-Null }
$name = & $git config --get user.name 2>$null
if (-not $name) { & $git config user.name $owner }
$email = & $git config --get user.email 2>$null
if (-not $email) { & $git config user.email "$owner@users.noreply.github.com" }
& $git add -A
$pending = $null
try { & $git diff --cached --quiet; $pending = $LASTEXITCODE } catch { $pending = 1 }
if ($pending -ne 0) {
    & $git commit -m "tg-claude-userbot: bot + userbot executor, planner, scheduler, tests" | Out-Null
}
try { & $git remote remove origin 2>$null } catch { }
& $git remote add origin "https://github.com/$owner/$Name.git"
$auth = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("x-access-token:$token"))
& $git -c "http.extraHeader=Authorization: Basic $auth" push -u origin main
if ($LASTEXITCODE -ne 0) { throw "git push failed" }
& $git ls-files
Write-Output "https://github.com/$owner/$Name"
