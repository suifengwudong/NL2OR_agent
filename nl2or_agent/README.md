# NL2OR Agent

> 将自然语言运筹学问题转化为数学模型并自动求解的智能体，基于 [HAMLET](https://github.com/MINDS-THU/HAMLET) 框架构建，使用 [uv](https://github.com/astral-sh/uv) 管理依赖。

## 快速开始

### 1. 安装依赖

```bash
# 安装 uv（若尚未安装）
pip install uv

# 在 nl2or_agent 目录下初始化环境并安装依赖
cd nl2or_agent
uv sync
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入你的 LLM API Key
```

`.env` 示例：

```dotenv
HAMLET_MODEL_ID=openrouter/deepseek/deepseek-v4.1-flash   # 或 openrouter/anthropic/claude-3.5-sonnet
OPENROUTER_API_KEY=sk-or-xxx
# 可选：off 关闭模型的思考 token（该模型的思考占 completion 约八成，单步耗时主要由它决定）
HAMLET_REASONING=off
```

### 3. 运行

命令行模式（默认）：

```bash
uv run python src/main.py
# 或
uv run python src/main.py --mode cli

# 自动模式：粘贴完整需求，一轮内完成建模与求解
uv run python src/main.py --agent-mode automatic
```

| 模式 | 行为 | 适用场景 |
|------|------|---------|
| `interactive`（默认） | 每轮推进一个步骤：解析 → 用户确认 → 求解 | 需求含糊、需要逐步核对解析结果 |
| `automatic` | 一轮内完成解析、校验、建模与求解 | 需求完整、一次性提交 |

测试与 Web 界面：

```bash
uv run pytest tests/                # 集成测试
uv run python src/main.py --mode web    # NiceGUI 界面，说明见「使用 NiceGUI 界面」
```

> VSCode / Pylance：项目根与 `nl2or_agent/` 都提供了 `pyrightconfig.json`，`extraPaths` 指向 `src`；如仍报 `agents` / `utils` 无法解析，执行 “Developer: Reload Window” 让 Pylance 重新读取配置。

## Benchmark 评测与结果

`benchmarks/` 提供五层评测，T1、T2、T4、T5 不依赖 LLM。块的语义只有一处实现（`src/core/block_model.py`），最优值来自独立求解与 OR-Library 的已发表值；用例 schema、命令与外部 benchmark 调研见 `benchmarks/README.md`。

最近一次真实评测（2026-10-26，`openrouter/deepseek/deepseek-v4.1-flash`，automatic 模式）：

| 层 | 命令 | 结果 |
|----|------|------|
| T1 IR 判定 | `uv run python benchmarks/run_benchmark.py` | 43/43 |
| T2 求解执行 | `--mode solver` | 29/29 |
| T3 端到端 | `--mode online --agent-mode automatic --repeats 3` | attempt 61/66（92.4%）；用例全过 17/22 |
| T4 紧约束 | `--mode tightness` | 17/17 |
| T5 情景对比 | `--mode what_if` | 20/20（46 个情景） |

T3 每次尝试同时要求：答复引用目标值（claim 95.5%），且落盘脚本重算一致（artifact 97.0%）。基础设施错误 0，time-to-success 172.2s，22 用例 × 3 次整轮 42.6 分钟，单次求解 6.8–113.8s。5 次失败尝试中，3 次为答复以「见上方输出」代替目标值（产物正确），2 次为落盘脚本未能复现答复数字（答复正确，单次现象）。

## 项目结构

```
nl2or_agent/
├── pyproject.toml          # uv 项目配置，依赖声明
├── .python-version         # Python 版本锁定（3.11）
├── .env.example            # 环境变量模板（复制为 .env 后填写）
│
├── src/                    # 主体代码（src layout）
│   ├── main.py             # 入口：--mode cli/web；--agent-mode interactive/automatic
│   ├── agents/
│   │   ├── nl2or_agent.py  # build_nl2or_agent() / apply_agent_mode()
│   │   └── runtime.py      # 单回合运行时、流式事件、HITL 策略
│   ├── core/               # 领域内核
│   │   ├── block_model.py  # 可执行块语义：IR → PuLP
│   │   ├── ir_catalog.py   # 模型库/约束/目标/pattern 加载
│   │   ├── ir_normalize.py # Problem IR 归一化
│   │   ├── ir_validate.py  # 骨架与维度校验
│   │   ├── model_assembly.py # 块增删/目标切换 → 组合模型
│   │   ├── model_document.py # IR → 数学模型文档
│   │   ├── model_library.py  # 两阶段检索
│   │   ├── output_format.py  # 输出清洗与占位符
│   │   ├── problem_ir.py     # IR 值对象与指纹
│   │   ├── prompt_loader.py  # 提示词加载
│   │   ├── proposals.py      # HITL 方案状态机
│   │   ├── report.py         # 报表派生与渲染
│   │   ├── validation.py     # 模型/情景/解/答复校验
│   │   └── what_if_plan.py   # 正向 pattern 执行器（pattern 在 data/）
│   ├── tools/              # Agent 工具适配层
│   ├── utils/              # artifact_store / session / contract
│   └── web/                # NiceGUI 工作台
│
├── data/
│   ├── model_bank/
│   │   ├── models.json             # 模板库
│   │   ├── constraint_blocks.json  # 约束块
│   │   ├── objective_blocks.json   # 目标函数库
│   │   └── what_if_patterns.json   # 正向 what-if pattern（外部数据）
│   └── workspace/          # 会话工作区
│
├── benchmarks/             # 五层评测 + context/library/location coverage 脚本
├── prompts/                # 系统提示词与工作流
└── tests/                  # pytest
```

## 架构说明

### HAMLET 核心组件映射

| 流程图模块 | HAMLET 组件 | 本项目实现 |
|-----------|-------------|-----------|
| 交互核心 | `CodeAgent` | `src/agents/nl2or_agent.py` 中的 `build_nl2or_agent()` |
| LLM | `LiteLLMModel` | 通过 `HAMLET_MODEL_ID` 环境变量切换提供商 |
| IR 校验接口 | `Tool` 子类 | `src/tools/ir_tools.py` — `ValidateProblemIrTool` / `ModelMathTool` |
| 求解器接口 | `Tool` 子类 | `src/tools/solver_tool.py` — `RunSolverTool` |
| 情景求解接口 | `Tool` 子类 | `src/tools/solve_ir_tool.py` — `SolveIrTool`（按 IR 求解单个情景，不写脚本） |
| 代码生成器 | `CodeAgent` 内置 | CodeAgent 自带 Python 代码生成与执行能力 |
| 本地存储 | 文件系统 | `data/workspace/sessions/<会话>/`，保存模型记录与求解脚本 |
| 用户界面 | NiceGUI | `src/web/app.py` — 自建 NiceGUI 工作台 + `main.py --mode web` |

### 模块职责划分

```mermaid
graph TD
    subgraph "agents/ (入口层)"
        A[build_nl2or_agent]
    end

    subgraph "tools/ (Agent 接口层)"
        T1[ValidateProblemIrTool]
        T2[ModelMathTool]
        T3[SolveIrTool]
        T4[RunSolverTool]
    end

    subgraph "core/ (处理引擎层)"
        C1["ir_catalog.py<br/>目录加载（缓存）"]
        C2["ir_normalize.py<br/>归一化"]
        C2b["ir_validate.py<br/>骨架与维度校验"]
        C3["output_format.py<br/>输出清洗"]
        C4["prompt_loader.py<br/>提示词加载"]
        C5["model_document.py<br/>数学模型文档"]
        C6["report.py<br/>报表派生与渲染"]
    end

    subgraph "utils/ (基础设施层)"
        U1["contract.py"]
        U2["session.py"]
    end

    subgraph "web/ (表现层)"
        W1["app.py"]
        W2["views.py"]
    end

    A -->|组装 tools| T1 & T2 & T3 & T4
    A -->|系统 prompt| C4
    T1 -->|归一化与校验| C1 & C2 & C2b
    T2 -->|数学模型文档| C5
    T3 -->|求解与报表| C1 & C2 & C6
    T3 & T4 -->|存储| U2
    T4 -->|输出契约| U1
    C4 -->|catalog| C1
    W1 -->|格式化输出| C3
    W1 -->|取值与渲染| W2
```

| 模块 | 职责 | 内容 |
|------|------|------|
| `src/core/` | 处理引擎层 | `ir_catalog.py`（目录加载，按文件状态缓存）、`ir_normalize.py`（归一化）、`ir_validate.py`（骨架与维度校验）、`model_document.py`（数学模型文档）、`report.py`（报表派生与渲染）、`problem_ir.py`（IR 值对象与词汇表）、`block_model.py`（可执行块语义）、`output_format.py`（输出清洗）、`prompt_loader.py`（按模式组装提示词）、`validation.py`（L0–L4）、`proposals.py`（HITL）、`what_if_plan.py`（正向 pattern 执行器）、`model_assembly.py`（模型装配/反向）、`library_audit.py`（库审计） |
| `src/tools/` | Agent 接口层 | HAMLET Tool 子类，薄封装调用 `src/core/` 函数 |
| `src/utils/` | 基础设施层 | `contract.py`（求解器输出契约）、`session.py`（会话管理） |
| `src/web/` | 表现层 | `app.py`（界面接线、对话轮次与 Agent 缓存）、`views.py`（会话视图取值与渲染） |
| `agents/` | 入口层 | `nl2or_agent.py`（组装 CodeAgent）、`runtime.py`（CLI 与 Web 共用的单回合运行时） |

### Agent 工作流

下图是 `interactive` 模式：解析与确认各占一个用户轮次，确认后进入求解。
`automatic` 模式在单轮内连续完成解析、校验与求解，只在最后给出一个 `final_answer`。

```
用户输入自然语言问题
        │
        ▼
  PARSING（CodeAgent 调用 LLM）
   ├─ 提取：问题类型 / 约束块 / 目标函数 / 参数
   └─ validate_problem_ir 归一与校验，追问用户确认
        │
        ▼
  CONFIRMING（用户确认或修改）
   ├─ 确认 ──► 进入 SOLVING
   └─ 修改 ──► 返回 PARSING
        │
        ▼
  SOLVING（SolveIrTool 按块语义求解）
   └─ 库外规则或用户要求手写代码时改用 RunSolverTool
        │
        ▼
  返回自然语言解释与数学模型
```

### 约束产生与上下文注入

```mermaid
flowchart LR
  A["constraint_blocks.json<br/>块定义"] --> B["ir_catalog.py<br/>加载与索引"]
  A2["models.json<br/>模型模板"] --> B
  B --> C1["model_library.py<br/>search / describe"]
  C1 --> D1["LLM 按需检索候选与模板"]
  D1 --> E["LLM 生成 IR"]
  E --> F["validate_problem_ir<br/>骨架与参数读取校验"]
  F --> G["block_model.py<br/>PuLP 约束"]
  F --> H["model_document.py<br/>数学模型展示"]
  F --> I["model.json<br/>运行时占位符来源"]
```

| 阶段 | 承载者 | 内容 |
|------|--------|------|
| 定义 | `data/model_bank/constraint_blocks.json` | block_id、名称、语义、数学形式、参数、典型模型 |
| 按需检索 | `src/core/model_library.py` + `tools/model_library_tool.py` | `search_model_library` 候选索引、`describe_model` 模板必需骨架；提示词不含块目录 |
| 生成 | LLM | 按模板选择 block_id，题面额外限制写入 `custom_constraints` |
| 校验 | `validate_problem_ir` | 别名归一、参数检查、骨架检查、方向检查、参数读取检查 |
| 执行 | `src/core/block_model.py` | 按 block_id 调用 builder，生成 PuLP 约束 |
| 展示 | `core/model_document.py` | 用同一份数学形式生成 LaTeX 模型；最终答复由 `expand_placeholders` 从 model.json 与 solve_result.json 填充 |

`constraint_blocks` 的 `natural_language` 省略时由目录描述自动补齐，用于追溯约束来源。

### 自定义 Tool 开发指南

在 `hamlet.core.tools.Tool` 基础上继承即可：

```python
from hamlet.core.tools import Tool

class MyTool(Tool):
    name = "my_tool"
    description = "工具的功能描述（LLM 依此决定何时调用）"
    inputs = {
        "param_name": {
            "type": "string",
            "description": "参数说明",
        }
    }
    output_type = "string"

    def forward(self, param_name: str) -> str:
        # 实现工具逻辑，这个必须重载！
        return "结果"
```

然后在 `build_nl2or_agent()` 的 `tools` 列表中添加即可。

## 扩展指南

### 切换 LLM 提供商

修改 `.env` 中的 `HAMLET_MODEL_ID`，支持的格式遵循 [litellm](https://docs.litellm.ai/docs/providers) 规范：

思考型模型的 reasoning token 会把单步耗时拉长（实测占 completion 的八成）。`HAMLET_REASONING=off` 时通过 `extra_body={"reasoning": {"enabled": false}}` 关闭思考；改用 `reasoning_effort=` 无效，litellm 的模型表里没有这个 id，参数会在过滤阶段被丢掉。

### 添加新的 OR 模型模板

编辑 `data/model_bank/models.json`，按现有格式添加新条目。字段说明：

- `id`: 唯一标识符
- `class`: 问题分类：`location_problem`（选址类，含 P-Median、P-Center、集合覆盖、最大覆盖、UFLP/CFLP、分散等）、`knapsack`（0-1 背包）、`general`（通用 LP/ILP、运输、指派等）
- `inherits`: 需要继承骨架时填写父族 id，如 `location_problem`
- `blocks`: 该模型自身的约束块 id 列表
- `objective_block`: 目标块 id
- `parameters`: 参数名、类型与是否必填

`models.json` 顶层的 `symbols` 保存参数符号映射，`model_document` 按该映射渲染公式中的符号。

约束块的数学形式、参数与可执行语义分别登记在 `constraint_blocks.json` 与 `src/core/block_model.py`。

### 使用 NiceGUI 界面

```bash
uv run python src/main.py --mode web                 # 默认 127.0.0.1:8080，并打开浏览器
uv run python src/main.py --mode web --port 8090 --no-browser
```

界面是本地单用户工作台：左侧历史会话抽屉、右侧对话 / 模型 / 代码三个视图，支持深色模式与 KaTeX 公式渲染。
每个浏览器标签页一个独立 agent 实例；顶部模式切换只替换系统提示词中的工作流部分，会话记忆保持。`--agent-mode` 决定界面打开时选中的模式。

| 视图 | 内容 |
|------|------|
| 对话 | 流式显示 agent 的规划、工具调用、代码与观察，结束后给出最终答复；Ctrl+Enter 发送；历史会话可搜索、加载，继续对话时恢复可见对话记忆 |
| 模型 | 统计卡（模型、已求解固定显示；参数补丁、校验异常、未关联求解仅在非零时显示）；模型版本下拉；artifact 元数据、逐块对照、目标函数、校验信息、KaTeX 数学模型、关联求解与原始 IR |
| 代码 | agent 写出的求解脚本：文件列表、CodeMirror 编辑、保存、原地重跑，输出含 `[RESULT] Objective: <值>`；可查看全部会话的求解文件 |

what-if 求解结果带「情景差异（相对基准）」段：目标值 delta/百分比与关键决策变量变化，仅在基准 solve 同指纹且同为最优时生成。参数补丁的答复默认只引用 `[SOLVE_RESULT:name]`，不再附完整数学模型；结构情景才贴 `[MODEL_MATH:name]`。

> 数学公式由 KaTeX 渲染，默认从 jsDelivr 加载资源；完全离线部署时把 `web/theme.py` 中的 CDN 地址换成本地静态文件即可。

## 计划

- [x] **主循环模块撰写**：进行试验性质 User - 交互核心 - LLM 模块初步开发，验证核心流程的可行性与效果；
- [x] **验证核心求解闭环**：通过配置环境、修复沙箱与提示词格式，使得基础求解能力可用；
- [x] **前端增强**：在 NiceGUI 工作台上补充模型逐块对照、代码查看与原地重跑，并把 agent 的中间步骤流式展示出来。

> 结构实现可以参考 `../docs/DESIGN.md` 中的设计方案（由于由大模型生成，不保证对），具体细节可根据实际开发进度进行调整与优化。

## 更新记录

- **2026-12-09** src layout + 两条 what-if 路径 + validation + HITL + 模型组合：主体代码移入 `src/`；正向 `what_if(plan_forward/run_forward)` 由软件读取 `data/model_bank/what_if_patterns.json` 组合数据情景（patch）或结构情景（model）；反向 `compose_model` 由 LLM 提交 `data_only`/`structural` 提案，先校验/proposal，批准后落盘/求解；`interactive=stepwise`、`automatic=end_to_end` 两个 HITL 策略；模型库拆出 `objective_blocks.json`（目标函数库）并新增组合空间普查（21 模板/27 块/173 个可执行组合候选）；原 `create_model_patch` + `solve_ir` 接口保留，goal search 删除；求解后 L3 用同一 `build_model` 重算目标、逐条约束和变量域，答复层校验 Objective 与引用 solve；详细笔记见 `issues/2026-12-09-what-if/`，流程图见 `docs/flowchart.md`。
- **2026-12-02** Web 界面从 Gradio 迁移到 NiceGUI：应用壳层（历史抽屉、状态顶栏、深色模式）、对话 / 模型 / 代码三视图、流式 agent 步骤、KaTeX 公式渲染（`web/markdown.py` 保护 LaTeX 不被 Markdown 解析器转义）、模型统计卡与版本选择、CodeMirror 脚本编辑；`src/agents/runtime.py` 新增 `on_event` 流式回合；`main.py` 新增 `--host` / `--port` / `--no-browser`。
- **2026-11-26** 模型从 Session 属性升级为会话 artifact：`utils/artifact_store.py` 采用最简扁平布局 `artifacts/model_<id>.json` / `patch_<id>.json` / `solve_<id>.json` / `state.json`，不做 index、指针目录或 answers/imports；完整模型只存 `report`、`normalized_ir` 落盘前去 prose/空参数（指纹不变），新会话不再写旧 `model.json`；新增 `create_model_patch` 只存参数 delta（base + overrides），`solve_ir` 只求解、不建模型；`validate_problem_ir` / `solve_ir` 返回 artifact 元数据并按指纹关联；`[MODEL_MATH:name]` / `[SOLVE_RESULT:name]` 支持命名引用，回答引用内联到 `conversation.jsonl`；模型 tab 显示模型/补丁汇总、版本与关联求解；旧 `model.json` / `solve_result.json` 只读兼容。
- **2026-11-13** 修正「模型已变更」误报：`fixed_cost`/`demand` 等按键数据按实体顺序归一为列表；指纹改为只哈希可执行模型内容（忽略说明文字、块顺序、`missing_data`），并对 `[MODEL_MATH\]` 这类转义占位符做展开容忍。提示词新增「缺数据先反问」规则：必需数据缺失时不建模、不填占位，先列出缺失项；同时要求每条消息为单个 python 块、答复放在 `final_answer` 内。
- **2026-11-13** 模型输出解析加固：`_patch_hamlet_code_parsing` 在原始解析失败后依次解包 DSML 原生调用、裁掉空 Early Stop 段、按序合并多个代码块、兜底裸代码；提示词补充「代码不要携带 LaTeX 转义」。
- **2026-11-13** 数学模型补齐 s.t. 的变量取值范围：决策变量的 0-1 / 整数 / 非负数域以显式约束形式渲染（带 `\forall` 量词，位于结构约束与库外规则之后），不再只写在符号说明的变量定义里。
- **2026-11-12** 上下文与校验收紧：模型库退出系统提示词，改为 `search_model_library` / `describe_model` 两阶段按需检索（提示词 20.1k→14.2k 字符，与库规模解耦）；`validate_problem_ir` 报告只留结论（删除目录回显与 `constraint_context`）；未消费数值参数在 solve_ir 路径升级为错误；`custom_constraints` 只收题面额外限制；最终答复改由运行时占位符 `[MODEL_MATH]` / `[SOLVE_RESULT]` 从 model.json 与 solve_result.json（带 IR 指纹）填充；hamlet 系统提示词残留 print 静音，agent 按 UI 实际模式构造，`LITELLM_LOCAL_MODEL_COST_MAP=true` 跳过价格表远程拉取。本轮建立的绑定约定汇总在 `../docs/AGENT.md`。
- **2026-10-26** 组分削减：工具 7→4（删除模型库检索、块目录、脚本渲染工具）；IR 删除报表规格面与死字段；`schema/` 并入 `src/core/`；报表由块结构派生。
- **2026-10-26** 模型与报表：`model_document`（LaTeX 数学模型）、`model_math`、八类结果报表、`solve_ir` 结果报表；location 扩展 7 个模型与对应约束块，模型库 schema v2（`class`/`inherits` 分离）。
- **2026-10-22** 求解快路径：默认 `solve_ir` 按块语义求解并落盘脚本，`run_solver` 退为库外块与手写代码的退路；观测只保留 stdout 尾部 40 行；`HAMLET_REASONING=off` 关闭思考 token。
- **2026-10-15** 双模式（interactive/automatic）；模型骨架校验（约束块集合 + 目标函数）；`what_if` 参数情景；`core` 分层归位（`block_model` 从 benchmarks 迁入）。
- **2026-05-27** Schema/Core/Web 三层分离；`ir_processor` 拆分；输出清洗归位。
- **2026-04-22** 主循环闭环：CodeAgent 工具调用、沙箱依赖白名单、多轮记忆。
