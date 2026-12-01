# datakit_eltdx — eltdx 行情接入示例

| 文件 | 作用 | 是否需要网络 |
| --- | --- | --- |
| `eltdx.yaml` | 实时解析器配置（demo 默认 `enabled: true`） | — |
| `runDT.py` | WtDtEngine + EltdxParser 实时行情 | 需要（主站 7709） |
| `run_history.py` | 历史 K 线回补到 DSB（转发 `wtpy.apps.EltdxHistory`） | 需要（或 `--source-factory` 指离线源） |
| `run_f10.py` | F10 SQLite：sync / verify / backup / 除权因子读回 | 不需要（用仓库夹具） |

## 快速开始

```bash
# 1) F10 + 除权因子（离线，任何机器都能跑）
python demos/datakit_eltdx/run_f10.py --root ./eltdx-f10-demo

# 2) 历史日线（需要 eltdx 与主站）
python demos/datakit_eltdx/run_history.py --codes SSE.600000 \
    --start 2024-01-01 --end 2026-11-29 --period day --root ./storage

# 3) 实时行情（需要 eltdx 与主站）
WTPY_ELTDX_CONFIG=demos/datakit_eltdx/eltdx.yaml python demos/datakit_eltdx/runDT.py
```

`data_root` 在 demo 配置里写的是容器路径 `/var/lib/wtpy/storage/eltdx`；本机跑
`run_f10.py` 时由 `--root` 决定，不会碰这个路径。

完整的配置/启动/停止/备份/回滚说明见 [docs/ELTDX.md](../../docs/ELTDX.md)。
