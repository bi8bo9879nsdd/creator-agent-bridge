# agent_bridge · 离线复现

从[答卷](../answer.md)中的三个工具契约出发，读取[合成快照](fixtures/fixtures.json)，生成[逐行核对单](report.md)和[异常日志](errors.log)。程序只写本地输出文件，不联网、不发送、不写业务库、不扣费。

## 运行

使用 Python 3.10 或更高版本，仅用标准库。实测为 Windows、CPython 3.12.10。无需安装包或设置环境变量。以下命令的工作目录是**仓库根目录**。

```sh
python -B -m unittest discover -s agent_bridge
python -B agent_bridge/agent_bridge.py
```

如果已进入 `agent_bridge/`，对应命令为 `python -B -m unittest -v` 和 `python -B agent_bridge.py`。`-B` 避免生成字节码缓存。默认从脚本所在目录定位输入，同时更新仓库根目录和 `agent_bridge/` 的两组同名产物，均为 UTF-8、LF 换行。试跑其他输入时用独立输出目录。

```sh
python -B agent_bridge/agent_bridge.py --fixtures agent_bridge/fixtures/fixtures.json --out-dir local-check
```

普通运行返回 0，部分行报错仍保留好行。无法读取或解析整个文件时写文件级错误并返回 2。整份 JSON 的结构已损坏时无法可靠恢复行边界，不能宣称其他行已处理。

## 输入和调用边界

| 顶层字段 | 数据形状与用途 |
| --- | --- |
| `creators` | 数组。每行有 `creatorId/name/platform/hasContact/followers/avgViews`，可有地区、语言、肤色和性别。数字为非负整数。 |
| `projects` | 以项目 ID 为键。`expired`、`contacts`、`existingInvites` 模拟服务端快照。仅 mock 能查地址，工具请求和结果不传邮箱。 |
| `threads` | 以线程 ID 为键。`deliverables` 按顺序列交付项，`currency` 给出三位币种代码。 |
| `requests` | 数组。每项含 `id/tool/params`。可选 `mockHttp` 仅用于本地故障注入，不能由工具参数控制。 |
| `inviteResults` | 已有投递回执数组，含 `rowId/projectId/creatorId/status` 和适用的 `reason`。与本次计划分开，不能据计划合成回执。 |

数组项可以是对象或独立编码的 JSON 字符串。第四条回执故意放入截断的单行 JSON，因而能在外层文件有效的前提下演示解析失败隔离。`X1` 的伪造邮箱是负例输入，其余联系方式来自虚构项目快照。所有地址都使用示例域名。

### 怎么读代码

1. `run(data, call_tool=None)` 先校验达人数据，再处理请求和既有回执。`validate_request` 在工具调用前拒绝未知工具和多余字段，含嵌套的写入字段。
2. 默认 `fixture_tool` 返回 `call_tool(tool_name, params)`。筛选仅返回 ID。计划只从服务端快照解析邮箱。草稿工具核对数量和币种，桥接层按用户给出的金额顺序组织文字。
3. `invite_decision` 只翻译受支持的状态和原因组合。`render` 依固定分类顺序输出，同类保留输入次序，文件不含时间戳。日志逐行记录对象标识和受控错误码，用制表符分隔。

接入时把受控 HTTPS 适配器作为 `run(data, call_tool=...)` 的第二个参数注入。它只接受白名单工具与已校验参数，在受信网关侧完成身份绑定和归属校验，返回第 2 题约定的最小字段，非成功状态转为 `HTTPError`。生产环境不应把联系人快照下发给 Agent，也不应允许客户端指定网关地址。此处没有实际连接远端。

### 影响结果的口径

- `hasContact` 必须是布尔真。`Global/all` 分别表示不限地区和语言，默认平台为 TikTok。范围含边界，粉丝量降序，同值保持原顺序。
- 输入 1–1000 行，先识别重复达人、过期、历史邀请和无效邮箱。地址去首尾空白并忽略大小写。同批中已有排队或发出记录的地址优先保留，别名不再计划。简单格式检查只用于 mock，不能证明邮箱可达。
- 只统计去重后可邀的有效地址。201 个时所有本可计划的行均提示拆批，不代选前 200 个。单条计划回包缺字段时保留相邻行；若整批数量不匹配，停止配对以防串行。
- `check_negotiation_items` 只比较两个列表的长度。对齐不证明价格合理、报价生效或订单已创建。

## 实测结果

以下记录来自 AI 编码助手在本地执行上述两条命令的一次输出，耗时随机器变化。6 条错误均由样本设计触发，用于检验防错路径。

```text
...........................
----------------------------------------------------------------------
Ran 27 tests in 0.253s

OK
report.md: 21 decisions | errors.log: 6 errors
```

报告原文节选（按文件内次序取四行）

```text
| R1/P6/C01 | 可推进 | inviteResults · queued · 仅已入队，送达未知 | 只读查询投递回执，勿重复提交。 |
| R3/P6/C02 | 可推进 | inviteResults · duplicate/duplicate_email | 本行去重，核对原行状态，勿补发。 |
| R5/P6/C05 | 可推进 | inviteResults · failed/drain_budget_exceeded · 需重试 | 由投递服务下轮重试原行，跟踪回执，勿新建邀请。 |
| R2/P6/C03 | 需补信息 | inviteResults · skipped/no_email | 请在平台补齐有效联系方式后重算。 |
```

`errors.log` 全文

```text
X1	forbidden_parameter
X2	http_429
X3	http_401
X4	http_403
X5	missing_field
inviteResults[4]	invalid_json
```

### 已核对的结果

- S1 按 `C03、C01、C02、C06` 输出。C04 粉丝更多但不能联系，C05 平台不同。S2 只命中名字含 Mina 的两人，同粉丝量时 C01 在前。
- B1 六行中，一行可交人工确认，一行同邮箱，一行同达人，一行缺有效邮箱，两行已有邀请。C03 的 `hasContact=true` 不能证明项目能解析到有效邮箱。B2 因项目过期跳过。
- D1 为 2 对 2，生成未提交草稿。D2 为 1 对 2，要求补齐。X1 在调用前拒绝。X2 的 429 读出 17 秒，X3 与 X4 分别引导重新认证和停止越权调用。
- 第四条回执解析失败后，R5 仍显示“需重试”。单测还向批量计划的中间行注入缺字段回包，验证另两行保留。
- 连续两次运行，逐字节比较四个产物。两轮一致，两处同名副本也一致。可在根目录用以下命令独立复核，第一条命令运行前先按开头步骤生成文件。

```sh
python -B -c "from pathlib import Path; from hashlib import sha256; print([(str(p), sha256(p.read_bytes()).hexdigest()) for p in map(Path, ['report.md','agent_bridge/report.md','errors.log','agent_bridge/errors.log'])])"
python -B agent_bridge/agent_bridge.py
python -B -c "from pathlib import Path; from hashlib import sha256; print([(str(p), sha256(p.read_bytes()).hexdigest()) for p in map(Path, ['report.md','agent_bridge/report.md','errors.log','agent_bridge/errors.log'])])"
```

本地测试覆盖契约拒绝、过滤排序、邀请边界、长度对齐、错误隔离、输出脱敏和可重复性。未实测真实鉴权、配额扣减、邮件投递、订单写入、Claude Code 或 n8n 在线联调。
