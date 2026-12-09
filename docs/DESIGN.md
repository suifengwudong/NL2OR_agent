# NL2OR 设计文档（实现对照，2026-12-09）

> 本文描述**当前代码的实际结构**。约定性规则以 `docs/AGENT.md` 为准；流程图见 `docs/flowchart.md` 与 `docs/flowchart.md`。
>
> 旧版设计中的 FastAPI + jq + SQLite + 手写 Gurobi 代码生成已不再使用；当前实现基于 HAMLET CodeAgent、NiceGUI、JSON artifact 与 PuLP/Gurobi 求解器。

## 1. 系统定位

**NL2OR** 是一个将自然语言运筹学问题转化为数学模型并自动求解的智能体系统，定位为“端到端教学型 NL2OR 选址/运筹建模工作台”。

输入：

- 自然语言问题描述（建模语义：模型类型、目标、约束、参数）；
- 结构化数据（实体、需求、距离/成本矩阵、容量、预算等，放在 IR 的 `parameters` 中）。

输出：

- 自然语言解释（面向学习者）；
- 权威数学模型（Markdown + LaTeX）；
- 求解结果与结果报表；
- 可追溯的 model/patch/solve/proposal artifact。

## 2. 分层架构

| 层 | 组件 | 当前实现 |
|---|---|---|
| View | CLI / Web | `src/main.py`（`--mode cli/web`）；`src/web/app.py` NiceGUI 工作台（对话 / 模型 / 代码三视图） |
| Agent | 交互核心 | HAMLET `CodeAgent`（`src/agents/nl2or_agent.py`）；`src/agents/runtime.py` 负责单回合、流式事件、会话与占位符展开 |
| Agent | 工作流 | `prompts/system.prompt.md` + `workflow.<interactive|automatic>.prompt.md` + `problem_ir_format.prompt.md` |
| Tools | Agent 接口层 | 10 个项目工具（检索、校验、补丁、求解、what-if、审批、组合、文档、脚本） |
| Core | 处理引擎 | IR 归一化/校验、块语义、模型库检索、报表、数学文档、validation、proposals、what-if pattern、composition、库审计、上下文审计 |
| Data | 模型库 | `data/model_bank/{models,constraint_blocks,objective_blocks,what_if_patterns}.json`；覆盖清单在 `benchmarks/location_coverage.json` |
| Data | 会话存储 | `data/workspace/sessions/<id>/`：`conversation.jsonl`、`artifacts/`、`code/` |
| External | LLM | LiteLLM（通过 `HAMLET_MODEL_ID` 切换提供商） |
| External | 求解器 | PuLP/CBC（默认）；Gurobipy 可选；`run_solver` 仅作库外块/手写代码退路 |

### 2.1 模块图

```mermaid
flowchart LR
    User((用户)) <--> HITL[HITL 审批<br/>proposal_*]
    HITL <--> Agent[CodeAgent<br/>交互核心]
    Agent <--> LLM[(LLM<br/>LiteLLM)]
    Agent --> Tools[工具层]
    Tools --> Retrieve[模型检索<br/>search_model_library<br/>describe_model]
    Tools --> IR[IR 校验<br/>validate_problem_ir]
    Tools --> Forward[正向 what-if<br/>software pattern]
    Tools --> Reverse[反向 what-if<br/>LLM 生成模型]
    Tools --> Compose[模型组合<br/>compose_model]
    Tools --> Solve[求解器<br/>PuLP / Gurobi]

    Retrieve <--> Bank[(模型库<br/>models.json<br/>constraint_blocks.json)]
    IR <--> Bank
    Compose <--> Bank
    Forward --> Solve
    Reverse --> Solve
    IR --> Solve
    Solve --> Artifacts[(会话 artifacts<br/>model_* / patch_*<br/>solve_* / proposal_*)]
    Artifacts --> Runtime[运行时<br/>占位符 / AnswerManifest]
    Runtime --> Agent
    Compose --> Artifacts
    Forward --> Artifacts
    Reverse --> Artifacts
```

### 2.2 工具全集

| 工具 | 职责 |
|---|---|
| `search_model_library(keywords)` | 两阶段检索第一阶段：候选模型 + 可组合块（有界） |
| `describe_model(model_id)` | 两阶段检索第二阶段：单个模板的必需块、目标、参数、变量 |
| `validate_problem_ir(ir, ...)` | 归一化、骨架/维度/参数校验，保存 model artifact |
| `create_model_patch(base_model_id, overrides)` | 只改数据/参数，生成 `patch_*`（不是模型修改） |
| `model_math(ir)` | 渲染数学模型文档（Markdown + LaTeX） |
| `solve_ir(ir, model_artifact_id=...)` | 按块语义构建 PuLP 并求解，写 solve artifact |
| `run_solver(code)` | 库外块/手写代码退路，要求 `Objective: <值>` 输出 |
| `what_if(action=plan_forward/run_forward/list_proposals)` | 正向：software 按固定 pattern 组合情景 |
| `review_proposal(proposal_id, decision)` | HITL：批准/拒绝方案 |
| `compose_model(...)` | 反向：LLM 生成 `data_only`/`structural` 提案，批准后应用 |
| `final_answer(...)` | HAMLET 内置最终答复 |

## 3. 核心数据契约

### 3.1 Problem IR

IR 是跨模块共享的模型结构，不承担执行逻辑：

| 字段 | 作用 |
|---|---|
| `problem_families` | 声明的族/模板 id（`{id}` 列表） |
| `entities` | 索引集合（`I` / `J` 的 size、ids） |
| `parameters` | 只放被启用块或目标块读取的数值数据 |
| `constraint_blocks` | 约束块列表：`block_id` + 块参数 + 可选说明 |
| `objective` | 目标块 `block_id` + `sense`（minimize/maximize） |
| `custom_constraints` | 题面额外、库无法表达的限制（文本） |
| `missing_data` | 缺失数据说明 |

IR 的归一化/校验在 `src/core/ir_normalize.py` / `src/core/ir_validate.py`；指纹在 `src/core/problem_ir.py::fingerprint`。

### 3.2 模型库

- `models.json`：模板（preset）与族；字段 `class` / `inherits` / `blocks` / `objective_block` / `parameters` / `optional_blocks`。
- `constraint_blocks.json`：约束块；字段 `category` / `math` / `parameters` / `typical_models` / `requires_one_of`；
- `objective_blocks.json`：目标块；字段 `sense` / `math` / `parameters` / `requires_blocks` / `requires_one_of_blocks` / `typical_models`。
- 块的可执行语义唯一实现于 `src/core/block_model.py`（`CONSTRAINT_BUILDERS` / `OBJECTIVE_BUILDERS`）。
- 当前规模：21 个具体模型、1 个族、27 个块、17 个可执行模板。

### 3.3 会话 artifact

| artifact | 内容 | 说明 |
|---|---|---|
| `model_<id>.json` | 完整模型（validation report + normalized IR + fingerprint） | `kind=baseline/scenario/composed/legacy` |
| `patch_<id>.json` | `base_model_ref` + `overrides` | 只改数据/参数，不是模型修改 |
| `solve_<id>.json` | 状态、目标值、变量、文本、model_ref、validation | 每次求解不可变 |
| `proposal_<id>.json` | 方案类型、payload、validation、审批状态 | HITL：pending/approved/rejected/applied |
| `state.json` | `baseline_model` / `baseline_solve` | 基准指针 |
| `conversation.jsonl` | 用户/助手消息 + `AnswerManifest` 引用 | 回答追溯 |

`source.authoring` 记录模型作者路径：

- `software_pattern`：正向；
- `llm_semantic`：反向。

### 3.4 AnswerManifest 与占位符

- 最终答复不手抄公式/报表；使用 `[MODEL_MATH]` / `[SOLVE_RESULT]` 占位符。
- `src/core/output_format.py::expand_placeholders` 在运行时从 baseline artifact 填充；命名引用支持 `[MODEL_MATH:name]` / `[SOLVE_RESULT:name]`。
- `src/core/answer_manifest.py` 把本轮引用的 model/solve id 写入 `conversation.jsonl` 的 assistant entry。

## 4. 主循环

### 4.1 一次回合

```text
用户输入
  → src/agents/runtime.py::run_turn
  → CodeAgent 多步推理（单个 python 代码块 / 工具调用）
  → search_model_library / describe_model（按需）
  → 构建 Problem IR
  → validate_problem_ir（归一化、骨架、参数）
  → [interactive] 用户确认；[automatic] 直接继续
  → solve_ir（块语义 → PuLP → [RESULT] Objective）
  → 结果报表 / 数学模型
  → final_answer 写 [MODEL_MATH] / [SOLVE_RESULT]
  → 运行时展开占位符 + L4 答复校验
  → 写入 conversation.jsonl / artifacts
```

### 4.2 模式

| 模式 | 行为 | 适用 |
|---|---|---|
| `interactive`（默认） | 每个用户回合推进一个步骤：解析 → 用户确认 → 求解 / what-if | 需求含糊、需要逐步核对 |
| `automatic` | 单回合内完成解析、校验、建模、求解 | 需求完整、一次性提交 |

模式只切换系统提示词中的 `workflow.<mode>.prompt.md`；会话记忆保留（`src/agents/nl2or_agent.py::apply_agent_mode`）。

## 5. 建模与求解

1. **检索**：模型库不进入提示词；`search_model_library` → `describe_model` 两阶段按需检索（详见第 9 节）。
2. **组合**：agent 按模板必需块 + 题面额外约束构建 IR；`custom_constraints` 只收库外限制。
3. **校验**：`validate_problem_ir` 检查骨架、维度、未读参数、缺数据；缺数据先反问，不编造。
4. **求解**：`solve_ir` 按 `constraint_blocks` + `objective` 构建 PuLP 模型；每个块只有一处可执行语义。
5. **结果**：`format_solution` / `render_report` 输出状态、目标值、决策、报表；`verify_solve` 重算目标/约束。
6. **退路**：仅当块无可执行语义或用户要求手写代码时，才用 `run_solver`。

## 6. 两条 what-if 路径

### 6.1 正向：software → model → LLM

由 `data/model_bank/what_if_patterns.json` 定义固定范式，`src/core/what_if_plan.py` 只负责执行：

- 数据 pattern：p 扫描、容量/预算/距离/需求/固定成本缩放；
- 结构 pattern：加容量块、加预算块、加距离上限块（仅当数据存在）。

```text
baseline
  → plan_forward（software 组合 pattern，写 pending proposal）
  → 用户批准
  → run_forward
      ├─ 数据 pattern → patch_* → solve_*
      └─ 结构 pattern → model_* → solve_*
  → 对比表 + 方向断言
```

### 6.2 反向：LLM → model → LLM

由 `compose_model` 承载：

```text
用户语义
  → LLM 检索模型库，生成结构化变更提案
  → compose_model 校验 + preview + pending proposal
  → 用户批准
  → compose_model(proposal_id=..., apply=True)
      ├─ data_only → patch_*
      └─ structural → composed model_* → solve_*
  → LLM 解释
```

规则：

- **patch 只改数据/参数，不是模型修改**；
- 只有新增/删除约束块或切换目标才是模型修改；
- 反向第一版不允许增删实体集合；
- 只允许模型库中的块/目标；
- `interactive` 使用 `stepwise`：未批准 proposal 不能 apply；`automatic` 使用 `end_to_end`：同一回合可执行 pending proposal；
- `promote=True` 只生成 pending `library_promotion` proposal，不直接写 `models.json`。

### 6.3 HITL

两个结构化层级，不是多档自治：

| 模式 | 策略 | 行为 |
|---|---|---|
| `interactive` | `stepwise` | 模型变更前展示 proposal/diff，等待用户确认；数据补丁可在模型确认后连续执行 |
| `automatic` | `end_to_end` | 同一回合完成 propose + apply；baseline 变更、库晋升仍不自动 |

| 阶段 | artifact | 是否改基准 |
|---|---|---|
| `plan_forward` / `compose_model` 提议 | `proposal_*`（pending） | 否 |
| `review_proposal(approved)` | proposal 状态更新 | 否 |
| `run_forward` / `compose_model(apply=True)` | patch/model/solve | 不移动 baseline，只新增情景 |
| `validate_problem_ir(baseline=True)` | baseline 模型 | 是，需用户明确确认 |
| `library_promotion` | pending proposal | 否，需维护流程批准 |

## 7. Validation 分层

| 层 | 实现 | 检查 | 阻断 |
|---|---|---|---|
| L0 库 | `src/core/validation.validate_library` / `src/core/library_audit` | 引用、可执行语义、元数据 | error |
| L1 IR | `src/core/ir_validate.validate_problem_ir` | 归一化、骨架、维度、未读参数 | error |
| L2 情景 | `src/core/validation.validate_scenario` | 数据补丁骨架不变；结构模型可比性 | error（数据补丁）/ warning（不可比） |
| L3 解 | `src/core/validation.verify_solve` | 用同一 `build_model` 重算目标、逐条约束、变量域 | error |
| L4 答复 | `src/core/validation.validate_answer` + `runtime` | Objective 数字与引用 solve 一致 | error |

`solve_ir` 求解后立即跑 L3；error 不生成可引用结果，warning 写入 solve artifact 的 `validation`。

## 8. 模型库丰富性

两个层次分开度量：

| | 维护层 | 建模层 |
|---|---|---|
| 内容 | 块、参数、可执行语义、兼容规则、测试 | 模板、合法组合、会话组合模型、晋升候选 |
| 指标 | 块数、类别覆盖、可执行覆盖率、元数据 | 模板数、合法组合数、benchmark 覆盖 |
| 当前 | 27 块，17 个可执行模板 | 173 个合法组合候选（85 块增量 + 88 目标替换） |

- `src/core/library_audit.py::candidate_compositions` 做组合空间普查；
- `benchmarks/location_coverage.json` + `benchmarks/location_coverage.py` 维护 location 覆盖清单（template / component / composable / unsupported），输出 stdout；
- `src/core/model_assembly.py::compose_ir` 只允许库内块/目标；
- `compose_model` 先 proposal，批准后落盘；
- 模板晋升必须人工审批、补测试/benchmark。

## 9. 上下文策略

模型库不进入系统提示词；LLM 通过两阶段检索知道有哪些模型：

```text
search_model_library("选址 容量")
  → 候选模型索引 + 可组合块
describe_model("capacitated_facility_location")
  → 必需块、目标、参数、变量
```

- 回归测试：150 个合成块注入后提示词字节不变（`tests/test_agent.py`）。
- 当前提示词约 19.4k 字符（interactive），库 19 模型/27 块，完整目录不在提示词。
- 运行时证据：`.scratch/latency_probe.json`（2026-11-13）显示 agent 实际调用检索工具；历史对照：`nl2or_agent/.scratch/bench_t3.txt`（2026-10-26）显示旧版硬编码目录。
- 详细审计见 `issues/2026-12-09-what-if/context-audit.md` 与 `issues/2026-12-09-what-if/context-audit.md`。

## 10. 运行与配置

```bash
cd nl2or_agent
uv sync
cp .env.example .env          # 填 HAMLET_MODEL_ID / OPENROUTER_API_KEY
uv run python src/main.py         # CLI
uv run python src/main.py --mode web
uv run python src/main.py --agent-mode automatic
```

关键环境变量：

```dotenv
HAMLET_MODEL_ID=openrouter/deepseek/deepseek-v4.1-flash
OPENROUTER_API_KEY=sk-or-xxx
HAMLET_REASONING=off          # 关闭思考 token
```

依赖：`minds-hamlet`、`litellm`、`pulp`、`gurobipy`、`nicegui`、`python-dotenv` 等（见 `pyproject.toml`）。

## 11. 测试与评测

```bash
uv run pytest tests/ -q
uv run python benchmarks/run_benchmark.py                 # T1 IR
uv run python benchmarks/run_benchmark.py --mode solver   # T2
uv run python benchmarks/run_benchmark.py --mode what_if  # T5
```

当前基线（2026-12-09）：

- 单元/集成测试：530 passed, 1 skipped；
- T2 求解：31/31；
- T5 情景：20/20；
- 组合空间：173 个可执行候选。

## 12. 扩展点

| 扩展 | 做法 |
|---|---|
| 新增约束语义 | 在 `constraint_blocks.json` 加约束块，在 `objective_blocks.json` 加目标块，在 `src/core/block_model.py` 加 builder，补测试 |
| 新增模板 | 在 `models.json` 加 preset；确保块/目标可执行；补 benchmark |
| 新增合法组合 | 用 `compose_model` 验证；稳定后按维护流程晋升 |
| 切换 LLM | 改 `HAMLET_MODEL_ID`，无需改代码 |
| 新增求解器 | 优先在 `src/core/block_model.py` 扩展；库外场景走 `run_solver` |
| 新增 UI 视图 | `src/web/views.py` 读 artifact，`src/web/app.py` 接线 |

## 13. 已知边界

- 反向路径是“LLM 生成 + 软件校验 + 人工批准”，不是通用逆优化；没有 goal search。
- 反向第一版只允许参数值、块、目标变化，不允许增删实体集合。
- `verify_solve` 验证返回变量满足模型，不证明全局最优；最优性由求解器状态负责。
- 模板晋升仍是人工流程，agent 不能直接写 `models.json`。
- Web 端 proposal 目前是文本审批 + 模型视图展示，没有图形化批准按钮。
- 173 个组合候选是规格级枚举，不保证每个都有现实意义；需数据校验与 benchmark 确认。

## 14. 与旧版设计的差异

| 旧版 | 当前 |
|---|---|
| FastAPI + Swagger | NiceGUI + CLI |
| `controller/` 状态机 | HAMLET CodeAgent + workflow 提示词 |
| jq 查询 JSON 模型库 | `src/core/model_library.py` 两阶段检索 |
| SQLite 会话 | 文件系统 `data/workspace/sessions/<id>/` |
| LLM 生成 Gurobi 代码 | `solve_ir` 按块语义构建 PuLP；`run_solver` 退路 |
| 全量模型库进提示词 | 检索按需，提示词大小与库规模解耦 |
| 单情景 what-if | 正向 software pattern + 反向 LLM 生成模型 + HITL |

---

> 本文是实现对照，不替代 `docs/AGENT.md` 的绑定约定；两者冲突时以 `docs/AGENT.md` 为准。
