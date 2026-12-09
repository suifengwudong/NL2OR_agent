# 上下文检查：LLM 如何得知不同的 OR 模型？

## 结论

**不是把所有 OR 模型硬编码进系统提示词，而是让 LLM 用自然语言关键词按需检索模型库。**

当前路径是两阶段检索：

```text
search_model_library("选址 容量")   → 候选模型索引 + 可组合块
describe_model("capacitated_facility_location") → 该模板的必需块、目标块、参数、变量
```

模型库本身（`models.json` / `constraint_blocks.json`）不进入系统提示词；提示词只包含检索协议、IR 格式和建模规则。这样库从 21 个模板扩到 100 个时，提示词长度不变。

> 注意一个容易误判的边界：提示词里仍会出现少量**示例 id**（如“不要把 `weighted_service_distance_objective` 这类内部 id 写进答复”）和**参数名**（如 `opening_budget`）。它们是个别示例，不是目录；审计脚本会区分“示例出现”与“完整目录被列出”。

## 这对两条 what-if 路径意味着什么

| 路径 | 模型知识从哪来 | 上下文检查的作用 |
|---|---|---|
| 正向（software→model→LLM） | 模型知识在代码与 pattern 表里，software 直接组合 | 确认提示词没有偷偷塞回整库；正向不依赖 LLM 记住模型 |
| 反向（LLM→model→LLM） | LLM 必须通过检索知道有哪些块/目标可组合 | 检索能力是反向路径的前提；日志证明 LLM 确实在查库 |

因此上下文检查不是“实现细节”，而是反向路径能否成立的前置条件。

## 代码证据

| 证据 | 位置 | 说明 |
|---|---|---|
| 提示词只由三部分组成 | `core/prompt_loader.py:34-57` | `system.prompt.md` + `workflow.<mode>.prompt.md` + `problem_ir_format.prompt.md`，不读取模型库 |
| 提示词明确要求先检索 | `prompts/system.prompt.md` “Model identification” 段 | `search_model_library("题面关键词")` → `describe_model(model_id)` |
| 检索实现 | `core/model_library.py:52-207` | `search_entries` 做关键词命中与有界排序；`describe_model` 返回单个模板骨架；两者都不带 LaTeX 公式 |
| 工具层 | `tools/model_library_tool.py` | 只是 HAMLET `Tool` 的薄封装 |
| 回归测试 | `tests/test_agent.py:81-106` | 把块目录替换成 150 个合成块，`load_system_prompt("automatic")` 必须逐字不变 |
| 当前审计 | `core/context_audit.py` + `benchmarks/audit_context.py` | 统计提示词长度、库规模、提示词中出现的 id 数、是否整目录列出 |

关键测试的判据不是“提示词里有没有出现某个词”，而是**目录规模变化时提示词字节不变**：

```python
plain = load_system_prompt("automatic")
with patch("core.ir_catalog._BLOCKS_PATH", big):   # 150 个合成块
    loaded = load_block_catalog(big)
    assert len(loaded["blocks"]) == 150
assert load_system_prompt("automatic") == plain
```

## 运行时日志证据

原始文件已复制到 `issues/2026-12-09-what-if/context-audit.md`：

- `issues/2026-12-09-what-if/context-audit.mdlatency_probe.json`
- `issues/2026-12-09-what-if/context-audit.mdlatency_probe.out`
- `issues/2026-12-09-what-if/context-audit.mdbench_t3_old_prompt_head.txt`
- `issues/2026-12-09-what-if/context-audit.mdbench_t3_old_catalog.txt`

### 1. 当前实现：LLM 实际发起了自然语言检索

`latency_probe.json`（2026-11-13）记录了一次真实回合的事件流：

```text
turn1  llm  generate             in=4049 out=96
turn1  tool search_model_library
turn1  tool search_model_library
turn1  tool describe_model
turn1  llm  generate             in=4395 out=51
turn1  tool search_model_library
turn1  tool describe_model
turn1  llm  generate             in=4881 out=1167
turn1  tool validate_problem_ir
turn1  llm  generate             in=7147 out=343
turn1  tool model_math
turn1  tool final_answer
turn2  llm  generate             in=7997 out=138
turn2  tool solve_ir
```

输入 token 从 4049 增长到 4395、4881、7147，正是检索结果和 IR 逐步进入上下文的过程。这说明模型不是从系统提示词里“读到”模板，而是在回合中**主动用关键词查询**。

### 2. 历史对照：旧实现确实硬编码过目录

`bench_t3.txt`（2026-10-26，旧版 benchmark 日志）的提示词里有：

```text
### Canonical block_id catalog

| block_id | category | 必填参数 |
|----------|----------|----------|
| `assign_each_demand_once` | assignment | — |
| `assignment_availability` | assignment | availability |
...
| `weighted_service_distance_objective` | objective | distance |
```

并且旧提示词的工具列表只有 `validate_problem_ir` / `model_math` / `solve_ir` / `run_solver`，没有 `search_model_library`。这是“硬编码上下文”的历史证据，也说明 2026-11-12 的检索化改动改变了实现路径。

## 当前审计输出

运行：

```bash
cd nl2or_agent
uv run python benchmarks/audit_context.py
```

本次结果（context audit stdout）：

```text
interactive: prompt 19380 chars; bank 21 concrete models / 1 family / 27 blocks
             model ids named: 2 (assignment, knapsack)
             block ids named:  3 (examples only)
             full catalog in prompt: False
             catalog formula leaked: False
automatic:   prompt 18984 chars; same bank; full catalog in prompt: False
```

检索探针 `"选址 容量"` 返回 `capacitated_facility_location` 等 8 个候选；`describe_model` 返回该模板的必需块（`assign_each_demand_once`、`link_assignment_to_open`、`facility_capacity`）与目标块。这是“自然 query → 结构化骨架”的直接输出证据。

## 复现命令

```bash
cd nl2or_agent
uv run pytest tests/test_agent.py::TestLoadSystemPrompt::test_prompt_size_is_independent_of_the_block_catalog -q
uv run python benchmarks/audit_context.py
uv run python -m json.tool ../issues/2026-12-09-what-if/context-audit.mdlatency_probe.json | Select-Object -First 80
```

## 结论如何影响后续设计

- 新增模型/块**不需要改系统提示词**，只需要进入模型库并补可执行语义；检索会按关键词发现它。
- 模型库的“丰富性”因此可以独立于提示词预算增长：维护层扩块，建模层通过组合产生新模型。
- 反向路径的 LLM 语义生成必须建立在检索之上；不能把整库重新塞回提示词。
