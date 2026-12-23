# 执行端能力与各软件开工说明

本文件登记各执行端的能力与限制、执行端分工建议、评审用的模型、组长通用说明以及各软件在 Windows / macOS 上的组长与工程师开工说明。所有接入项目共用本文件（随通用规则同步到各项目仓库）；**每个项目具体启用哪些执行端、以及本项目在各端上的组长会话 ID，登记在各项目自己的值班单（空位 8 / 空位 10）。**

> **本机路径与名称提示：** 下文中的 `<本机安装目录>`、`<项目收件目录>`、`<转发插件名>`、`<存活检查任务名>` **一律以本机 `config.json` 与实际已装的插件/定时任务名为准**（全新安装的默认值为 Windows `%USERPROFILE%\MACS`、macOS `~/.local/share/macs`、插件 `macs-relay`、Claude 存活检查定时任务 `macs-watchdog-wake`；尚未做改名迁移的既有安装继续沿用本机配置里的实际路径和名称）。

## 执行端能力名册

| 编号 | 电脑/系统 | 软件 | 建会话 | 叫醒 | 备注与限制 |
|---|---|---|---|---|---|
| `example-win-antigravity` | example-win / Windows | Antigravity | 组长用 `agentapi new-conversation` | 组长用 `agentapi send-message`；通知经转发插件送进组长会话 | 支持自动建会话与叫醒 |
| `example-win-codex` | example-win / Windows | Codex | 组长用 `create_thread`（建在本项目下） | 组长用会话内发消息工具；通知由监听程序用 `codex queue` 直投 | 正常支持自动建会话与叫醒。通知叫醒的轮次偶尔没有 `create_thread`，此时无法自动建会话，见 [Codex 组长开工说明（Windows）](#codex-组长开工说明windows)。后台新建会话实测接不通内置浏览器，见 [Codex 组长开工说明](#codex-组长开工说明windows)。 |
| `example-win-claude` | example-win / Windows | Claude 桌面应用 | 组长用会话内建会话工具；被通知叫醒的轮次里改留启动卡片，负责人点一下 | 组长用会话间发消息；通知由组长会话里的 `claude-wait.ps1` 取 | 工程师会话需负责人点组长留的启动卡片 |
| `example-win-deepseek` | example-win / Windows | DeepSeek | 组长用 `schedule_create`（`target=new_once`） | 组长用 `schedule_edit` 改建会话时那个定时任务；通知由 `deepseek-wait.ps1` 取 | 双会话结构：存活检查会话建并守护组长会话 |
| `example-win-qoder` | example-win / Windows | Qoder（国际版） | 组长用 `create_chat_session`（`model=qmodel_latest`） | 组长用 `send_message_to_chat_session`；通知由 `qoder-wait.ps1` 取 | 支持自动建会话与叫醒 |
| `example-win-qodercn` | example-win / Windows | QoderCN | 组长用 `create_chat_session`（`model=qmodel_latest`） | 组长用 `send_message_to_chat_session`；通知由 `qodercn-wait.ps1` 取 | 支持自动建会话与叫醒 |
| `example-win-cursor` | example-win / Windows | Cursor | 没有组长；负责人为每张单开一个会话 | 叫不醒；工程师等待时每 15 分钟只查本单 | 无组长 |
| `example-mac-antigravity` | example-mac / macOS | Antigravity | 组长用 `agentapi new-conversation` | 组长用 `agentapi send-message`；通知经转发插件送进组长会话 | 支持自动建会话与叫醒 |
| `example-mac-codex` | example-mac / macOS | Codex | 组长用会话内建会话工具（建在本项目下） | 组长用会话内发消息工具；通知由监听程序用 `codex queue` 直投 | 支持自动建会话与叫醒 |
| `example-mac-claude` | example-mac / macOS | Claude 桌面应用 | 组长用会话内建会话工具；被通知叫醒的轮次里改留启动卡片，负责人点一下 | 组长用会话间发消息；通知由组长会话里的 `claude-wait.sh` 取 | 工程师会话需负责人点组长留的启动卡片 |
| `example-mac-deepseek` | example-mac / macOS | DeepSeek | 组长用 `schedule_create`（`target=new_once`） | 组长用 `schedule_edit` 改建会话时那个定时任务；通知由 `deepseek-wait.sh` 取 | `rrule` 用 UTC；双会话结构 |
| `example-mac-qoder` | example-mac / macOS | Qoder（国际版） | 组长用 `create_chat_session`（`model=qmodel_latest`，显式传本仓库 `workspaceId`） | 组长用 `send_message_to_chat_session`；通知由 `qoder-wait.sh` 取 | 支持自动建会话与叫醒；建会话须显式传 `workspaceId` |
| `example-mac-qodercn` | example-mac / macOS | QoderCN | 组长用 `create_chat_session`（`model=qmodel_latest`，显式传本仓库 `workspaceId`） | 组长用 `send_message_to_chat_session`；通知由 `qodercn-wait.sh` 取 | 支持自动建会话与叫醒；建会话须显式传 `workspaceId` |
| `example-mac-cursor` | example-mac / macOS | Cursor | 没有组长；负责人为每张单开一个会话 | 叫不醒；工程师等待时每 15 分钟只查本单 | 无组长 |

## 执行端分工

是派单时的默认做法，不是硬性规则：

- **Antigravity、Codex：** 大部分开发单、运维单和评审。它们的组长被叫醒后能自己建会话，全程不用负责人。
- **Claude：** 大副（管理流程），加上要负责人深度参与、负责人必须在场的工程师单（复杂需求的澄清和概要设计）。进入开发以后，用交接说明（`rule/templates/handover.md`）交给 Antigravity 或 Codex。
- **例外：** Antigravity、Codex 都忙或额度用完时，可以临时派给 Claude，派单里写一句原因。

## 评审用的模型

以下都是**优先**，不是必须；做不到时在派单里写原因。派给谁的原则见 `rule/roles/first-mate.md`“评审怎么组织”：

- 先跨厂商；
- 在 Antigravity、Codex 里挑。Claude 只在负责人在场、能点启动卡片时派；一般不派给其他执行端；
- 优先和被审改动同一台电脑。

| 软件 | 可选模型 | 推理强度 | 概要设计评审 | 其他评审 |
|---|---|---|---|---|
| Antigravity | Neon、Carbon | High | Carbon | Neon |
| Codex | Sol、Astra | Ultra | Astra | Sol |
| Claude | Opus、Fable | High | Fable | Opus |

派 Codex 评审时，大副在派单里写明模型和推理强度。未指定模型或建会话工具不支持指定时，写“应用默认”和原因。传参见下文“Codex 组长开工说明（Windows）”和“Mac 上的 Antigravity 与 Codex”，顺位按[评审怎么组织](roles/first-mate.md#评审怎么组织)判定。

## 接入说明

新执行端接入的做法见 `rule/roles/first-mate.md`“新执行端接入”。本项目负责人先确认启用的执行端及允许接收本项目材料的软件服务商（空位 10）。由该执行端的使用者在本项目文件夹下手动开设普通组长会话，组长在本项目值班单登记。Claude 启动卡片、DeepSeek 存活检查会话和无组长的 Cursor 按下文对应说明办理。

同事电脑的具体执行端编号和组长会话只登记在启用它的项目值班单。名册已有的软件沿用对应软件和系统的说明，无需改通用原件。未列出的新软件按上述流程接入，将实测的软件能力补入本文件的通用原件。

## 组长说明（各项目各执行端的组长照做）

组长的规则在 `rule/roles/dispatcher.md`，这里只写具体做法。组长不实现任务；派单和这些记录都不是授权。

1. **什么时候动：** 只在收到本机监听程序的通知、存活检查叫醒、负责人在本会话说“查单”时动。不设巡检 GitHub 的定时。没事可做就结束，不写评论。
2. **通知：** 监听程序按本机定时配置（如每 3 分钟或 5 分钟一轮）只看带本项目纳管标签（空位 8）的单，每单一行，带项目短名（多项目配置下）、派单版本、工程师会话 ID 和状态。例行情况照通知直接做，不读 GitHub；通知标了异常或信息对不上时才只读 GitHub。
3. **新单建会话：** 建桌面可见的会话，名字 `#<编号> 工程师`（评审任务写 `#<编号> 评审者`），首条提示只用下面的模板。建完在该单写一条评论：第一行 ``组长｜<软件>｜`<本会话 ID>` ``，第二行 `【组长 · #<编号> 已建工程师会话】`，正文写执行端编号与新会话 ID。已有这条评论仍无绑定时不重复建，写 `【唤醒异常】`。一张单一个会话，同一张单的后续派单版本叫醒同一会话。
   > 你是执行端 `<执行端编号>` 的工程师，接手 `<owner>/<repo>` `#<编号>`（带本项目纳管标签，按 `rule/` 执行）。先 `git fetch origin`，在基于 `origin/main` 的独立分支或 worktree 里工作，不要动别人的工作目录。依次读：根目录 `AGENTS.md`、`rule/common.md`、`rule/project/README.md`、`rule/roles/engineer.md`、Issue 正文、当前派单评论，以及派单“要读的规则”一行写明的内容；机读记录格式见 `rule/project/README.md`（空位 8）登记的协作程序文档。派单写明这是评审任务时，你的角色是评审者，角色文件读 `rule/roles/reviewer.md`，全程只读。先读回自己的会话 ID，写绑定评论（`confirmed_version` 为派单版本，状态“进行中”），再开工。每条评论第一行 ``工程师｜<软件>｜`<本会话 ID>` ``（评审任务写 `评审者`），第二行 `【工程师 · #<编号> …】`。任何时候停下，先把绑定改成“等大副”“等负责人”“等到点”或“已交付”，不能停在“进行中”。
4. **叫醒工程师：** 通知说派单版本变了、到点了、本项目大副有新回复、卡住提醒时，给该单的工程师会话发消息，写清为什么叫醒。
5. **点名指示：** 只认本项目值班单上第二行以 `【大副 · 致 <本执行端编号>` 开头的指示，照做并在本项目值班单回一行。代看进展只在点名时做，只读。
6. **评论：** 只写“已建工程师会话”、`【唤醒异常】` 和点名回执三种。某一轮没处理完通知就要结束时，在会话里写明哪张单没处理；工具都用不了时写 `【唤醒异常】`。
7. **不做：** 实现任务；给工程师设定时；照办没点名给自己的指示；往别的执行端或别的项目的会话发消息；改 Issue 正文、摘标签；处理不带本项目纳管标签的单。

| 软件 | 通知怎么送到组长 | 建会话 | 叫醒工程师 | 工程师模型 |
|---|---|---|---|---|
| Antigravity | 转发插件把通知文件送进组长会话 | `agentapi new-conversation` | `agentapi send-message` | `--model=gemini-4-neon-high` |
| Qoder、QoderCN | 组长会话里的等待程序 `qoder-wait.*` / `qodercn-wait.*` 取通知文件 | `create_chat_session` | `send_message_to_chat_session` | `model=qmodel_latest` |
| Codex | 监听程序用 `codex queue` 直接投进组长会话（本机配置里登记组长会话 ID） | `create_thread`，建在本项目下 | 会话内发消息工具 | 应用默认 |
| Claude | 组长会话里的等待程序 `claude-wait.*` 取通知文件 | 会话内建会话工具；被通知叫醒的轮次里应用不让直接建，改留启动卡片，负责人点一下 | 会话间发消息工具 | 跟组长会话的模型 |
| DeepSeek | 组长会话里的等待作业 `deepseek-wait.*` 取通知文件 | `schedule_create`，`target=new_once` | `schedule_edit` 改建会话时那个定时任务的 `rrule` 和 `prompt` | 应用默认 |
| Cursor | 没有组长，监听程序不送通知 | 负责人为每张单开一个会话 | 叫不醒；工程师等待时每 15 分钟只查本单 | 负责人开会话时选 |

## Antigravity 组长开工说明（Windows）

通用做法见上面的“组长说明”，这里只写 Antigravity 不一样的地方。

- **怎么开：** 该执行端的使用者在本项目文件夹下新开一个桌面可见会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’和‘Antigravity 组长开工说明’照做。”
- **开工（只做一次）：** 不设任何定时，不巡检 GitHub；读回本会话 ID，在本项目值班单写上岗登记（第一行 ``组长｜Antigravity｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号和会话 ID），结束本轮；等本机 `config.json` 与转发插件配置配好后开始收通知。
- **每次被叫醒：** 通知由本机转发插件（`<转发插件名>`，以本机实际为准，新装默认 `macs-relay`）送进本会话。建工程师会话用 `agentapi new-conversation`，`--model=gemini-4-neon-high`，会话名 `#<编号> 工程师`；建之前先只读看一眼这张单的标题，以 `[Task] 评审任务` 开头的，模型按派单写的来；派单没写按上面“评审用的模型”表（概要设计评审 `--model=gemini-4-carbon-high`，其他评审 `--model=gemini-4-neon-high`），会话名 `#<编号> 评审者`，首条提示里的“工程师”换成“评审者”。叫醒工程师用 `agentapi send-message`。

## Qoder、QoderCN 组长开工说明（Windows）

通用做法见上面的“组长说明”，这里只写 Qoder、QoderCN 不一样的地方。`<软件>` 是 Qoder 或 QoderCN。

- **怎么开：** 该执行端的使用者在本项目文件夹下新开一个会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’和‘Qoder、QoderCN 组长开工说明’照做。”
- **收件目录与等待命令：** 以本机 `config.json` 中本项目的收件目录为准（`<项目收件目录>\qoder` 或 `<项目收件目录>\qodercn`），用 Bash 工具 `run_in_background=true` 运行：
  `pwsh -NoProfile -File "<本机安装目录>\qoder-wait.ps1" -DataDir "<项目收件目录>"`（QoderCN 换 `qodercn-wait.ps1`；沿用根目录的老项目可按本机既有参数运行）。
- **开工（只做一次）：**
  1. 不设任何巡检 GitHub 的定时。
  2. 起等待程序（已在跑就不要再起，不要自己移动或删除 `notice-*.txt`）。
  3. 建存活检查：`qoder_cron` 新建一条每 10 分钟一次的定时，名字“组长存活检查（`<项目短名>`）”，独立输出模式（不在本会话里跑），能选模型就选最便宜的。提示写：“只读 `<项目收件目录>\qoder(cn)\wake-needed.txt`，不读 GitHub。没有内容就结束。有内容：用 `send_message_to_chat_session` 给组长会话 `<本会话 ID>` 发一句‘【组长存活检查】<标记第一行>。请确认等待程序在跑，不在就重起，再处理积压的通知。’，发送成功后删除这个标记文件，结束。”独立输出模式的会话发不出消息时，改成本会话里每 30 分钟一次、只看标记和等待程序，并在本项目值班单写明原因。
  4. 在本项目值班单写上岗登记：第一行 ``组长｜<软件>｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号、会话 ID、等待程序和存活检查定时 id。
- **每次被叫醒：** 照“组长说明”第 2–6 步。建工程师会话用 `create_chat_session`，`model` 必传 `qmodel_latest`，会话名 `#<编号> 工程师`（评审任务写 `#<编号> 评审者`）；叫醒用 `send_message_to_chat_session`。处理完确认等待程序在跑，不在就重起。
- **停用或换组长：** 删掉存活检查定时，结束等待程序，删除收件目录下的 `waiter-started.txt`，否则监听程序会一直报掉线。

## Codex 组长开工说明（Windows）

通用做法见上面的“组长说明”，这里只写 Codex 不一样的地方。

- **怎么开：** 该执行端的使用者在 Codex 桌面应用里、本项目下新开一个会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’和‘Codex 组长开工说明’照做。”
- **开工（只做一次）：**
  1. 不设任何定时。
  2. 读回本会话 ID，在本项目值班单写上岗登记：第一行 ``组长｜Codex｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号和会话 ID。然后结束本轮。
  3. 等本机监听配置里本项目的 `codex` 路线配上你的会话 ID；在那之前收不到通知，这是正常的。
- **每次被叫醒：** 通知由监听程序用 `codex queue` 直接投进本会话。照“组长说明”第 2–6 步。建工程师会话用 `create_thread`，建在本项目下，名字 `#<编号> 工程师`。“已建工程师会话”评论的第三行写 `执行端：<本执行端编号>`，监听程序靠前三行里的执行端编号认出这是你的记录。只需叫醒已有会话时，照常用会话内发消息工具，不报这类异常。本轮需要新建工程师或评审者会话，但没有 `create_thread` 时，按以下步骤处理。
  - 组长不要改用命令行建会话（桌面上看不到）。在本单写 `【唤醒异常】`，注明“本轮没有 create_thread”，并在会话窗口提示负责人重启 Codex 桌面应用后，在组长会话说“查单”。
  - 大副收到这类异常时，在本单回复“暂不改派”，请负责人重启 Codex 桌面应用后在组长会话说“查单”，派单版本不变。
- **新建评审会话：** 新单通知缺少任务类型或评审模型，按“组长说明”第 2 步的“信息对不上”处理，只读核对本单正文指针和当前派单。选模的前提是本项目负责人已确认启用该 Codex 执行端，且建会话工具支持选模。
  - 按表选模时，只有当前派单的模型和推理强度都与上文“评审用的模型”表中 Codex 对应评审类别（概要设计评审或其他评审）完全一致，才用 `create_thread` 传 `model` 和 `thinking`。这仅算负责人对本次新建评审会话选模的明确指定，不扩大其他权限，不改变“派单不是授权”。
  - 派单指定的模型与该类别表列模型不同时，只有本项目负责人原话明确覆盖该模型才可传，推理强度仍须与表中一致。
  - 未指定模型、工具不支持选模或不满足上述传参条件时，省略选模参数，用应用默认，在“已建工程师会话”评论里写一句原因。
- 无人值守时先确认浏览器可用，无法接通时按阻塞流程上报。
  - 大副给这类单优先选用已有无人值守接通实测记录的执行端。需负责人确认执行端的单仍按[谁批什么](roles/first-mate.md#谁批什么)办理。中途改派先请负责人确认，见[共同的规矩](common.md#共同的规矩)。
  - 能改用外部浏览器的，工程师按[共同的规矩](common.md#共同的规矩)先在 Issue 写明原因再使用。只有任务确实需要无人值守使用本会话的内置浏览器，按现行规则尝试后仍拿不到时，才按[阻塞上报](templates/blocker-report.md)在本单写明尝试时间和结果，绑定改为“等大副”，不自行请人点开会话。
  - Windows 上 [Claude](https://code.claude.com/docs/en/desktop) 和 [Antigravity](https://antigravity.google/docs/browser/) 新会话无人值守时能否接通内置浏览器均为未知（未实测）。

## Claude 组长开工说明（Windows）

通用做法见上面的“组长说明”，这里只写 Claude 不一样的地方。

- **怎么开：** 大副留一张启动卡片，本项目负责人点一下开出组长会话；或者该执行端的使用者在 Claude 桌面应用里、本项目下新开一个会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’和‘Claude 组长开工说明’照做。”
- **开工（只做一次）：**
  1. 不设任何定时。调 `gh` 一律用 Bash 工具。
  2. 读回本会话 ID（`local_` 开头）。
  3. 起等待程序：用后台任务运行 `pwsh -NoProfile -File "<本机安装目录>\claude-wait.ps1" -DataDir "<项目收件目录>" -SessionId <本会话 ID>`（命令里写固定路径与会话 ID，不用变量；沿用根目录的老安装以本机实际路径为准）。脚本会把会话 ID 登记到 `claude\session.txt`，本机的存活检查靠它找到你；以后每次重起都带上 `-DataDir` 与 `-SessionId`。它不用模型，看到监听程序写的通知文件就打印内容并退出，退出时本会话被叫醒。**它每次结束都是通知：读输出、处理、再用后台任务重新运行，一次都不能漏。**输出“已有等待进程”时不用处理，也不要再起。
  4. 在本项目值班单写上岗登记：第一行 ``组长｜Claude｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号和会话 ID。
  5. 等本机监听配置打开本项目的 `claude` 路线。
- **每次被叫醒：** 照“组长说明”第 2–6 步，不一样的有三处：
  - **新单：** 被等待程序叫醒的轮次里，应用不允许直接建会话。改留启动卡片（提议方式；独立 worktree、基于 `main`；标题 `#<编号> 工程师`；首条提示用“组长说明”第 3 步的模板），同一张单只留一张。留好后在该单写评论，第二行 `【组长 · #<编号> 已留启动卡片】`，并在会话窗口提示负责人去点。负责人在本会话说“查单”的那一轮可以直接建，建完照常写“已建工程师会话”。
  - **叫醒工程师：** 用会话间发消息工具。
  - **处理完重起等待程序：** 每次通知处理完，立即用后台任务重新运行 `pwsh -NoProfile -File "<本机安装目录>\claude-wait.ps1" -DataDir "<项目收件目录>" -SessionId <本会话 ID>`，一次都不能漏。
- **存活检查：** 本机 Claude 定时任务（`<存活检查任务名>`，每台电脑共用一个，以本机实际为准，新装默认 `macs-watchdog-wake`）每 10 分钟读一次各项目标记；等待程序掉了它会给你发消息，收到后重起等待程序并处理积压的通知。
- **停用或换组长：** 结束等待程序，删除 `<项目收件目录>\claude\` 下的 `session.txt` 和 `owner.txt`，在本项目值班单写一行，大副把路线停用。

## DeepSeek 组长开工说明（Windows）

通用做法见上面的“组长说明”，这里只写 DeepSeek 不一样的地方。收件目录以本机 `config.json` 中本项目的 `<项目收件目录>\deepseek\` 为准。

DeepSeek 用两个会话：人开的会话外面叫不醒，所以人开的那个只当“组长存活检查”，组长由它用定时任务建出来，这样存活检查能叫醒组长、换掉组长。

- **怎么开：** 本项目负责人本人在 DeepSeek 里新开本项目会话，**权限选完全访问**（等待脚本要写工作区外的目录），说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长存活检查，读本仓库 `rule/endpoints.md` 的‘DeepSeek 组长开工说明’照做。”负责人亲自开这个会话并指示照本说明做，才授权它用 `schedule_create`、`schedule_edit` 建和改本说明列出的定时；别的定时不建。
- **硬规矩：** 换下或停用组长时，绝不删除工程师的定时任务（删了工程师就再也叫不醒）。同一时刻只有一个等待作业。

### 存活检查会话（负责人开的那个），只做一次

1. **建组长：** `schedule_create`，`target=new_once`，标题“组长（`<项目短名>`）”，`rrule` 为 `DTSTART;TZID=Asia/Singapore:<一分钟后>` 换行 `RRULE:FREQ=DAILY;COUNT=1`，提示用下面的【组长首条提示】，填好仓库、执行端编号与本会话 ID。
2. **记下组长：** 在 `<项目收件目录>\deepseek\` 写 `lead.txt`，第一行组长会话 ID（拿不到先写“未知”，组长报到后自己补），第二行它的定时任务 id。
3. **给自己设定时：** `schedule_create`，`target=this_session`，标题“组长存活检查（`<项目短名>`）”，`rrule` 为 `DTSTART;TZID=Asia/Singapore:<现在>` 换行 `RRULE:FREQ=MINUTELY;INTERVAL=15`，提示用下面的【存活检查提示】。
4. **登记：** 在本项目值班单写一条，第一行 ``组长｜DeepSeek｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 存活检查会话登记】`，写执行端编号、组长的定时任务 id、本会话存活检查定时的 id。

这个会话不起等待作业，不建工程师会话，平时不读 GitHub。

【存活检查提示】

```text
【组长存活检查】读 <项目收件目录>\deepseek\ 下的 wake-needed.txt、lead.txt（第一行组长会话 ID，第二行它的定时任务 id）、wake-sent.txt。不读 GitHub。
- 没有 wake-needed.txt：只回“正常”，结束。
- 有 wake-needed.txt、没有 wake-sent.txt：用 schedule_edit 改 lead.txt 第二行那个定时任务，只改 rrule（一分钟后、FREQ=DAILY;COUNT=1）和 prompt（“【组长存活检查】<标记第一行>。确认等待作业在跑，不在就起；处理积压通知；处理完删除 wake-needed.txt 和 wake-sent.txt。”），不传 target。然后写 wake-sent.txt（现在时间和标记第一行），结束。
- 有 wake-needed.txt、也有 wake-sent.txt（上一轮叫过，到这一轮仍没反应），或 schedule_edit 返回 schedule_not_found：做【换组长】。
【换组长】① 用 schedule_edit 给旧组长的定时任务发 prompt“【停用】你已被换下：job_kill 你的等待作业后结束。不要删除任何工程师的定时任务，不写 GitHub。”（失败就跳过）；② 照第一次的做法用 schedule_create target=new_once 建新的组长会话，提示同【组长首条提示】；③ 更新 lead.txt，删除 wake-sent.txt；④ 在 <owner>/<repo> #<值班单号> 写一行：第一行“组长｜DeepSeek｜`<本会话 ID>`”，第二行“【组长 · #<值班单号> 已换组长】”，写新旧会话 ID 和定时任务 id。
```

【组长首条提示】

```text
你是 <owner>/<repo> 执行端 `<执行端编号>` 的组长，由“组长存活检查”会话 `<存活检查会话 ID>` 建。读本仓库 `rule/endpoints.md` 的“组长说明”和“DeepSeek 组长开工说明”里“组长”那一段，照做。你不设任何定时，也不删、不改别人的定时；存活检查由会话 `<存活检查会话 ID>` 负责。
```

### 组长（存活检查建出来的那个）

- **开工（只做一次）：**
  1. 起等待作业：先 `job_list`，没有才用 `pwsh` 工具、`run_in_background=true` 运行 `& "<本机安装目录>\deepseek-wait.ps1" -DataDir "<项目收件目录>"`。不要用 `job_output` 的 `wait:true` 等它，也不要在一轮结束前 `job_kill` 它。输出“已有等待进程…这不是通知”时不用处理，直接结束本轮。
  2. 把本会话 ID 和自己的定时任务 id 写进 `<项目收件目录>\deepseek\lead.txt`（两行）。
  3. 在本项目值班单写上岗登记：第一行 ``组长｜DeepSeek｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号、会话 ID、自己的定时任务 id、等待作业 id。
- **每次被叫醒：** 照“组长说明”第 2–6 步，不一样的有这几处：
  - **新单：** `schedule_create`，`target=new_once`，标题 `#<编号> 工程师`（评审任务写 `#<编号> 评审者`），`rrule` 为 `DTSTART;TZID=Asia/Singapore:<一分钟后>` 换行 `RRULE:FREQ=DAILY;COUNT=1`，提示用“组长说明”第 3 步的模板，末尾加一句“不要给自己设任何定时，组长会叫醒你。”。“已建工程师会话”评论里写新会话 ID 和**定时任务 id**。
  - **叫醒工程师：** 从该单“已建工程师会话”评论取出定时任务 id，用 `schedule_edit` 只改 `rrule`（一分钟后、`COUNT=1`）和 `prompt`（写清为什么叫醒），不传 `target`。取不到 id 或返回 `schedule_not_found`：写 `【唤醒异常】`，不另建。
  - **被存活检查叫醒：** 确认等待作业在跑（不在就起），处理积压的通知，然后删除收件目录下的 `wake-needed.txt` 和 `wake-sent.txt`。
  - **收到【停用】：** `job_kill` 等待作业后结束。
  - **处理完：** `job_list` 确认没有等待作业后重新起一个。
- **整个停用 DeepSeek 时：** 删掉存活检查定时，结束等待作业，删除收件目录下的 `waiter-started.txt` 和 `lead.txt`，否则监听程序会一直报掉线。

## Cursor 开工说明（没有组长，负责人为每张单开会话）

Cursor 的会话外面叫不醒，也不能由别的会话建，所以不设组长。

- **怎么开：** 大副派单后，负责人在 Cursor 里、本项目下为这张单新开一个会话，说：“你是执行端 `<执行端编号>` 的工程师，接手 `<owner>/<repo>` `#<编号>`，读本仓库 `rule/endpoints.md`‘组长说明’第 3 步的首条提示模板，照它做。”
- **等待时自己查本单：** 每次停下等待（绑定“等大副”“等到点”“已交付”），每 15 分钟只查这一张单：派单版本和自己的 `confirmed_version` 不同、到了自己写的 `next_wake_at`、或绑定最后更新之后有第二行以 `【大副` 开头的新评论，就继续做；否则结束这次检查。本单关闭后取消这个定时。不查别的单。

## Mac 上的组长开工说明

通用做法见上面的“组长说明”及对应软件 Windows 说明，这里只写 macOS 上不一样的地方。Mac 上的程序目录、收件目录、转发插件名与存活检查定时任务名**以本机 `config.json` 与实际已装名称为准**（全新安装默认 `<本机安装目录>` 为 `~/.local/share/macs`、转发插件 `macs-relay`、Claude 存活检查定时任务 `macs-watchdog-wake`）。

### Mac 上的 Antigravity 与 Codex

- **怎么开：** 该执行端的使用者在本项目文件夹下新开桌面可见会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’和‘Mac 上的组长开工说明’照做。”
- **开工（只做一次）：** 不设任何定时，也不巡检 GitHub；读回本会话 ID，在本项目值班单写上岗登记：第一行 ``组长｜<Antigravity 或 Codex>｜`<本会话 ID>` ``，第二行 `【组长 · #<值班单号> 上岗登记】`，正文写执行端编号和会话 ID；然后结束本轮，等待本机 `config.json`（Antigravity 含转发插件配置）配好并启用路线。
- **每次被叫醒：** 照“组长说明”第 2–6 步。Antigravity 建会话与叫醒做法同 Windows；Codex 建会话用会话内建会话工具、建在本项目下，“已建工程师会话”评论第三行写 `执行端：<本执行端编号>`，没有建会话工具时写 `【唤醒异常】`。
- **Codex 评审选模：** Mac 端的选模参数未核实，照 Windows 的“新建评审会话”办理。

### Mac 上的 Qoder、QoderCN

照“Qoder、QoderCN 组长开工说明”做，只有这几处不一样：

- **怎么开：** 该执行端的使用者在 Mac 的 Qoder（或 QoderCN）里、本项目下新开一个会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’‘Qoder、QoderCN 组长开工说明’和‘Mac 上的组长开工说明’照做。”
- **起等待程序命令：** Bash 工具 `run_in_background=true` 运行 `bash "<本机安装目录>/qoder-wait.sh" "<项目收件目录>"`（QoderCN 换 `qodercn-wait.sh`）。
- 存活检查定时读 `<项目收件目录>/qoder(cn)/wake-needed.txt`；停用时删 `<项目收件目录>/qoder(cn)/waiter-started.txt`。
- 建工程师会话时必须显式传本仓库的 `workspaceId`，否则会建到组长会话当前项目下。

### Mac 上的 DeepSeek

照“DeepSeek 组长开工说明”做（两个会话：存活检查 + 组长），只有这几处不一样：

- **怎么开：** 本项目负责人本人在 Mac 的 DeepSeek 里新开本项目会话，**权限选完全访问**，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长存活检查，读本仓库 `rule/endpoints.md` 的‘DeepSeek 组长开工说明’和‘Mac 上的组长开工说明’照做。”
- 组长起等待作业：先 `job_list`，没有才用 `bash` 工具、`run_in_background=true` 运行 `bash "<本机安装目录>/deepseek-wait.sh" "<项目收件目录>"`。
- `rrule` 里的时间写 UTC：`DTSTART:<UTC 时间，如 20261129T093000Z>`，不写 `TZID`。
- 整个停用时删 `<项目收件目录>/deepseek/` 下的 `waiter-started.txt` 和 `lead.txt`。

### Mac 上的 Claude

照“Claude 组长开工说明”做，只有这几处不一样：

- **怎么开：** 该执行端的使用者在 Mac 的 Claude 桌面应用里、本项目下新开一个会话，说：“你是 `<owner>/<repo>` 执行端 `<执行端编号>` 的组长，读本仓库 `rule/endpoints.md` 的‘组长说明’‘Claude 组长开工说明’和‘Mac 上的组长开工说明’照做。”
- **开工第 2、3 步与常态重启：** 读回本会话 ID（`local_` 开头），用后台任务运行 `bash "<本机安装目录>/claude-wait.sh" "<项目收件目录>" --session-id <本会话 ID>`（脚本自动将本会话 ID 写入 `<项目收件目录>/claude/session.txt`，无需手工写入）。它每次结束都是通知：读输出、处理、再用后台任务重新运行同一命令（带上 `<项目收件目录>` 与 `--session-id <本会话 ID>`），一次都不能漏。
- **存活检查：** 每台 Mac 的 Claude 桌面应用共用一个存活检查定时任务（`<存活检查任务名>`，每 10 分钟，以本机实际为准，新装默认 `macs-watchdog-wake`）。若该任务尚未安装或未覆盖本项目收件目录，**按本项目获批的安装或迁移范围处理**（未获授权时停下上报大副/负责人，不得自行假定拥有创建定时任务的授权）。

### Mac 上的 Cursor

没有组长，照“Cursor 开工说明”，大副派单后由负责人为那张单开会话。
