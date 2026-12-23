# §6 运行时视图

- arc42 第 6 节

> 说明：本仓库已落地的运行时链路包括 **PR/本地 CI 守卫与协作程序测试**、**通用规则清单产出** 与 **本机多项目监听轮询及唤醒链路**。

## 场景 1：PR 提交触发 CI 守卫与单元测试

### 正常路径

```mermaid
sequenceDiagram
  participant Dev as 开发者 / PR 推送
  participant CI as ci-required
  participant Runner as run_guards
  participant MGuard as check_rule_manifest
  participant LGuard as check_links
  participant Tests as scripts/ci/tests

  Dev->>CI: 推送分支更新 PR（异步事件触发）
  CI->>Runner: python scripts/ci/run_guards.py
  Runner->>Runner: 校验 AGENTS.md 行数与体积预算（≤ 100 行 / 8192 字节）
  Runner->>MGuard: 校验 rule/manifest.json 与 rule/ 目录
  MGuard-->>Runner: 逐文件 SHA-256 一致、无清单外文件（exit 0）
  Runner->>LGuard: 扫描 AGENTS.md / README.md / rule/ / architecture/ 相对链接与锚点
  LGuard-->>Runner: 全部相对链接与标题锚点可达（exit 0）
  Runner-->>CI: 全部守卫通过（exit 0）
  CI->>Tests: python -m unittest discover -s scripts/ci/tests -v
  Tests-->>CI: 守卫单元测试通过（exit 0）
  CI->>Tests: python -m unittest discover -s tools/collab/tests -v 与 node --test relay.test.mjs
  Tests-->>CI: 协作程序与转发插件测试通过（exit 0）
  CI-->>Dev: 报告 ci-required 成功
```

省略说明：本图省略 GitHub Actions 检出代码与配置 Python/Node.js 环境的公共步骤。

### 关键异常与失败路径

- **通用规则被修改但未更新 `rule/manifest.json`（或夹带清单外文件）：** `check_rule_manifest` 输出具体失配文件路径与原因并以非零退出码终止，`run_guards` 立即返回非零，`ci-required` 标红，阻断合并。
- **`Slot 11` 兼容入口写入多段规则正文或未指向 `rule/project/`：** `check_rule_manifest` 拒绝该文件并返回非零，阻断合并。
- **规则或架构文档出现失效相对链接：** `check_links` 列出所有断链并返回非零，`ci-required` 标红。
- **可观测位置：** GitHub Actions `ci-required` 作业日志及本地命令行标准输出/标准错误。

## 场景 2：产出与导出通用规则清单（I5）

### 正常路径

```mermaid
sequenceDiagram
  participant Maintainer as 维护者 / 同步工程师
  participant Gen as generate_rule_manifest
  participant Rules as rule-originals
  participant Manifest as rule-manifest

  Maintainer->>Gen: 运行脚本（原件模式 --origin-repo 或下游导出 --source-commit <40位小写SHA>）
  Gen->>Rules: 原件模式扫描工作树并标“本仓库原件”；下游模式先校验 40 位 SHA 再从该固定提交读取 rule/ 树
  Rules-->>Gen: 返回排序后的文件字节内容
  Gen->>Manifest: 计算 SHA-256 并以规范 JSON 写入目标清单路径
  Manifest-->>Maintainer: 输出覆盖文件数与校验摘要（exit 0）
```

省略说明：下游项目大副同步合并前使用本机 `gh` 核对 `rocatriver88/macs-oss` 原件清单的步骤由人工按规则执行，不在本脚本内。

### 关键异常与失败路径

- **下游导出模式传入非法 `source_commit`（非 40 位小写十六进制）：** `generate_rule_manifest` 直接报错退出（非零），不写出损坏清单。
- **可观测位置：** 命令行标准输出/标准错误及写出的 `rule/manifest.json`。

## 场景 3：本机多项目轮询、跨项目通知与存活检查（`tools/collab/`）

### 正常路径

```mermaid
sequenceDiagram
  title 本机多项目轮询与文件通知
  participant Cron as 本机定时任务
  participant Watch as collab-watch（watch.py）
  participant GH as GitHub API（gh CLI）
  participant Dir as 项目数据目录
  participant Waiter as 等待脚本 / macs-relay

  Cron->>Watch: 按外置 config.json 启动一轮（持 watch.lock）
  Watch->>GH: 逐项目只读拉取值班单与受管 Issue 评论
  GH-->>Watch: 返回本项目值班大副名册与事件快照
  Watch->>Dir: 按项目隔离更新 state.json / on-duty.txt 并写 notice-*.txt
  Waiter->>Dir: 读取 notice-*.txt 并送达对应大副或组长会话，移入 delivered/
  Watch->>GH: 仅在存在 escalate/*.md 时查重并写值班单升级评论
```

省略说明：本图只画文件投递。Windows Codex 队列路径见下节，独立漏办查询见[协作程序说明](../tools/collab/README.md)。

### 关键异常与失败路径

- **单项目配置错误或读取失败：** `watch.py` 跳过该项目并向 `watch.log` 写 `ERROR`，同轮其余项目正常投递，整轮结束后返回非零退出码。
- **外项目大副评论或项目无在岗大副：** `projects` 模式下按本项目值班单过滤大副身份；空岗时不推进 `first_mate.baseline`、撤销残留本地在岗标记并发去重升级提醒。
- **可观测位置：** `<W>/watch.log`、`<项目数据目录>/state.json` 及各收件目录 `sidecar.log` / `delivered/` / `failed/`。

### Windows Codex 核查与单次恢复

**代码已有但受门禁。** 在同一台 Windows 主机上，同一 [`collab-watch`](../tools/collab/watch.py) 为本项目启用目标组长和在岗大副通知，且双方实际都走 `codex_queue`，才适用下图。其他组合沿用原路径。


监听从本项目开放、未暂停的纳管单中核对派单归属、指针、版本和执行端。首派与到点分别计时，路线判定、响应依据和核查阈值见[现行行为说明](../tools/collab/README.md#windows-codex-组长首派和到点核查)。

| 事件 | 监听从何时计时 | 何时停止核查原事件 |
|---|---|---|
| 首派 | 首次同时满足适用条件并读齐当前有效的 `v1` 派单 | 目标组长已响应、本端最新有效绑定已确认本版，或已续派 |
| 到点 | 最新有效绑定确认本版且仍等到点，按带时区的约定时刻计时 | 组长或原绑定会话已响应本次约定，或已离开等待、取消、改期 |

```mermaid
sequenceDiagram
  title 原通知投递、大副独立核查与单次恢复
  box 本项目 GitHub 单据
    participant GH as 值班单与工作单
    participant R as 脱敏留证评论
  end
  participant Watch as collab-watch
  participant GQ as Codex 组长队列
  participant MQ as Codex 大副队列
  participant Mate as 在岗大副
  participant Lead as 原组长
  participant Work as 工程师或评审者

  Watch->>GH: 读取在岗表、派单、绑定和回应
  GH-->>Watch: 返回本轮快照
  Watch->>GQ: 投递原通知（异步）
  alt 确认入队
    GQ-->>Watch: 入队回执
  else 投递结果不明
    Watch->>Watch: 挂起该组长批次
  end
  Note over Watch,MQ: 大副路线独立判断，达到阈值仍未见本次响应
  Watch->>MQ: 投递核查提醒（异步）
  MQ-->>Watch: 入队回执
  MQ->>Mate: 呈现核查提醒（异步）
  Mate->>GH: 重读当前派单、绑定和在岗表
  GH-->>Mate: 返回最新记录
  Mate->>R: 按原事件查询既往尝试
  R-->>Mate: 返回可跨重启、交接核对的记录
  Mate->>Mate: 核实原通知待取、原组长未加载和授权
  alt 证据不足、条件不符或已有尝试
    Mate->>R: 记录停止原因或复核结果，不发提示
  else 条件齐备且尚未尝试
    Mate->>R: 写入本次脱敏尝试，按原事件读回
    R-->>Mate: 返回已保存的尝试记录
    Mate->>Mate: 重核原事件和恢复条件
    alt 读回相符且条件仍成立
      Mate->>Lead: 通过桌面工具发送恢复提示（异步）
      GQ->>Lead: 呈现原通知（异步）
      alt 首派
        Lead->>Work: 新建会话（异步）
        Work->>GH: 写入本版绑定
      else 到点
        Lead->>Work: 转发给原绑定会话（异步）
        Work->>Work: 接手本次约定
      end
      Mate->>R: 写入取件、动作次数和接手核实结果
    else 未能确认记录或条件失效
      Mate->>R: 记录停止原因，不发提示
    end
  end
```

省略说明：图中省略两次投递间的轮询和批次持久化。入队时间不改变核查起点。脱敏留证评论与派单、绑定共用本项目 GitHub 单据，重启或交接后仍从单据按原事件核对。[组长](../rule/endpoints.md#组长说明各项目各执行端的组长照做)只按原入口呈现的原通知处理一次。仅见恢复提示时不执行，原通知先到时也不因后到的提示再执行。

- **监听判定**　单据暂停、证据冲突或归属待核时，不据此触发核查。撤销、关单、摘标或改派时停查原派单。读取失败和空岗不计投递成功。同一事件已确认投递的提醒不因换班重发。见[核查和去重依据](../tools/collab/README.md#windows-codex-组长首派和到点核查)。
- **投递异常**　[监听程序](../tools/collab/watch.py)分别处理组长和大副路线。组长投递结果不明时，只有对应批次挂起（`HOLD`），挂起期间不重投。大副路线仍独立判断，符合条件时照常发核查提醒。提醒不能证明原通知已入队。大副无法核实原通知仍待取时，不发恢复提示，并在本项目 GitHub 单据记明原因。
- **恢复边界**　监听未见本单回写时，组长也可能已转发。提醒不授予权限。在岗大副核实原事件、原通知和负责人对本会话的授权。单据暂停、路线不符、原绑定已替换、已有对应响应、通知已取或已处理、证据不足时，停止并记原因。给原组长的恢复提示不带任务、授权或查单指令，大副不重投、不代派。旧单归属复核、授权和单次恢复条件见[大副规则](../rule/roles/first-mate.md#windows-codex-组长未响应时)。
- **可观测位置**　按[投递、取件与接手证据](08-1-data.md#windows-codex-通知证据)对照监听批次、桌面原通知和本项目记录。已记尝试后即使中断或结果未核实，也不补发。

### Codex 队列唤醒

**已落地并验证。** [监听程序](../tools/collab/watch.py)分别检查本机登记、走 `codex_queue` 的组长和在岗大副。任一方有原件超时仍留在队列，就为该会话立标记。另一方可以走其他路线。时间阈值和定时任务提示词见[协作程序说明 §5.3](../tools/collab/README.md#53-codex-队列唤醒)。

```mermaid
sequenceDiagram
  title Codex 原件超时、认领与唤醒
  participant Watch as collab-watch
  participant Q as Codex 会话队列
  participant Dir as 项目数据目录
  participant Task as macs-codex-watchdog-wake
  participant Target as 原组长或在岗大副会话

  Watch->>Q: 按登记会话只读查询
  Q-->>Watch: 待取条目标识和入队时间
  Watch->>Dir: 超时后记下批次、轮次并立标记
  Note over Dir,Task: 桌面定时任务调用本机 watch.py 认领
  Task->>Dir: 持锁核对本项目登记、标记和当前轮次
  Task->>Q: 复核原批仍有待取条目
  Q-->>Task: 返回待取条目元数据
  Task->>Dir: 持久记录认领，随后释放锁
  Task->>Target: 仅发“查单”（异步）
  par 记录发送结果
    Task->>Dir: 按认领编号写回，发送成功时清除匹配标记
  and 原会话自行取件
    Q->>Target: 呈现原通知（异步）
  end
```

省略说明：图中只画认领成功的一个目标，省略同轮续领和[写回暂存](08-1-data.md#codex-队列唤醒证据)。定时任务只向认领返回的会话发送提醒，不重投原件、不代办。登记不符、归属有冲突或原批已取完时不发，不转给接班人。

- **轮次与升级**　监听把首次立标记时已超时的原件归为一批。计算第二轮或升级的[等待间隔](../tools/collab/README.md#53-codex-队列唤醒)时，监听比较上一轮已记录的立标记、认领和尝试完成时间，从最晚的一项起算。原批未取完，间隔届满才立第二轮标记。第二轮后再满间隔仍未取完，监听为该批生成一次升级记录，查重后发往本项目值班单。部分取件、新消息和监听重启均不重置轮次。
- **发送异常**　每个目标每轮最多尝试一次。认领后即使工具不可用、发送失败、结果不明或任务中断，也计入该轮，不在同轮补发。首次认领和同轮续领遇锁忙的处理见[锁竞争](11-risks.md#codex-队列唤醒的锁竞争)。
- **应用关闭**　桌面定时任务停跑，监听仍推进轮次和升级，只保留最新标记。只有这一轮从未被认领时，才按立标记时间起算。应用恢复后，定时任务只认领复核后仍有效的标记。
- **并行检查**　[首派和到点核查](#windows-codex-核查与单次恢复)看工作单响应，由在岗大副核实后决定是否单次恢复。[Claude 存活检查](../tools/collab/README.md#52-存活检查定时任务读取-wake-neededtxt)使用独立的 `wake-needed.txt`。两者均保留，和队列唤醒互不替代。
- **可观测位置**　发送结果、原件出队和会话恢复分别核对，见[队列唤醒证据](08-1-data.md#codex-队列唤醒证据)。
