# 运筹学“智能体”

## 一、探索与需求分析

### 1.1 计划的 Milestone

- [x] 完成核心流程验证，实现初步**Demo 原型**；
- [ ] 开发面向运筹学入门学生的**教学版本**，支持学习理解、课堂教学与成果演示；
- [ ] 迭代开发面向行业应用的**工程版本**，支持实际场景下的选址决策与模型构建。

> 说明：本次SRT项目周期内，目标为完成前两个Milestone；第三个面向行业落地的Milestone，作为项目后续延伸与迭代方向，暂不纳入本阶段实施范围。

### 1.2 需求分析

核心定位：**端到端教学型NL2OR选址智能体**
- 输入：自然语言问题描述 + 结构化数据集
- 处理流程：全自动运筹模型生成 → 外部求解器调用与求解 → 结果解析
- 输出：**双模式解释结果**
  1. 自然语言解释（人话）：面向入门学习者，清晰说明选址方案、优化逻辑与结果意义；
  2. 专业技术表述（鬼话）：给出标准运筹学数学模型、公式定义、建模逻辑与求解过程信息。

一、系统输入规范（遵循运筹学问题工程化范式）
1. 自然语言：用于描述**建模语义**，包括模型类型（P-median/P-center）、设施数量P、优化目标、约束条件等问题意图；
2. 结构化数据集文件（如CSV格式）：用于承载需求点、候选设施点、需求量等**大规模数值数据**。

端到端约束：自然语言与数据集为必要输入组合，系统基于二者完成完整的自动化建模与求解。

二、数据质量与鲁棒性需求
1. 系统具备数据集合法性与完整性校验能力，可识别缺失值、异常坐标、非法参数、重复节点等典型数据问题；
2. 受限于项目范围与开发资源，**不实现全自动数据清洗功能**，但需以自然语言形式向学习者反馈数据异常原因与修正建议，辅助教学与问题排查。
3. 数据校验模块定位为**增强性功能**，在项目开发中优先级低于核心端到端流程，可根据进度灵活安排实现。

### 其他

> 模型库写得太死板了，不好组装；
>
> constraint 模块和 objective 模块的设计过于细粒度，导致模型定义过于冗长，难以维护；
> templates?
> 识别目标函数和约束 -> templates 爬取 -> 生成  ------ pipeline

```json
{
  "id": "p_median",
  "family": "location_problem",
  "name": "P-Median 选址",
  "description": "正好开设 p 个设施，最小化所有需求点到其服务设施的总需求加权距离。",
  "blocks": [
    "cardinality_open_p_facilities"
  ],
  "objective_block": "weighted_service_distance_objective",
  "variables": [
    {
      "symbol": "y_j",
      "type": "binary",
      "meaning": "若在候选点 j 开设设施则为 1，否则为 0"
    },
    {
      "symbol": "x_ij",
      "type": "binary",
      "meaning": "若需求点 i 由候选设施 j 服务则为 1，否则为 0"
    }
  ],
  "objective": "minimize sum_{i in I} sum_{j in J} h_i * d_ij * x_ij",
  "constraints": [
    "sum_{j in J} x_ij = 1, for all i in I",
    "sum_{j in J} y_j = p",
    "x_ij <= y_j, for all i in I, j in J",
    "x_ij in {0,1}, for all i in I, j in J",
    "y_j in {0,1}, for all j in J"
  ],
  "parameters": [
    {
      "name": "p",
      "type": "integer",
      "required": true,
      "description": "需要开设的设施数量"
    },
    {
      "name": "distance",
      "type": "dict",
      "required": true,
      "description": "d_ij，需求点 i 到候选设施 j 的距离或服务成本"
    },
    {
      "name": "demand",
      "type": "dict",
      "required": false,
      "description": "h_i，需求点 i 的需求权重；若未给出可默认为 1"
    },
    {
      "name": "weight",
      "type": "dict",
      "required": false,
      "description": "兼容旧字段：需求权重，可与 demand 等价"
    }
  ],
  "solver_hint": "0-1 integer programming; use Gurobi binary variables y[j], x[i,j].",
  "keywords": [
    "P-Median",
    "p-median",
    "p median",
    "p中位",
    "p中位数",
    "中位选址",
    "加权距离",
    "总距离最小",
    "average distance",
    "minimize total demand-weighted distance"
  ]
},
```

## TODOs

### TODOs 2026/10/22

1. 定位：
   1. 用户是谁？正常交流
      1. USER_CASE
      2. order winners & order qualifiers
   2. scope objective
   3. PPT（showcasting）
   4. 再拆下 modeling。“从零开始”（from-zero）test
   5. solving + modeling + what-if analysis
   6. 可视化（人的感受） + argumentation
   7. 标准化、结构化
2. 微软 + what-if analysis
   1. 第一公里（problem -> model） + 最后一公里（solution -> explanation）
      1. Problem-modeling + Decision-making (explanation 给出 confidence)
   2. capacitated fix charge
   3. imbalance -> 新约束
3. 需求
   1. 写出数学模型（敬畏`:)`）的形式 ✅
      1. 公式渲染 ✅
   2. 报表类型的严格映射 ✅

### TODOs 2026/10/29

1. 约束的产生过程，如何注入上下文
2. 页码，文字太密

### TODOs 2026/11/12

1. 用户的内容具有信息空缺如何？
2. 问题的结构化默认分析，比如 location 这类的一些指标（需要查阅）

### TODOs 2026/11/26

1. what-if analysis 与中间表示的版本管理，effective revise，模块化
2. 修改 flowchart.md 加入中间表示

### TODOs 2026/12/03

1. 正向的 what-if（自己提前做好一些固定的 what-if 分析）和反向的 what-if（大模型自己决定如何改变约束和目标函数与数据）；
   1. 正向的接口要保留，都是有用的
2. validation 要做
3. human in the loop
4. 利用模型库产生新的模型，model 的可能性
   1. lib 本身蕴含的丰富性
   2. lib 的丰富（维护层次）和模型的丰富（建模层次）
5. 流程图，lib 的作用，画图

### 2026/12/09 落地情况

1. **正向 what-if（software→model→LLM）**：`what_if(plan_forward/run_forward)` 按固定 pattern 组合情景；数据 pattern 产出 patch，结构 pattern 产出 model。原 `create_model_patch` + `solve_ir` 接口与 benchmark T5 保留。见 `issues/2026-12-09-what-if/what-if.md`。
2. **反向 what-if（LLM→model→LLM）**：`compose_model` 接收 LLM 的语义变更提案（`data_only`/`structural`），先校验并生成 pending proposal，批准后才落盘/求解；结构变化才叫模型修改。原 goal search 已删除。
3. **Validation**：L0 库审计、L1 IR、L2 情景（数据补丁 vs 结构模型）、L3 解（重算目标/逐条约束/变量域）、L4 答复；`solve_ir` 直接接入。见 `issues/2026-12-09-what-if/validation.md`。
4. **HITL**：`proposal_*` 方案层 + `review_proposal`；未批准的 `run_forward` / `compose_model(apply=True)` 直接拒绝。见 `issues/2026-12-09-what-if/what-if.md` 第 4 节。
5. **模型库产生新模型**：`compose_model` 组合块/目标；`library_audit` 普查出 19 模板 / 26 块 / 162 个可执行组合候选；模板晋升仍走人工 proposal。见 `issues/2026-12-09-what-if/model-library.md`。
6. **流程图**：`report/flowcharts.md` + `report/figures/*.mmd|svg|png`（系统架构、库的两层丰富、两条 what-if 路径、validation/HITL、上下文检索）。
7. **上下文检查**：LLM 通过 `search_model_library` / `describe_model` 自然检索，不硬编码模型库；日志证据与历史对照见 `issues/2026-12-09-what-if/context-audit.md`，审计输出见 `report/context_audit.md`。
8. **代码布局**：主体代码收进 `nl2or_agent/src/`（agents/core/tools/utils/web/main.py），`benchmarks/`、`tests/`、`data/`、`prompts/` 保持在项目根；pytest 通过 `pythonpath = ["src"]` 找到包。