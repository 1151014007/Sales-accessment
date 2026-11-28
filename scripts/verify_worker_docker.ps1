# Docker worker real-entrypoint offline integration check.
# Creates a disposable *_test database, enqueues one job from the host, then runs the
# REAL container worker entrypoint (python -m app.jobs.worker --drain) with provider
# keys blanked so nothing can be dispatched externally. Asserts the job was consumed
# (failed/chat_unavailable) and that zero ai_calls ledger rows exist.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$compose = Join-Path $root 'compose.yaml'
$uv = 'C:/Users/123/.local/bin/uv.exe'
$probeDb = 'sales_training_worker_probe_test'
$env:PYTHONIOENCODING = 'utf-8'

$pw = ''
Get-Content (Join-Path $root '.env') | ForEach-Object {
  if ($_ -match '^\s*POSTGRES_PASSWORD\s*=(.*)$') { $pw = $Matches[1] }
}
if (-not $pw) { throw 'POSTGRES_PASSWORD missing in .env' }

Write-Host '== recreate probe database =='
docker exec ecommerce-sales-training-db-1 psql -U training -d postgres -c "DROP DATABASE IF EXISTS $probeDb WITH (FORCE);" | Out-Null
docker exec ecommerce-sales-training-db-1 psql -U training -d postgres -c "CREATE DATABASE $probeDb OWNER training;" | Out-Null
docker exec ecommerce-sales-training-db-1 psql -U training -d $probeDb -c 'CREATE EXTENSION IF NOT EXISTS vector;' | Out-Null

$probeUrlHost = "postgresql+asyncpg://training:${pw}@127.0.0.1:15437/$probeDb"
$probeUrlContainer = "postgresql+asyncpg://training:${pw}@db:5432/$probeDb"

Write-Host '== migrate probe database =='
Push-Location $backend
$env:DATABASE_URL = $probeUrlHost
& $uv run alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw 'alembic upgrade failed on probe db' }

Write-Host '== seed one user for ownership =='
& $uv run python -c "import asyncio;from sqlalchemy import select;from app.core.db import Database;from app.core.config import get_settings;from app.core.security import hash_password;from app.auth.models import User;`nasync def m():`n    db=Database(get_settings().database_url)`n    async with db.session() as s:`n        u=await s.scalar(select(User).limit(1))`n        if u is None:`n            s.add(User(username='probe-owner',password_hash=hash_password('probe-only-password'),role='admin'))`n    await db.close()`nasyncio.run(m())"
if ($LASTEXITCODE -ne 0) { throw 'probe user seed failed' }

Write-Host '== enqueue probe job (host, cloud gate open, keys real but unused) =='
$env:CLOUD_ENABLED = 'true'
$env:CLOUD_DAILY_CALL_LIMIT = '10'
$env:CLOUD_DAILY_TOKEN_LIMIT = '1000000'
$jobId = (& $uv run python -m scripts.worker_probe enqueue | Select-Object -Last 1).Trim()
Write-Host "job=$jobId"
if (-not $jobId) { throw 'enqueue produced no job id' }

Pop-Location
Write-Host '== run REAL container worker entrypoint (keys blanked, --drain) =='
docker compose -f $compose run --rm `
  -e DATABASE_URL=$probeUrlContainer `
  -e TEST_DATABASE_URL=$probeUrlContainer `
  -e CLOUD_ENABLED=true `
  -e CLOUD_DAILY_CALL_LIMIT=10 `
  -e CLOUD_DAILY_TOKEN_LIMIT=1000000 `
  -e DASHSCOPE_API_KEY= `
  -e TEXT_EMBEDDING_API_KEY= `
  -e TAVILY_API_KEY= `
  worker python -m app.jobs.worker --drain
$workerExit = $LASTEXITCODE
Write-Host "worker drain exit=$workerExit"

Write-Host '== assert consumption and zero ledger rows =='
Push-Location $backend
$env:DATABASE_URL = $probeUrlHost
Remove-Item Env:CLOUD_ENABLED -ErrorAction SilentlyContinue
& $uv run python -m scripts.worker_probe assert $jobId
$assertExit = $LASTEXITCODE
Pop-Location

Write-Host '== drop probe database =='
docker exec ecommerce-sales-training-db-1 psql -U training -d postgres -c "DROP DATABASE IF EXISTS $probeDb WITH (FORCE);" | Out-Null
Write-Host "PROBE RESULT exit=$assertExit"
exit $assertExit
