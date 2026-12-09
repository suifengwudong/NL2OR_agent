# Validation：从 IR 校验到“这个解真的可行”

## 1. 为什么不止 `validate_problem_ir`

`validate_problem_ir` 回答“这个模型结构是否合法”：块 id、骨架、参数维度、未读参数。它不回答：

- 数据补丁是否偷偷改了块集合或目标？
- 求解器返回的变量值是否真的满足约束？
- 最终答复里的目标值是否来自它引用的 solve artifact？
- 模型库本身是否还有悬空引用、缺可执行语义的块？

因此把 validation 拆成五层，统一报告形状：

```json
{
  "valid": true,
  "issues": [
    {"level": "error|warning", "code": "V-...", "message": "...", "evidence": {}}
  ]
}
```

`error` 阻断结论；`warning` 展示给用户并记录。所有层共用这个形状，HITL 方案里直接内联。

## 2. 五层

| 层 | 函数 | 检查内容 | 阻断? |
|---|---|---|---|
| L0 库 | `core.validation.validate_library` / `core.library_audit.library_report` | schema、重复 id、悬空块/模型引用、目标 sense、可执行语义、元数据完整性 | 是 |
| L1 IR | `core.ir_validate.validate_problem_ir`（已有） | 归一化、骨架、维度、未读参数、缺数据 | 是 |
| L2 情景 | `core.validation.validate_scenario` | 数据补丁不得改块集合/目标/实体；覆盖键必须可读；结构情景（模型修改）与基准可比性 | 是（补丁）/ warning（结构不可比） |
| L3 解 | `core.validation.verify_solve` | 用变量值重建 PuLP 模型，重算目标、逐条检查约束、检查变量域 | 是 |
| L4 答复 | `core.validation.validate_answer` | 答复中的 `Objective:` 数字必须匹配所引用的 solve artifact | 是 |

### L3 的实现要点

不复制一套公式，而是用**同一个 `build_model`**：

1. `build_model(ir)` 重建模型；
2. 把 `SolveResult.variables` 写回 PuLP 变量（求解器省略的零值按 0 处理）；
3. `prob.objective.value()` 与返回目标值比较（容差 `1e-6`）；
4. 逐条检查 `prob.constraints` 的标准化残差（`<= 0` / `>= 0` / `= 0`）；
5. 检查 0-1 变量与下界。

这样验证器和求解器共享唯一语义源，不会出现“公式改了但校验器没改”的漂移。

### L2 的语义

- `kind="parameter_patch"`：**数据补丁**，块集合、目标块、sense、实体集合必须与基准一致；`overrides` 的键必须属于该模型可读参数。数据补丁不是模型修改。
- `kind="structural"`：**模型修改**，允许块/目标变化；若目标块或方向与基准不同，给 `V-SCEN-INCOMPARABLE` warning，禁止直接相减。

### L4 的语义

`agents/runtime.py` 在展开占位符后调用 `validate_answer`：

- 答复没有 Objective 数字但引用了 solve → warning；
- 有 Objective 数字但没有引用 solve → error；
- 数字与引用 solve 不一致 → error，并触发一次同轮修复提示。

## 3. 接入点

| 位置 | 行为 |
|---|---|
| `tools/solve_ir_tool.py` | 求解后立即 `verify_solve`；error 直接返回“求解结果校验失败”，不生成可引用结果；warning 附在输出末尾，并写入 solve artifact 的 `validation` |
| `tools/what_if_tool.py` | 正向：计划阶段逐个 `prepare_overrides` + `validate_scenario`；结构 pattern 先 `validate_problem_ir` |
| `tools/compose_model_tool.py` | 反向：提案阶段做数据补丁/结构模型校验；应用阶段重新校验并落盘 |
| `agents/runtime.py` | 最终答复的 Objective 声明检查 |
| `core/proposals.py` | proposal 保存创建时的 validation，审批时可见 |
| `benchmarks/library_audit.py` | 离线审计模型库 |

## 4. 错误码

| 码 | 含义 |
|---|---|
| `V-LIB-REF` / `V-LIB-META` | 模型库引用错误 / 元数据缺失 |
| `V-SCEN-SKELETON` | 数据补丁改了块集合 |
| `V-SCEN-OBJECTIVE` | 数据补丁改了目标 |
| `V-SCEN-ENTITIES` | 数据补丁改了实体 |
| `V-SCEN-KEY` | 覆盖键不可读 |
| `V-SCEN-INCOMPARABLE` | 结构情景目标不同，不能直接比较 |
| `V-SCEN-SAME` | 结构情景与基准指纹相同 |
| `V-SOLVE-BUILD` | 无法重建模型 |
| `V-SOLVE-DOMAIN` / `V-SOLVE-BOUND` | 变量域/下界违反 |
| `V-SOLVE-OBJECTIVE` | 目标值重算不一致 |
| `V-SOLVE-CONSTRAINT` | 约束违反 |
| `V-SOLVE-NO-SOLUTION` | 非最优，无可行解可核对（warning） |
| `V-ANS-NO-SOLVE` | 有 Objective 数字但没有 solve |
| `V-ANS-OBJECTIVE` | Objective 数字与 solve 不一致 |
| `V-WHATIF-DIRECTION` | 方向断言违反（warning） |

## 5. 测试

```bash
cd nl2or_agent
uv run pytest tests/test_validation.py -q
uv run pytest tests/test_what_if_plan.py -q
uv run pytest tests -q
```

`test_validation.py` 覆盖：

- 真实解通过；
- 篡改目标值被 `V-SOLVE-OBJECTIVE` 抓住；
- 全部 `x2=1` 的伪造解被 `V-SOLVE-CONSTRAINT` 抓住；
- 数据补丁改骨架被拒；
- 覆盖不可读键被拒；
- 答复数字与 solve 不一致被拒。

## 6. 与 HITL 的关系

validation 是 HITL 的输入，不是替代品：

- `error`：方案不能批准，agent 必须修正；
- `warning`：方案可以批准，但用户要在方案里看到；
- 人工审批记录在 `proposal_*.json`，与 validation 一起构成可追溯链。

## 7. 已知边界

- `verify_solve` 只验证“返回的变量值满足模型”，不证明全局最优；最优性仍由求解器 `Optimal` 状态负责。
- 结构情景与基准目标不同时，只给不可比 warning，不做数值相减。
- 答复校验是**结构化声明**级别（Objective 行、占位符、命名引用）；不对自由散文里的每个数字做全量抽取，避免误报。
- 模型库审计检查“可执行语义存在”，不替代每个块的行为测试；块级测试仍在 `tests/` 与 benchmark 中。
