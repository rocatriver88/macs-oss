# §5 构件视图

- arc42 第 5 节

## 第 1 层容器图

```mermaid
flowchart TB
  subgraph Legend["图例"]
    L1["实线：同步读取/调用"]
    L2["虚线：按需生成/更新"]
  end

  subgraph Repo["rocatriver88/macs-oss 仓库"]
    Rules["通用规则原件<br/>文档集 / Markdown<br/>rule/（不含 rule/project/）"]
    ProjectLayer["MACS 项目层<br/>文档集 / Markdown<br/>AGENTS.md + rule/project/"]
    Manifest["通用规则清单<br/>JSON 数据文件<br/>rule/manifest.json"]
    ArchDocs["现状架构文档<br/>文档集 / Markdown<br/>architecture/"]

    GenScript["清单产出脚本<br/>Python CLI<br/>scripts/ci/generate_rule_manifest.py"]
    ManifestGuard["清单一致性守卫<br/>Python CLI<br/>scripts/ci/check_rule_manifest.py"]
    LinkGuard["相对链接守卫<br/>Python CLI<br/>scripts/ci/check_links.py"]
    GuardRunner["守卫总入口<br/>Python CLI<br/>scripts/ci/run_guards.py"]
    GuardTests["守卫单元测试<br/>Python unittest<br/>scripts/ci/tests/test_guards.py"]
    CollabWatch["多项目监听程序<br/>Python CLI<br/>tools/collab/watch.py"]
    CollabScripts["等待与漏办脚本<br/>PowerShell / Bash<br/>tools/collab/*-wait.* + missed-check-query.sh"]
    RelaySidecar["Antigravity 转发插件<br/>Node.js sidecar<br/>tools/collab/antigravity-sidecar/"]
    CollabTests["协作程序测试<br/>Python unittest + Node test<br/>tools/collab/tests/ + relay.test.mjs"]
  end

  CI["GitHub Actions ci-required<br/>CI 工作流 / YAML<br/>.github/workflows/ci.yml"]

  GenScript -- "扫描哈希" --> Rules
  GenScript -. "写出/核对" .-> Manifest
  CI -- "同步调用" --> GuardRunner
  CI -- "同步调用" --> GuardTests
  CI -- "同步调用" --> CollabTests
  GuardRunner -- "同步调用" --> ManifestGuard
  GuardRunner -- "同步调用" --> LinkGuard
  ManifestGuard -- "校验哈希与目录" --> Rules
  ManifestGuard -- "读取校验输入" --> Manifest
  ManifestGuard -- "核对 Slot 11 登记" --> ProjectLayer
  LinkGuard -- "扫描相对链接" --> Rules
  LinkGuard -- "扫描相对链接" --> ProjectLayer
  LinkGuard -- "扫描相对链接" --> ArchDocs
  CollabWatch -- "写通知文件" --> CollabScripts
  CollabWatch -- "写通知文件" --> RelaySidecar
  CollabScripts -- "复用配置校验" --> CollabWatch
```

省略说明：本图将 10 个等待脚本（`first-mate`/`claude`/`deepseek`/`qoder`/`qodercn` 的 `.ps1`/`.sh`）与 `missed-check-query.sh` 合并为 `等待与漏办脚本` 节点。

## 构件清单

| 名称 | 类型 | 职责 | 不做什么 | 代码入口 | 部署定义位置 | 发布单元 | 成熟度 | 证据 |
|---|---|---|---|---|---|---|---|---|
| `rule-originals` | 规则文档集 | 承载所有项目共用的通用规则、流程、模板、空位清单、接入清单与执行端能力说明 | 不放单个业务项目专属参数或会话 ID | [`rule/README.md`](../rule/README.md) | — | Git 仓库主干 | 已落地并验证 | [`rule/manifest.json`](../rule/manifest.json) |
| `macs-project-layer` | 项目层文档集 | 填报 MACS 自身的 `Slot 1`–`Slot 11` 空位 | 不覆写通用层条款 | [`rule/project/README.md`](../rule/project/README.md) | — | Git 仓库主干 | 已落地并验证 | [`AGENTS.md`](../AGENTS.md) |
| `rule-manifest` | 清单数据文件 | 记录通用规则原件逐文件 SHA-256 与来源提交标识 | 不参与自身逐文件哈希计算 | [`rule/manifest.json`](../rule/manifest.json) | — | Git 仓库主干 | 已落地并验证 | [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py) |
| `generate_rule_manifest` | Python CLI | 原件模式下产出标为 `"本仓库原件"` 的清单；下游导出模式下先校验 40 位 SHA 再从该固定 Git 提交取规则文件产出清单 | 不联网、不修改规则正文 | [`scripts/ci/generate_rule_manifest.py`](../scripts/ci/generate_rule_manifest.py) | — | 随仓库源码运行 | 已落地并验证 | [`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py) |
| `check_rule_manifest` | Python CLI | 离线核对通用规则逐文件哈希、禁止清单外文件、校验 `Slot 11` 单句兼容入口 | 不联网访问其他仓库、不自动同步 | [`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py) | — | CI / 本机 CLI | 已落地并验证 | [`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py) |
| `check_links` | Python CLI | 校验仓内 Markdown 相对链接可达性 | 不请求外部 HTTP/HTTPS 链接 | [`scripts/ci/check_links.py`](../scripts/ci/check_links.py) | — | CI / 本机 CLI | 已落地并验证 | [`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py) |
| `run_guards` | Python CLI | 串行执行仓库全部守卫并汇总退出码 | 不绕过单个守卫失败 | [`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py) | — | CI / 本机 CLI | 已落地并验证 | [`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py) |
| `collab-watch` | Python CLI | 单实例按外置 `config.json` 巡检单/多项目受管 Issue、按项目大副名册投递通知并执行本地存活检查与升级 | 不改写业务 Issue、不内置项目凭据/会话 ID | [`tools/collab/watch.py`](../tools/collab/watch.py) | [`tools/collab/README.md`](../tools/collab/README.md) | 本机定时任务安装 | 已落地并验证 | [`tools/collab/tests/test_watch_multiproject.py`](../tools/collab/tests/test_watch_multiproject.py)、[`tools/collab/tests/test_watch_crossproject.py`](../tools/collab/tests/test_watch_crossproject.py) |
| `collab-wait-and-query` | PowerShell / Bash 脚本 | 10 个本机收件等待脚本（保留显式目录参数重启命令）与只读漏办查询脚本 `missed-check-query.sh` | 不写 GitHub、不代办业务单 | [`tools/collab/missed-check-query.sh`](../tools/collab/missed-check-query.sh) | [`tools/collab/README.md`](../tools/collab/README.md) | 本机脚本复制安装 | 已落地并验证 | [`tools/collab/tests/test_wait_scripts_datadir.py`](../tools/collab/tests/test_wait_scripts_datadir.py) |
| `macs-relay` | Node.js Sidecar 插件 | Antigravity 单实例多项目中继（`MACS_RELAY_CONFIG`）与单项目兼容模式（`MACS_*`），按项目隔离转发通知 | 不持久化 CSRF 令牌、不越权写目标目录 | [`tools/collab/antigravity-sidecar/sidecars/collab_relay/main.mjs`](../tools/collab/antigravity-sidecar/sidecars/collab_relay/main.mjs) | [`tools/collab/antigravity-sidecar/plugin.json`](../tools/collab/antigravity-sidecar/plugin.json) | Antigravity 插件目录 | 已落地并验证 | [`tools/collab/antigravity-sidecar/sidecars/collab_relay/relay.test.mjs`](../tools/collab/antigravity-sidecar/sidecars/collab_relay/relay.test.mjs) |
| `ci-required` | GitHub Actions Job | 在 PR 与主干推送时运行守卫、守卫测试、协作程序测试与 sidecar 测试 | 不部署、不写回仓库 | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | GitHub 托管机 | 代码已有但受门禁（必需检查待负责人设） | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |

## 代码地图

| 顶层目录 | 职责 | 所属角色 |
|---|---|---|
| `rule/` | 通用规则原件、空位清单、接入清单、执行端说明与清单文件 | 规则源与同步产出 |
| `rule/project/` | MACS 自身项目层文件 | 项目配置层 |
| `tools/collab/` | 多项目监听程序、等待脚本、漏办查询脚本、Antigravity 转发插件、说明与单元测试 | 协作运行时程序与测试 |
| `scripts/ci/` | 清单生成脚本、离线一致性守卫、链接守卫、总入口及单元测试 | 仓库守卫与 CI 门禁 |
| `architecture/` | MACS 现状架构文档（arc42 裁剪 10 文件） | 架构基线文档 |
| `.github/workflows/` | GitHub Actions `ci-required` 工作流定义 | CI 编排 |

## 结构不变量

1. **通用规则目录纯净性：** 除 `rule/manifest.json`、`rule/project/**` 与 `Slot 11` 登记的单句兼容入口外，`rule/` 下不得出现任何未登记文件，且所有登记文件 SHA-256 必须与清单一致。守护者：[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)、[`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py)。
2. **`Slot 11` 兼容入口不得夹带正文：** 登记在 `Slot 11` 的文件只能包含指向 `rule/project/` 的单句说明，禁止夹带规则条款。守护者：[`scripts/ci/check_rule_manifest.py`](../scripts/ci/check_rule_manifest.py)。
3. **离线零外部凭据：** 守卫脚本仅依赖 Python 标准库与本地工作树，不联网、不读取任何凭据或环境变量令牌。守护者：[`scripts/ci/run_guards.py`](../scripts/ci/run_guards.py)、[`.github/workflows/ci.yml`](../.github/workflows/ci.yml)。
4. **仓内相对链接可达：** `AGENTS.md`、`README.md`、`rule/`、`architecture/` 内所有相对文件链接必须指向真实存在目标。守护者：[`scripts/ci/check_links.py`](../scripts/ci/check_links.py)。
