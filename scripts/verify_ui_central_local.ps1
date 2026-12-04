param([switch]$CloseRun, [switch]$CutVueStream, [switch]$Conversation, [ValidateSet('openJiuwen','LangGraph','OpenAI Agents SDK')][string]$SdkFramework)
$ErrorActionPreference='Stop'
if($Conversation -and (-not $SdkFramework -or $CloseRun -or $CutVueStream)){
  throw 'Conversation requires -SdkFramework and no unrelated smoke switches.'
}
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
$b=$null
$v=$null
$faultProxy=$null
$sdk=$null
$overrides=@(
  'PYTHONPATH','CENTRAL_URL','WORKER_BOOTSTRAP_TOKEN','RUN_ROOT','TEMIS_JOINT_PASSWORD','TEMIS_JOINT_DEVELOPER_PASSWORD','TEMIS_JOINT_PYTHON',
  'TEMIS_WORKER_GIT_TARGETS','TEMIS_WORKER_NOTICE_URL','TEMIS_JOINT_GIT_MIRROR',
  'TEMIS_JOINT_DATABASE','TEMIS_JOINT_ARTIFACTS','TEMIS_JOINT_WORKSPACE','TEMIS_JOINT_CENTRAL',
  'TEMIS_JOINT_UI','TEMIS_JOINT_WORKER_ID','TEMIS_JOINT_WORKER_TOKEN','TEMIS_JOINT_CUT_VUE_STREAM',
  'TEMISGUARD_API_TARGET','TEMIS_DB_PATH','TEMIS_OUTPUTS','TEMIS_ALLOWED_ROOT','TEMIS_PUBLIC_ORIGIN',
  'TEMIS_SESSION_SECRET','TEMIS_WORKER_BOOTSTRAP_TOKEN','TEMIS_SECURE_COOKIES','TEMIS_START_WORKERS'
)
$saved=@{}
foreach($key in $overrides){$saved[$key]=[Environment]::GetEnvironmentVariable($key,'Process')}
try {
foreach($key in $overrides){[Environment]::SetEnvironmentVariable($key,$null,'Process')}
$centralPort=if($Conversation){18207}else{18107}
$uiPort=if($Conversation){18208}else{18108}
$env:TEMIS_JOINT_UI="http://127.0.0.1:$uiPort"
$env:TEMIS_SESSION_SECRET=[guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N')
$neededPorts=@($centralPort,$uiPort)
if($CutVueStream){$neededPorts+=18110}
foreach($port in $neededPorts){
  $listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
  try {$listener.Start()} finally {$listener.Stop()}
}

$base=Join-Path $root ('outputs/ui-a-closed-'+(Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory "$base/workspaces/workspace","$base/artifacts" | Out-Null
$cfg=Join-Path $base 'platform.toml'
$boot=[guid]::NewGuid().ToString('N')
$env:TEMIS_WORKER_BOOTSTRAP_TOKEN=$boot
$path=$base.Replace('\','/')
$gitSecurity=''
if($Conversation){
  $source=Join-Path $base 'workspaces/workspace'
  $mirror=Join-Path $base 'fixture.git'
  & git init --bare --template= $mirror | Out-Null
  if($LASTEXITCODE){throw 'Cannot create isolated bare Git fixture'}
  & git -C $source init --template= -b review | Out-Null
  if($LASTEXITCODE){throw 'Cannot initialize isolated Git worktree'}
  & git -C $source -c user.name=fixture -c user.email=fixture@example.invalid commit --allow-empty -m fixture | Out-Null
  if($LASTEXITCODE){throw 'Cannot create synthetic commit'}
  $env:TEMIS_WORKER_GIT_TARGETS=@{fixture=$mirror}|ConvertTo-Json -Compress
  $env:TEMIS_JOINT_GIT_MIRROR=$mirror
  $gitSecurity='git_allowed_remotes = ["fixture"]' + [Environment]::NewLine + 'git_allowed_branches = ["review"]'
}
@"
[server]
bind = "127.0.0.1:$centralPort"
internal_bind = "127.0.0.1:$centralPort"
public_origin = "http://127.0.0.1:$uiPort"
start_workers = false
[storage]
database = "$path/platform.db"
outputs = "$path/artifacts"
keys = "$path/keys"
backups = "$path/backups"
[security]
allowed_root = "$path/workspaces"
secure_cookies = false
$gitSecurity
[[workspaces]]
id = "workspace"
path = "$path/workspaces/workspace"
[[skills]]
id = "code-assistant"
version = "1.0.0"
"@ | Set-Content -Encoding utf8NoBOM $cfg
$p=(Resolve-Path .\.venv-m0-current-api\Scripts\python.exe).Path
$env:PYTHONPATH=Join-Path $root 'src'
$env:TEMIS_JOINT_PYTHON=$p
$env:TEMIS_JOINT_DATABASE=Join-Path $base 'platform.db'
$env:TEMIS_JOINT_PASSWORD=[guid]::NewGuid().ToString('N')
$env:TEMIS_JOINT_ARTIFACTS="$base/browser"
$env:TEMIS_JOINT_WORKSPACE="$base/workspaces/workspace"
$env:TEMIS_JOINT_CENTRAL="http://127.0.0.1:$centralPort"
$env:TEMISGUARD_API_TARGET=$env:TEMIS_JOINT_CENTRAL
& $p scripts/create_admin.py --config $cfg --username joint-browser --display-name '联调管理员' --password-env TEMIS_JOINT_PASSWORD
if($LASTEXITCODE -ne 0){throw 'Temporary account creation failed'}
$env:TEMIS_JOINT_DEVELOPER_PASSWORD=[guid]::NewGuid().ToString('N')
& $p scripts/create_admin.py --config $cfg --username joint-developer --role developer --display-name '联调开发者' --password-env TEMIS_JOINT_DEVELOPER_PASSWORD
if($LASTEXITCODE -ne 0){throw 'Temporary developer account creation failed'}
$b=Start-Process -FilePath $p -ArgumentList @('scripts/run_platform.py','--config',('"' + $cfg + '"'),'--no-workers') -WindowStyle Hidden -PassThru -RedirectStandardError "$base/service.log"
if($CutVueStream){
  $env:TEMIS_JOINT_CUT_VUE_STREAM='1'
  $env:TEMISGUARD_API_TARGET='http://127.0.0.1:18110'
  $faultProxy=Start-Process -FilePath (Get-Command node).Source -ArgumentList @('ui/scripts/cut-local-sse.mjs') -WindowStyle Hidden -PassThru -RedirectStandardOutput "$base/fault-proxy.log"
}
$v=Start-Process -FilePath (Get-Command node).Source -ArgumentList @('ui/node_modules/vite/bin/vite.js','ui','--config','ui/vite.config.ts','--host','127.0.0.1','--port',"$uiPort",'--strictPort') -WindowStyle Hidden -PassThru -RedirectStandardOutput "$base/vite.log"
foreach($url in @("$env:TEMIS_JOINT_CENTRAL/healthz","$env:TEMIS_JOINT_UI/")){
 $ready=$false
 for($i=0;$i -lt 25;$i++){try{$null=Invoke-WebRequest $url -TimeoutSec 2;$ready=$true;break}catch{Start-Sleep -Milliseconds 250}}
 if(-not $ready){throw "Service not ready: $url"}
}
$flags=@('--create-run')
if($SdkFramework){
  $sdkEnv=if($SdkFramework -eq 'openJiuwen'){'.venv-m0-jiuwen'}else{'.venv-m0-frameworks'}
  $sdkPy=(Resolve-Path "$sdkEnv/Scripts/python.exe").Path
  $env:CENTRAL_URL=$env:TEMIS_JOINT_CENTRAL
  $env:WORKER_BOOTSTRAP_TOKEN=$boot
  $env:RUN_ROOT=Join-Path $base 'workspaces'
  $sdk=Start-Process -FilePath $sdkPy -ArgumentList @('tests/platform/sdk_browser_worker.py','--framework',('"' + $SdkFramework + '"')) -WindowStyle Hidden -PassThru -RedirectStandardOutput "$base/sdk.log" -RedirectStandardError "$base/sdk-error.log"
  $registered=$false
  for($i=0;$i -lt 120;$i++){
    if($sdk.HasExited){throw "SDK worker exited; see $base/sdk-error.log"}
    & $p -c "import os, sqlite3, sys; c = sqlite3.connect(os.environ['TEMIS_JOINT_DATABASE']); sys.exit(not c.execute('SELECT 1 FROM workers WHERE framework = ?', (sys.argv[1],)).fetchone())" $SdkFramework
    if($LASTEXITCODE -eq 0){$registered=$true;break}
    Start-Sleep -Milliseconds 250
  }
  if(-not $registered){throw "SDK worker did not register; see $base/sdk-error.log"}
  $flags+='--approve-sdk'
}else{
  $w=Invoke-RestMethod 'http://127.0.0.1:18107/internal/v1/workers/register' -Method POST -Headers @{'X-Worker-Bootstrap-Token'=$boot} -ContentType 'application/json' -Body '{"framework":"openJiuwen","version":"0.1.20.post1","pid":1,"capabilities":{}}'
  $env:TEMIS_JOINT_WORKER_ID=$w.worker_id
  $env:TEMIS_JOINT_WORKER_TOKEN=$w.token
  $flags+='--approve-local'
}
if($CloseRun){$flags+='--close-run'}
if($Conversation){node ui/scripts/smoke-conversation-local.mjs $SdkFramework}
else{node ui/scripts/smoke-central-browser.mjs @flags}
if($LASTEXITCODE -ne 0){throw "Browser probe failed; evidence directory: $base"}
Write-Output $base
} finally {
 foreach($proc in @($v,$faultProxy,$sdk,$b)){if($null -ne $proc -and -not $proc.HasExited){Stop-Process -Id $proc.Id -PassThru | Wait-Process}}
 foreach($key in $overrides){[Environment]::SetEnvironmentVariable($key,$saved[$key],'Process')}
 Pop-Location
}
