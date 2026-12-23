# §7 部署视图

- arc42 第 7 节

## 环境清单

本项目**无生产环境与 Canary 环境**，详见 [`rule/project/prod-env.md`](../rule/project/prod-env.md) 与 [`rule/project/README.md`](../rule/project/README.md#slot-4有没有生产环境和怎么发)。当前实际运行环境仅包含以下两类：

| 环境 | 用途 | 托管方 | 依据 |
|---|---|---|---|
| GitHub Actions 托管机（`ubuntu-latest`） | 在 PR 与 `main` 推送时执行 `ci-required` 守卫、守卫测试、协作程序测试与 sidecar 测试 | GitHub | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |
| 本地开发机（Windows / macOS） | 运行本地守卫、单元测试，并按外置 `config.json` 部署单实例 `watch.py`、等待脚本、`missed-check-query.sh` 与 `macs-relay` 插件。走 Codex 队列的主机另在桌面应用中安装唤醒任务 | 负责人本机 | [`AGENTS.md`](../AGENTS.md#常用命令)、[`tools/collab/README.md`](../tools/collab/README.md) |

## 部署图

```mermaid
---
title: 本机协作程序、Codex 桌面任务与 GitHub 托管环境
---
flowchart TB
  subgraph Legend["图例"]
    L1["实线：同步执行/拉取"]
    L2["虚线：事件触发或按次执行"]
  end

  subgraph DevHost["本地开发机（Windows / macOS）"]
    LocalGit["本地工作树<br/>Git + Python 3.12 + Node.js"]
    LocalRuntime["本机协作运行目录<br/>watch.py + *-wait.* + macs-relay + config.json"]
    App["Codex 桌面应用<br/>调度任务与承载会话"]
    Wake["macs-codex-watchdog-wake<br/>Codex 本地定时任务"]
    Lock["数据根目录下的 watch.lock<br/>共享文件锁"]
    Queue["Codex 会话队列<br/>客户端管理的 SQLite 库"]
  end

  subgraph GitHub["GitHub 托管平台"]
    Repo["接入项目的私有 Git 仓库"]
    Runner["ubuntu-latest 运行器<br/>ci-required 作业"]
  end

  LocalGit -- "git push / PR" --> Repo
  LocalRuntime -- "gh 只读轮询 / 升级评论" --> Repo
  Repo -. "事件触发" .-> Runner
  Runner -- "只读检出并回写检查状态" --> Repo
  App -. "按周期启动新会话" .-> Wake
  Wake -- "调用认领和写回函数" --> LocalRuntime
  LocalRuntime -- "主监听轮询时持锁" --> Lock
  Wake -- "认领和写回时申请锁" --> Lock
  LocalRuntime -- "按会话只读查询待取条目" --> Queue
  Wake -. "向认领目标发查单" .-> App
  Queue -. "向原会话呈现原件" .-> App
```

省略说明：本图将 Windows 计划任务（`MACS-GitHub-Watch`）与 macOS `launchd`（`com.macs.github-watch`）以及桌面软件侧车进程合并展示在 `本机协作运行目录` 内，安装细则见 [`tools/collab/README.md`](../tools/collab/README.md)。

## 运行单元与配置

| 名称 | 类型 | 触发方式 | 依赖 | 配置/定义位置 |
|---|---|---|---|---|
| `ci-required` | GitHub Actions Job | `pull_request`、`push`（`main`） | Python 3.12 + Node.js 22 + Bash | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |
| `MACS-GitHub-Watch` / `com.macs.github-watch` | 本机定时任务 | 每 3 分钟执行 `watch.py --config <W>/config.json` | Python 3.11+、`gh` CLI | [`tools/collab/README.md`](../tools/collab/README.md) |
| `macs-codex-watchdog-wake` | Codex 桌面定时任务 | 同机各项目共用，每轮启动独立本地会话 | 电脑和桌面应用运行，与主监听共用本机用户、队列目录、Python 程序、外置配置和数据根目录下的 `<W>/watch.lock`，见[§11 锁竞争](11-risks.md#codex-队列唤醒的锁竞争) | [安装与标准提示词](../tools/collab/README.md#53-codex-队列唤醒) |
| `macs-relay` | Antigravity Sidecar | 随 Antigravity 启动（`restart_policy: always`） | Node.js、`agentapi` | [`tools/collab/antigravity-sidecar/plugin.json`](../tools/collab/antigravity-sidecar/plugin.json) |

- **托管依赖与网络入口：** 仅使用 GitHub 托管仓库与 GitHub Actions；无对外服务端口、无云账号、无密钥管理服务。
- **发布线结构：** 不适用（无生产发布线，所有改动合并至 `main` 即交付）。

## 声明和现网的差距

### Codex 队列唤醒的安装证据

| 层次 | 核验结果 | 依据 |
|---|---|---|
| 仓库 | 合并版本包含监听检查、供定时任务调用的认领和写回逻辑，以及任务提示词。合并不会在主机注册任务 | [监听程序](../tools/collab/watch.py) |

### 部署声明与仓库设置

- 不适用（本项目无生产环境、无 IaC/容器部署声明）。
- 仓库分支保护与 `ci-required` 设为必需检查需由负责人本人在 GitHub 仓库设置中完成（记入 [`11-risks.md`](11-risks.md#待核清单)）。
