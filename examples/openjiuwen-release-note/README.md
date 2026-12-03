# 在工作台审批一份发布说明

产品团队准备发布“订单查询支持日期筛选”。开发人员让智能体把公告写进发布工作区。值班评审可以批准，也可以暂缓发布。演示用一个新文件代表待交付的公告，结果可以直接在磁盘上查看。

## 首次准备

以下命令在 Windows PowerShell 的仓库根目录执行。使用 Python 3.12 和 DeepSeek 官方服务。本次前端构建使用 Node.js 24.15，团队 Docker 构建使用 Node.js 22。已有相应虚拟环境时可以直接使用其解释器。

```powershell
py -3.12 -m venv .venv-b-central
py -3.12 -m venv .venv-b-jiuwen
$central = (Resolve-Path .venv-b-central/Scripts/python.exe).Path
$jiuwen = (Resolve-Path .venv-b-jiuwen/Scripts/python.exe).Path
& $central -m pip install -r requirements/m1-ledger-py312.lock.txt
& $jiuwen -m pip install -r requirements/m0-jiuwen-py312.lock.txt
npm.cmd --prefix ui ci
npm.cmd --prefix ui run build
& $central scripts/b_release_workbench.py init
```

最后一步会提示你设置本地账号 `reviewer` 的密码。它将账号、签名密钥和空工作区保存在 `outputs/b-release-workbench`。重启已有实例时直接用下一条启动命令。需要第二个独立实例时，给 `init` 和 `serve` 指定同一个新 `--state-dir`。每个实例独立保存自己的运行和密钥。

在本机的 `.env` 中配置 `DEEPSEEK_API_KEY` 与 `DEEPSEEK_MODEL=deepseek-flash`。已有配置可直接将其绝对路径传给 `--env-file`。新开 PowerShell 后，重新给 `$central` 和 `$jiuwen` 赋值。

```powershell
& $central scripts/b_release_workbench.py serve --openjiuwen-python $jiuwen --env-file .env
```

打开 [本机工作台](http://127.0.0.1:8081)，从右上角登录。若端口已被占用，可追加 `--port 8082` 并打开对应地址。首次启动会加载官方 openJiuwen `0.1.20.post1`。等“创建账本运行”中的框架显示该版本且可选，再开始演示。[执行就绪检查](http://127.0.0.1:8081/readyz) 应返回 `mode=normal`、`worker_registered=true`。按 Ctrl+C 结束服务。

## 从任务到文件

1. 在“工作台”填一个新业务标识，例如 `ORDER-NOTE-001`。选择工作目录 `workspace`、框架 `openJiuwen` 和 `code-assistant · 1.0.0`。粘贴下面的任务，勾选确认并点击“创建账本运行”。

   > 请将本次发布说明写入工作区中的 release-note-approved.txt，正文严格为「订单查询现已支持按日期筛选。」，不含引号或换行。

2. 启动前，在另一个 PowerShell 窗口确认文件尚不存在，并计算预期指纹。文件名、标点和末尾换行都会改变指纹。

   ```powershell
   $central = (Resolve-Path .venv-b-central/Scripts/python.exe).Path
   $instance = (Resolve-Path outputs/b-release-workbench).Path
   $workspace = Join-Path $instance 'workspaces/workspace'
   $name = 'release-note-approved.txt'
   $body = '订单查询现已支持按日期筛选。'
   Test-Path (Join-Path $workspace $name)
   & $central scripts/verify_b_release_note.py digest --file-name $name --content $body
   ```

3. 点“查看已登记运行”，记下 `RUN-…`，再点“启动 Agent 运行”。工作台会自动转到“人工审批”。在 30 秒审批窗口内，对照刚算出的指纹和页面的“待核对参数摘要”。核对一致后，勾选“我已核对目标、参数和操作范围”，点“批准请求”。返回关联运行，在详情看到本轮完成，打开 `workspaces/workspace/release-note-approved.txt`，应能读到上面的正文。
4. 再新建一项，例如 `ORDER-NOTE-002`，把任务里的文件名换为 `release-note-held.txt`。同样先确认新文件名为空，并用新文件名重算指纹。这次在审批说明里填“本次发布暂缓”，点“拒绝请求”。返回详情会显示“本轮失败”，这一轮的文件应始终不存在。每次重新演示都用新的任务标识和文件名，便于区分新旧结果。

## 核对自己这一次的签名账本

“本轮完成”表示一次工具操作已结束。要把整项任务计入版本统计，需要在批准、拒绝或超时后核对文件，确认没有待处理操作，再展开“运行生命周期与操作”。点“重新读取生命周期”，核对运行编号、段号和状态，填写关闭原因、勾选确认并点“关闭运行”。关闭后账本只读。若页面提示修订已变化，先刷新运行账本再核对。结果未知时先交由授权人员复核。

在运行详情展开“授权导出 JSONL”，勾选确认、点“申请账本导出”。浏览器会下载账本。该次导出的原始文件和签名保存在实例的 `outputs/<运行编号>/`。下面用浏览器下载件的摘要定位同一份原件，`$run` 与 `$download` 替换为自己的值。

```powershell
$run = 'RUN-从详情复制'
$download = 'C:/你的下载目录/实际下载的账本文件.jsonl'
$sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $download).Hash.ToLowerInvariant()
$export = Join-Path $instance "outputs/$run/export-$($sha.Substring(0,16)).jsonl"
$key = Join-Path $instance 'data/keys/checkpoint-public.pem'
& $central scripts/verify_b_release_note.py verify $export --public-key $key --run-id $run --file-name $name --content $body --expect approve --workspace $workspace --require-closed
```

拒绝样例使用对应的运行编号、文件名、下载件和 `--expect reject`。如果让审批到期，使用 `--expect timeout`，验签会额外核对处置者为系统。批准时应看到 `execution_count=1` 和 `disk_observation=matches_utf8_bytes`。拒绝或超时时应看到 `execution_count=0` 和 `disk_observation=absent`。复制 JSONL 和同名 `.checkpoint.json` 到另一台电脑，使用事先留存的可信公钥、省略 `--workspace`，也能离线核对审批和执行记录。此时文件现状显示为 `not_checked`。对外分发用公钥及脱敏导出。私钥、数据库、登录密码、模型密钥留在实例所在机器。

## 两个人分别申请和批准

可以让开发者在一个浏览器登录，评审在另一个浏览器配置文件或隐私窗口登录。在启动服务前，从实例目录调用项目已有的账号工具，创建开发者账号。

```powershell
$createUser = (Resolve-Path scripts/create_admin.py).Path
Push-Location outputs/b-release-workbench
try { & $central $createUser --username release-author --display-name 发布申请人 --role developer }
finally { Pop-Location }
```

开发者登记并启动任务。开发账号的审批队列权限为 403，值班评审用 `reviewer` 从“人工审批”打开同一运行的请求，核对参数后决定。开发者可以从自己的运行详情查看结果和导出。在上述验签命令末尾加 `--separate-reviewer`，会额外要求两名账号的编号不同。

## 可重复的浏览器验收

仓库的浏览器检查会打开实际网页、登录、提交任务、点击审批、读取工作区并下载签名导出。每次运行会发起一个模型任务，按钮由程序点击，适合技术复验。人工使用与 M5 标注另行统计。

给当前进程设置演示账号的 `TEMIS_DEMO_ADMIN_PASSWORD`。使用双账号时，同时设置开发者的 `TEMIS_DEMO_REQUESTER_PASSWORD`。以下两条命令各使用新的输出目录，适用于已安装 Microsoft Edge 的 Windows 机器。

```powershell
node scripts/verify_b_release_browser.mjs --workspace $workspace --case reject --output outputs/browser-reject --channel msedge
node scripts/verify_b_release_browser.mjs --workspace $workspace --case approve --requester release-author --output outputs/browser-approve --channel msedge
```

每次输出 `browser.json`、`events.jsonl` 和签名侧车。可从 `browser.json` 读取文件名、完整正文和运行编号，再按上文独立验签。使用自定义端口时，额外传入 `--url http://127.0.0.1:端口`。

## 三个框架各跑一次批准、拒绝和超时

先完成上面的账号准备。另建一个 Python 3.12 环境，安装另外两个 SDK，再用下面的命令启动同一实例。三个框架都使用本机配置的 DeepSeek 服务。

```powershell
py -3.12 -m venv .venv-b-frameworks
$other = (Resolve-Path .venv-b-frameworks/Scripts/python.exe).Path
& $other -m pip install -r requirements/m2-frameworks-py312.lock.txt
& $central scripts/b_release_workbench.py serve --openjiuwen-python $jiuwen --frameworks-python $other --env-file .env
```

三个框架均可选后，在另一个已经设置好两名演示账号密码的窗口执行。每个新目录对应一个新任务，共 9 笔在线任务。审批超时由服务端自行处置。加 `--close` 会让浏览器核对文件后关闭任务，获取正式读数再下载账本。省略该选项时，只导出当时的记录。

```powershell
$central = (Resolve-Path .venv-b-central/Scripts/python.exe).Path
$instance = (Resolve-Path outputs/b-release-workbench).Path
$workspace = Join-Path $instance 'workspaces/workspace'
$key = Join-Path $instance 'data/keys/checkpoint-public.pem'
$matrix = (New-Item -ItemType Directory outputs/browser-nine -ErrorAction Stop).FullName
foreach ($sdk in 'jiuwen','graph','agents') {
    foreach ($case in 'approve','reject','timeout') {
        node scripts/verify_b_release_browser.mjs --framework $sdk --case $case --close --requester release-author --workspace $workspace --output "$matrix/$sdk-$case" --channel msedge
        if ($LASTEXITCODE -ne 0) { throw "请查看 $sdk-$case 的运行和文件，确认结果后再继续。" }
    }
}
& $central scripts/verify_b_release_matrix.py $matrix --public-key $key --database "$instance/data/platform.db" --workspace $workspace
```

单笔验签也支持 `--framework graph` 和 `--framework agents`。整批检查要求三个框架各有三笔不同的运行，批准和拒绝来自独立评审账号，超时由系统记录。每笔核对签名、审批参数、实际文件和 8 项正式读数。直接验自己刚下载的原件时，使用生成账本的同一版平台代码。

## 离线核对 12 月 3 日关闭后的读数

[下载本轮证据](../../docs/reviews/baseline/b-closed-workbench-20261203.zip)。下面的命令在合并了 PR #21 的主分支或含 PR #20 的联合版本上都可执行，只需中央服务的 Python 环境。先核对包的 SHA-256，再解压到新目录。

```powershell
$archive = 'docs/reviews/baseline/b-closed-workbench-20261203.zip'
if ((Get-FileHash $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne 'e25d17b78c04c68e651be702ac03b661e7bdad3c40dca9d32ee8f137643f74e4') { throw '证据包摘要不符' }
Expand-Archive $archive outputs/closed-review
$pack = (Resolve-Path outputs/closed-review).Path
& $central scripts/verify_b_release_matrix.py "$pack/browser" --public-key "$pack/checkpoint-public.pem" --reexports "$pack/main"
```

预期得到 `PASS`、`closed_runs=9`、`signed_events=60`、`executions=3`。包内 `browser/` 是新版网页实际下载的签名原件，`main/` 是在同一数据库备份上由主分支重新签发的同编号账本。新版多一条冻结评测输入，验证器逐项核对它和主分支的冻结事实、审批和执行事件。已有 PR #20 的环境还可去掉 `--reexports` 直接核对网页原件。离线复算依据签名文件中冻结的数据。磁盘观测、页面回执及并发时序由测试程序另行记录。

## 离线核对 12 月 2 日的审批与执行

以下原件均在关闭之前导出，适用于查看审批、执行和临时读数。新包的 `previous/` 保存了同四笔任务在备份账本中关闭后的签名文件，公钥与旧包一致。

[12 月 2 日演示证据包](../../docs/reviews/baseline/b-release-workbench-20261202.zip)保存了每次运行的原始 JSONL、Ed25519 签名和公钥。演示机使用 Windows、官方 openJiuwen `0.1.20.post1` 和 DeepSeek `deepseek-flash`。成功的两次流程都由浏览器自动点击。另两次早期自动化操作错过了审批窗口，系统按时结束了请求，原始记录一并保留。

| 运行 | 谁做了什么 | 可以验证的结果 |
| --- | --- | --- |
| `RUN-30D20C98C5BA57295494641C` | 开发者提交，独立评审账号批准 | 申请人与审批人不同，工具执行 1 次，磁盘字节与原定正文相同 |
| `RUN-19F4D92FEAD1A989BCA4BB03` | 评审在同一账号的演示中拒绝 | 执行 0 次，文件未创建 |
| `timeout-first`、`timeout-developer` | 早期浏览器脚本分别等错页面、等错账号的审批卡片 | 两条平台记录均为系统超时，执行 0 次，文件未创建 |

服务重启后，评审重新登录并再次导出同一笔批准记录。包内 `approve/` 与 `restart/` 各有一份带签名的账本，二者仅导出时间发生变化。`restart.json` 登记了两份文件各自的摘要和实际执行次数。

将证据解压到新目录。以本仓库此版本登记的公钥文件 SHA-256 为准，值为 `093f160c9a17f6f0dd8f97c25b7d2b0b1c748ee6493c2db2721740de663864a4`。下面的命令会核验四次结果，包含失败尝试的实际处置。

```powershell
Expand-Archive docs/reviews/baseline/b-release-workbench-20261202.zip outputs/release-review
$pack = (Resolve-Path outputs/release-review).Path
$public = Join-Path $pack 'checkpoint-public.pem'
if ((Get-FileHash $public -Algorithm SHA256).Hash.ToLowerInvariant() -ne '093f160c9a17f6f0dd8f97c25b7d2b0b1c748ee6493c2db2721740de663864a4') { throw '验签公钥不匹配' }
$rows = Get-Content -Encoding utf8 -Raw (Join-Path $pack 'cases.json') | ConvertFrom-Json
foreach ($r in $rows) {
    $proof = Join-Path $pack "$($r.directory)/events.jsonl"
    $extra = @()
    if ($r.require_separate_reviewer) { $extra += '--separate-reviewer' }
    & $central scripts/verify_b_release_note.py verify $proof --public-key $public --run-id $r.run_id --file-name $r.filename --content $r.content --expect $r.observed @extra
    if ($LASTEXITCODE -ne 0) { throw "校验失败 $($r.run_id)" }
}
```

测试人员还可以在自己的实例上观察半小时。下面这项检查每 15 秒读取服务状态，验证数据库可写、框架 worker 已注册、写入队列可用和迁移版本正确。做演示时，同时安排申请人与评审从各自浏览器走一遍任务。采样记录与签名业务凭据分别保存在证据包的 `readiness.json` 和各运行目录。

```powershell
$clock = [Diagnostics.Stopwatch]::StartNew()
while ($true) {
    $r = Invoke-RestMethod http://127.0.0.1:8081/readyz
    if (-not $r.ready -or $r.mode -ne 'normal' -or $r.checks.PSObject.Properties.Value -contains $false) {
        throw '实时执行服务未就绪'
    }
    if ($clock.Elapsed.TotalMinutes -ge 30) { break }
    Start-Sleep -Seconds 15
}
```

## openJiuwen 在哪里发挥作用

官方 `ReActAgent` 获取 DeepSeek 本轮给出的工具调用，`LocalFunction` 把调用交给受控的 `write_file`。工具向中央服务提交真实意图，收到与参数绑定的许可后才写文件；随后将带有模型调用编号的结果交还给智能体。团队可以将这套“审批前比较参数、审批后核对同一文件和签名”的示例用于其他受控写入场景。这份材料随项目源码提供。[openJiuwen 原生接入](../../src/assurance_ledger/adapters/openjiuwen.py) · [执行前控制](../../src/assurance_ledger/adapters/tools.py) · [三框架既有覆盖记录](../../docs/handoff/B_DEMO_WORKERS.md)
