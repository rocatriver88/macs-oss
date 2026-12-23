# §11 风险、技术债和成熟度

- arc42 第 11 节

## 成熟度表

| 能力 | 成熟度 | 证据 / 依据 |
|---|---|---|
| 通用规则原件与模板（`rule/`） | 已落地并验证 | [`rule/README.md`](../rule/README.md)、[`rule/manifest.json`](../rule/manifest.json) |
| 项目层空位清单（`Slot 1`–`Slot 11`）与新项目接入清单 | 已落地并验证 | [`rule/project-slots.md`](../rule/project-slots.md)、[`rule/onboarding.md`](../rule/onboarding.md) |
| 执行端能力与各软件开工说明 | 已落地并验证 | [`rule/endpoints.md`](../rule/endpoints.md) |
| MACS 自身项目层（`AGENTS.md` + `rule/project/`） | 已落地并验证 | [`AGENTS.md`](../AGENTS.md)、[`rule/project/README.md`](../rule/project/README.md) |
| I5 清单产出脚本、离线一致性守卫、相对链接守卫与单元测试 | 已落地并验证 | [`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py)、[`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py) |
| 协作监听程序套件（`tools/collab/` 监听、等待脚本、漏办脚本、`macs-relay` 与测试） | 已落地并验证 | [`tools/collab/watch.py`](../tools/collab/watch.py)、[`tools/collab/README.md`](../tools/collab/README.md)、[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |
| [Codex 队列唤醒](06-runtime.md#codex-队列唤醒) | 按项目核验 | 发送失败、应用关闭、未登记目标仅有测试证据 |
| GitHub Actions `ci-required` 工作流作为合并必需检查 | 代码已有但受门禁 | 工作流已落地于 [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)（含守卫与协作程序测试）；分支保护与必需检查待负责人本人设置 |

## 已知风险和技术债

1. **离线一致性检查依赖人工核对原件清单：** 因不新增跨仓只读令牌，下游项目 CI 只能离线核对“副本与清单一致”，拦不住“副本与清单被同时改写”的 PR；需依赖下游大副合并同步 PR 前用本机 `gh` 对照 `rocatriver88/macs-oss` 原件清单核对一次（出处：[`rule/onboarding.md`](../rule/onboarding.md#接入原则)）。
2. 在负责人设置分支保护与 `ci-required` 必需检查之前，需靠协作规矩保证不直推 `main` 且不合并未过 CI 的 PR（出处：[`07-deployment.md`](07-deployment.md#声明和现网的差距)）。

### Codex 队列唤醒的锁竞争

| 时点 | 影响 | 依据 |
|---|---|---|
| 首次认领 | 主监听持有 `watch.lock` 时，定时任务只查看各启用项目目录下有没有 `codex-wake-*.json` 标记文件，不打开文件。有标记就等锁，取得锁后照常复核、认领；没有标记就立即结束本轮。 | [本机调度与锁处理](../tools/collab/README.md#53-codex-队列唤醒) |
| 同轮续领 | 已认领过目标后，定时任务等待锁释放再复核其余目标。若主监听挂死并一直持锁，续领会一直等待，没有超时上限。首次认领有标记时现在也会等锁，主监听挂死一直持锁时同样没有超时上限 | [认领实现](../tools/collab/watch.py) |

### Codex 队列唤醒遇到正忙的会话

目标会话正在跑的一轮迟迟不结束时，“查单”和原件一样排在队列后面，叫不醒会话。监听按[轮次与升级](../tools/collab/README.md#53-codex-队列唤醒)提醒两轮后，向本项目值班单升级一次，交给人处理。

## 待核清单

| 待核项 | 证据应该在哪 | 谁能核 |
|---|---|---|
| 自然卸载后能否唤醒取件 | 自然卸载路径没有单独验证，缺同一会话自然卸载、原件出队和恢复活动的关联记录 | 有权核对本机桌面与监听记录的维护者 |
| 接入项目私有仓库的 `main` 分支保护已开启且 `ci-required` 列为必需检查 | GitHub 仓库 Settings → Branches / Rulesets 读回结果 | 负责人（设置后由大副只读核对） |
