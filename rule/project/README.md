# MACS 项目层说明

本文件为接入项目的配置示例，严格对照 [`rule/project-slots.md`](../project-slots.md) 的 `Slot 1`–`Slot 11` 填写；若与通用层存在冲突，一律以通用层为准。

## Slot 1：项目说明、硬约束与领域判定补充

- **项目说明与硬约束：** 见根目录 [`AGENTS.md`](../../AGENTS.md)。
- **代码侧未决占位：** 本项目无风险三态输出，未决行为在文档与方案中用 `〔待定〕` 占位，不预设未定方向。
- **紧急级 Bug 领域补充判定：** 监听程序误投递到错误项目/错误会话、持续丢通知导致在办单中断、或守卫失效放行损坏的通用规则清单，归紧急级。
- **攻防攻击面与处置：** 本项目不直接面向外部公开流量，重点关注 GitHub 评论输入解析边界（防止将非负责人评论前缀/绑定文本误判为授权）与本机文件路径校验（防越界写或误删非目标目录）。
- **须负责人定的领域口径：** 机读记录格式（指针/派单/绑定代码块名与字段）、角色标准名、五种绑定状态、通用规则同步与审批口径。

## Slot 2：测试命令、仓库守卫与 CI 入口

- **仓库守卫单一入口：** `python -B scripts/ci/run_guards.py`（依次运行 `AGENTS.md` 预算检查、通用规则清单一致性检查、相对链接检查；Windows 默认编码与重定向输出下已内建 UTF-8 兼容，直接运行即可）。
- **守卫脚本单元测试：** `python -B -m unittest discover -s scripts/ci/tests -v`。
- **协作程序测试：** `python -B -m unittest discover -s tools/collab/tests -v` 与 `node --test tools/collab/antigravity-sidecar/sidecars/collab_relay/relay.test.mjs`。
- **CI 范围与必需检查：** 本仓库体量小，GitHub Actions 工作流 `.github/workflows/ci.yml` 的 `ci-required` 作业对每次 PR 与主干提交全量运行守卫与单元测试（满足完整差异与保守全跑要求）。
- **改守卫或 CI 工具：** 必须先运行 `python -m unittest discover -s scripts/ci/tests -v`，并对当前仓库运行 `python scripts/ci/run_guards.py`。
- **特有行为必测场景：** 修改通用规则清单生成/校验脚本时，必须覆盖一致通过、单字节篡改失败、清单外多余文件失败、`Slot 11` 单句兼容入口通过与夹带正文失败。
- **文档配套断言测试与评审处置校验脚本：** 无额外手册文字断言脚本；碰敏感清单的评审处置直接按 `rule/roles/first-mate.md` 在 Issue/PR 记录处置值、作出者类别与身份。

## Slot 3：行为规格、契约、知识库与现状架构补充

- **现行行为规格同步位置：** 本仓库不在 `openspec/specs/` 下建规格域；修改协作程序行为时，规格增量写进轻量变更包，同一 PR 将现行行为说明同步至 [`tools/collab/README.md`](../../tools/collab/README.md)；修改 CI 守卫脚本时，行为与用法同步至脚本顶部说明与 `scripts/ci/tests/`。
- **契约目录：** 无（本项目不维护业务契约，机读记录格式以 [`tools/collab/README.md`](../../tools/collab/README.md) 为准）。
- **知识库位置：** 暂用 `docs/knowledge/`（按需建立）。
- **现状架构补充：** 见 [`architecture/README.md`](../../architecture/README.md)。核心场景覆盖通用规则清单生成与离线一致性校验、CI 守卫执行，以及多项目监听轮询、跨项目通知与存活检查链路。

## Slot 4：有没有生产环境和怎么发

- **无生产环境（合并即交付）：** 本项目不构建也不发布生产服务镜像，没有生产集群与 Canary 环境。所有改动合进 `main` 即交付，**不适用** `rule/workflows/feature.md` 第四段（部署发布）、第五段生产验收（第 32–33 步及第 37 步），也**不适用** `rule/workflows/ops.md` 与 `rule/workflows/monitor.md`；合并后直接进入 Feature 第 34–36 步检查与关单。
- **协作程序本机安装：** 按 [`tools/collab/README.md`](../../tools/collab/README.md) 安装至开发电脑并保留上一版以支持换回，不走生产流水线。

## Slot 5：生产环境、已批准身份与入口

- 见 [`rule/project/prod-env.md`](prod-env.md)（无生产环境，不适用）。

## Slot 6：敏感清单加项与敏感意见处置格式

- 见 [`rule/project/sensitive.md`](sensitive.md)（无额外项目加项，执行通用敏感项 `G1–G5`）。
- 本项目不单独定义评审意见处置机读围栏格式，碰敏感清单的评审意见处置在 Issue 或 PR 中明文记录处置值、作出者类别（`human` / `agent`）和身份即可。

## Slot 7：仍生效的决策

- 见 [`rule/project/decisions.md`](decisions.md)（暂无未并入规则的生效决策）。

## Slot 8：仓库、值班单、纳管标签与协作程序入口

- **GitHub 仓库：** `example/private-project`（请替换为接入项目自己的私有仓库）。
- **本项目值班单：** 填接入项目自己的私有值班单。
- **本项目纳管标签：** `新轨`（与本机多项目配置保持一致）
- **协作程序与机读格式文档：** [`tools/collab/README.md`](../../tools/collab/README.md)
- **大副漏办检查运行间隔：** 每 60 分钟一轮。

### 看板

接入项目的看板不依赖自动加入，由大副手动加单并维护必填字段 `Status`：开单时填 `Todo`，开始处理时改为 `In Progress`，完成关单时改为 `Done`。

## Slot 9：备用大副配置

- 本项目配 **1 位**备用大副：执行端 `example-mac-claude`（Mac 上的 Claude），冷备，平时不收通知、不派单、不以大副身份评论。获批顺位表和会话 ID 以本项目值班单（空位 8）的 `## 备用大副` 为准，本文件不写会话 ID。
- **主动交接：** 负责人让在岗大副下班时，指定了接班人就交给谁；没指定时按 [`rule/roles/first-mate.md`](../roles/first-mate.md#备用大副与主动交接)“备用大副与主动交接”交给值班单顺位表上的备用大副，跨电脑接班照那里的顺序做。
- **失联或异常：** 不自动接管，由负责人手工切换，备用大副不自行改表接管。

## Slot 10：在用执行端与材料去向确认

- **在用执行端：** 本项目启用的执行端及各端组长会话，以接入项目值班单正文的「执行端名册」为准。
- **外部软件服务商确认：** 允许接收接入项目私有材料用于开发与外部评审的软件服务商，由负责人在接入项目值班单启用对应执行端时逐项确认登记。

## Slot 11：旧路径兼容入口

- 无（本仓库为全新建立，不存在旧规则路径）。
