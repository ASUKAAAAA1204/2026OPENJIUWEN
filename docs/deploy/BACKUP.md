# TemisGuard 每日备份与签名检查点

备份由 `scripts/backup_db.py` 在线复制已提交的 SQLite 数据（包括 WAL）；校验
副本而非另开一次读取源库。外置快照经路径与摘要校验后内联到副本，原库与事件链不变。
配置了检查点私钥时默认生成对整个副本签名的 `.manifest.json`。

## 1 准备密钥

```bash
python scripts/init_checkpoint_key.py --config configs/platform.toml
```

- 私钥 `data/keys/checkpoint-private.pem` 只留在受控主机或离线介质；
- 公钥 `data/keys/checkpoint-public.pem` 可随备份分发，用于独立校验；
- 已有私钥时脚本拒绝覆盖；轮换必须显式 `--rotate`，旧私钥先备份为 `.bak`；
- Windows 的 ACL 检查是 best-effort，POSIX 要求私钥权限 0600。

## 2 备份

```bash
# 自动用配置中的私钥签名
python scripts/backup_db.py --config configs/platform.toml

# 显式关闭检查点（不建议用于生产）
python scripts/backup_db.py --config configs/platform.toml --no-checkpoint

# 指定目标与显式私钥
python scripts/backup_db.py --config configs/platform.toml \
  --destination /secure/backups/platform-$(date +%Y%m%d).db \
  --checkpoint-key /secure/keys/checkpoint-private.pem
```

产物：

```text
data/backups/platform-<stamp>.db
data/backups/platform-<stamp>.db.manifest.json
```

备份与私钥分开存放；单独可信地保存公钥。仅当数据库文件与签名清单都已发布时，
才将其登记为可恢复的签名备份。数据库、清单和还原目标均不覆盖已有文件。
使用 `--source` 直接指定库且库含外置快照时，同时提供 `--snapshots-root`；
缺失或被篡改的快照会使备份失败，不发布不完整的副本。

## 3 校验与离线恢复

```bash
python scripts/restore_db.py --backup data/backups/platform-<stamp>.db \
  --public-key /trusted/checkpoint-public.pem \
  --destination /offline/restore/platform-<stamp>.db
```

- 退出码：0 PASS、1 FAIL；可使用 `--manifest` 指定单独交付的清单。
- 检查签名、整库摘要和长度、SQLite 完整性和外键、迁移版本、事件数和链头。
- 旧版 `.checkpoint.json` 是事件链检查点，不是完整数据库的签名恢复清单。
- 检测到目标库或残留 SQLite 边车即拒绝；上线切换需与还原操作分开进行。

## 4 定时调度

计划任务加 `--require-signed`，避免私钥未挂载时产生未签名备份并返回成功。

### 4.1 cron

```cron
17 3 * * * cd /srv/temisguard && .venv/bin/python scripts/backup_db.py \
  --config configs/platform.toml --require-signed >> /var/log/temisguard/backup.log 2>&1
```

### 4.2 systemd timer

`/etc/systemd/system/temisguard-backup.service`

```ini
[Unit]
Description=TemisGuard backup

[Service]
Type=oneshot
WorkingDirectory=/srv/temisguard
ExecStart=/srv/temisguard/.venv/bin/python scripts/backup_db.py --config configs/platform.toml --require-signed
```

`/etc/systemd/system/temisguard-backup.timer`

```ini
[Unit]
Description=Daily TemisGuard backup

[Timer]
OnCalendar=*-*-* 03:17:00
Persistent=true

[Install]
WantedBy=timers.target
```

### 4.3 Windows 任务计划

```powershell
schtasks /Create /TN "TemisGuard Backup" /SC DAILY /ST 03:17 /RU SYSTEM `
  /TR "E:\Dev_Project\2026OPENJIUWEN\.venv\Scripts\python.exe E:\Dev_Project\2026OPENJIUWEN\scripts\backup_db.py --config E:\Dev_Project\2026OPENJIUWEN\configs\platform.toml --require-signed"
```

### 4.4 Docker Compose

在宿主机定时任务中运行以下命令，备份写入 `temis-data` 持久卷。将数据副本与清单成对复制到
独立备份位置，并用独立保存的可信公钥执行第 3 节的验证。容器内缺少签名密钥会返回失败，
不留未签名产物。

```bash
docker compose exec -T app python scripts/backup_db.py \
  --config /app/configs/platform.docker.toml --require-signed
```

## 5 独立账本归档

整库备份用于恢复平台；账本证据包用于脱离平台验签。为同一次归档选择未使用的包路径和独立检查点路径。
按日调度时用 UTC 时间戳命名，检查点放在与证据包分开控制且不覆盖的目录，私钥不随副本复制。
外置快照路径取平台配置中的 `storage.snapshots`。

```bash
stamp=$(date -u +%Y%m%dT%H%M%SZ)
python -m assurance_ledger.ledger.cli export \
  --database /srv/temisguard/data/platform.db \
  --snapshots-root /srv/temisguard/data/snapshots \
  --destination "/secure/evidence/ledger-$stamp" \
  --private-key /secure/keys/checkpoint-private.pem \
  --checkpoint-out "/independent/checkpoints/ledger-$stamp.json"
python -m assurance_ledger.ledger.cli verify \
  --bundle "/secure/evidence/ledger-$stamp" \
  --public-key /trusted/checkpoint-public.pem \
  --trusted-checkpoint "/independent/checkpoints/ledger-$stamp.json"
```

记录包与锚点的配对、验签退出码、事件数和链头。仅独立校验通过的输出登记为当日归档。

## 6 恢复演练

每次演练记录备份与签名清单、退出码、事件数、链头和恢复耗时。按第 3 节恢复到
离线空路径，再用该副本启动临时平台，检查 `/healthz`、`/readyz` 和代表性历史运行。
演练不覆盖原库，也不依赖源库的快照目录。
