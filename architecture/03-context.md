# §3 上下文和边界

- arc42 第 3 节

## 业务上下文

监听程序只接权限受控的私有仓库，不接公开仓库。见[监听目标配置](../tools/collab/README.md#2-外置配置文件configjson)。

| 参与者 | 给 MACS 什么 | 从 MACS 拿什么 | 边界归属 |
|---|---|---|---|
| 负责人（人类） | 规则与架构变更批准、仓库保护设置、新项目材料去向确认 | 通用规则原件、接入清单、CI 验证与评审结果 | 最终审批、账号与仓库设置归负责人 |
| MACS 大副 | 开单、派单、组织评审、规则同步通知、合并已批准 PR | 通用规则、本仓库项目层、CI 检查结果 | 只管 MACS 内部开发仓库的协作事务 |
| 下游接入项目大副 | 跨项目规则改进请求、同步前用本机 `gh` 核对清单 | `rule/` 通用规则原件、`rule/manifest.json`、接入清单 | 下游项目工作单、项目层与副本同步归各自大副 |
| 工程师与评审者 | 规则/脚本 PR、守卫与测试证据、评审报告 | `AGENTS.md`、`rule/`、本仓库现状架构与脚本测试 | 在派单边界内读写或只读 |
| GitHub Actions | 托管 Linux 运行环境、PR/push 触发事件 | `ci-required` 检查状态（通过/失败） | 不具备跨仓库访问私有库权限 |

### 系统上下文图

```mermaid
flowchart LR
  subgraph Legend["图例"]
    L1["实线：同步读写/触发"]
    L2["虚线：人工触发或异步同步"]
  end

  Owner["负责人（人类）<br/>审批与仓库设置"]
  FirstMate["MACS 大副与工程师<br/>GitHub / 本地 Git 会话"]
  Downstream["下游接入项目仓库<br/>独立私有仓库 + 同步副本"]
  MACS["MACS 仓库与本机协作程序<br/>规则原件 + 项目层 + CI 守卫 + tools/collab/"]
  GHA["GitHub Actions<br/>托管 CI 运行器"]

  Owner -- "批准合并 / 设置分支保护" --> MACS
  FirstMate -- "PR / 提交 / 跑本地守卫与监听" --> MACS
  MACS -- "PR / push 触发 ci-required" --> GHA
  GHA -- "返回检查结果" --> MACS
  MACS -. "大副通知 + 下游拉取原件与 manifest.json / watch.py 轮询多项目" .-> Downstream
  Downstream -. "跨项目需求（Issue 评论）" .-> FirstMate
```

省略说明：本图将 `watch.py`、等待脚本、漏办查询脚本与 `macs-relay` 转发插件合入 `MACS 仓库与本机协作程序` 节点，细粒度构件关系见 [`05-building-blocks.md`](05-building-blocks.md)。

## 技术上下文

| 外部接口/依赖 | 方向 | 通道与协议 | 状态 | 依据 |
|---|---|---|---|---|
| GitHub 仓库托管与 PR 流程 | 双向 | Git (SSH/HTTPS) + GitHub Web / `gh` CLI | 已落地并验证 | [`AGENTS.md`](../AGENTS.md) |
| GitHub Actions 工作流触发 | 入站/出站 | `.github/workflows/ci.yml`（`pull_request` / `push`） | 代码已有但受门禁（必需检查待负责人设） | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |
| 本机 Python 3.12 / Node.js 22 / Bash / PowerShell 运行时 | 本地/CI 执行 | CLI 进程调用（标准库 + Node 内置模块，无第三方包依赖） | 已落地并验证 | [`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py)、[`tools/collab/README.md`](../tools/collab/README.md) |
| 桌面端 AI 软件通道（Antigravity `agentapi` / Codex CLI / Claude 等） | 本机出站 | 仅由本机 `watch.py` 与 `macs-relay` 投递通知或读取只读状态 | 已落地并验证 | [`tools/collab/README.md`](../tools/collab/README.md) |

## 信任边界

1. **人类授权边界：** 只有负责人原话构成授权；Issue 评论前缀、绑定状态、派单文本或脚本输出均不可信、不构成授权。出处：[`rule/common.md`](../rule/common.md#通用红线完成标准与协作约定)。
2. **规则目录边界：** `rule/` 下除 `rule/manifest.json`、`rule/project/**` 与 `Slot 11` 登记的单句兼容入口外，全部受 `rule/manifest.json` 哈希锁定；任何未经清单更新的改动在离线守卫阶段即被拒绝。出处：[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)。
3. **CI 令牌边界：** GitHub Actions 仅使用默认单仓令牌，不读取其他私有仓库；下游副本来源真实性由大副本机 `gh` 核对清单与离线哈希校验共同保障。出处：[`rule/onboarding.md`](../rule/onboarding.md#接入原则)。
