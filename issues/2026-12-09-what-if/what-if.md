# What-if 的两条路径：正向（software）与反向（LLM）

## 1. 定义

这里的“正向/反向”指 **what-if 模型由谁生成**，不是推理方向。

```text
正向：fixed what-if pattern → software 组合 model → LLM 解释
反向：用户语义 → LLM 生成 model → 校验/求解 → LLM 解释
```

| | 正向 | 反向 |
|---|---|---|
| 谁生成 what-if 模型 | software，按固定范式 | LLM，按语义理解 |
| 模型来源 | 模型库 + 当前 IR + pattern | LLM 读取题面/模型库后提出变更 |
| LLM 角色 | 下游：解释结果 | 上游 + 下游：生成模型并解释 |
| 信息流 | software → model → LLM | LLM → model → LLM |
| 典型问题 | “p 从 1 到 5 各是多少”“容量 ±20% 会怎样” | “如果加一条预算约束会怎样”“换一个更公平的目标会怎样”“把需求结构改一下会怎样” |
| 关键能力 | 范式库、确定性组合、可复现 | 语义理解、模型库检索、结构生成、校验 |
| 主要风险 | 范式覆盖不到 | LLM 生成的模型语义错误/不可执行 |

## 2. patch 不是“修改模型”

必须区分三类对象：

| 对象 | 变更内容 | artifact | 是否模型修改 |
|---|---|---|---|
| 数据情景 | 只改参数/数据值（p、容量、预算、需求、成本） | `patch_*` | **否** |
| 结构情景 | 增删约束块、切换目标函数 | `model_*`（kind=scenario/composed） | **是** |
| 库模板 | 把一个组合晋升为新的 `models.json` 条目 | 人工维护 | 是（库层面） |

因此：

- `create_model_patch` + `solve_ir` 只处理**数据情景**，不改变模型骨架；
- 只有约束块/目标变化才叫模型修改，必须走 `validate_problem_ir`；
- 文档和 UI 不再把 patch 称为“模型版本”。

## 3. 正向：software 组合固定范式

入口：

```python
what_if(action="plan_forward", base_model_id="model_...", profile="standard", max_scenarios=8)
```

固定 pattern 由 `core/what_if_plan.py::PATTERNS` 声明，当前包括：

| pattern | 类型 | 触发条件 |
|---|---|---|
| `p_sweep` | 数据 | 有 `p` |
| `capacity_scale` | 数据 | 有 `facility_capacity` |
| `budget_scale` | 数据 | 有 `opening_budget` |
| `distance_limit_scale` | 数据 | 有 `service_distance_limit` |
| `fixed_cost_scale` | 数据 | 成本型目标 + `fixed_cost` |
| `scalar_capacity_scale` | 数据 | 有 `capacity` |
| `demand_scale` | 数据 | 有 `demand` |
| `add_capacity_block` | 结构 | 有 `facility_capacity` + `demand` 且未启用该块 |
| `add_budget_block` | 结构 | 有 `fixed_cost` + `opening_budget` 且未启用该块 |
| `add_distance_limit_block` | 结构 | 有 `distance` + `service_distance_limit` 且未启用该块 |

规则：

- 数据 pattern 产出 `patch_*`；结构 pattern 产出 `model_*`。
- 结构 pattern 先 `compose_ir` + `validate_problem_ir`，不合法直接跳过。
- 计划有上限（默认 8），按轴轮转取样，避免被单一参数族占满。
- 方向断言（如 p 增大时目标值应非增）只产生 warning，不阻断。

执行：

```python
what_if(action="plan_forward", ...)          # 生成 pending proposal
review_proposal(proposal_id=..., decision="approved")
what_if(action="run_forward", proposal_id=...) # 逐个 patch/model → solve → 对比表
```

## 4. 反向：LLM 生成 what-if 模型

入口：

```python
compose_model(
    base_model_id="model_...",
    change_type="structural",        # data_only | structural
    add_blocks_json=["opening_budget"],
    parameters_json={"opening_budget": 30},
    intent="预算约束下的覆盖率分析",
    rationale="题面明确给出预算上限",
    expected_effect="覆盖率可能下降，但方案可执行",
    comparability="目标块不变，可与基准比较",
)
```

行为：

1. 校验并生成 pending `proposal_*`，不落盘模型；
2. 返回 `preview`：块增删、目标变化、参数变化、是否模型修改；
3. 用户批准后：

```python
review_proposal(proposal_id=..., decision="approved")
compose_model(proposal_id=..., apply=True)
```

4. `change_type="data_only"` → `patch_*`，`model_modified=False`；
5. `change_type="structural"` → `model_*`（kind=composed），`model_modified=True`；
6. `apply=True` 后自动求解；`promote=True` 再生成一个 pending `library_promotion` proposal。

边界：

- 只允许模型库中的块/目标；不能发明库外约束。
- 数据变更走 `parameters_json`；结构变更走 `add_blocks_json` / `remove_blocks_json` / `objective_block`。
- 第一版不允许增删实体集合，只允许参数值、块、目标。
- LLM 生成的模型必须通过 `validate_problem_ir` 与 `validate_scenario`；失败则提案不能批准。

## 5. 两条路径的共同点

| 共同设施 | 作用 |
|---|---|
| `proposal_*` | HITL：分析 → 批准 → 应用 |
| `validate_problem_ir` | 结构合法性、骨架、参数 |
| `validate_scenario` | 数据补丁骨架不变；结构情景可比性 |
| `solve_ir` | 求解并做 L3 解校验 |
| `model_*` / `patch_*` / `solve_*` | 不可变 artifact，带 `source.authoring` |
| `review_proposal` | 批准/拒绝记录 |

`source.authoring` 取值：

- `software_pattern`：正向；
- `llm_semantic`：反向。

## 6. 与原接口的关系

- `create_model_patch` + `solve_ir`：保留，单数据情景原语；
- `validate_problem_ir(kind="scenario")`：保留，手工结构模型入口；
- `what_if(plan_forward/run_forward)`：正向固定范式；
- `compose_model`：反向 LLM 语义生成；
- 删除 goal search（目标反解）；它不是本设计的指标。

## 7. 验收

```bash
cd nl2or_agent
uv run pytest tests/test_what_if_plan.py tests/test_validation.py -q
uv run pytest tests/test_what_if.py -q
uv run python benchmarks/run_benchmark.py --mode what_if
```

测试覆盖：

- 正向 pattern 计划有界、带 pattern 标签；
- 数据 pattern 只产生 patch；结构 pattern 产生 model；
- 反向 data_only 提案是 patch，`model_modified=False`；
- 反向 structural 提案未批准不能落盘；
- 批准后 structural 产生 composed model，块集合包含新增块；
- 拒绝的 proposal 不能应用；
- 晋升只生成 pending `library_promotion`，不写 `models.json`。
