# T11 最终 diff 审查

## 1. 本轮改动（只在我的写范围内）

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `tests/integration/eltdx_end_to_end/test_remediation_semantics_e2e.py` | 新增（6.8KB，5 用例） | 订阅 opt-in / 空 codes 不建连 / v1 老库错误口径 / 锚点优先级 / 锚点 raw JSON 落库 |
| `tests/integration/eltdx_end_to_end/test_docs_and_config_contract.py` | 修改 | 文档 token 守卫增加 `accept_engine_subscriptions`、`legacy_single_factor`、`anchor_source` |
| `docs/ELTDX.md` | 修改 | 新增 3.1 订阅语义；6.2 补 v1 老库口径与锚点 provenance；配置表补 `accept_engine_subscriptions`；故障排查加 2 行 |
| `docs/validation/eltdx/remediation/*` | 新增 | README、defect-ledger、retest-report、final-diff-review、t12-recommendation |
| `outputs/eltdx/remediation/logs/*` | 新增 | 8 份测试日志（命令 + 退出码 + `-rA` 明细） |

## 2. 未改动声明

- **产品代码零改动**：`wtpy/apps/*`、`deploy/docker/*`、`compose*.yaml`、`Dockerfile.eltdx` 本轮均未修改。
- 工作区其余变更来自 T01–T10 各 owner 的交付（`git status --short` 共 46 项），不属于 T11 的 diff。
- 未提交、未 push；未生成 `f10-att-*` 之类仓库根残留（复查为空）。

## 3. 自检

- 新增测试全部离线：不联网、不装 eltdx、不写仓库目录（pytest `tmp_path`）；`__pycache__` 在 `.gitignore` 覆盖内。
- 断言类型：行为断言（health gauges、`ignored_*` 方法、异常 `code/detail.reason`、raw JSON 字段），除 v1 老库用例直接构造最小 SQLite 文件外无 mock 泄漏。
- 文档 token 守卫保证 `docs/ELTDX.md` 与代码口径同源；改口径不更新文档会红。
