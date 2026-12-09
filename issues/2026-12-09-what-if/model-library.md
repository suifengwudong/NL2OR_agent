# 模型库：维护层的丰富 与 建模层的丰富

## 1. 两个“丰富”不是一回事

| | 维护层（library maintenance） | 建模层（model creation） |
|---|---|---|
| 内容 | 约束块、参数定义、可执行语义、兼容规则、测试、文档 | 模板（preset）、合法组合、会话内组合模型、晋升候选 |
| 增长方式 | 人工增加/修订块，补 `CONSTRAINT_BUILDERS` 与测试 | 由块组合派生，必要时晋升为模板 |
| 成本 | 每个新块都要维护公式、代码、测试、兼容性 | 组合本身成本低；错误组合由 validator 拦住 |
| 指标 | 块数、类别覆盖、可执行覆盖率、元数据完整率、测试/benchmark 覆盖 | 模板数、合法组合数、benchmark 覆盖、真实需求覆盖 |

当前基线（`report/library_richness.md`）：

```text
models / families / blocks: 19 / 1 / 26
executable templates: 15
candidate compositions: 162 (162 executable)
  block additions: 85
  objective alternatives: 77
```

**关键点**：`models.json` 里的 19 个模板不是模型空间的全部。模板是“有名字的常用组合”；真正的表达能力来自块集合与目标的组合。

## 2. 组合空间

`core/library_audit.py::candidate_compositions` 为每个可执行模板枚举：

1. **加一个可选块**：从模板/族的 `optional_blocks` 中取，检查类别冲突、`requires_one_of`、可执行语义；
2. **换目标块**：从同类别模型的 `typical_models` 中取，检查目标块的可执行语义与激活块（例如覆盖目标需要 coverage 激活块）。

候选去重后得到 162 个模型规格。它们还没有绑定数据，因此不会被直接求解；`compose_model` 在具体基准模型上验证并生成会话级 artifact。

示例：

```text
p_median + facility_capacity            （有容量 P-中位，但目标仍是加权距离）
p_median + opening_budget               （预算约束下的 P-中位）
maximum_covering + opening_budget       （预算最大覆盖）
facility_location + assignment_distance_limit
```

有些候选会匹配到已有模板（例如 `p_median` + `facility_capacity` + `total_service_distance_objective` 正好是 `capacitated_p_median`），此时 `compose_ir` 会把 `problem_families` 指向匹配模板；不匹配的保留基准族并给出“块通常用于其他模板”的 warning。

## 3. 组合与两条 what-if 路径

| 路径 | 谁生成模型 | 和模型库的关系 |
|---|---|---|
| 正向 | software 按固定 pattern | 从库里取 block/目标，机械组合；库越丰富，固定范式覆盖越多 |
| 反向 | LLM 语义生成 | LLM 检索库后提出组合；库是合法性边界，不是候选清单 |

两条路径都只能使用库内 block/目标；不能发明库外约束。反向生成的结构模型（`kind=composed`）与正向的结构 pattern 都走同一套 `compose_model` / `validate_problem_ir`。

## 4. 会话级组合：`compose_model`

反向路径的工具：

```python
compose_model(
    base_model_id="model_...",
    change_type="structural",
    add_blocks_json=["facility_capacity"],
    parameters_json={"facility_capacity": [100, 100, 100, 100, 100]},
    intent="题面有容量上限",
    rationale="每个设施的服务量不能超过容量",
)
```

行为：

- 复制 base 的实体与数据；
- 只允许模型库中的约束块/目标；
- 用 `validate_problem_ir` 完整校验；
- 生成 **pending proposal**，返回变更预览（块增删、目标变化、参数变化、是否模型修改）；
- 批准后 `apply=True` 才保存为 `kind="composed"` 的 model artifact 并求解；
- **不修改 baseline，不写 `models.json`**。

`change_type="data_only"` 时只生成 `patch_*`，`model_modified=False`，不算模型修改。

## 5. 库级晋升：从组合到模板

`compose_model(apply=True, promote=True)` 会再生成一个 `library_promotion` proposal，包含：

- base 模型与组合 delta；
- 完整 validation 报告；
- 建议名称。

维护流程（人工）：

1. 在 benchmark 用例上跑通，补 benchmark case；
2. 补块级/组合级测试；
3. 检查是否与现有模板重复或冲突；
4. 决定是新增模板，还是只作为文档中的示例；
5. 更新 `models.json` / `constraint_blocks.json`，同步 README 与 `docs/AGENT.md`。

这样“模型的可能性”不会被自动写入库，避免模型库被 LLM 污染；同时组合结果可以立即在会话中使用。

## 6. 什么时候该加块，什么时候该加模板

- **加块**：新的约束语义（如新的覆盖规则、新的容量形态），或现有块参数化不够。
- **加模板**：一组块 + 目标 + 参数约定经常一起出现，且需要一个人类可读的名字/关键词用于检索。
- **不加**：只是某个题目的数据不同（用参数/数据），或组合已经能被现有块表达（用 `compose_model`）。

这条规则对应两个层次的健康度：维护层不应为了“模型数量”膨胀；建模层不应为了“组合数量”绕过可执行语义。

## 7. 命令

```bash
cd nl2or_agent
uv run python benchmarks/library_audit.py
uv run python benchmarks/library_audit.py --candidates
uv run python benchmarks/library_audit.py --write ../report/library_richness.md
```

## 8. 与检索/上下文的关系

组合空间不进入系统提示词。Agent 仍然通过：

```text
search_model_library("容量 预算") → 候选模板 + 可组合块
describe_model("capacitated_p_median") → 必需骨架
compose_model(...) → LLM 生成组合（反向）
what_if(plan_forward) → software 按 pattern 组合（正向）
```

上下文检查见 `issues/2026-12-09-what-if/context-audit.md`：提示词长度不随库增长，组合候选只在需要时被检索/生成。

## 9. 已知边界

- 162 个候选是“规格级”枚举，不是“每个都保证有现实意义”；`compose_model` 的数据校验与 benchmark 才能确认可用性。
- 目标块替换的兼容性目前依赖 `typical_models` 启发式与激活块检查；更严格的兼容矩阵可以后续加入 `constraint_blocks.json`。
- 模板晋升仍是人工流程；没有自动写库的入口。
