# End-to-end runner (host mode, isolated *_test database):
# - Recreates sales_training_e2e_test (extension + migrations + demo seed); business DB untouched
# - Stops Docker api/worker/web (keeps db) so the container worker never races the offline E2E worker
# - Starts host API/Vite pointed at the E2E test DB (cloud gates open for test only, provider keys blanked)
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
$e2eDb = 'sales_training_e2e_test'

# accounts from private files (values never printed)
$envValues = @{}
Get-Content (Join-Path $root '.env') | ForEach-Object {
  if ($_ -match '^\s*([A-Z0-9_]+)\s*=(.*)$') { $envValues[$Matches[1]] = $Matches[2] }
}
$pw = $envValues['POSTGRES_PASSWORD']
$env:E2E_ADMIN_USER = 'admin'
$env:E2E_ADMIN_PASSWORD = $envValues['BOOTSTRAP_ADMIN_PASSWORD']
$env:E2E_BASE_URL = $BaseUrl
$e2eUrlHost = "postgresql+asyncpg://training:${pw}@127.0.0.1:15437/$e2eDb"
$env:E2E_DATABASE_URL = $e2eUrlHost

Write-Host '== recreate isolated E2E test database =='
docker exec ecommerce-sales-training-db-1 psql -U training -d postgres -c "DROP DATABASE IF EXISTS $e2eDb WITH (FORCE);" | Out-Null
docker exec ecommerce-sales-training-db-1 psql -U training -d postgres -c "CREATE DATABASE $e2eDb OWNER training;" | Out-Null
docker exec ecommerce-sales-training-db-1 psql -U training -d $e2eDb -c 'CREATE EXTENSION IF NOT EXISTS vector;' | Out-Null

Push-Location $backend
$env:DATABASE_URL = $e2eUrlHost
& $uv run alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw 'alembic upgrade failed on e2e db' }
$learnerPw = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 16 | ForEach-Object { [char]$_ })
$env:SEED_DEMO_LEARNER_PASSWORD = $learnerPw
& $uv run python -m scripts.seed_demo --database-url $e2eUrlHost
if ($LASTEXITCODE -ne 0) { throw 'seed_demo failed on e2e db' }
Remove-Item Env:SEED_DEMO_LEARNER_PASSWORD
Remove-Item Env:DATABASE_URL
Pop-Location

# 演示账号密码由本运行器注入（不依赖 accounts.json 写入时序）
$env:E2E_LEARNER_USER = 'demo-learner'
$env:E2E_LEARNER_PASSWORD = $learnerPw

docker compose -f $compose stop api worker web | Out-Null

# process-level env overrides only; .env stays untouched
$env:DATABASE_URL = $e2eUrlHost
$env:TEST_DATABASE_URL = $e2eUrlHost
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
  Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
  Remove-Item Env:TEST_DATABASE_URL -ErrorAction SilentlyContinue
  docker compose -f $compose start api worker web | Out-Null
}
Write-Host "E2E exit code: $code"
exit $code
