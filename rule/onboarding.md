# 新项目接入清单

新项目接入多 Agent 协作系统（MACS）时，按本清单依次完成全部步骤即可接入，**不需要修改协作系统的程序代码**。

## 接入原则

1. **工作单留在各项目自己的仓库：** 需求单、子需求单、Bug 单、任务单、PR、Milestone、项目值班单与看板均建在本项目仓库，不集中到协作系统仓库。
2. **项目独立可用：** 每个项目仓库自带一份同步来的通用规则副本（`rule/` + `rule/manifest.json`）与自己的项目层（根目录 `AGENTS.md` + `rule/project/`），拿掉其他项目仍可独立运转。
3. **各用本人的 GitHub 账号：** 同事可以接入自己账号下的私有仓库，由他担任该项目负责人。从公开仓库读取原件，监听只接入自己的私有项目。不新增跨仓库令牌或机器人账号。同步通用规则副本的 PR 合并前，同步方大副用本机 `gh` 读取 `rocatriver88/macs-oss` 在副本清单 `source_commit` 所指提交的 `rule/manifest.json`，核对一次两份清单的文件路径和 SHA-256，在 PR 上记下提交号和结果，再用不联网的 CI 一致性检查把关。

## 接入步骤

### 第 1 步：负责人确认材料去向与仓库准备（负责人本人做）

1. **确认私有材料可提供的软件服务商：** 逐一确认本项目私有代码、文档和评审材料允许提供给哪些软件的服务商（记入本项目 `rule/project/README.md` 空位 10）。未确认前，本项目不自动具备外部评审授权。
2. **确认仓库与保护设置：** 本项目负责人在自己的私有仓库确认已建立 `main` 分支，并亲自设置分支保护与 CI 必需检查（`ci-required`）。

### 第 2 步：同步通用规则副本并搭建一致性检查

1. 从 `rocatriver88/macs-oss` `main` 的确定提交复制通用规则原件（`rule/` 下除 `rule/project/` 外全部文件），并用 `rocatriver88/macs-oss` 中的 `scripts/ci/generate_rule_manifest.py --source-commit <40位SHA>` 产出 `rule/manifest.json` 随副本一起放入本项目仓库。
2. 在本项目 CI（`ci-required`）接入不联网的一致性检查守卫（校验 `rule/manifest.json`、禁止通用目录夹带清单外文件、核对 `Slot 11` 兼容入口）与相对链接检查。

### 第 3 步：填写本项目项目层（对照 `rule/project-slots.md`）

按 `rule/project-slots.md` 的 `Slot 1`–`Slot 11` 逐项填写以下 5 个文件（遵守 `rule/project-slots.md` 的两条限制：**项目条款只能填在已登记空位内，空位外不得写；若项目层与通用层说法不一致，一律以通用层为准**）：

1. 根目录 `AGENTS.md`（参考下方骨架，控制在 100 行 / 8 KB 以内）；
2. `rule/project/README.md`（逐项填明 `Slot 1`–`Slot 4`、`Slot 6`（如需）、`Slot 8`–`Slot 11`，**必须明确声明“有生产环境”还是“无生产环境”**）；
3. `rule/project/prod-env.md`（无生产环境的项目写“无生产环境，不适用”；有生产环境的项目填环境、已批准身份、固定入口与生产只读常设授权生效状态）；
4. `rule/project/sensitive.md`（填写本项目新增敏感项 `P1`、`P2`… 及可否搭车；无加项写“无额外项目加项，执行通用敏感项 `G1–G5`”）；
5. `rule/project/decisions.md`（填写本项目仍在生效的负责人决策；无则写“暂无”）。

### 第 4 步：在本项目仓库建立值班单

在本项目仓库开一张常设 Issue（挂 `常设` 标签），作为本项目的值班单，正文按下方“值班单模板”填写（**正文只由本项目在岗大副或负责人修改**）：

- 填写 `## 当前在岗大副`；
- 按本项目 `Slot 9` 决定是否填写 `## 备用大副`（可 0 位，即不设或留空表；设多位时写明顺位、执行端、独立大副会话 ID 与投递方式）；
- 在 `## 执行端名册` 列出本项目要启用的执行端。新组长的会话 ID 待第 6 步上岗后补入，软件能力与开工说明链接到本仓库同步的 `rule/endpoints.md`。

### 第 5 步：在本机监听配置中登记本项目

仅对私有项目，在参与本项目监听的每台电脑上，将本项目加入本机 `config.json` 的 `projects` 列表：

- 填写本项目短名、`repository`、`duty_issue`、`managed_label` 及本项目独立的收件与状态子目录（例如 `<安装目录>/<项目短名>/`）。`routes` 只配置本人本机的执行端，`endpoint` 使用本项目值班单上与其他电脑区分的编号。新路线先设 `enabled: false`，等第 6 步组长上岗；
- 仅在本项目在岗大副所在的电脑启用 `first_mate.enabled`，其余电脑显式设为 `false`。跨电脑交接或交回时，按[备用大副与主动交接](roles/first-mate.md#备用大副与主动交接)切换开关并手工叫醒接班会话。在岗电脑核对本项目大副漏办检查定时任务（运行间隔按[大副规则](roles/first-mate.md#叫醒)核对，指向本项目短名与收件目录），各机按启用路线核对存活检查唤醒任务覆盖本项目的收件目录；
- 本机使用 Antigravity 转发插件（`antigravity_relay` 路线或 Antigravity 大副）时，在 `config.json` 新增或启停项目，或修改 `antigravity_relay` 路线、`first_mate.enabled`、`data_dir` 等插件会用到的配置后，须重启转发插件并确认生效（做法见 `rocatriver88/macs-oss` 的 `tools/collab/README.md` [Windows 步骤 3](https://github.com/rocatriver88/macs-oss/blob/main/tools/collab/README.md#步骤-3安装独立的-antigravity-通知转发插件macs-relay) 与 [Mac 步骤 3](https://github.com/rocatriver88/macs-oss/blob/main/tools/collab/README.md#步骤-3安装独立的-antigravity-通知转发插件macs-relay-1)）。

### 第 6 步：开大副会话与本项目组长会话

1. 负责人在本项目文件夹下打开本项目大副会话，完成上岗登记与等待程序启动；
2. 组长会话由谁开、哪些动作须负责人本人操作，见本仓库同步的 [`rule/endpoints.md` 接入说明](endpoints.md#接入说明)。组长按对应软件的说明登记上岗，并按需启动等待程序。
3. 大副将组长登记的会话 ID 补入本项目值班单名册。各执行端使用者在本人电脑上配置路线：`codex_queue`、`antigravity_relay` 要先将该组长 ID 填入 `session_id`。随后启用本机已登记的路线，前台试跑监听程序，确认退出码为 `0`、无配置报错且不影响其他已接入项目。本机使用 Antigravity 转发插件（`antigravity_relay` 路线或 Antigravity 大副）时，在 `config.json` 填入 `antigravity_relay` 路线的 `session_id`、启用或改动该路线后，同样须重启转发插件并确认生效（做法见 `rocatriver88/macs-oss` 的 `tools/collab/README.md` [Windows 步骤 3](https://github.com/rocatriver88/macs-oss/blob/main/tools/collab/README.md#步骤-3安装独立的-antigravity-通知转发插件macs-relay) 与 [Mac 步骤 3](https://github.com/rocatriver88/macs-oss/blob/main/tools/collab/README.md#步骤-3安装独立的-antigravity-通知转发插件macs-relay-1)）。

### 第 7 步：跑通第一张测试单

在本项目仓库开一张小测试单（挂本项目纳管标签），从大副派单、监听唤醒组长、组长在本项目文件夹下建工程师会话、工程师读通用层与本项目项目层并提交 PR、CI 通过、评审到关单完整走通一遍：

- 确认工程师会话落在目标项目文件夹，读到的是通用层与本项目项目层，未读到其他项目的规则；
- 无生产环境的项目确认合并后直接进检查和关单，未触发部署或生产验收任务；
- 确认接入全过程未修改协作系统程序代码。

---

## 根目录 `AGENTS.md` 骨架

```markdown
# AGENTS.md

## 项目背景
- <一到三句项目定位与背景>

## 产品硬约束
- <本项目领域硬约束；无则写明协作或兼容性硬约束>

## 通用红线、完成标准与协作约定
- 见 [`rule/common.md`](rule/common.md#通用红线完成标准与协作约定)（受 `rule/manifest.json` 覆盖的权威条款）。
- <如有本项目特有的生产操作补充红线，列于此处；无则删除本行>

## 规则在哪
- 规则只在根目录 `AGENTS.md` 和 `rule/`（通用规则副本见 `rule/`，本项目项目层见 [`rule/project/README.md`](rule/project/README.md)）。
- 每个会话必读四样：`rule/common.md`、`rule/project/README.md`、自己角色那一份（`rule/roles/`）和派单写明的流程段、模板和决策。碰生产的另读 `rule/project/prod-env.md`（无生产项目不适用），碰敏感清单的另读 `rule/sensitive.md` 与 `rule/project/sensitive.md`。大副全读。
- [规则目录索引](rule/README.md)。本项目值班单见 `<值班单链接或待建>`；执行端能力与各软件开工说明见 [`rule/endpoints.md`](rule/endpoints.md)；协作程序与机读格式见 `rule/project/README.md` 空位 8。

## 常用命令
- <本项目单元测试、仓库守卫与常用验证命令>
```

---

## 项目值班单模板

```markdown
> 本 Issue 是本项目在岗大副、备用大副与本项目在用执行端/组长会话的唯一来源，规则见 `rule/roles/first-mate.md`“值班和名册”。**正文只由本项目在岗大副修改**（负责人不受限）；其他会话只写评论或修改自己的评论。各软件能力与开工说明见本仓库 `rule/endpoints.md`。

## 当前在岗大副
| 会话 ID | 软件 | 电脑 | 上岗时间 | 任命依据 |
|---|---|---|---|---|
| `<session_id>` | `<软件>` | `<电脑 / 系统>` | `<时间>` | `<负责人原话链接>` |

## 备用大副
（按本项目空位 9 填写；不设备用大副的项目可写“本项目暂不设备用大副（0 位）”，不建表。）

## 执行端名册
（只登记本项目启用的执行端与本项目组长会话；软件能力与开工说明见 `rule/endpoints.md`。）

| 编号 | 组长会话 | 状态 |
|---|---|---|
| `<endpoint>` | `<组长会话 ID 与上岗登记链接>` | 在用 / 试用 / 停用 |
```
