# openJiuwen 0.1.20.post1 兼容性补丁

v2.7 的正式依赖是官方 `0.1.20.post1`。本目录提供独立版本 `0.1.20.post1+temis.1`，供团队在单独的工作区评审和复验。两个版本都使用真实 SDK。每次运行记录实际安装的版本。

| 文件 | 用途 |
| --- | --- |
| `sdk.patch` | 在官方源码上迁移两个 Pydantic 配置类，以受支持的字段保留枚举元数据，移除三个 SQLAlchemy 已弃用的混入装饰器，并为产物设置独立版本号 |
| `build.py` | 从 PyPI 获取官方源码，核对 SHA-256，应用补丁并调用标准打包工具。传入 `--source 本地源码包路径` 可离线构建 |
| `platform.patch` | 在独立检出中显式登记这个候选构建，让采集器、适配器、中央服务和验证器使用同一版本检查。worker 与报告都保留安装包的完整版本号 |
| `verify_sdk.py` | 检查冻结和额外字段限制、两种类型的枚举约束是否保留在导出的 JSON Schema，以及三张 ORM 表的主键和真实 SQLite 读写 |

### 可核对的制品

官方源码包 SHA-256 为 `ba98af23a858fc3d17e27e4420f0e158e65a5eed121810d312739a608e957ad4`。官方 wheel 为 `d71eea5d27ba361923b67a1f36ed71c3963a00afeafd0425cd8463899b1339a7`。本次用 Windows、Python 3.12.14 和下面列出的构建工具独立构建两次，候选 wheel 均为 `4aa8767437f9dd5e8a0b91a8f9307e2dc1c17885f30ec1f33a270528c0b24117`。对比两个安装包的 `openjiuwen/` 目录，3,076 个文件路径一致，其中四个 Python 文件的内容有差异。运行时依赖及上游许可随制品保留。[官方发行页](https://pypi.org/project/openjiuwen/0.1.20.post1/)

Ubuntu 24.04、Python 3.12.3 用相同源码和补丁构建的 wheel 为 `96f07a1a05200d33fe8fa38c11ed9c3c472c5a5dbfde7dfd9e87dcd407352b72`。两个平台生成的包包含相同文件。四个 Python 文件和 METADATA 存在换行符差别，这也会改变 RECORD 中的文件摘要。[双平台实测记录](../../../docs/reviews/baseline/b-sdk-warnings-20261129.json)

### 在独立检出复验

从包含此目录的提交运行以下命令。新建工作区用于评审候选版本的登记逻辑。

```console
git worktree add --detach ../temis-jiuwen-check HEAD
cd ../temis-jiuwen-check
git apply --check requirements/patches/openjiuwen-0.1.20.post1/platform.patch
git apply requirements/patches/openjiuwen-0.1.20.post1/platform.patch
```

使用 Git 和 Python 3.12，在新建的虚拟环境中运行。Windows 的完整依赖锁包含 Windows 专用包。

```powershell
py -3.12 -m venv .venv-compat
$py = ".\.venv-compat\Scripts\python.exe"
$patchDir = "requirements/patches/openjiuwen-0.1.20.post1"
$env:PYTHONPATH = (Resolve-Path src).Path
$env:PYTHONUTF8 = "1"
& $py -m pip install setuptools==84.2.1 wheel==0.48.0
& $py "$patchDir/build.py" --out outputs/compat-wheels
& $py -m pip install -r requirements/m0-jiuwen-py312.lock.txt -r requirements/m1-ledger-py312.lock.txt outputs/compat-wheels/openjiuwen-0.1.20.post1+temis.1-py3-none-any.whl
& $py -m pip check
& $py -m pytest -q -W error -rs
& $py -m pytest -q -W error "$patchDir/verify_sdk.py"
```

Linux 使用同一 SDK 版本约束，安装核心依赖及 SDK 在 Linux 上实际依赖的发行包。下面的命令适用于已安装系统 pip 的 Ubuntu 24.04，包括没有预装 ensurepip 的 WSL。在 Linux 文件系统中建工作区和虚拟环境，以便真实验证符号链接与进程资源限制。

```bash
python3.12 -m venv --without-pip .venv-compat
python3.12 -m pip --python .venv-compat/bin/python install pip
source .venv-compat/bin/activate
patch_dir=requirements/patches/openjiuwen-0.1.20.post1
export PYTHONPATH="$PWD/src" PYTHONUTF8=1
python -m pip install setuptools==84.2.1 wheel==0.48.0
python "$patch_dir/build.py" --out outputs/compat-wheels
python -m pip install -c requirements/m0-jiuwen-py312.lock.txt -r requirements/m1-ledger-py312.lock.txt httpx2 opentelemetry-sdk outputs/compat-wheels/openjiuwen-0.1.20.post1+temis.1-py3-none-any.whl
python -m pip check
python -m pytest -q -W error -rs
python -m pytest -q -W error "$patch_dir/verify_sdk.py"
```

正式环境继续按原锁文件安装时，官方 SDK 会报告 13 次弃用提醒。候选结果用于团队决定是否采用私有构建，正式版本的证据单独记录。
