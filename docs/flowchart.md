---
title: NL2OR系统流程图
author: suifengwudong
date: 2026-11-26
output:
    pdf_document:
        toc: true
---

# NL2OR系统流程图

## 模块图

```mermaid
flowchart TD
    subgraph nl2or[NL2OR系统]
        direction TB
        interactCore[交互核心]
        ir[(Problem IR\n归一化中间表示)]
        modelParser[模型库接口]
        solverInterface[求解器接口]
        codeGen[代码生成器]

        interactCore <--> ir
        interactCore <--> modelParser
        interactCore <--> solverInterface
        interactCore <--> codeGen
        ir <--> modelParser
        ir <--> codeGen
        ir <--> solverInterface
    end
    llm[(LLM)] <--> interactCore
    user((用户)) <--> interactCore
    modelParser <--> modelBank[模型库]
    solverInterface <--> solver[求解器]
    codeGen <--> localStorage[本地会话存储]
    ir <--> localStorage
    subgraph backEnd[后端/知识库]
        direction TB
        modelBank
        solver[求解器]
    end
```

## 活动图

```mermaid
sequenceDiagram
    participant User as 用户
    participant InteractCore as 交互核心
    participant IR as Problem IR（中间表示）
    participant LLM as LLM
    participant CodeGenerator as 代码生成器
    participant LocalStorage as 本地会话存储
    participant ModelParser as 模型库接口
    participant SolverInterface as 求解器接口
    participant ModelBank as 模型库
    participant Solver as 求解器
    loop 用户提问
        User->>InteractCore: 输入自然语言问题
        InteractCore->>LLM: 解析问题并组织数据发送
        LLM-->>InteractCore: 返回中间表示（Problem IR）
        InteractCore->>IR: 归一化并保存当前 IR
        IR-->>InteractCore: 返回当前 IR 版本
        InteractCore-->>User: 输出自然语言与 IR 摘要，追问确认
        User->>InteractCore: 可能的回复或确认
    end
    alt 判断一轮对话结束（常规任务）
        InteractCore->>LocalStorage: 存储对话历史与 IR 快照
        LocalStorage-->>InteractCore: 返回是否存储成功
    end
    alt 判断模型类型信息已确定
        InteractCore->>ModelParser: 请求与 IR 问题族匹配的模型信息
        ModelParser->>IR: 读取问题族与约束块
        IR-->>ModelParser: 返回结构化字段
        ModelParser->>ModelBank: 查询模型库
        ModelBank-->>ModelParser: 返回模型信息
        ModelParser-->>InteractCore: 返回模型信息
    end
    alt 判断模型信息缺失或不准确
        InteractCore->>LLM: 请求模型矫正
        LLM-->>InteractCore: 返回经矫正的 IR / 向用户请求添加模型信息
    end
    alt 判断需要生成代码
        InteractCore->>LLM: 请求代码生成
        LLM-->>InteractCore: 返回生成的代码/序列指令
        InteractCore->>CodeGenerator: 提交 IR 与模型信息
        CodeGenerator->>IR: 读取目标函数与约束块
        CodeGenerator->>LocalStorage: 存储生成的代码/指令
        LocalStorage-->>CodeGenerator: 返回是否存储成功
        CodeGenerator-->>InteractCore: 返回生成结果
    end
    alt 判断用户确认开始求解
        InteractCore->>SolverInterface: 提交 IR 请求求解
        SolverInterface->>IR: 读取归一化模型数据
        SolverInterface->>Solver: 调用求解器进行求解
        Solver-->>SolverInterface: 返回求解结果
        SolverInterface-->>InteractCore: 返回求解结果
    end
```

下面阐述各个模块的行为：
1. 交互核心：负责与所有的模块进行交互，主要交互对象分为三类：用户、LLM、处理模块（中间表示、模型库接口、求解器接口、代码生成器、本地存储）。交互核心的主要职责是协调各个模块之间的交互，确保系统能够顺利地完成用户的请求。最关键的是保证信息流的完整（即**有出有入**），并且在必要时进行**追问**以获取更多信息。
2. LLM：负责解析用户输入的自然语言问题，可以是远端调用（个人推荐），也可以是本地部署。这里主要是想运用大模型的语义理解能力来解析用户的输入（代替死板的规则解析）。
3. 代码生成器：负责将 Problem IR 与模型信息转换成具体求解器可执行的代码或适配指令，并且将其存储到本地会话存储中。这里说的指令像方法接口，此处的设计是为了能够在不同的求解器之间进行适配（即不同求解器可能需要不同的输入格式）。总而言之，其更像是一个抽象层，负责将中间表示转换成求解器能够接受的输入。
4. 本地会话存储：负责存储用户的对话历史、生成的代码/指令以及相关信息。可以采用数据库或者文件系统来实现（其实我觉的文件系统就够用了，不上大量的话不需要数据库）。
5. 模型库接口：负责与模型库进行交互，查询相关的模型信息。
6. 求解器接口：负责与求解器进行交互，调用求解器进行求解，并返回求解结果。
7. 模型库：负责存储各种模型的信息，可以是预先定义好的模型，也可以是用户添加的模型（必须要符合模型的规则以及“人类经验”的条件，也就是不能随意的添加，但必须要有这么个功能）。模型库的设计需要考虑到模型的分类、检索以及更新等功能。【具体的设计需要更多的实验】
8. 求解器：负责执行求解任务，可以是各种不同类型且具有统一接口（这里就涉及分发）的求解器。目前采用 Gurobi 作为开发使用的求解器。

### 中间表示（Problem IR）

中间表示是跨模块共享的数据契约，不承担执行逻辑。它把自然语言解析结果固定为可核对、可校验、可替换的结构，避免各模块直接消费 LLM 的自由文本。

- **内容**：问题族、索引集合、参数、决策变量、目标函数、约束块、库外规则与缺失数据。
- **生产者**：LLM 根据自然语言与数据集生成 IR。
- **维护者**：交互核心负责归一化、校验、版本保存与用户确认。
- **消费者**：模型库接口按问题族与约束块检索模板；代码生成器按 IR 生成求解器输入；求解器接口按归一化 IR 执行求解。
- **持久化**：本地存储保存 IR 快照，供会话恢复、模型对照与结果追溯。
- **边界**：IR 描述“模型是什么”，不包含具体求解器代码；求解器差异由代码生成器与求解器接口处理。库外规则以文本保留，进入人工或代码生成路径。

IR 的生命周期为：

```text
自然语言 + 数据集
        ↓
LLM 解析
        ↓
Problem IR
        ↓ 归一化 / 校验 / 用户确认
模型库匹配 → 代码生成 → 求解器
        ↓
IR 快照与结果进入本地存储
```

<!-- TODOs -->
> 知识库
> 流程：范例 / Example（具体化）
> MVC 架构
> Raw Resources --generate-> Wiki files <-structure-- Schema (style)
> **结构** + 建模 + 拆分的 tools (functions)
> "上下文"上动态拼接 `skill.md`，知识库

---

## HAMLET 实现映射

> 以下说明当前 `nl2or_agent/` 目录下的实现如何与本流程图对应，使用 [HAMLET](https://github.com/MINDS-THU/HAMLET) 框架（`minds-hamlet` 包）。

### 模块图 → HAMLET 组件

```mermaid
flowchart TD
    subgraph hamlet[HAMLET CodeAgent]
        direction TB
        codeAgent[CodeAgent\n交互核心 + 代码生成器]
        ir[(Problem IR\n归一化模型结构)]
        retrieve[search_model_library /\ndescribe_model\n模型库接口]
        validate[validate_problem_ir /\nmodel_math\n模型校验与文档]
        solverTool[RunSolverTool\n求解器接口]
        solveIr[SolveIrTool\n按块语义直接求解]
        codeAgent -->|生成/确认| ir
        codeAgent -->|调用| retrieve
        codeAgent -->|调用| validate
        codeAgent -->|调用| solveIr
        codeAgent -->|调用| solverTool
        validate <-->|归一化/校验| ir
        solveIr -->|读取| ir
    end
    litellm[(LiteLLMModel\nLLM)] <--> codeAgent
    user((用户)) <--> codeAgent
    retrieve --> modelBank[(models.json /\nconstraint_blocks.json\n模型库)]
    validate --> modelBank
    solveIr --> modelBank
    ir -->|快照| workspace[(artifacts/\nmodel_* / patch_* / solve_* /\nstate.json /\ncode/\n本地存储)]
    solveIr --> workspace
    solverTool --> workspace
    solverTool --> pulp[pulp / gurobipy\n求解器]
    runtime[run_turn\n会话与占位符展开 + AnswerManifest] -.->|最终答复填充\n[MODEL_MATH[:name]] / [SOLVE_RESULT[:name]]| workspace
```

工具全集见 `nl2or_agent/tools/`（10 个项目工具 + HAMLET 自带 `final_answer`）；模型库与系统提示词的关系、占位符与校验契约见 `docs/AGENT.md`。

#### what-if 数据链

what-if 不新增执行模块，仍是同一 `solve_ir` 路径上的一次求解；补丁与结构情景都以 artifact 形式参与，不扩展 IR 字段。

```text
baseline model artifact（model_*）
        │
        ├─ 参数补丁 patch_*（扁平：根 base_model_ref + 合并 overrides，skeleton 不变）
        └─ 结构情景 model artifact（kind=scenario，重新校验的完整 IR）
                │
                ▼
        solve artifact（solve_*，记录 model_ref、模型指纹与 overrides）
                │  基准 solve 同指纹，且基准与情景均为 Optimal
                ▼
        情景差异（相对基准）：目标值 delta/百分比 + 决策变量变化
```

差异段由 `src/core/report.py::render_scenario_diff` 从基准 solve 与情景 solve 的求解结果生成，参数补丁与结构情景都适用：参数补丁以根完整模型为基准，结构情景以 baseline 为基准；基准缺失、指纹相同或同一 artifact 时跳过。补丁创建时扁平化，不依赖其他补丁；块集合、目标或实体变化必须走 `validate_problem_ir` 另建结构情景。

### 活动图 → Agent 执行步骤

| 活动图步骤 | HAMLET 实现 | 位置 |
|-----------|-------------|------|
| 用户输入自然语言问题 | `run_turn(user_input, session_id, mode)` | `src/agents/runtime.py` |
| 解析问题并组织数据发送 | `CodeAgent` 内置多步推理 + `LiteLLMModel` | `hamlet.core` |
| 返回并维护中间表示，追问用户 | `validate_problem_ir` 归一化并校验 Problem IR；报告与模型快照写入会话目录；Agent 输出文本（占位符由运行时展开）在 CLI/NiceGUI 回显 | `src/tools/ir_tools.py` / `src/core/ir_validate.py` / `src/agents/runtime.py` |
| 中间表示作为跨模块契约 | `entities`、`parameters`、`objective`、`constraint_blocks`、`custom_constraints` 由模型库匹配、求解、报表与数学模型共同消费 | `src/core/ir_*.py` |
| 请求相关模型信息 | `search_model_library(keywords)` → `describe_model(model_id)` 两阶段 | `src/tools/model_library_tool.py` |
| 查询模型库 | 读取 `data/model_bank/{models,constraint_blocks}.json` | `src/core/model_library.py` |
| 请求代码生成 | `CodeAgent` 自动生成 Python 代码块并执行 | `hamlet.core` |
| 存储生成的代码 | `RunSolverTool.save_code()` → `data/workspace/sessions/{id}/code/` | `src/tools/solver_tool.py` |
| 调用求解器求解 | `solve_ir(ir)` 按块语义构建 PuLP 并求解；`run_solver(code)` 仅库外块退路 | `src/tools/solve_ir_tool.py` / `src/tools/solver_tool.py` |
| 返回求解结果 | `[RESULT] Objective: <值>` 回传 Agent；每次求解落盘不可变 solve artifact（指纹自动关联模型版本），基准结果另存 `solve_result.json` 供答复占位符填充 | `src/tools/solve_ir_tool.py` |

### 运行方式

```bash
cd nl2or_agent
uv sync                          # 安装依赖
cp .env.example .env             # 配置 API Key
uv run python main.py            # CLI 模式
uv run python main.py --mode web # NiceGUI 界面
```

---

## 2026-12-09 扩展：两条 what-if 路径、validation、HITL 与模型组合

完整图与可渲染 SVG/PNG 见 `report/flowcharts.md` 与 `report/figures/`。两条路径按“谁生成 what-if 模型”区分：

```mermaid
flowchart LR
    subgraph F[正向：software → model → LLM]
        F1[固定 pattern 库] --> F2[software 组合]
        F2 --> F3[数据 pattern: patch_*]
        F2 --> F4[结构 pattern: model_*]
        F3 --> F5[solve_*]
        F4 --> F5
        F5 --> F6[LLM 解释]
    end
    subgraph R[反向：LLM → model → LLM]
        R1[用户语义] --> R2[LLM 读取模型库<br/>生成变更提案]
        R2 --> R3[校验/预览<br/>pending proposal]
        R3 -->|用户批准| R4[apply=True]
        R4 --> R5[data_only: patch_*<br/>structural: model_*]
        R5 --> R6[solve_*]
        R6 --> R7[LLM 解释]
    end
    subgraph V[validation]
        V1[L0 库审计] --> V2[L1 IR]
        V2 --> V3[L2 情景]
        V3 --> V4[L3 解]
        V4 --> V5[L4 答复]
    end
    subgraph H[HITL]
        PR[proposal_*] -->|批准| AP[review_proposal]
        AP --> EX[执行]
        PR -->|拒绝| CL[关闭]
    end
    F --> V
    R --> V
    V --> H
    H --> EX
```

| 新模块 | 职责 | 位置 |
|---|---|---|
| `src/core/what_if_plan.py` | 固定 pattern：数据扫描 + 结构 pattern，检查方向断言 | 正向 |
| `src/core/model_assembly.py` | 块增删/目标切换；匹配已有模板 | 反向底层 |
| `src/tools/compose_model_tool.py` | `compose_model`：LLM 提案 → 校验 → proposal → 批准后落盘/求解 | 反向 |
| `src/core/validation.py` | L0–L4 校验：库、情景、解、答复 | 横切 |
| `src/core/proposals.py` | `proposal_*` 的创建、审批、应用状态 | HITL |
| `src/core/library_audit.py` | 库引用/可执行语义审计与组合空间普查 | 模型库维护 |
| `benchmarks/context_audit.py` | 提示词与模型库解耦的审计 | 上下文检查 |
| `src/tools/what_if_tool.py` | `what_if` 工具（plan/run/list） | 正向 Agent 接口 |
| `src/tools/proposal_tool.py` | `review_proposal` 工具 | HITL |

### 与旧接口的关系

- `create_model_patch` + `solve_ir` 仍是单数据情景原语，所有既有测试与 benchmark T5 继续通过；
- 数据 pattern 产生 `patch_*`（不是模型修改）；结构 pattern/反向结构提案产生 `model_*`（模型修改）；
- 结构变化仍走 `validate_problem_ir(kind="scenario")`；
- 模型组合/晋升产生 `kind="composed"` 会话 artifact 或 pending `library_promotion` proposal，不直接写 `models.json`；
- goal search 已删除，不是本设计的指标。

### 上下文证据

`issues/2026-12-09-what-if/context-audit.md` 说明 LLM 不是硬编码读取 OR 模型，而是用 `search_model_library` / `describe_model` 自然检索。运行时证据在 `.scratch/latency_probe.json`（2026-11-13），历史硬编码对照在 `nl2or_agent/.scratch/bench_t3.txt`（2026-10-26）；审计输出在 `report/context_audit.md`。