param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('Complaints', 'Portal')]
    [string]$Area,
    [switch]$Resume,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
$checkout = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$commonGitDirectory = & git -C $checkout rev-parse --path-format=absolute --git-common-dir
if ($LASTEXITCODE -ne 0) { throw 'Cannot locate the shared Git repository.' }
$primary = Split-Path -Parent $commonGitDirectory
$worktree = "$primary-$($Area.ToLowerInvariant())"
$branch = "codex/$($Area.ToLowerInvariant())"
$port = if ($Area -eq 'Complaints') { 8001 } else { 8002 }
if (-not (Test-Path -LiteralPath $worktree)) { throw "Worktree missing: $worktree. See docs/runbooks/two-codex-sessions.md." }
$actualBranch = & git -C $worktree branch --show-current
if ($LASTEXITCODE -ne 0 -or $actualBranch -ne $branch) { throw "Expected branch $branch in $worktree." }
$actualCommonDirectory = & git -C $worktree rev-parse --path-format=absolute --git-common-dir
if ($LASTEXITCODE -ne 0 -or $actualCommonDirectory -ne $commonGitDirectory) { throw 'Worktree belongs to another repository.' }
$python = Join-Path $worktree '.venv/Scripts/python.exe'
foreach ($required in @($python, (Join-Path $worktree '.env'), (Join-Path $worktree 'node_modules/playwright/package.json'))) {
    if (-not (Test-Path -LiteralPath $required)) { throw "Local setup is incomplete: $required" }
}
$codex = (Get-Command codex.cmd -ErrorAction Stop).Source
$localEnvironment = @{
    PATH = (Join-Path $worktree '.venv/Scripts') + ';' + $env:PATH
    VIRTUAL_ENV = Join-Path $worktree '.venv'
    DATABASE_URL = 'sqlite:///' + ((Join-Path $worktree 'db.sqlite3') -replace '\\', '/')
    DJANGO_SETTINGS_MODULE = 'config.settings'
    DJANGO_SECRET_KEY = $null
    TEST_DATABASE_URL = $null
    DEBUG = 'True'
    ALLOWED_HOSTS = 'localhost,127.0.0.1,testserver'
    APP_BASE_URL = "http://127.0.0.1:$port"
    CSRF_TRUSTED_ORIGINS = "http://127.0.0.1:$port"
    TELEGRAM_BOT_TOKEN = ''
    RESEND_API_KEY = ''
    REPORT_EMAIL_DELIVERY_ENABLED = 'False'
}
$previousEnvironment = @{}
foreach ($name in $localEnvironment.Keys) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $localEnvironment[$name], 'Process')
}
Push-Location $worktree
try {
    Write-Host "$Area | $branch | $worktree | http://127.0.0.1:$port"
    if ($Check) {
        @'
import django
from pathlib import Path
from decouple import config
import dj_database_url
db = dj_database_url.parse(config('DATABASE_URL'))
assert Path(db['NAME']).resolve() == Path('db.sqlite3').resolve()
print('Python/Django and isolated SQLite configuration verified.')
'@ | & $python -
        if ($LASTEXITCODE -ne 0) { throw 'Local environment verification failed.' }
        return
    }
    $focus = if ($Area -eq 'Complaints') {
        'Own Complaints and its related intake, imports, reporting, evidence and Sheet publication issues.'
    } else {
        'Own Portal and its related intake, pipeline, visits, decisions, orders, reporting and publication issues.'
    }
    $prompt = "Read AGENTS.md and docs/runbooks/two-codex-sessions.md. $focus Work on $branch in this worktree. Keep edits scoped; identify necessary shared-code changes in your handoff. Use .venv/Scripts/python.exe and local port $port. PostgreSQL tests need an area-specific local test database. Keep production services unchanged unless explicitly requested. Do not merge or push main or deploy as part of session startup. Confirm your area, branch and directory, then wait for my task."
    if ($Resume) { & $codex resume --last $prompt }
    else { & $codex $prompt }
    if ($LASTEXITCODE -ne 0) { throw "Codex exited with code $LASTEXITCODE." }
}
finally {
    Pop-Location
    foreach ($name in $previousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
}
