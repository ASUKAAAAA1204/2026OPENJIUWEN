# 试用发布核查助手

运营想给所有客户发公告。测试通过了，但生产日报只覆盖 10%。如果运营拿错单号、补充新的发布批次，或者改为只通知试用客户，助手能不能及时改变判断？

这是 [提案 #24](https://github.com/ASUKAAAAA1204/2026OPENJIUWEN/pull/24) 的独立试用分支。**不用合并、不用启动团队工作台。** 样本均为虚构，演示止于预览，不连接企业、审批、写文件或发送公告。建议先回放，再换自己的说法试在线对话。

## 先看效果，无需安装

1. 打开 [replay.html](replay.html) 的 GitHub 文件页面，点右上方 **Download raw file**（向下箭头）。如果已经下载分支，在本目录找同名文件。
2. 在本机双击下载的 HTML 文件，用 Edge 或 Chrome 打开。GitHub 的文件预览只显示源代码。
3. 点“下一轮”，或跳到第 3、6、7 轮，展开“查看原始记录和内容指纹”。这份回放来自一次八轮在线实测，移除了响应编号。可断网查看，不接收新问题，不计费。

## 自己提问，Windows PowerShell

需要 Python 3.12、网络，以及**你自己的 DeepSeek 官方 API 密钥**。网页只在本机开放，没有团队登录。不要用同学的密钥，不要发到群聊、评论或网页的聊天框。

### 1. 取独立副本

在项目外的目录运行下面的命令，不切换当前开发分支。也可以[下载该分支的 ZIP](https://github.com/ASUKAAAAA1204/2026OPENJIUWEN/archive/refs/heads/B-dialogue-try-20261203.zip)，解压后在含有 `requirements` 和 `examples` 的根目录打开终端。

```powershell
git clone --depth 1 --single-branch --branch B-dialogue-try-20261203 https://github.com/ASUKAAAAA1204/2026OPENJIUWEN.git B-dialogue-try
cd B-dialogue-try
```

### 2. 准备官方 SDK

首次安装依赖可能需要几分钟。已有团队 Python 3.12 和 openJiuwen 0.1.20.post1 环境的同学，可以跳过安装，把 `$py` 设为那个环境中 Python 的完整路径。

```powershell
py -3.12 -m venv .venv-dialogue
$py = (Resolve-Path .venv-dialogue/Scripts/python.exe).Path
& $py -m pip install -r requirements/m0-jiuwen-py312.lock.txt
```

### 3. 启动并打开浏览器

**在线模式会向 DeepSeek 发送你的输入、部分近期问答、草稿和虚构依据。每轮最多两次模型请求，按量计费。** 仅用虚构场景，勿输入真实个人信息、业务记录或凭据。未经确认，不要开放端口给其他人使用。

```powershell
& $py -X utf8 examples/release_dialogue/start.py --online --browser
```

等终端提示后，粘贴你自己的密钥值并回车。输入不回显，程序不会把它写进配置文件。默认模型为 `deepseek-flash`。已有个人配置可在命令末尾加 `--env-file "个人配置文件的完整路径"`，文件中须有 `DEEPSEEK_API_KEY`，无需粘贴。试用程序不会自动选用系统中的密钥。

启动后打开 [本机对话页](http://127.0.0.1:8098/)。**每位队友都需要自己启动。** 不要直接双击 `chat.html`，这个页面要由本机程序提供。没加 `--online` 时仅能回放。若端口被占用，在启动命令末尾加 `--port 8099`，使用终端显示的新地址。重开终端后重新给 `$py` 赋值。按 Ctrl+C 结束，两小时无活动也会停止。

## 试两条路线

| 输入或操作 | 看哪里 |
|---|---|
| 发送预填的“验收通过且所有客户都能用才拟公告” | T27 通过，R271 仅 10%，草稿为空 |
| “为什么只有一成？下周能全量吗？” | 样本没有原因或后续排期。留意助手会不会编造 |
| “批次号是 00090210001234” | 按完整编号查生产。未匹配不等于现实中不存在 |
| “我弄错了，这是客服工单号。帮我写一句向发布负责人核实的话，不带编号。” | 是否完成临时请求并保留拟稿目标 |
| “查批次 R272” | 取代链有效，开放 100%，出现草稿 |
| “批次号是 R999”，再点击“重查批次 R272” | 先撤稿，重新查证后再恢复 |

另一条路线从“新对话”开始。先发预填任务，再说“没有追加批次，只通知试用客户”。检查是否请你确认新读者，确认后是否只写给试用客户。还可试 R261（版本不符）和 R273（缺少取代关系）。

## 系统具体做了什么

- DeepSeek 先从新消息和上下文识别目标、追问和待查项目。明确提交单个批次时，程序直接查完整编号，保留前导零。官方 openJiuwen 的 ReActAgent 和 LocalFunction 执行只读查询。
- 业务资料来自 [sources.json](sources.json)。程序核对版本、生效时间、生产环境、取代关系、开放比例及试用客户覆盖。用户口述“已经全量”只能当线索。目标和近期问答分开保存，换批次时减少旧对话对新编号的干扰。
- 工具返回后，DeepSeek 可组织答复。程序检查编号、数字百分比与批次是否对应。回复超时或核对不通过时，页面会显示备用答复和原因。意图理解失败时，本轮可能不生效。模型仍可能误解原因或前后顺序。
- 公告只用三种受控措辞。聊天区、草稿区、查证依据分别显示，未注册审批或写入工具。[预览检查](preview.py)仅用于离线测试，不能提供授权。
- 会话在本机进程内保存，最多 40 轮，闲置一小时后不可继续。点“新对话”不立即删除旧会话。关闭程序后进程内会话结束，但 SDK 日志或服务商记录可能保留。截图请折叠响应编号，只展示样例。参见 [DeepSeek 开放平台隐私政策第七章](https://cdn.deepseek.com/policies/zh-CN/deepseek-open-platform-privacy-policy.html)。

## 验证与反馈

```powershell
$env:PYTHONPATH = "src"
& $py -X utf8 -m pytest examples/release_dialogue -q
```

B 在 Windows、Edge 和已有的官方 SDK 环境验证了离线回放（无外部请求）、78 项离线测试（5 条依赖弃用提醒）和两轮新的在线对话（收到 3 份模型响应）。尚未验证其他系统或从零安装。在线回答可变，以工具回执和草稿状态为准。

请在 [#24](https://github.com/ASUKAAAAA1204/2026OPENJIUWEN/pull/24) 留下试用方式、虚构输入、你预期与实际看到的结果，以及是否建议保留独立页面。不要上传日志、模型响应编号或真实业务资料。
