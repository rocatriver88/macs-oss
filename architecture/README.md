# 多 Agent 协作系统（MACS）现状架构

- arc42 第 1、2、4、12 节

## 阅读入口

本套文档记录 `rocatriver88/macs-oss` 仓库当前已经落地的结构边界、构件、运行时守卫与协作监听链路及成熟度状态。写法与出处分工见[现状架构模板](../rule/templates/architecture.md#写法规则)。

| 读者 | 阅读顺序 |
|---|---|
| 负责人、新接入项目大副、新会话 | [目标](#1-目标) → [上下文和边界](03-context.md) → [风险与成熟度](11-risks.md) |
| 工程师、评审者 | [方案策略](#4-方案策略) → [构件视图](05-building-blocks.md) → [运行时视图](06-runtime.md) → [横切概念](08-crosscutting.md) → [决策索引](09-decisions.md) |
| CI 与规则同步维护者 | [部署视图](07-deployment.md) → [数据与证据](08-1-data.md) → [质量场景](10-quality.md) |

| 成熟度标记 | 读法 |
|---|---|
| 已落地并验证 | 代码或规则文件已在仓库落地，并通过本地与 CI 自动化检查（本项目无生产环境）。 |
| 代码已有但受门禁 | 已落地到仓库，但依赖外部配置或人工门禁（如仓库分支保护）方生效。 |
| 只在需求里 | 已确认但尚未完成落地或自接入的能力，仅在[风险与成熟度](11-risks.md)登记。 |
| 待核 | 现有证据不足，核对入口与负责角色见[待核清单](11-risks.md#待核清单)。 |

## 1 目标

MACS（Multi-Agent Collaboration System）为多个独立项目提供一套共用的通用协作规则原件、接入清单、执行端能力说明、离线一致性校验工具以及协作监听程序套件（`tools/collab/`）；各接入项目保留自己的仓库、工作单、值班单与项目层配置。MACS 不托管各业务项目的工作单、业务代码或生产凭据。出处：[`AGENTS.md`](../AGENTS.md)、[`rule/onboarding.md`](../rule/onboarding.md)、[`tools/collab/README.md`](../tools/collab/README.md)。

| 读者 | 关心的问题 |
|---|---|
| 负责人 | 通用规则原件、协作程序套件与门禁守卫是否完整落地，哪些自接入与仓库设置事项仍待完成？ |
| 接入项目大副 | 如何同步通用规则副本、核对 `rule/manifest.json`，以及项目层允许填哪些空位？ |
| 工程师与评审者 | 改通用规则或 CI 守卫会触碰哪些构件、守卫边界和结构不变量？ |

| 编号 | 质量目标 | 结构保障 | 需求出处 |
|---|---|---|---|
| Q1 | 通用规则原件单一权威，下游副本漂移可被离线拦截 | [规则分层与离线清单](#4-方案策略) · [构件视图](05-building-blocks.md#结构不变量) | [`rule/project-slots.md`](../rule/project-slots.md) |
| Q2 | 各项目可独立运行，不引入跨仓凭据或新令牌 | [零跨仓令牌策略](#4-方案策略) · [横切概念](08-crosscutting.md#86-密钥凭据和脱敏) | [`rule/onboarding.md`](../rule/onboarding.md) |
| Q3 | 规则引用与目录边界持续自洽 | [CI 守卫链路](06-runtime.md) · [数据与证据](08-1-data.md) | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |

## 2 约束

- **组织与审批约束：** 通用规则原件与现状架构在本仓库的合并须经负责人批准；不改分支保护、仓库设置和 CI 必需检查。出处：[`rule/common.md`](../rule/common.md#通用红线完成标准与协作约定)、[`rule/roles/first-mate.md`](../rule/roles/first-mate.md#谁批什么)。
- **安全与权限约束：** 不新增 GitHub 身份、跨仓只读令牌或机器人账号；凭据与未脱敏数据不得进仓库。出处：[`AGENTS.md`](../AGENTS.md#产品硬约束)、[`rule/onboarding.md`](../rule/onboarding.md#接入原则)。
- **分层约束：** 项目层只能在 `Slot 1`–`Slot 11` 空位内补充，冲突一律以通用层为准。出处：[`rule/project-slots.md`](../rule/project-slots.md)。
- **环境约束：** 本仓库无生产环境，所有变更合并即交付，不适用部署与生产验收流程。出处：[`rule/project/README.md`](../rule/project/README.md#slot-4有没有生产环境和怎么发)、[`rule/project/prod-env.md`](../rule/project/prod-env.md)。

## 4 方案策略

1. **规则双层拆分 + 副本同步：** 通用规则原件存于 `rule/`，各项目自有内容隔离在 `rule/project/` 与根目录 `AGENTS.md`，各接入项目持有一份带提交号与逐文件 SHA-256 的同步副本，实现单项目独立可用（服务 Q1、Q2）。
2. **不联网离线清单校验 + 人工核对原件：** 通过 `scripts/ci/generate_rule_manifest.py` 产出 `rule/manifest.json`，由 `scripts/ci/check_rule_manifest.py` 在 CI 中离线校验逐文件哈希与目录纯净性，避免为 CI 增配跨仓凭据（服务 Q1、Q2）。
3. **单一守卫入口驱动 CI：** 所有规则链接、清单一致性与守卫回归测试收口至 `scripts/ci/run_guards.py` 与 `.github/workflows/ci.yml` 的 `ci-required` 作业（服务 Q3）。

## 12 术语

- 协作流程名词统一见 [`rule/common.md`](../rule/common.md#名词)“名词”；
- 项目层空位定义见 [`rule/project-slots.md`](../rule/project-slots.md)；
- 不在此重复建立术语表。

## 维护

维护时机、评审标准与更新页首要求见[现状架构模板“维护”一节](../rule/templates/architecture.md#维护)。
