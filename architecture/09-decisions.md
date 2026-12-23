# §9 结构性决策索引

- arc42 第 9 节

本节只做结构性决策索引，不搬运原文；MACS 自身项目层的仍在生效临时决策见 [`rule/project/decisions.md`](../rule/project/decisions.md)。

| 编号 | 一句结论 | 影响构件 | 状态 | 原文依据 |
|---|---|---|---|---|
| MACS-D1 | 规则分通用层（`rule/` 原件与下游副本）与项目层（根目录 `AGENTS.md` + `rule/project/`），项目层只在 `Slot 1`–`Slot 11` 空位补充，冲突以通用层为准 | `rule-originals`、`macs-project-layer`、`check_rule_manifest` | 生效 | [`rule/project-slots.md`](../rule/project-slots.md) |
| MACS-D2 | 通用规则同步采用不联网离线 `rule/manifest.json` 哈希校验 + 下游大副合并前用本机 `gh` 核对原件清单，不新增跨仓只读令牌 | `generate_rule_manifest`、`check_rule_manifest`、`ci-required` | 生效 | [`rule/onboarding.md`](../rule/onboarding.md#接入原则) |
| MACS-D3 | 敏感清单拆为通用 `G1–G5`（只加不减）+ 项目 `P1…`；`G3–G5` 与项目须单独发项单独发布，双人核对严格限 `G3` | `rule/sensitive.md`、`rule/project/sensitive.md` | 生效 | [`rule/sensitive.md`](../rule/sensitive.md) |
| MACS-D4 | 各项目自定备用大副位数（可 0 位）；通过一致性检查与 CI 的纯同步副本 PR 由本项目大副批并合并，原件合并仍由负责人批 | `rule/roles/first-mate.md`、`rule/workflows/document.md`、`rule/templates/doc-review.md` | 生效 | [`rule/roles/first-mate.md`](../rule/roles/first-mate.md#谁批什么) |
| MACS-D5 | `Slot 11` 仅允许登记 `rule/` 下单句指向 `rule/project/` 的旧路径兼容入口文件，不纳入通用清单且由守卫拦截正文夹带 | `rule/project-slots.md`、`check_rule_manifest` | 生效 | [`rule/project-slots.md`](../rule/project-slots.md#空位清单slot-1slot-11) |
