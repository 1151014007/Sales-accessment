# End-to-end runner (host mode):
# - Stops Docker api/worker/web (keeps db) so the container worker never races the offline E2E worker
# - Starts host API with cloud gates open for test only (provider keys blanked => no real HTTP possible)
# - Starts Vite (18086) then Playwright (local Edge channel)
# - AI jobs are driven by backend/scripts/e2e_worker.py (offline deterministic stub) inside the spec
# - Restores the Docker stack afterwards. Real cloud samples: run scripts.smoke_cloud explicitly.
param([string]$BaseUrl = 'http://127.0.0.1:18086')
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$compose = Join-Path $root 'compose.yaml'
$uv = 'C:/Users/123/.local/bin/uv.exe'
$node = 'E:/Desktop/dw/github-ready/ecommerce-livestream-clipper/.local/tools/node-v24.22.3-win-x64'

# accounts from private files (values never printed)
$envValues = @{}
Get-Content (Join-Path $root '.env') | ForEach-Object {
  if ($_ -match '^\s*([A-Z0-9_]+)\s*=(.*)$') { $envValues[$Matches[1]] = $Matches[2] }
}
$accounts = Get-Content (Join-Path $root '.local\accounts.json') -Raw | ConvertFrom-Json
$env:E2E_ADMIN_USER = $accounts.admin.username
$env:E2E_ADMIN_PASSWORD = $envValues['BOOTSTRAP_ADMIN_PASSWORD']
$env:E2E_LEARNER_USER = $accounts.demo_learner.username
$env:E2E_LEARNER_PASSWORD = $accounts.demo_learner.password
$env:E2E_BASE_URL = $BaseUrl

# reset demo progress so the journey is reproducible (keeps users/knowledge/banks)
Push-Location $backend
& $uv run python -m scripts.reset_demo
Pop-Location

docker compose -f "$compose" stop api worker web | Out-Null

# process-level env overrides only; .env stays untouched
$env:CLOUD_ENABLED = 'true'
$env:CLOUD_DAILY_CALL_LIMIT = '500'
$env:CLOUD_DAILY_TOKEN_LIMIT = '100000000'
$env:DASHSCOPE_API_KEY = ''
$env:TEXT_EMBEDDING_API_KEY = ''
$env:TAVILY_API_KEY = ''
$env:WEB_SEARCH_ENABLED = 'false'
$env:PYTHONIOENCODING = 'utf-8'
$env:Path = "$node;$env:Path"
$env:npm_config_cache = Join-Path $root '.local\npm-cache'

$api = Start-Process -FilePath $uv -ArgumentList 'run','uvicorn','app.main:app','--host','127.0.0.1','--port','18006' -WorkingDirectory $backend -PassThru -WindowStyle Hidden
$web = Start-Process -FilePath "$node\npm.cmd" -ArgumentList 'run','dev' -WorkingDirectory $frontend -PassThru -WindowStyle Hidden
$code = 1
try {
  $ok = $false
  $deadline = (Get-Date).AddSeconds(90)
  do {
    Start-Sleep 2
    try { $ok = (Invoke-WebRequest 'http://127.0.0.1:18006/health/ready' -UseBasicParsing).StatusCode -eq 200 } catch { $ok = $false }
  } until ($ok -or (Get-Date) -gt $deadline)
  if (-not $ok) { throw 'API not ready' }
  $wok = $false
  $deadline = (Get-Date).AddSeconds(60)
  do {
    Start-Sleep 2
    try { $wok = (Invoke-WebRequest 'http://127.0.0.1:18086/' -UseBasicParsing).StatusCode -eq 200 } catch { $wok = $false }
  } until ($wok -or (Get-Date) -gt $deadline)
  if (-not $wok) { throw 'Web not ready' }

  Set-Location $frontend
  & "$node\npx.cmd" playwright test
  $code = $LASTEXITCODE
} finally {
  if ($api) { Start-Process -FilePath 'taskkill.exe' -ArgumentList '/PID',"$($api.Id)",'/T','/F' -WindowStyle Hidden -Wait | Out-Null }
  if ($web) { Start-Process -FilePath 'taskkill.exe' -ArgumentList '/PID',"$($web.Id)",'/T','/F' -WindowStyle Hidden -Wait | Out-Null }
  docker compose -f "$compose" start api worker web | Out-Null
}
Write-Host "E2E exit code: $code"
exit $code
