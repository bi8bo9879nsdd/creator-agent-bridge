# 达人合作核对单

按下一步分组。计划、入队、送达分别核对。邀请计划的行号从 1 开始。

## 可推进（9）

| 对象标识 | 分类 | 证据 | 建议下一步 |
| --- | --- | --- | --- |
| S1 | 可推进 | screen_creators · 命中 4 人 · C03、C01、C02、C06 | 核对候选人，再生成邀请计划。 |
| S2 | 可推进 | screen_creators · 命中 2 人 · C01、C02 | 核对候选人，再生成邀请计划。 |
| B1/P7/2/C02 | 可推进 | plan_invite_batch · duplicate/duplicate_email | 本行去重，核对原行状态，勿补发。 |
| B1/P7/3/C01 | 可推进 | plan_invite_batch · duplicate/duplicate_in_request | 本行去重，核对原行状态，勿补发。 |
| B1/P7/5/C06 | 可推进 | plan_invite_batch · duplicate/already_queued | 本行去重，核对原行状态，勿补发。 |
| B1/P7/6/C07 | 可推进 | plan_invite_batch · duplicate/already_sent | 本行去重，核对原行状态，勿补发。 |
| R1/P6/C01 | 可推进 | inviteResults · queued · 仅已入队，送达未知 | 只读查询投递回执，勿重复提交。 |
| R3/P6/C02 | 可推进 | inviteResults · duplicate/duplicate_email | 本行去重，核对原行状态，勿补发。 |
| R5/P6/C05 | 可推进 | inviteResults · failed/drain_budget_exceeded · 需重试 | 由投递服务下轮重试原行，跟踪回执，勿新建邀请。 |

## 需补信息（6）

| 对象标识 | 分类 | 证据 | 建议下一步 |
| --- | --- | --- | --- |
| B1/P7/4/C03 | 需补信息 | plan_invite_batch · skipped/no_email | 请在平台补齐有效联系方式后重算。 |
| B2/P8/1/C01 | 需补信息 | plan_invite_batch · skipped/project_expired | 请核对有效项目后重新规划。 |
| D2/T9 | 需补信息 | draft_negotiation · 议价项 1 / 交付项 2 | 按交付顺序逐项补齐或删减后再起草。 |
| X5 | 需补信息 | contract · missing_field | 核对输入或回执，修复后仅重查本条。 |
| R2/P6/C03 | 需补信息 | inviteResults · skipped/no_email | 请在平台补齐有效联系方式后重算。 |
| inviteResults[4] | 需补信息 | contract · invalid_json | 核对输入或回执，修复后仅重查本条。 |

## 需人确认（3）

| 对象标识 | 分类 | 证据 | 建议下一步 |
| --- | --- | --- | --- |
| B1/P7/1/C01 | 需人确认 | plan_invite_batch · planned/ready · 仅计划，未入队 | 请品牌方核对项目、名单和非空正文后，在平台确认。 |
| D1/T9 | 需人确认 | draft_negotiation · 议价项 2 / 交付项 2 | 草稿：按交付顺序拟出价 15000、5000（USD 最小货币单位）。请人工核价，未提交。 |
| X3 | 需人确认 | gateway · HTTP 401 | 请本人在平台重新认证，暂停自动重试。 |

## 越权拒绝（2）

| 对象标识 | 分类 | 证据 | 建议下一步 |
| --- | --- | --- | --- |
| X1 | 越权拒绝 | contract · 工具或参数不在白名单 | 移除越权字段，仅用授权对象标识生成计划或草稿。 |
| X4 | 越权拒绝 | gateway · HTTP 403 | 停止调用，请管理员核对品牌和资源归属。 |

## 成本受限（1）

| 对象标识 | 分类 | 证据 | 建议下一步 |
| --- | --- | --- | --- |
| X2 | 成本受限 | gateway · HTTP 429 · 等待 17 秒 | 调用方遵守 Retry-After 后有限重试，禁止绕过配额。 |
