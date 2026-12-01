# T12 候选建议

## 1. 结论

**建议进入 T12（独立发布验收并冻结候选）**。依据：

- 六目录联合 **692 passed / 6 skipped / 1 deselected**；integration/ABI/offline/datahelper/monitor 全绿；
- P0：0；P1：全部关闭（D-1..D-4）或用户决策接受并限定环境（D1）；
- F10 D9/D10、历史 A–D 均有代码 + 测试/复核双证据；
- 无未决需要修的缺陷。

## 2. 进入 T12 的前置条件（建议由 T12 owner 逐条确认）

1. **候选物固定**：以本报告的工作区为候选，冻结提交后记录 commit/tag 与镜像 digest（ryzen 重建）；
2. **D1 范围声明**：ryzen 内网放松仅限该验收环境；公网/生产必须保持 loopback（`127.0.0.1:`）。发布说明显式写出，避免被复制；
3. **T09 观察 1 产品口径**：15:00 后同价同量续期快照是否折叠/静默，需在 T12 前定口径（改下游过滤或维持现状并写入已知行为），**不能用测试补丁掩盖真实数据**；
4. **D6 workaround 写入运维文档**：多数据集要分批 `sync`（`--dataset` 会施于该次所有 `--input`）；
5. **D3 收集问题不作为阻塞**：`pytest tests` 仍有 2 个既有收集错误（abi 同名、analytics pytest_plugins），发布验收使用显式目录集合；
6. **残留与清理**：`docker compose -f compose.eltdx.yaml down`（不带 `-v`），确认 `market-data` 卷与 `/var/lib/wtpy/storage/eltdx` 状态符合预期。

## 3. T12 最小复核集合（建议原样执行并留日志）

```bash
P=.venv/Scripts/python.exe
$P -m pytest tests/integration/eltdx_parser tests/integration/eltdx_history \
   tests/integration/eltdx_f10 tests/integration/eltdx_end_to_end \
   tests/unit/eltdx_common tests/docker_runtime -q \
   --deselect tests/docker_runtime/test_compose_contract.py::test_ports_are_published_on_loopback_only
$P -m pytest tests/integration tests/abi tests/integration/offline tests/datahelper tests/monitor -q
# ryzen 上（T08 口径）：
docker compose -f compose.eltdx.yaml up -d --build
docker compose -f compose.eltdx.yaml exec datakit python -m wtpy.apps.eltdx_f10.cli verify \
  --root /var/lib/wtpy/storage/eltdx --require-attachment-files
```

## 4. 风险与建议跟踪项

| 项 | 级别 | 建议 |
| --- | --- | --- |
| D1 monitor 端口（接受） | P1（环境例外） | 公网部署前必须改为 loopback 或前置鉴权；发布说明写清 |
| T09 15:00 续期快照 | P2（口径未定） | T12 内定口径；若维持现状，写入「已知行为」并给下游去重建议 |
| D6 `--dataset` 强加 | P3 | 运维文档写明分批调用；可选在 T04 增加 `--dataset-map`（不进本次发布） |
| 历史旧窗口线性分页 | P3 | 限速下首轮回补耗时随窗口线性增长；建议在 T12 记录回补耗时基线 |
| 诊断接口形态不一致（T11-O1） | P3 | 可选整理为 property，不阻塞 |
| 锚点两条路径口径（T11-O2） | P3 | 已在 `docs/ELTDX.md` 6.2 写明，T12 复核文档一致性即可 |
