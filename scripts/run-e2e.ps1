# 运行端到端验收（Playwright + 本机 Edge）。
# 前提：docker compose up -d 已启动且健康；已执行 seed_demo。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'

# 从私有 .env 与 .local/accounts.json 读取账号（不打印值）
$envValues = @{}
Get-Content (Join-Path $root '.env') | ForEach-Object {
  if ($_ -match '^\s*([A-Z0-9_]+)\s*=(.*)$') { $envValues[$Matches[1]] = $Matches[2] }
}
$accounts = Get-Content (Join-Path $root '.local\accounts.json') -Raw | ConvertFrom-Json

$env:E2E_ADMIN_USER = $accounts.admin.username
$env:E2E_ADMIN_PASSWORD = $envValues['BOOTSTRAP_ADMIN_PASSWORD']
$env:E2E_LEARNER_USER = $accounts.demo_learner.username
$env:E2E_LEARNER_PASSWORD = $accounts.demo_learner.password
$env:E2E_BASE_URL = if ($env:E2E_BASE_URL) { $env:E2E_BASE_URL } else { 'http://127.0.0.1:18086' }

$node = 'E:/Desktop/dw/github-ready/ecommerce-livestream-clipper/.local/tools/node-v24.22.3-win-x64'
$env:Path = "$node;$env:Path"
$env:npm_config_cache = Join-Path $root '.local\npm-cache'

Set-Location (Join-Path $root 'frontend')
& "$node/npx.cmd" playwright test @args
exit $LASTEXITCODE
