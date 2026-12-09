# NL2OR Agent 实现约定

本文是 agent 与维护者共同遵守的绑定约定。`docs/DESIGN.md` 与 `docs/flowchart.md` 是设计参考（DESIGN.md 由 AI 生成，不保证正确）；与本文冲突时以本文为准。改动触及下列任一条约定时，同步更新本文与对应测试。

代码布局：主体代码在 `nl2or_agent/src/`（`agents/`、`core/`、`tools/`、`utils/`、`web/`、`main.py`），`benchmarks/`、`tests/`、`data/`、`prompts/` 保持在项目根；pytest 通过 `pythonpath = ["src"]` 找到包。

每条约定附验收方式；约定没有自动验收信号的，列人工判定点。

---

## 1. 系统提示词恒定大小：模型库不入提示词

系统提示词只由三部分组成（`src/core/prompt_loader.py`）：

1. `system.prompt.md`（模式无关核心）；
2. `workflow.<mode>.prompt.md`（当前模式工作流）；
3. `problem_ir_format.prompt.md`（IR 字段结构）。

| 规则 | 说明 |
|------|------|
| 模型库静态注入禁止复活 | `models.json` / `constraint_blocks.json` 的条目、块名、LaTeX 公式不得静态拼进提示词；`catalog_markdown` 一类目录渲染函数不得重新出现在提示词路径上 |
| 检索两阶段 | `search_model_library(keywords)` 给候选索引 → `describe_model(model_id)` 给单个模板的必需骨架。实现归 `src/core/model_library.py`，工具层只做参数适配 |
| 检索输出上限 | 有关键词：最多 8 个模型 + 10 个积木块；无关键词：返回全部模型（当前 19 个），积木块不展示 |
| 检索输出不含公式 | 候选索引与模板细节都不带 LaTeX；公式唯一来源是 `model_math` / `render_model_document` |
| 模板视图只列必需块 | `describe_model` 不列族的可选块，避免无关变体污染判断；额外约束由 agent 用 `search_model_library` 按题面关键词查找 |
| 静态附录不得枚举参数名 | `problem_ir_format.prompt.md` 是静态文件，不写积木块参数枚举（会随库演化漂移）；参数名一律来自检索工具输出 |

验收：`tests/test_agent.py::test_prompt_size_is_independent_of_the_block_catalog`（150 个合成块注入后提示词长度不变）、`test_modes_share_core_and_ir_appendix_without_the_catalog`。

背景：2026-11-12 之前，全量目录（25 块，5,896 字符）与 what_if 手册静态挂在提示词末尾，占单轮上下文约三成，并导致 agent 在纯正 UFLP 上把 `demand` 塞进 parameters、在 custom_constraints 里逐条排除上下文中看到的其他块（会话 c1e3c75f55da）。

## 2. 校验报告只承载结论

`validate_problem_ir` 返回且仅返回：`valid`、`normalized_ir`、`errors`、`warnings`、`skeleton`。

| 规则 | 说明 |
|------|------|
| 不回显目录 | 不返回 `catalog_block_ids`、`catalog_objective_ids`、`constraint_context`；块定义与公式不进对话历史 |
| 缺必需块 → 错误带候选 | `_substitute_candidates` 在报错文本中列出可替代的同类别可选块；骨架完整时不预告任何可选块 |
| 未消费数值参数 | solve_ir 路径（存在约束块且目标块在目录中）判为**错误**，错误信息列出读取该键的块；库外模型（`lp_general` 等，走 `run_solver`）保留**警告** |
| 持久化 | `write_model_of_record` 整份报告落盘，无需剥离派生键（已无派生键） |

验收：`tests/test_ir_schema.py`（报告五键、未消费参数错误/警告分路径、缺块候选）、`tests/test_utils.py::test_model_of_record_persists_the_whole_report`。

## 3. IR 内容约定

| 主题 | 约定 |
|------|------|
| 缺数据先反问 | `describe_model` 列出的必需数据在题面缺失且无法从文字推出时，先用 `final_answer` 列出具体缺失项并停止；不得编造数值、不得用占位字符串凑出一个「可校验」的模型。IR 只用用户真实给出的数据构建 |
| `custom_constraints` | 只收题面明确提出、库无法表达的额外限制；「不考虑容量」「不限定开设数量」这类说明某库块不适用的语句是建模假设，进答复的「模型假设」章节，禁止写入 IR |
| `entities.*.ids` | 按题面出现的写法抄录（中文题面用中文名，不替换成括号内外文）；无名称时用 `I1…`、`J1…` |
| `parameters` | 只放被启用块或目标块读取的键。派生数据（如每单费率 × 订单量）只有在参数不会再被单独变化时才可预先计算；若模型要支持该参数的情景分析，保留源参数（如单位服务成本与需求量），在目标函数中相乘，不要把两者合并成单个系数 |
| 基准用例 | `benchmarks/**` 的 `input_ir.parameters` 同样只含块读取键；`benchmarks/import_orlib.py` 生成的 IR 与该规则同步（UFLP 变体不带 `demand` / `facility_capacity`，CFLP 保留；CFLP 的 `unit_service_cost` 按单位需求存储，不预乘 `demand`） |

`custom_constraints` 的语义判定（题面额外限制 vs 说明某块不适用）没有自动信号，属人工判定点：review 时逐条核对 custom_constraints 是否对应题面中的一个真实限制。

## 4. 最终答复：运行时占位符填充

LLM 不抄写数学模型与结果报表；答复中的两段权威文本由运行时填充（`core/output_format.py::expand_placeholders`，`agents/runtime.py::run_turn` 调用）。

| 项 | 约定 |
|----|------|
| 占位符形状 | `[MODEL_MATH]`、`[SOLVE_RESULT]`，各自单独一行，原样书写，不带反斜杠或 LaTeX 转义；展开时把 `[MODEL_MATH\]` 这类转义变体按同一占位符处理 |
| Jinja 限制 | hamlet 的 `populate_template` 用 Jinja `StrictUndefined` 渲染系统提示词；**提示词与模板文件中禁止出现 `{{ }}` 与 `{% %}`**（`{{MODEL_MATH}}` 会让 agent 构造直接抛 `UndefinedError`）。需要占位符语义时用 `[名字]` 形状 |
| `[MODEL_MATH]` 来源 | 会话 baseline model artifact 的 `normalized_ir`；`[MODEL_MATH:name]` 读命名 artifact；旧会话回退 `model.json` |
| `[SOLVE_RESULT]` 来源 | 会话 baseline solve artifact 的 `result.text`；`[SOLVE_RESULT:name]` 读命名 artifact；旧会话回退 `solve_result.json` |
| 指纹配对 | solve artifact 记录 `model_ref.artifact_id` 与归一化 IR 的 MD5 指纹（`core/problem_ir.py::fingerprint`）；展开时校验模型引用，失配报「模型版本不匹配」 |
| 失败语义 | 占位符未解析（无模型 / 无产物 / 指纹失配）→ 本回合计为错误终止，不把字面量留给用户 |
| 标题合并 | 粘贴的数学文档自带 `## 数学模型` 标题；agent 若在占位符前另写该标题，相邻重复标题合并为一个 |
| 收益 | 防止 LLM 手抄改写公式、删减报表列、翻译实体名；同时免去逐字复述大段 LaTeX 的输出耗时 |

验收：`tests/test_output_format.py::TestExpandPlaceholders`（来源渲染、指纹失配、未解析报错、标题合并）、`tests/test_what_if.py::test_baseline_saves_a_solve_result_artifact` 与 `test_scenario_solves_do_not_overwrite_the_artifact`。

## 5. 数学文档渲染

| 规则 | 说明 |
|------|------|
| 符号说明自洽 | `_render_parameters` 的候选集限制为 `readable_keys(ir)`：符号说明中出现的每个参数都必须出现在某条公式里（悬空符号如 `d_i` 在渲染层不可能出现） |
| 实体名排版 | 非 `[A-Za-z0-9_-]+` 的实体名（中文、带空格）包 `\text{}`，避免数学模式拆分或渲染失败 |
| 数域写进约束 | 决策变量的取值域作为 s.t. 的尾部显式列出（`**变量取值范围**`，位于结构约束与库外规则之后）：0-1 变量写 `x_{ij} \in \{0,1\}, \quad \forall i \in I,\ j \in J`，连续变量写 `w \ge 0`。数域不能只写在符号说明的变量定义里；量词由符号下标推出（`x_ij` → `i \in I, j \in J`） |

验收：`tests/test_model_document.py`（含 `test_all_valid_documents_hide_catalog_ids`：文档不得泄漏目录 id）。

## 6. 对 minds-hamlet 的补丁

对 `minds-hamlet` 的所有补丁集中在 `agents/nl2or_agent.py`，带上游位置注释；`.venv` 里的文件不改（重装即失效）。

| 补丁 | 上游问题 | 位置 |
|------|----------|------|
| `_patch_hamlet_code_parsing` | `parse_several_code_blobs` 只接受「单块」或「多块 + Early Stop」两种形状；模型常见退化：每个工具调用各写一块、单块后跟空的 Early Stop、DeepSeek 原生 `<｜DSML｜ invoke>` 标记、裸 `final_answer(...)` 无围栏。补丁在原始解析失败后依次：解包 DSML 的 code 参数、裁掉 Early Stop 段、按顺序合并多块、最后把裸代码当单个动作 | `hamlet/core/utils.py::parse_several_code_blobs` |
| `_silence_system_prompt_print` | `CodeAgent.initialize_system_prompt()` 末尾硬编码 `print(system_prompt)`（`hamlet/core/agents.py:1486`）；`__init__` 与每次 `run()` 都求值 `self.system_prompt`，整份提示词每回合打印两次，`verbosity_level=0` 不起作用 | `hamlet/core/agents.py:1486` |

解析修复只处理输出形状，不改写代码内容与语义：纯文本答复（没有 ```python 块）不猜测包裹，交给提示词要求「每条消息必须是一个 python 块、答复放在 final_answer 内」；Python 里的 LaTeX 转义（`\]`、`\{`）仍按语法错误交给执行器反馈。占位符的 `[MODEL_MATH\]` 变体在展开时按同一占位符处理。验收：`tests/test_agent.py` 的解析用例（裸代码、正常围栏、多块合并、空 Early Stop、DSML 解包、原生 Early Stop 不受影响、纯文本答复被拒收）。

补丁用 `contextlib.redirect_stdout` 只包住提示词构建，求解输出与日志不受影响。验收：`tests/test_agent.py::test_build_and_prompt_evaluation_are_silent`（capsys）。

## 7. Agent 构造与环境

| 主题 | 约定 |
|------|------|
| 工厂签名 | `agent_factory: Callable[[mode], Any]`；`get_agent: Callable[[sid, mode], Any]`。web 首次构造使用 UI 当前选中的模式（`web/app.py::_get_or_create_agent(sid, mode, factory)`），消除「以 interactive 构造、实际以 automatic 运行」的错配与二次提示词求值 |
| 模式缓存 | `apply_agent_mode` 依赖构造时写入的 `agent._nl2or_mode`：同模式回合跳过重载，异模式才替换模板 |
| 启动横幅 | `build_nl2or_agent` 的 `print("Using model: ...")` 仅 `verbosity_level >= 1` 输出 |
| LiteLLM 价格表 | `os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")` 必须写在项目内**第一次导入 hamlet/litellm 之前**（`agents/nl2or_agent.py` 模块顶部）；litellm 在 import 时读取该变量，`true` 时直接读本地备份，不发 HTTPS 请求。价格表对当前模型 id 本来无用途 |

验收：`tests/test_agent.py::test_startup_banner_follows_verbosity`、`tests/test_main.py::test_first_agent_build_uses_the_selected_mode`、`tests/test_runtime.py::test_factory_receives_the_turn_mode`；人工判定点：CLI 启动输出无提示词、无 `Failed to fetch remote model cost map` 告警。

## 8. 测试面与文档同步

改上述任一约定时同步改动的测试与文档：

- `tests/test_agent.py`（提示词内容与静音）、`tests/test_ir_schema.py`（报告契约与 artifact 元数据）、`tests/test_what_if.py`（solve_ir 产物与求解关联）、`tests/test_what_if_plan.py`（正向/反向/组合/上下文审计）、`tests/test_validation.py`（L0–L4）、`tests/test_output_format.py`（占位符/AnswerManifest）、`tests/test_artifact_store.py`（版本、索引、legacy、imports）、`tests/test_problem_ir.py`（指纹归一）、`tests/test_main.py`（模型汇总/选择/历史）、`tests/test_model_library.py`（检索契约）、`tests/test_ir_catalog.py`（无目录渲染函数）；
- `nl2or_agent/README.md`（目录树、结构图、更新记录）、`issues/README.md`（归档）、本文、`issues/2026-12-09-what-if/what-if.md`、`issues/2026-12-09-what-if/validation.md`、`issues/2026-12-09-what-if/model-library.md`、`issues/2026-12-09-what-if/context-audit.md`；
- `docs/flowchart.md` 与 `docs/flowchart.md` 的 HAMLET 实现映射段。

## 9. 模型 Artifact 与回答引用

模型是会话内可追溯的 artifact，不是 Session 的单一属性。名称是逻辑标识，`artifact_id` 才是身份；同一个名称可以有多个不可变版本。

| 规则 | 说明 |
|------|------|
| 存储 | `utils/artifact_store.py`：扁平 `artifacts/` 下 `model_<id>.json`（完整模型）、`patch_<id>.json`（参数补丁：base + overrides）、`solve_<id>.json`、`state.json`；没有 index、指针目录、answers/imports。完整模型只存 `report`（不再存重复的 `validation`），`normalized_ir` 落盘前去 prose/空参数（指纹不变）；新会话不再写旧 `model.json` |
| 版本 | 同名同指纹幂等；同名同 kind 不同内容必须 `revise=True`（`overwrite=True` 为别名）；同一逻辑名不允许在完整模型/补丁间切换 kind；`baseline=True` 才移动基准指针 |
| 补丁 | `create_model_patch(base_model_id, name, overrides)` 只存 delta；以补丁为基座时先沿 `base_model_ref` 链回到根完整模型，按父→子合并 overrides（子覆盖父）后保存为指向根的扁平补丁，新补丁不依赖其他补丁；旧嵌套补丁仍可递归读取；skeleton（块集合/目标/实体）变化即拒绝，改走 `validate_problem_ir` |
| 关联 | `SolveArtifact.model_ref` 记录 `artifact_id` + name + fingerprint；自动关联只接受唯一指纹匹配，显式 `model_artifact_id` 指纹不符即拒绝；`solve_ir` 只求解，不创建模型/补丁 |
| 基准 | `state.json` 只存 `baseline_model` / `baseline_solve`；补丁不能当 baseline |
| 引用 | `[MODEL_MATH]` / `[SOLVE_RESULT]` 默认 baseline；`[MODEL_MATH:name]` / `[SOLVE_RESULT:name]` 解析逻辑名或 artifact_id；一次回答解析出的 id 由 `AnswerManifest` 内联写入 `conversation.jsonl` 的 assistant entry |
| 兼容 | 旧 `model.json` / `solve_result.json` 只读映射为 `legacy` 合成 artifact，不落盘、不迁移 |

验收：`tests/test_artifact_store.py`（扁平存储、补丁、state、legacy、AnswerManifest）、`tests/test_output_format.py`（命名占位符与 manifest）、`tests/test_ir_schema.py`（校验工具返回 artifact）、`tests/test_what_if.py`（补丁 + 求解关联）、`tests/test_main.py`（模型汇总/选择/历史计数）。

## 10. What-if 情景

What-if 是单情景 `solve_ir` 之上的工作流，不是新的 IR 字段，也不是批量求解器。一个情景由「基准模型 → 数据补丁/结构模型 → solve artifact」组成。

> 术语：本节旧称的“参数补丁/参数情景”均指**数据补丁**，只改参数/数据，不改模型骨架；只有结构情景（块/目标变化）才是模型修改。

| 规则 | 说明 |
|------|------|
| 参数情景 | `create_model_patch(base_model_id, overrides)` → `solve_ir(model_artifact_id=patch_id)`；补丁只存 delta，skeleton（块集合/目标/实体）变化即拒绝；在补丁之上再建补丁会扁平化到根完整模型，新补丁不依赖其他补丁 |
| 结构情景 | 构建 scenario IR → `validate_problem_ir(ir, kind="scenario")` → `solve_ir(model_artifact_id=model_id)`；参数情景不贴 `[MODEL_MATH:name]`，结构情景才贴 |
| 补丁求解 | `SolveIrTool` 从 `patch.overrides` 回填“应用的覆盖”；旧嵌套补丁按父→子累计；solve artifact 记录 `overrides`；报表裁剪为目标项；决策摘要用实体名，无 ids 时用 1-based |
| 情景差异 | 参数补丁与结构情景的 solve text 都带 `**情景差异（相对基准）**`：目标值 delta/百分比与 `y` / `x1` / `z` / `x2` 变化；只在基准 solve 同指纹且为 `Optimal` 时生成；结构情景以 baseline 为基准，基准缺失、同指纹或同一 artifact 时跳过 |
| 可比性 | 目标块或 sense 不同时不与基准相减；不可行情景不给目标值，差异段只写状态；不编造原因 |
| 版本 | 只比较同一 baseline 版本；参数情景引用 `[SOLVE_RESULT:name]` 即可，不要求 `[MODEL_MATH:name]`；结构情景两者都用 |
| 提示词 | 只保留一个 What-if 协议（约 973 字符），交互系统提示词约 19.4k 字符；不恢复 `what_if_manual.json` 或静态 what-if 附录 |

补丁创建时扁平化：以补丁为基座时先沿 `base_model_ref` 链回到根完整模型，合并 overrides 后只保存一个指向根的扁平补丁；旧嵌套补丁仍能读取，但新建时不再产生补丁链。结构情景与参数情景共用同一差异渲染，基准缺失或指纹相同时不生成。未校验/异常状态只是模型 artifact 的 `validation_status`，不是主动导入功能的标志——当前没有模型导入入口。

验收：`tests/test_what_if.py`（补丁扁平化与合并 overrides、报表裁剪、实体名/1-based、情景差异、不可行、结构 scenario diff）、`tests/test_output_format.py::test_named_solve_resolves_without_named_model`、`tests/test_agent.py::TestLoadSystemPrompt::test_what_if_protocol_is_stated_once_and_follows_the_patch_flow`。

## 11. 问题分类

问题类型先看决策对象，再看约束结构。`models.json` 的 `class` 字段必须与下表一致，UI 示例与检索结果也不得把覆盖、背包并列为同一级分类。

| class | 含义 | 代表模型 |
|-------|------|----------|
| `location_problem` | 选址类：选择设施并服务/覆盖需求点 | P-Median、P-Center、UFLP、CFLP、集合覆盖、最大覆盖、预算/容量/强制开设变体、P-Dispersion |
| `knapsack` | 0-1 背包类：在容量内选择物品 | `knapsack` |
| `general` | 通用 LP/ILP、运输、指派等 | `lp_general`、`ilp_general`、`transportation`、`assignment` |

- **覆盖是选址的子类**：最大覆盖、集合覆盖、有容量最大覆盖都属于 `location_problem`；不要把它们归为与选址并列的独立大类。
- **背包是另一类**：决策对象是物品而非设施，约束是容量/重量，不与选址混用。
- 判断顺序：先问“决策对象是设施还是物品”，再看目标（距离/覆盖/成本/价值）和约束（容量/预算/基数）。

## 12. 两条 What-if 路径与 HITL

这里的“正向/反向”指 **what-if 模型由谁生成**：

- **正向**：software 按固定 pattern 组合 model，LLM 解释（software → model → LLM）；
- **反向**：LLM 语义生成 model，software 校验/求解，LLM 解释（LLM → model → LLM）。

原语 `create_model_patch` + `solve_ir` 保留。新增两个工具：

### `what_if`（正向，software-authored）

| action | 语义 | 是否写模型 | 是否改基准 |
|---|---|---|---|
| `plan_forward` | 从当前参数/块派生固定 pattern 计划，写 pending `proposal_*` | 否 | 否 |
| `run_forward` | 仅执行已批准的 proposal：数据 pattern → patch，结构 pattern → model → solve | 写 patch/model/solve | 否 |
| `list_proposals` | 列出方案 | 否 | 否 |

### `compose_model`（反向，LLM-authored）

| 调用 | 语义 | 是否写模型 | 是否改基准 |
|---|---|---|---|
| 无 `proposal_id` | LLM 提交结构化变更，校验后写 pending `proposal_*` | 否 | 否 |
| `proposal_id` + `apply=True` | 仅执行已批准 proposal：`data_only` → patch，`structural` → composed model → solve | 写 patch/model/solve | 否 |

规则：

- **patch 只改数据/参数，不是模型修改**；只有增删约束块或切换目标才叫模型修改。
- `plan_forward` 只产生计划；`interactive` 的 `stepwise` 策略要求 proposal 为 `approved`，`automatic` 的 `end_to_end` 策略允许同一回合内执行 pending proposal（baseline 变更与库晋升仍不自动）。
- 正向结构 pattern 先 `compose_ir` + `validate_problem_ir`；反向结构提案同样先校验，不能绕过模型库。
- 反向 proposal 必须带 `intent` / `rationale` / `expected_effect` / `comparability`，批准前展示变更预览。
- 人工审批记录在 `proposal_*.json`，与 validation 报告一起构成审计链。
- artifact 记录 `source.authoring`：正向 `software_pattern`，反向 `llm_semantic`。
- `promote=True` 只生成 `library_promotion` proposal，不直接写库。
- 已删除 goal search（目标反解）；它不是本设计的指标。
- 恢复历史会话时，`agents/runtime.py::_session_context` 把 baseline model/solve artifact id 追加到系统提示词；新 agent 不需要用户重述题面。`interactive` 确认后必须在同一回合完成 `solve_ir` 并给出完整 `[SOLVE_RESULT]` 答复；“正在求解”不能作为最终答复。

验收：`tests/test_what_if_plan.py`、`tests/test_validation.py`、`tests/test_runtime.py`（历史上下文与状态话术拒绝）。

## 13. Validation 分层

| 层 | 实现 | 阻断 |
|---|---|---|
| L0 库 | `core/validation.validate_library` + `core/library_audit` | error |
| L1 IR | `core/ir_validate.validate_problem_ir`（既有） | error |
| L2 情景 | `core/validation.validate_scenario` | error（数据补丁）/ warning（结构不可比） |
| L3 解 | `core/validation.verify_solve` | error；复用 `build_model` 重算目标/约束/变量域 |
| L4 答复 | `core/validation.validate_answer` + `agents/runtime.py` | error |

`solve_ir` 求解后立即跑 L3；error 不生成可引用结果，warning 写入 solve artifact 的 `validation` 并在输出末尾提示。`verify_solve` 不复制公式，必须使用 `build_model`，避免语义漂移。

## 14. 模型库：维护层 vs 建模层

- 模板（`models.json`）是“有名字的常用组合”，不是模型空间边界。
- `src/core/library_audit.candidate_compositions` 枚举合法的一块增量和目标替换，形成组合空间（当前 173 个规格）。
- `src/core/model_assembly.compose_ir` 只允许库内块/目标；`compose_model` 先生成 pending proposal，批准后才保存为 `kind="composed"` 会话 artifact；匹配已有模板时更新 `problem_families`。
- 正向结构 pattern 与反向 LLM 组合都走同一套 `validate_problem_ir`；数据 pattern/数据提案只产生 patch。
- 晋升模板必须人工审批、补测试/benchmark，不能由 agent 直接写 `models.json`。
- 指标分开报告：维护层（块、可执行覆盖、元数据、兼容规则、测试）与建模层（模板、合法组合、benchmark 覆盖）。

验收：`tests/test_what_if_plan.py`（组合、候选去重、richness）、`benchmarks/library_audit.py`。

## 15. 上下文审计

模型库不进入系统提示词。`benchmarks/context_audit.py` 统计提示词长度、库规模、提示词中出现的 id 数与是否整目录列出；`tests/test_agent.py` 用 150 个合成块证明提示词字节不变。运行时证据与历史对照见 `issues/2026-12-09-what-if/context-audit.md`。

验收：`uv run python benchmarks/audit_context.py`、`tests/test_what_if_plan.py` 的 context audit 用例。
