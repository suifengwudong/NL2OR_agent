# 2026-12-09 What-if / Validation / Model Library 笔记

这些是工作笔记，不放进 `docs/`，避免把稳定设计文档变成流水账。约定性内容已收敛到：

- `docs/AGENT.md` 第 1、12–15 节
- `docs/flowchart.md`
- `report/flowcharts.md`

详细材料：

| 文件 | 内容 |
|---|---|
| `what-if.md` | 正向（software pattern）与反向（LLM 生成模型）两条路径；patch vs model；`compose_model` proposal 流程 |
| `validation.md` | L0–L4：库、IR、数据补丁/结构情景、解、答复 |
| `model-library.md` | 维护层 vs 建模层的丰富性；162 个组合候选；库晋升 |
| `context-audit.md` | LLM 如何得知 OR 模型；自然检索 vs 历史硬编码；日志证据 |

相关输出：

- `report/context_audit.md`
- `report/library_richness.md`
- `report/evidence/`
- `report/IMPLEMENTATION_REPORT.md`
- `report/flowcharts.md`
