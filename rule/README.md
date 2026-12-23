# 规则目录

## 和现行规则的关系

规则只在根目录 `AGENTS.md` 和 `rule/`。其中 `rule/` 下的通用规则受 `rule/manifest.json` 覆盖并由一致性检查守卫；各项目的项目层放在 `rule/project/` 与根目录 `AGENTS.md`（可填空位见 `rule/project-slots.md`）。

## 哪类单读哪篇

每个会话读四样，不通读全部规则：`rule/common.md`；本项目项目层 `rule/project/README.md`；自己角色那一份（`rule/roles/`）；派单“要读的规则”一行写明的流程段、模板和决策。碰生产的另读 `rule/project/prod-env.md`（无生产项目不适用），碰敏感清单的另读 `rule/sensitive.md` 与 `rule/project/sensitive.md`。大副全读。

| 单子 | 读哪篇 |
|---|---|
| 需求单、子需求单（Feature） | `rule/workflows/feature.md` |
| Bug 单（Bug） | `rule/workflows/bug.md` |
| 文档单（Document） | `rule/workflows/document.md` |
| 运维单（Ops） | `rule/workflows/ops.md` |
| 观察任务 | `rule/workflows/monitor.md` |
| 调研单（Research） | `rule/workflows/research.md` |

## 每个文件管什么

规则按“谁在什么时候要读”分文件：每次都要的在根目录 `AGENTS.md`，每个会话都要的在 `common.md`，一个角色才用的在 `roles/`，一类单才用的在 `workflows/`。

| 文件 | 谁读 | 管什么 |
|---|---|---|
| `common.md` | 每个会话 | 角色、通用红线与完成标准、授权怎么认、单子和记录、评论和绑定、共同的规矩、名词 |
| `project-slots.md` | 大副、接入或改项目层时 | 项目层可填的空位清单（Slot 1–Slot 11）与冲突处理规矩 |
| `onboarding.md` | 接入新项目时 | 新项目接入清单、值班单模板与根目录 `AGENTS.md` 骨架 |
| `endpoints.md` | 大副、组长、接入新执行端时 | 各执行端能力与限制、执行端分工、评审用的模型、组长说明与各软件开工说明 |
| `roles/engineer.md` | 工程师 | 能自己做的、不能做的、什么时候停下、验证和 CI |
| `roles/reviewer.md` | 评审者 | 怎样算独立、评审尺度、第二轮和增量复评、交报告 |
| `roles/dispatcher.md` | 组长 | 怎么做、不能做的、什么时候写唤醒异常 |
| `roles/first-mate.md` | 大副 | 谁批什么、单子怎么管、评审怎么组织、防过度设计、值班、会话和叫醒、日常 |
| `sensitive.md` | 碰到清单的单 | 通用敏感项（`G1–G5`）、碰和不碰的区别（项目加项见 `rule/project/sensitive.md`） |
| `project/README.md` | 每个会话 | 本项目项目层总入口（填 `rule/project-slots.md` 中除独立文件外的全部空位） |
| `project/prod-env.md` | 碰生产的单 | 本项目生产环境清单、已批准的身份和入口、生产只读常设授权（无生产项目写不适用） |
| `project/sensitive.md` | 碰到清单的单 | 本项目敏感清单加项（`P1…`，只加不减）及新旧编号对照 |
| `project/decisions.md` | 派单点到时 | 本项目仍在生效、还没并进项目层规则的决策 |
| `workflows/feature.md` | 这类单 | Feature：新功能和改代码、改环境的需求（Feature 类型） |
| `workflows/bug.md` | 这类单 | Bug：诊断、修复、上线、复盘（Bug 类型） |
| `workflows/document.md` | 这类单 | 文档：只改文档的单（Document 类型） |
| `workflows/ops.md` | 这类单 | 运维：不动代码的生产变更（Ops 类型，无生产项目不适用） |
| `workflows/monitor.md` | 观察任务 | 监控：只读观察生产（无生产项目不适用） |
| `workflows/research.md` | 这类单 | 调研：只要结论的单（Research 类型） |
| `templates/` | 派单点到时 | 每个模板一个文件，见下表 |

机读记录（派单指针、派单、绑定）的格式见 `rule/project/README.md`（空位 8）登记的协作程序文档；各软件的能力、限制与开工说明在 `rule/endpoints.md`；本项目的在岗大副、备用大副、在用执行端与组长会话在本项目值班单（见 `rule/project/README.md` 空位 8）。

## 规则怎么维护

- **预算：** 根目录 `AGENTS.md` 不超过 100 行、8 KB；超了先删再加。
- **加一句话之前先过五问，** 第一个不过的就决定去向：
  1. 现在为真吗？对着代码、契约或实际做法核对过。不是的，写成“现状 + 方向”，或者不写。
  2. 不写这句，会有人做错吗？从代码和现有文件读得出来的不写。
  3. 谁要读？每次任务都要的进 `AGENTS.md`，每个会话都要的进 `common.md`，一个角色才用的进 `roles/`，一类单才用的进 `workflows/`。
  4. 机器能判吗？能判的做成检查（CI 守卫、分支保护、权限规则），文字里只留一句“由谁执行”。
  5. 只说了一次吗？别处已经有的，改成指过去。
- **什么时候删：** 改规则的 PR 里，加一句之前先找一句能删或能合并的；每个需求关单的收尾 PR 回写规则时（Feature 第 36 步），顺带核对碰到的那几句是不是还为真。

## 模板索引

| 模板 | 文件 | 谁写 | 哪些流程用 |
|---|---|---|---|
| 需求卡 | `requirement.md` | 工程师写草稿，大副定稿 | Feature、文档、运维 |
| 确认需求申请 | `requirement-confirm.md` | 大副 | Feature、运维（大） |
| 派单 | `dispatch.md` | 大副 | 全部 |
| 讨论小结、阶段小结 | `discussion-summary.md` | 工程师 | Feature、文档、调研 |
| 审查意见 | `first-mate-review.md` | 大副 | Feature、运维（大） |
| 意见处理表 | `review-response.md` | 工程师 | Feature、Bug、文档、运维 |
| 概要设计（含基础设施版） | `design.md` | 工程师 | Feature、运维（大） |
| 确认申请（概要设计版） | `design-confirm.md` | 大副 | Feature、运维（大） |
| 子需求卡 | `sub-requirement.md` | 大副 | Feature |
| 设计关检查 | `design-check.md` | 大副 | Feature、Bug |
| PR 说明 | `pr-description.md` | 工程师 | Feature、Bug、文档、运维 |
| 阻塞上报 | `blocker-report.md` | 工程师 | 全部 |
| 评审重点清单 | `review-focus.md` | 大副（派评审单时选） | Feature、Bug、运维 |
| 评审报告 | `review-report.md` | 评审者 | Feature、Bug、运维 |
| 合并记录 | `merge-record.md` | 大副 | Feature、Bug |
| 交付报告 | `delivery-report.md` | 工程师 | Feature、Bug、文档、运维 |
| 部署范围块 | `deploy-scope.md` | 大副 | Feature、Bug |
| 部署方案（运维的操作方案共用） | `deploy.md` | 工程师 | Feature、Bug、运维 |
| 发布记录摘要 | `release-record.md` | 工程师 | Feature、Bug |
| 生产验收报告 | `prod-acceptance-report.md` | 工程师 | Feature、Bug、运维 |
| 关单申请 | `close.md` | 大副 | Feature、运维（大） |
| 文档对照表 | `doc-mapping.md` | 工程师 | 文档 |
| 文档评审 | `doc-review.md` | 评审者 | 文档 |
| 现状架构 | `architecture.md` | 工程师 | Feature、Bug、文档、运维 |
| 交接说明 | `handover.md` | 工程师 | 全部 |
| 诊断结论 | `diagnosis.md` | 工程师 | Bug |
| 修复卡 | `fix.md` | 大副或工程师 | Bug |
| 调研问题卡 | `research-brief.md` | 大副 | 调研 |
| 调研报告 | `research-report.md` | 工程师 | 调研 |
| 观察任务派单和观察报告 | `observation.md` | 大副、工程师 | Feature、Bug、运维、监控 |
| 决策记录 | `decision-record.md` | 大副 | 全部 |
| 授权清单 | `authorization-list.md` | 大副 | Feature、Bug、运维 |

模板文件名用英文和连字符，标题和正文用中文；文件名不带步骤编号。
