# 车队智析 · 租赁小宝

用 openJiuwen 0.1.22 运行钉钉「查询车队多月运营数据对比」工作流和迁移的 [fleet-direct Skill](skills/fleet-direct/SKILL.md)。ReActAgent 让 DeepSeek 根据自然语言选择普通月报、全网对标或综合诊断。CLI 也保留了原工作流的表格及 `车辆运营汇总` JSON 输出。

## 第五阶段 · 经营驾驶舱

**页面操作手册**　[网页版图解](docs/车队智析-Web操作手册.html)　[PDF 打印版](docs/车队智析-Web操作手册.pdf)　[可编辑 Word](docs/车队智析-Web操作手册.docx)

同时查位置和常跑城市时，先看两项均有数据的车辆数，再在车辆明细中筛选「两项都有数据」。两类记录必须按同一 VIN 关联，不能用两个总数代替交集。对于 GCJ-02 联调车载上报，若经纬度的绝对值同时小于 1°，按疑似占位坐标处理，不参与地图标注。

启动方式见下方 Web 工作台。服务启动后打开[经营驾驶舱](http://127.0.0.1:8766/#cockpit)，该链接默认运行合成示例，不会访问业务平台。车队模式将所选月份的运营对比、全网对标和诊断报告与聚焦月车辆关联。

1. 首次验证用示例一车队，选择 2025 年 9 至 11 月。点击地图标记查看车辆信息，点击常跑城市排行筛选地图和车辆明细。点击核查提示中的车辆代号可反查位置。切换聚焦月会重新调用工作流。城市按月、按车辆去重，同一辆车可出现在多个城市。
2. 点击「按 VIN 查询」，选择末次位置、常跑城市或两者。支持 1 至 100 个 VIN，按输入顺序去重编号。示例 VIN 为 `TSTFLEET000000001` 至 `TSTFLEET000000006`。只查询末次位置无需填写月份。单独查车不推断月度经营状况。
3. 已有对话时可在报告中点击「驾驶舱」，也可追问「查看车辆分布和常跑城市」。单独打开时可向聊天框发送「打开示例一车队 2025 年 9 月至 11 月的经营驾驶舱」，先将对话模式切换到示例数据。车队位置查询按指定月份取车，无月份和上文时使用上个完整月。联调请使用本人有权查询的车队和车辆。
4. 查看「智能异常诊断」中的证据、建议和诊断依据。车队与全网对比使用同月、同车型、同能源的样本，单车低运营、组内里程和能耗偏差、定位时效等由本地规则初筛。核查提示不能用作故障定性。点击「工作流」可核对分页、有效数量、无记录数量和失败数量。
5. 车队模式可查看综合报告和下载 11 张工作表的 Excel，新增「经营异常核查」和「车辆城市分布」。工作簿只展示城市级地理信息，车辆代号仅在当前查询有效。驾驶舱结果不写入对话或报告中心，切换查询、离开或刷新前请下载。

### 工作流与数据边界

- [车辆工作流](fleet_agent/geo_workflows.py) 按钉钉编辑器可见的配置迁移。每条工作流均通过 openJiuwen 的 Start、取数、核对和 End 节点执行。末次位置按 100 台一批访问原业务 SOP，每批最多 10 个点做地址解析，地址缺失时仍保留有效坐标。常跑城市按单车和已结束年月查询。钉钉编辑器中的城市 SOP 路径联调返回 HTTP 404，改用车队业务网关已提供的同名相对路径。未命中数据和调用失败分别展示。
- [本机编排](fleet_agent/cockpit_run.py) 先核验运营分页，再将聚焦月 VIN 关联到定位和城市。Web 识别到地理问题后仅使用本地 Worker。原有的三类运营对话仍可用 DeepSeek。车辆地理查询不经过在线模型。联调只向固定的业务网关发送必要参数，浏览器会接收本次查询的匿名车辆点位，请勿共享页面或端口。
- 地图在浏览器使用内置的 [Natural Earth 公共领域底图](https://www.naturalearthdata.com/about/terms-of-use/) 呈现分布，不向第三方地图服务发送点位。底图为简化的东亚 WGS84 地形参考，GCJ-02 上报点与底图可能有偏移。定位时间为北京时间，末次上报点与经营月份相互独立，不能用于还原历史轨迹。城市无记录不以末次位置补齐。

## 第四阶段 · Web 工作台

在已安装依赖的 Windows 项目中，双击 [start-web.cmd](start-web.cmd) 即可启动并打开网页。再次双击会尝试复用已经运行的本机服务。也可以从 PowerShell 启动。

```powershell
Set-Location -LiteralPath 'D:\yukuai project\fleet-agent-openjiuwen'
.\.venv\Scripts\python.exe -m fleet_agent.web --open
```

服务只监听 [127.0.0.1:8766](http://127.0.0.1:8766/)。去掉 `--open` 可只启动服务。端口冲突时追加 `--port 8767`。在启动服务的终端按 Ctrl+C 停止。网页静态资源均随项目提供，无需 Node.js、CDN 或构建步骤。

1. 选择右上角的模型与数据源。有业务配置时默认使用本地规则和联调数据。无业务配置时使用示例。DeepSeek 需配置项目根目录的 `.env`，选择在线模式后页面会提示数据发送范围和费用。切换模式会新建对话。
2. 点击「多月运营对比」将示例填入输入框，或用「车队与月份」指定查询范围。按 Enter 发送，Shift+Enter 换行。示例数据仅提供 2025 年 9 至 11 月，只有日均里程具备全网基准。
3. 依次追问「跟全网比呢？」和「生成综合诊断报告和 Excel」。展开每轮的「工具调用过程」检查实际工具、分页核验、复用情况及耗时。首次使用某种模式需等待 openJiuwen 初始化。
4. 在报告中按车型、能源切换日均里程曲线。间隔月份不连线。右上角可展开报告，或从「报告中心」回看。窄屏点击对话中的报告卡片打开详情。只有有数据且未要求不保存的综合诊断会生成 Excel，点击「下载 Excel」保存到浏览器下载目录。

**留存范围**　Web 的报告与工作簿保存在服务内存，按浏览器会话隔离，不扫描或开放 CLI 的 `outputs/` 目录。刷新后从「最近对话」进入。每个工作区最多 20 个对话，每个对话最多 30 轮。删除对话会移除该对话的报告和下载链接。服务重启或工作区约两小时没有请求后清空，请及时保存需要的 Excel。这是单机演示服务，未接入企业登录和多用户权限体系，请勿直接开放到局域网或公网。

### 从钉钉补充的能力

- 单月查询沿用钉钉「查询车队运营数据」节点的 `team_name` 与 `mt` 文本语义。在已核对的车队转发接口中，单月发 `teamName` 和 `mt`，每页 20 条。多月仍使用 `teamName` 和 `monthList`。二者共用已注册的 openJiuwen 分页工作流，单月失败时直接报错。直连及其他转发地址沿用之前的 `monthList` 约定。
- 问「2026 年 1 月比上月」会同时查 2025 年 12 月和 2026 年 1 月。查完 9 月再问「加上 10 月一起比」会合并两个月。「再看 10 月」仅查询指定月份。「和去年同期比」包含所选月份及其上年同期。已选多个月又要求跟上月比时，本地模式会先问基准月份。
- 沿用钉钉的角色名「租赁小宝」。本版专注车队运营分析，没有迁移个人身份和合同查询，也不上传文件至钉钉。单月工作流的首末 VIN 等内部校验字段不展示到页面。

### Web 代码结构

| 模块 | 职责 |
|---|---|
| [web.py](fleet_agent/web.py) | 本机 aiohttp 服务、流式事件、历史记录、受限 Markdown 渲染和工作簿下载 |
| [web_worker.py](fleet_agent/web_worker.py) | 按模式延迟启动独立的进程，隔离 openJiuwen Runner，同模式依次执行 |
| [web_engine.py](fleet_agent/web_engine.py) | 按对话隔离上下文与已核验数据，提取图表指标，生成内存工作簿 |
| [static](fleet_agent/static/) | 浏览器对话、调用过程、报告中心与 SVG 图表 |

## 第三阶段 · 车队运营诊断与 Excel

先用本地规则和合成数据跑一次，不需要模型密钥或联调配置。

```powershell
Set-Location -LiteralPath 'D:\yukuai project\fleet-agent-openjiuwen'
.\.venv\Scripts\python.exe -m fleet_agent --local --demo --trace --ask "诊断示例一车队2025年9月至11月的运营情况，生成综合分析报告和Excel"
```

用已配置的业务接口验证多轮对话，运行 `.\.venv\Scripts\python.exe -m fleet_agent --local --chat --trace`。使用在线 DeepSeek 时先阅读下方在线模式说明，确认数据可发送后去掉 `--local`。每次输入一行，等待答复后继续。

```text
帮我分析联调测试一车队2026年9月至11月的运营情况，生成一份报告。
跟全网平均水平相比怎么样？
结合刚才的月报和全网对标，做一次车队运营诊断，给我一份综合分析报告和 Excel。
/exit
```

也可以第一轮直接说“诊断联调测试一车队2026年9月至11月的运营情况，生成综合分析报告和Excel”。诊断入口会执行或复用已核验的月报数据，并按相同月份计算全网对标。追问只看某个月份后，诊断默认沿用该月。要恢复整段查询，可说“对整个查询期间做综合诊断”。月份缩小后会重新计算首末差、有效月均值和去重车辆数。

有数据的综合诊断默认在 `outputs/` 生成同名的 Markdown 和 Excel。Excel 包含总览、里程、运营效率、能耗、环比、低运营、全网对标、诊断建议和统计口径。普通月报与单独对标只生成 Markdown。单次查询可指定 `--report 路径.md`，同名文件不会覆盖。用 `--no-save` 禁止保存整个会话，或在当轮问题中加入“不保存”。

### Skill 迁移范围

- 钉钉页面的名称、描述与本机 `fleet-direct-v1.6.2` 包一致，页面未展示线上版本号。本项目以本地包为迁移依据，保留[车队指标算法](fleet_agent/skill_analysis.py)和 [Excel 模板](fleet_agent/excel_report.py)，改用现有 openJiuwen 工作流取数。报告仅保存在本机，未接入钉钉文档上传。工作簿以全网对标和诊断页替代车辆明细，使用分组代称，不列出 VIN 或真实车队编号。
- [统计口径](skills/fleet-direct/references/calculation-rules.md)按车队编号、车型、能源和月份核对九项车队指标。日均里程、运营天数、百公里能耗、低运营占比按有效月份等权计算。车队指标与查询样本分开显示。缺值不补零，冲突值留空。全网对标及首末月里程差距使用同月、同车型和同能源的样本与全网数据。
- [诊断逻辑](fleet_agent/diagnosis.py)从核验后的汇总计算差距、运营不足 10 天的车辆数和核查建议。运营不足 10 天的计数与接口给出的低运营占比口径独立。模型决定入口和参数，诊断结论、数字与文件由本机生成。

## 自然语言查询和 Markdown 报告

在 PowerShell 进入项目根目录。以下命令通过本地规则模拟 DeepSeek 的 Chat Completions 对话，实际执行 openJiuwen ReActAgent、原生工作流和已配置的业务查询接口。

```powershell
Set-Location -LiteralPath 'D:\yukuai project\fleet-agent-openjiuwen'
.\.venv\Scripts\python.exe -m fleet_agent --local --ask "帮我分析联调测试一车队2026年9月至11月的运营情况，生成分析报告" --trace
.\.venv\Scripts\python.exe -m fleet_agent --local --chat --trace
```

对话中可以依次输入「帮我分析联调测试一车队」「2026 年 9 月至 11 月」「再查 9 月和 11 月」。输入 `/exit` 退出。缺少条件时先补问，查询成功后在终端显示 Markdown 并自动写入 `outputs/`。单次提问可以指定 `--report 输出文件.md`，已有文件不会被覆盖。一次进程内的对话共享会话，退出后重新开始。

| 模式 | 对话处理 | 车队数据 |
|---|---|---|
| `--local --demo` | 本机临时兼容接口，无需模型密钥 | 合成样例，2025 年 9 月至 11 月 |
| `--local` | 本机临时兼容接口，无需模型密钥 | 实际业务查询接口 |
| `--demo` 加 `--ask` 或 `--chat` | 在线 DeepSeek | 合成样例 |
| `--ask` 或 `--chat` | 在线 DeepSeek | 实际业务查询接口 |

本地联调以规则解析车队和月份，不执行大模型推理。支持「车队」结尾的常用名称、带引号的完整名称、中文月份、跨年区间、枚举、最近若干个已结束月和上下文补充。单次本地解析最多 24 个月。复杂表达请用引号标明车队全名并明确列出月份。完全离线的测试命令如下。

```powershell
.\.venv\Scripts\python.exe -m fleet_agent --local --demo --ask "分析示例车队2025年九月到十一月的运营趋势"
```

### 切换到在线 DeepSeek

在项目根目录的 `.env` 中填写 `DEEPSEEK_API_KEY`，或使用同名进程环境变量。进程环境变量优先。仅在数据允许发送给模型服务时去掉 `--local`。可以先用合成样例验证模型权限和费用，再连接业务接口。

```powershell
.\.venv\Scripts\python.exe -m fleet_agent --demo --ask "分析示例车队2025年九月到十一月的运营趋势" --trace
.\.venv\Scripts\python.exe -m fleet_agent --chat --trace
```

在线模式使用 [DeepSeek 官方接口](https://api-docs.deepseek.com/zh-cn/) 的 `deepseek-flash`，关闭思考模式，通过工具调用决定查询参数并提供补充核查建议。缺密钥时直接报错，不会自动切换模型。模型服务可见用户输入、对话历史（含用户提供的车队名）、工具参数及去掉标识符的分组汇总。不要在对话里粘贴凭证、VIN 或个人信息。配置文件 `.env`、`fleet.local.json` 和输出报告均被 Git 忽略。工作流的车队名检查只用于防止模型杜撰，业务访问权限仍由服务端控制。

### 多轮对话与全网对标

启动 `--chat --trace` 后，可逐行输入下列问题。每次提问后等待工具执行完成。使用 `--demo` 时请改为“示例一车队”和 2025 年 9 至 11 月，合成数据仅提供日均里程的全网基准。

```text
帮我分析联调测试一车队2026年9月至11月的运营情况
跟全网平均水平相比怎么样？
10月哪类车日均里程落后最多？
能耗呢？
重新生成这支车队的普通月报
/reset
/exit
```

也可以在首轮直接询问“帮我对标联调测试一车队 2026 年 10 月的全网日均里程”。如果缺少车队、月份或年份，智能体会先追问。一次处理一支车队。只需某项指标时可点名，综合对标时显示四项指标。

| 轨迹 | 说明 |
|---|---|
| `[tool] name=fleet_monthly_comparison` | 生成本车队月报，重新执行数据查询 |
| `[tool] name=fleet_network_benchmark` | 生成同月同车型同能源的全网对标报告 |
| `[cache] status=hit` | 同一车队且各目标月份都在本次会话快照内，直接计算，无需访问业务接口 |
| `[skill] name=fleet-direct status=loaded` | SkillManager 已注册并加载技能正文 |
| `[tool] name=fleet_diagnosis` | 执行综合诊断，按选择的月份复用或查询数据 |
| `[component] name=fleet_network_benchmark` | 综合诊断内部按全部四项指标计算全网对标 |
| `[diagnosis]` | 已核验车辆月记录数、车队统计分组数和建议条数 |
| `[cache] status=miss` | 首次对标或诊断、换车队或范围外月份，重新执行完整工作流并替换快照 |
| `[workflow]` 和 `[page]` | 实际工作流执行和每页记录数。同一轮选中对标工具时也可能由工具内部调用工作流 |

查询 9 至 11 月后先只看 10 月，接着问“能耗呢”会继续看 10 月。此时回到 9 月仍能复用三个月的快照。缓存命中只节省业务查询，在线模式仍会调用 DeepSeek。输入 `/reset` 清除会话及快照。业务或模型调用失败时也会清除会话，下一条请写全车队和月份。已保存的报告文件会保留。

对标计算见 [benchmark.py](fleet_agent/benchmark.py)。全网基准直接取自接口返回的 `network`。日均里程、车均运营天数、百公里能耗按车队各项有效样本均值与基准比较，低运营占比取唯一有效车队基准。差值统一为车队减全网，比例差使用百分点。缺失或冲突时标出原因，不用零补齐。不同能源的能耗单独排名。报告只描述指标差距，不能据此确定差距成因。

### ReActAgent 调用链

[agent.py](fleet_agent/agent.py) 用 `Runner.resource_mgr.add_workflow` 注册原生 Workflow，用 `add_tool` 注册对标和诊断两个 LocalFunction，并通过 `agent.ability_manager.add` 暴露三份参数定义。[fleet_skill.py](fleet_agent/fleet_skill.py) 通过 openJiuwen 的 `SkillManager` 注册固定目录中的 Skill，将正文加入 ReActAgent 的 `skills` 提示区，加载后注销文件操作资源。模型没有本地文件或命令工具。

在线模式由 DeepSeek 在每轮选择一个入口和参数。本地规则仅用于 `--local`。每次取数创建独立分页缓冲和流程图，普通月报和全网对标只把 [compact](fleet_agent/report.py) 筛选的汇总或对标分组返回模型。综合诊断只回传技能名、月份和核验状态。工具不发送原始行、VIN、车队 ID、经销商编号、报告文件或网关配置。

同一 CLI 进程复用 openJiuwen 的 `conversation_id`，ContextEngine 配置最近 6 轮上下文。新问题到达时，`AnalysisHistory` 通过 AgentRail 保留前轮工具参数，将已完成的旧指标表及解读替换为简短回执。车队名、当前选定月份、指标和最近一次核验后的分组快照单独保存在本机内存。退出后不跨进程恢复。

[report.py](fleet_agent/report.py) 根据已核对的汇总在本机计算趋势、表格和活跃度。低运营占比仅取无冲突且唯一的车队基准。模型只补充非数值建议，未成功查询时不生成指标报告。`--trace` 将代理类型、实际工作流名、月份与分页计数写入标准错误，不输出密钥或车辆明细。

## 原有结构化查询

使用 PowerShell。当前电脑的项目虚拟环境和联调配置已经就绪。

```powershell
Set-Location -LiteralPath 'D:\yukuai project\fleet-agent-openjiuwen'
.\.venv\Scripts\python.exe -m fleet_agent --team-name "联调测试一车队" --months "202609,202610,202611" --trace
```

- `--json` 输出完整对象，`--trace` 将分页进度和汇总计数写到标准错误，两者可同时使用。
- `--team_name` 和 `--monthList` 兼容钉钉参数名。月份可以是逗号分隔的 YYYYMM 或 JSON 字符串数组。按北京时间校验已结束的自然月，自动去重排序。指定 9 月和 11 月时不会补查 10 月。
- 单月也可以用 `--team_name "联调测试一车队" --mt 202609 --trace`。`--mt` 仅接受一个 YYYYMM，与 `--months` 互斥。
- `--dealer-code` 可选。仅对结果中该经销商的车辆生成经销商基准。未指定时与原流程一样返回空列表。
- 无网络时使用 `--demo`，只切换到本地合成数据。联网查询失败时会返回错误，不会自动切换示例。

```powershell
.\.venv\Scripts\python.exe -m fleet_agent --demo --trace
.\.venv\Scripts\python.exe -m fleet_agent --team_name "联调测试一车队" --monthList "202609,202611" --json
```

## openJiuwen 使用位置

[工作流定义](fleet_agent/workflow.py) 使用 `WorkflowCard` 声明输入，`WorkflowComponent` 执行各节点，`BranchRouter` 决定是否需要续页。每次调用独立创建 `Workflow` 和 `create_workflow_session()`，通过 `Workflow.invoke` 执行。各页的车辆明细保存在本次执行专用的内存中，不进入工作流状态、进度日志或最终输出。

```mermaid
flowchart LR
    start --> normalize --> first_page
    first_page -->|多页| remaining
    first_page -->|一页或空| reconcile
    remaining --> reconcile --> aggregate --> finish[End]
```

| 钉钉步骤 | 新项目节点 | 作用 |
|---|---|---|
| 1–2 | start、normalize | 解析 team_name、monthList，生成查询参数 |
| 3–4 | first_page | 发送 POST，校验首页，按总记录数计算页数 |
| 5–9 | BranchRouter、remaining | 从第 2 页顺序查询，核对页码、总量和返回行数，按月份和 VIN 检查重复 |
| 10 | reconcile | 核对已取记录数、唯一键数量及首页 records，形成 fleet-merged-v1 元数据 |
| 11 | aggregate | [移植的汇总算法](fleet_agent/summary.py)按月份、车型、能源分组，独立计算每项指标有效样本量 |
| 12 | End | 使用对象键 `车辆运营汇总` 输出 summary |

[数据源](fleet_agent/source.py) 将车队名称转换为 teamName，多月查询将 monthList 转为字符串数组并共用分页，钉钉单月查询使用 mt。请求业务失败、缺页、重复车辆月、返回车队不匹配或汇总不完整会使本次查询失败，CLI 以非零状态结束。数据未处理完成返回 DATA_NOT_READY。命中 0 条则保留月份和零计数，不据此推定停运。

## 结果解读

- `expectedRecords`、`processedRecords` 统计车辆月记录，`distinctVins` 跨月去重。每个请求月都有一条 `monthly` 记录。
- `groups` 中 `sampleMean` 为命中样本均值。每列按 `validN` 独立排除空值，保留有效的零值。能耗保持原单位，不跨能源混算。
- `sampleDeltaVsPrevious` 用同车型、同能源、自然上月的未舍入均值计算差额。中间缺月时不跨月计算，差额与官方环比百分数分开。
- `network`、`teamBenchmarks` 和 `dealerBenchmarks` 分别引用全网、车队和指定经销商的上游指标。组内重复值只引用一次，冲突字段从结果移除并计入 `conflicts`。低运营比例直接取车队基准，不能用命中车辆数推算。
- 完整 JSON 仍可能含车队标识和经销商编码，仅限授权场景使用。作为库嵌入其他服务时，需由宿主配置 openJiuwen 日志级别及访问权限。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\acceptance.py -v
```

前两条离线执行。最后一条通过实际 CLI 只读访问本机配置的联调接口，要求测试数据仍然存在。该验收单独运行，不会随普通单元测试触发。验收数据来自“联调测试一车队”2026 年 9 至 11 月的钉钉预览。按每页 30 条共取 4 页，预期 120 条车辆月记录、40 台车、6 组，逐组核对以下指标。若上游样本发生变化，先核查来源再更新预期值。

| 月份 | 车型 | 日均里程 km | 车均运营天数 | 百公里能耗（两位小数） | 车队低运营占比 |
|---|---|---:|---:|---:|---:|
| 202609 | 牵引 | 208.0 | 18.1 | 26.68 | 10% |
| 202609 | 载货 | 209.8 | 17.3 | 26.73 | 15% |
| 202610 | 牵引 | 180.0 | 18.2 | 26.98 | 15% |
| 202610 | 载货 | 181.8 | 17.0 | 27.03 | 5% |
| 202611 | 牵引 | 220.0 | 17.9 | 27.58 | 5% |
| 202611 | 载货 | 221.8 | 17.1 | 27.63 | 10% |

## 在新环境安装

本机验证使用 Windows、Python 3.13.2 和 openJiuwen 0.1.22。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m fleet_agent --demo
```

联网时按 [配置模板](fleet.example.json) 在项目根目录新建 `fleet.local.json`，也可以用 `--config` 指定文件。不要覆盖已有的联调配置。只使用可信配置，接口地址不接受用户动态输入。

| 配置 | 行为 |
|---|---|
| url | 实际 POST 地址。远端使用 HTTPS，本机测试可用 HTTP |
| forwardUri 是相对路径 | 使用钉钉联调转发格式，外层为 uri、method 和 JSON 文本 params |
| forwardUri 是完整地址 | 外层字段使用 url、method 和 JSON 文本 params |
| 省略 forwardUri | 直接发送 teamName、monthList、pageNum、pageSize |
| pageSize | 5 到 30，默认 30，钉钉单月查询固定 20 |

`fleet.local.json`、虚拟环境和日志已在 .gitignore 中排除。不要将包含这些文件的项目目录直接打包分享。本地模拟端点仅在联调期间绑定 127.0.0.1 随机端口，退出即关闭。
