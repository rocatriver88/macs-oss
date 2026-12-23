# §10 质量场景

- arc42 第 10 节

| 场景 | 触发 | 系统响应 | 怎么度量 | 对应 §1 质量目标 |
|---|---|---|---|---|
| 通用规则副本被就地篡改 | 有人在未同步更新清单的情况下修改通用规则中任意 1 个字节 | `check_rule_manifest` 在本地与 `ci-required` 中报告具体文件 SHA-256 失配并返回非零退出码 | 单元测试验证改 1 字节即红（[`scripts/ci/tests/test_guards.py`](../scripts/ci/tests/test_guards.py)） | Q1 |
| 通用规则目录混入清单外文件 | 在 `rule/` 下新增未登记在 `rule/manifest.json`、`rule/project/` 或 `Slot 11` 的文件 | `check_rule_manifest` 报告清单外文件并阻断 | 单元测试覆盖多余文件拦截 | Q1 |
| `Slot 11` 兼容入口夹带规则正文 | 在登记于 `Slot 11` 的文件中写入多行规则正文或缺失 `rule/project/` 指向 | `check_rule_manifest` 拒绝该文件并阻断 | 单元测试覆盖单句通过与多行/无指向失败 | Q1、Q3 |
| 规则或架构文档相对链接失效 | 重命名或移动文档导致 Markdown 相对路径不可达 | `check_links` 列出所有断链并返回非零退出码 | 单元测试覆盖断链检测与全仓现行链接为 0 断链 | Q3 |
| 无跨仓凭据环境下离线运行 CI | GitHub Actions 仅提供默认单仓 `contents: read` 权限 | 全部守卫与单元测试不发起任何网络请求且正常通过 | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) 无额外 Secret 引用且运行成功 | Q2 |
