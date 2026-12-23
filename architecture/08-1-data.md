# §8.1 数据与证据

- arc42 第 8.1 节

## 存储清单

MACS 不自建数据库、消息队列或云存储。仓库和本机运行目录保存文件，协作记录由 GitHub 托管。[首派和到点核查](../tools/collab/README.md#windows-codex-组长首派和到点核查)以单据响应为据。[队列唤醒](../tools/collab/README.md#53-codex-队列唤醒)由[监听程序](../tools/collab/watch.py)按登记会话只读查询客户端队列中的条目标识和入队时间，不读消息正文，不直接写库。

| 存储载体 | 存什么 | 归属角色 | 出处 |
|---|---|---|---|
| Git 仓库文件树（`rule/`） | 通用规则原件与项目层文档 | 规则维护者与各接入项目 | [`rule/README.md`](../rule/README.md) |
| 清单文件（`rule/manifest.json`） | 通用规则原件来源标识与逐文件 SHA-256 哈希表 | 清单产出脚本与一致性守卫 | [`rule/manifest.json`](../rule/manifest.json) |
| GitHub Issue / PR 评论区 | 派单指针、派单、绑定、评审报告与审批原话。本项目 Issue 评论还承载恢复尝试和核实结果 | 大副、组长、工程师、评审者、负责人 | [单子和记录](../rule/common.md#单子和记录) |
| 本机运行目录（顶层 `<W>` 及项目数据目录 `<P>`，仓库外） | 外置 `config.json`、进程锁 `watch.lock`、主日志 `watch.log`、暂存回执，按项目隔离的 `state.json`、`on-duty.txt`、唤醒标记、`notice-*.txt` 与 `escalate/*.md` | 本机监听程序、Codex 唤醒定时任务、等待脚本与 `macs-relay` | [`tools/collab/README.md`](../tools/collab/README.md) |
| Codex 会话队列（外部） | 按目标会话区分的通知批次，例如给组长的首派、到点和大副回复，给在岗大副的核查提醒 | Codex 桌面客户端 | [投递实现](../tools/collab/watch.py) |

## 状态文件与清单表

| 文件/数据载体 | 谁写 | 谁读 | 一条记录代表什么 | 保留期 / 依据 |
|---|---|---|---|---|
| `rule/manifest.json` | `generate_rule_manifest.py` | `check_rule_manifest.py`、下游大副人工核对 | `files` 中每个键代表一个受控通用规则文件的相对路径与规范化字节的 SHA-256 | 随 Git 仓库提交历史长期保留，定义见 [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py) |
| `<P>/state.json` | `collab-watch`，定时任务经 `watch.py` 认领和写回 | 监听与定时任务 | [各路线的基线、待发批次、最近投递和存活检查状态](../tools/collab/README.md#windows-codex-组长首派和到点核查)。事件观测与已确认提醒分开保存。各目标的 `codex_wake` 记录原批、轮次、认领、结果和升级状态 | 本机持久保存，不入仓。清批时可保留最近未回报的认领编号，见[队列唤醒](../tools/collab/README.md#53-codex-队列唤醒) |
| `<P>/codex-wake-<session_id>.json` | 监听 | 定时任务经 `watch.py` 复核 | 本项目该会话当前轮的标记，不能单凭文件确定收件人 | 新轮替换旧轮，写回 `sent` 或清批时删除匹配标记，见[标记生命周期](../tools/collab/README.md#53-codex-队列唤醒) |
| `<W>/.codex-result-<attempt_id>.json` | 定时任务写回遇锁忙时经 `watch.py` 暂存 | 监听或定时任务持锁后读取 | 一次认领的结果和原完成时间 | 按编号匹配合入后删除，见[写回实现](../tools/collab/watch.py) |
| `<P>/escalate/*.md` | 监听 | 监听的升级投递流程 | 待发往本项目值班单的一条升级评论 | 发布成功或查重确认已存在后删除，见[升级实现](../tools/collab/watch.py) |
| `<W>/watch.log` | 监听与定时任务调用的 `watch.py` | 有权排查本机通知的人员 | 以项目、路线和批次关联入队回执或挂起原因，以认领编号关联发送结果 | 本机轮转，见[监听实现](../tools/collab/watch.py) |
| `queue_1.sqlite` 的 `queued_items` | Codex 客户端 | 客户端，监听和定时任务经 `watch.py` 只读核对 | 下列两类会话队列中的一条待取原件 | 客户端管理，MACS 不设保留期，见[队列检查](../tools/collab/README.md#53-codex-队列唤醒) |
| Codex 组长队列 | `collab-watch` 经桌面 CLI 投递 | 目标组长会话 | 发给该组长的通知批次，含首派、到点、续派升版、大副回复和点名等 | 客户端管理，MACS 不设保留期，见[投递实现](../tools/collab/watch.py) |
| Codex 大副队列 | `collab-watch` 经桌面 CLI 投递 | 投递时在岗的大副会话 | 包含核查提醒的通知批次 | 客户端管理，MACS 不设保留期，见[投递实现](../tools/collab/watch.py) |
| `<P>/first-mate/on-duty.txt` | `watch.py` | `first-mate-wait.*`、漏办检查定时任务、监听与 Codex 唤醒定时任务 | 当前生效在岗大副会话 ID（第 1 行）与执行端（第 2 行），项目空岗时自动删除 | 每轮原子同步，不入 Git 仓库，见 [`tools/collab/README.md`](../tools/collab/README.md) |

## 数据血缘图

```mermaid
flowchart LR
  subgraph Legend["图例"]
    L1["实线：确定性读取/计算"]
    L2["虚线：下游同步消费"]
  end

  OriginRules["通用规则原件<br/>rule/（不含 rule/project/）"]
  Gen["generate_rule_manifest<br/>Python CLI"]
  Manifest["rule/manifest.json<br/>SHA-256 清单"]
  Guard["check_rule_manifest<br/>离线守卫"]
  CIStatus["ci-required 检查结果<br/>GitHub Actions"]
  Downstream["下游项目同步副本与校验<br/>各项目仓库"]

  OriginRules -- "读取文件字节" --> Gen
  Gen -- "写出哈希映射" --> Manifest
  OriginRules -- "校验对象" --> Guard
  Manifest -- "校验输入" --> Guard
  Guard -- "输出通过/失败" --> CIStatus
  Manifest -. "随副本同步 + 大副核对原件" .-> Downstream
```

省略说明：本机运行目录的 `state.json`、`on-duty.txt` 与通知文件血缘见 [`06-runtime.md`](06-runtime.md#场景-3本机多项目轮询跨项目通知与存活检查toolscollab) 及 [`tools/collab/README.md`](../tools/collab/README.md)。

## Windows Codex 通知证据

[运行路径](06-runtime.md#windows-codex-核查与单次恢复)中的两条队列各有自己的收件人和回执。排查原组长是否取件时，追溯的是组长的原通知。大副收到核查提醒，不能证明原通知已入队或仍待取。

```mermaid
---
title: Windows Codex 原通知与核查提醒的证据流
---
flowchart TB
  subgraph Key["图例"]
    K1["实线表示读取或写入"]
    K2["虚线表示异步或按次核对"]
  end
  subgraph Project["本项目 GitHub 单据"]
    GH["值班单与工作单<br/>在岗表、派单、绑定和回应"]
    R["脱敏留证评论<br/>尝试与核实结果"]
  end
  W["collab-watch<br/>Python 轮询与投递"]
  S["state.json<br/>本项目观测与投递状态"]
  L["watch.log<br/>本机批次日志"]
  GQ["Codex 组长队列<br/>桌面原通知"]
  MQ["Codex 大副队列<br/>桌面核查提醒"]
  G["原组长<br/>Codex 会话"]
  M["在岗大副<br/>Codex 会话"]

  GH -- "本轮快照" --> W
  S -- "上轮基线与已报记录" --> W
  W -- "观测、批次与确认" --> S
  W -- "入队或挂起" --> L
  W -. "原通知批次" .-> GQ
  W -. "核查提醒批次" .-> MQ
  GQ -. "原通知呈现" .-> G
  MQ -. "核查提醒呈现" .-> M
  GH -. "最新单据与接手记录" .-> M
  G -. "原件呈现与处理证据" .-> M
  M -- "调用前写入尝试" --> R
  R -- "按原事件读回并复核" --> M
  M -- "留存结果或停止原因" --> R
```

省略说明：图中只画证据流，原组长到大副的虚线表示大副核对已有记录，不要求组长另发回执。省略客户端内部存储、文件路线和独立漏办查询。

| 核对环节 | 谁能看到什么 | 证据边界 |
|---|---|---|
| 投递 | [监听程序](../tools/collab/watch.py)从桌面 CLI 取得入队回执，在日志和项目状态中关联批次 | `QUEUED` 仅证实该批次入队。最近投递可被后续批次覆盖，不能只看最后一条回执推断原事件 |
| 取件 | 原组长看到原入口呈现的通知。在岗大副在授权范围内按原回执核对待取状态和原会话中出现的批次 | 仅有桌面工具返回值不能证明取件。单上没有回复也不能证明仍待取 |
| 接手 | 组长的建会话或转发记录与[执行会话的绑定和处理记录](../rule/roles/first-mate.md#windows-codex-组长未响应时)相互印证 | 首派核对新建与绑定，到点核对转发给原会话及该会话实际处理的轮次。后续点名单独计 |
| 留证 | 在岗大副按[大副规则](../rule/roles/first-mate.md#windows-codex-组长未响应时)在本项目 GitHub 单据写入脱敏尝试，读回核对后再行动，按原事件记录取件、动作次数和结果 | 首派和到点核查中的单次恢复由在岗大副执行。尝试写入即占用本次机会。重启或交接后从本项目单据读回，调用前中断、超时或未证实接手均标为未核实，不补发 |


## Codex 队列唤醒证据

核对唤醒时，用入队回执定位原件。投递批次和唤醒批次分开记录，一批超时原件可来自多次投递。按项目、目标、唤醒批次和轮次找到认领，再按认领编号追到结果。

```mermaid
---
title: 从待取原件到 Codex 唤醒结果
---
flowchart TB
  Q["Codex 队列 · SQLite<br/>待取原件"]
  W["collab-watch · Python<br/>判断超时与升级"]
  F["项目标记 · JSON<br/>当前轮次"]
  S["state.json<br/>批次、认领与结果"]
  T["macs-codex-watchdog-wake<br/>桌面任务调用本机 Python"]
  R["顶层暂存回执 · JSON<br/>认领编号与结果"]
  L["watch.log<br/>本机事件日志"]
  C["Codex 原会话<br/>组长或在岗大副"]
  Q -- "待取条目标识和入队时间" --> W
  W -- "本批原件和轮次" --> S
  W -- "超时标记" --> F
  W -- "立标记与清批" --> L
  F -- "候选目标和轮次" --> T
  S <-- "读取批次，写入认领和结果" --> T
  Q -- "仍待取的条目" --> T
  T -. "写回锁忙" .-> R
  R -. "持锁匹配后合入" .-> S
  T -- "认领编号与发送结果" --> L
  T -. "查单" .-> C
  Q -. "原件" .-> C
  Key["图例<br/>实线为读写<br/>虚线为异步或按条件执行"]
```

省略说明：同一客户端库中的两类收件会话按同一路径分别核对。图中省略本机配置、在岗文件与升级投递，见[监听实现](../tools/collab/watch.py)和[协作程序说明 §5.3](../tools/collab/README.md#53-codex-队列唤醒)。

| 核对环节 | 日志与证据边界 |
|---|---|
| 入队与超时 | `CODEX_RESUME_FAILED` 表示恢复警告，仍须退出码为零且有有效回执才确认入队。带批次、轮次的 `WAKE_FLAG` 表示已立标记 |
| 认领与写回 | `CODEX_WAKE_CLAIM` 表示已占用本轮尝试。`CODEX_WAKE_RESULT_DEFERRED` 只表示暂存，合入后 `CODEX_WAKE_RESULT` 带 `CODEX_WAKE_APPLIED` |
| 取件 | `CODEX_WAKE_RESULT` 里的 `sent` 只证明提醒发送成功。`WAKE_OK` 也可能由登记变化引起。原件出队与会话恢复要另核 |
| 异常与升级 | `CODEX_WAKE_REJECTED` 核对登记、标记或回执，`CODEX_WAKE_FAILED` 核对队列、文件或锁。`ESCALATE` 表示生成升级记录，`ESCALATE_POSTED` 表示已发或查重确认已存在 |

## 脱敏边界与项目数据专项

- **脱敏边界：** 仓库内文档、脚本、测试、清单及 Issue/PR 评论一律不得包含凭据、Token 或未脱敏敏感数据，出处：[`rule/common.md`](../rule/common.md#通用红线完成标准与协作约定)。
- **其他项目数据专项：** 不适用（本仓库仅维护多 Agent 协作规则、文档与离线守卫脚本，无业务数据链路）。
