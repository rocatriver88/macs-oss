# AGENTS.md

## 项目背景

- 多 Agent 协作系统（MACS，Multi-Agent Collaboration System）仓库，存放各项目共用的通用协作规则原件、接入清单、执行端能力与开工说明，以及协作监听工具套件。
- 本仓库提供公开快照。请在接入项目自己的私有仓库运行协作流程。

## 产品硬约束

- 通用规则的外部修改按[贡献说明](CONTRIBUTING.md)审核后保留署名引入内部开发分支，经负责人批准合并，随下一版快照公开。各项目同步副本，项目层只能在 `rule/project-slots.md` 声明的空位内补充，冲突以通用层为准。
- 机读记录格式（`agent-waker-pointer`、`agent-waker-dispatch`、`agent-waker-binding` 代码块名与字段）、标准角色名和五种绑定状态保持向后兼容，不得未经决议擅自变更。
- 监听仅接私有项目，见[接入原则](rule/onboarding.md#接入原则)。

## 通用红线、完成标准与协作约定

- 见 [`rule/common.md`](rule/common.md#通用红线完成标准与协作约定)（受 `rule/manifest.json` 覆盖的权威条款）。

## 规则在哪

- 规则只在根目录 `AGENTS.md` 和 `rule/`。`rule/` 下受 `rule/manifest.json` 覆盖的是通用规则原件；本项目项目层在 [`rule/project/README.md`](rule/project/README.md)。现状架构见 `architecture/`。
- 每个会话必读四样：`rule/common.md`、`rule/project/README.md`、自己角色那一份（`rule/roles/`）和派单写明的流程段、模板和决策。本项目无生产环境，`rule/project/prod-env.md` 不适用；碰敏感清单的另读 `rule/sensitive.md` 与 `rule/project/sensitive.md`。大副全读。

| 单子 | 读哪篇 |
|---|---|
| 需求单、子需求单（Feature） | `rule/workflows/feature.md` |
| Bug 单（Bug） | `rule/workflows/bug.md` |
| 文档单（Document） | `rule/workflows/document.md` |
| 运维单（Ops，本项目无生产不适用） | `rule/workflows/ops.md` |
| 观察任务（本项目无生产不适用） | `rule/workflows/monitor.md` |
| 调研单（Research） | `rule/workflows/research.md` |

- [规则目录索引](rule/README.md) · [空位清单](rule/project-slots.md) · [新项目接入清单](rule/onboarding.md) · [执行端能力与开工说明](rule/endpoints.md)

## 常用命令

- 仓库守卫：`python -B scripts/ci/run_guards.py`
- 守卫脚本单元测试：`python -B -m unittest discover -s scripts/ci/tests -v`
- 重建通用规则原件清单：`python -B scripts/ci/generate_rule_manifest.py --origin-repo`
- 为下游导出带原件提交号的清单：`python -B scripts/ci/generate_rule_manifest.py --source-commit <40位小写SHA> --output <路径>`
- 协作程序单元测试：`python -B -m unittest discover -s tools/collab/tests -v`
- Antigravity 转发插件测试：`node --test tools/collab/antigravity-sidecar/sidecars/collab_relay/relay.test.mjs`
