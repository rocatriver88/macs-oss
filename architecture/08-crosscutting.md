# §8.2 起的横切概念

- arc42 第 8.2–8.7 节

## 8.2 错误、降级与未知态

- **规则：** 守卫与清单生成脚本遇输入缺失、非法 JSON、哈希失配、目录多余文件或非法提交号时，必须明确打印失败原因并以非零退出码终止，绝不静默放行。
- **实现部件：** [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py)、[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)、[`scripts/ci/check_links.py`](../scripts/ci/check_links.py)、[`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py)。
- **出处：** [`rule/workflows/feature.md`](../rule/workflows/feature.md#开发段的补充要求)、[`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py)。

## 8.3 隔离与边界

- **规则：** 通用规则（`rule/`）与项目层（`rule/project/` + 根目录 `AGENTS.md`）目录物理隔离；项目层只能在 `Slot 1`–`Slot 11` 空位内补充，冲突以通用层为准。
- **实现部件：** [`rule/project-slots.md`](../rule/project-slots.md)、[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)。
- **出处：** [`rule/project-slots.md`](../rule/project-slots.md#分层与冲突规矩)。

## 8.4 配置与版本化

- **规则：** 原件仓库清单 `source_commit` 标为 `"本仓库原件"`（仅 `--origin-repo` 模式准入）；下游同步副本清单通过 `--source-commit <40位小写SHA>` 从实际含规则的固定提交产出，下游校验强制 40 位小写 SHA 并拒绝原件标记。
- **实现部件：** [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py)、[`rule/manifest.json`](../rule/manifest.json)。
- **出处：** [`rule/project-slots.md`](../rule/project-slots.md#一致性检查与-rulemanifestjson-边界)。

## 8.5 幂等与防滥用

- **规则：** `generate_rule_manifest.py` 对同一文件树多次运行产出字节完全一致的排序 JSON（LF 换行、UTF-8 无 BOM）；`check_rule_manifest.py` 拦截在 `Slot 11` 兼容入口中夹带规则正文的行为。
- **实现部件：** [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py)、[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)。
- **出处：** [`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py)。

## 8.6 密钥、凭据和脱敏

- **规则：** 仓库与 CI 均不引入跨仓令牌、机器人账号或私钥；凭据与未脱敏数据禁止进仓，CI 仅使用默认单仓只读检出权限。
- **实现部件：** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)（`permissions: contents: read`）、[`rule/common.md`](../rule/common.md#通用红线完成标准与协作约定)。
- **出处：** [`AGENTS.md`](../AGENTS.md#产品硬约束)、[`rule/onboarding.md`](../rule/onboarding.md#接入原则)。

## 8.7 可观测

- **规则：** 每次守卫执行均打印已核验文件数、失败项路径与具体失配原因，并通过 GitHub Actions `ci-required` 作业保留执行日志。
- **实现部件：** [`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py)、[`.github/workflows/ci.yml`](../.github/workflows/ci.yml)。
- **出处：** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)。
