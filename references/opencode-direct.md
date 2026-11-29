# OpenCode CLI 正式直连入口（opencode-direct，BW-OPENCODE-20261019-S1/S3）

正式入口 `scripts/opencode_direct.py` 服务两个精确模型，各独立 1 槽：
`opencode-go:hungerg-free`（弱档层1，provider `opencode-go`）与
`opencode:deepseek-v4.1-flash-free`（弱档层3，provider `opencode`）。
`opencode:glm-5.3-flash-free` 已于 2026-11-27 退役，旧记录仍可结算。

## 无进展看门狗（BW-DISPATCH-WAIT-20261019-S1）

总墙钟上限仍为 1800 秒。正式入口同时按 stdout JSONL 观察有效事件；连续 300 秒没有任何可解析且带 `type` 的事件时终止本次子进程并记录 `stalled_no_progress=true`、`termination_reason=stalled_no_progress`，保留原始 stdout/stderr，已确认终态后释放本槽。普通噪声、半行和不可解析文本不冒充进展。用户明确要求本次继续等待时可传 `--no-progress-timeout-seconds 0` 关闭无进展门，但总墙钟仍必须保留；负值在 Popen 前拒绝。

入口也监视本轮私有 OpenCode 日志。收到该免费模型的明确 `Free usage limit reached`
流错误后立即终止，确认退出后释放槽位，并在回执标记 `free_quota_exhausted` 与
`failure_classification.quota=true`。额度重置时间由服务端决定。

## 精确模型硬门

- 传入 `--model deepseek-v4.1-flash-free` 时 CLI 收到 `opencode/deepseek-v4.1-flash-free`；
  传入 `--model hungerg-free` 时 CLI 收到 `opencode-go/hungerg-free`。
- 其它模型在读配置、创建输出目录、申请容量或启动进程前以 `cli_model_rejected` 拒绝，退出码 2。
- 弱档层序：OpenCode Go HungerG Free 排第一（层1），OpenCode DeepSeek 排第三（层3）；
  两者均无时段门或 CodeBuddy 额度前提，仍受国内总容量、
  task ID 去重、同一工作区单写与 unknown 保占位约束。见 [全局派工](global-dispatch.md)。

## 工作区与快照

可从任意目录运行 `python /engine/brain-worker/scripts/opencode_direct.py`，并传
绝对 `--workspace /project`、`--prompt-file /path/to/task.md` 和
`--output-dir /path/to/new-evidence`。子进程 cwd 和 PWD 均固定为工作区真实路径。
工作区内文件若被 CLI 误判为 `external_directory`，入口中止该轮并保留原始证据，
确认进程退出后释放槽位。入口配置关闭 OpenCode 快照；CLI 自身的项目 ID 缓存
`.git/opencode` 是独立行为，首次使用 Git 工作区时仍可能写入。

## CLI 形态与传输

- argv：`<executable> run --pure --model <provider>/<ID> --format json`，`shell=False`；
  `--pure` 禁外部插件。
- **完整九节契约 + 任务原文经 stdin 发送**（`prompt_contract` 组合后的 payload 原字节，
  不裁剪、不进 argv）；每个 run 恰好一次 `communicate(input=payload, timeout=...)`。
- 有界墙钟：默认 `DEFAULT_TIMEOUT_SECONDS=1800`，可 `--timeout-seconds` 显式覆盖（正整数），
  0/负值拒绝（`timeout_out_of_bounds`）。OpenCode 独占一个真实写槽，墙钟必须有界，超时后
  kill + 收集真实输出，**如实定为失败，绝不记 healthy**。
- stdin 可用性核验状态（与生产声明分开）：root 已核验官方 v1.19.3 `packages/opencode/src
  /run.ts` 第 401 行使用 `Bun.stdin.text()`（读至 EOF），据此本入口采用 stdin 传任务；
  该核验属**验证记录**，入口不宣称其它未逐行核验的 CLI 特性为事实。

## 可执行文件与私有配置（公开示例用通用路径）

- 配置发现顺序（fail-closed，BW-ZCODE-RESTORE-OPENCODE-REPAIR-20261022）：显式 `--config`
  最高优先，路径不存在/非 JSON 对象一律拒绝、绝不回退；未显式指定时，仓库相邻真实配置
  `scripts/opencode-entry.json` 存在即优先；仅当该默认配置缺失时，才回退本用户已安装
  brain-worker 引擎的同名配置（复用 `install_desktop_skill` 既有引擎根约定，`Path.home()`
  推导，跨用户、无当前用户名/本机路径硬编码；回退候选存在但非法同样抛错，不静默降级）。
  两处都不存在 → 空配置。回退只消费"路径存在 + 解析后 executable 存在"类结果，
  绝不复制或输出私有配置内容。
- 可执行文件解析顺序：入口配置 `executable`/`exe`（绝对路径或 PATH 名）→ 环境变量
  `OPENCODE_EXE` → PATH 中的 `opencode`；全部缺失即如实抛错、0 副作用。
  **公开 example 一律用通用可配置名**
  （`scripts/opencode-entry.json.example`：`{"executable": "opencode", "allowed_tools": []}`），
  不写真实用户安装路径。
- **不复制、不注入任何现有 OpenCode（含 OpenCode Go）凭据**；凭据不进 argv/request/异常/证据。

## 环境隔离（每 run 强制）

- `OPENCODE_CONFIG_CONTENT`：`{"share":"disabled","permission":{"*":"deny","read":"allow",
  "edit":"allow","external_directory":"deny", …显式 allowed_tools},"mcp":{},"plugin":[]}`。
  `external_directory` 恒为 `deny`，配置打不开；`agent`/`task`/`subagent` 永远禁止出现在
  `allowed_tools`（畸形即抛）。默认仅 read/edit（原生 write 由 edit 权限控制）；配置可显式
  追加已授权工具（如 bash），但**这是整工具开关，不是逐文件沙箱**——本入口不宣称任何
  per-file 隔离能力。
- `OPENCODE_CONFIG_DIR`、`XDG_CONFIG_HOME`、`XDG_DATA_HOME` 指向每 run 在 outdir 下新建的
  **私有空目录**（已存在或非空即抛），绝不指向用户全局配置/数据目录。
- `OPENCODE_DISABLE_AUTOUPDATE=1`、`OPENCODE_DISABLE_CLAUDE_CODE=1`、
  `OPENCODE_DISABLE_LSP_DOWNLOAD=1`。

## 生命周期（复用既有原子容量生命周期，零新增服务/表/后台重试）

1. 预检失败（模型/超时/outdir 已存在/prompt SHA 复核/config/argv/`--dispatch-plan`
   preflight）⇒ **零 claim、零 Popen**。
2. `dp.consume_for_entry(..., executor='opencode')` 原子消费/自动路由 claim → `mark_running`
   （真实 wrapper PID）→ `dp.bind_child`（真实子进程 PID + 创建身份；**`bound` 必须显式
   `true`**）。
3. bind 未明确成功：**绝不写 stdin、不杀进程、不假释放**，`mark_unknown` 保留占位
   （`launch_unknown=True`），交 `reconcile` 对账。
4. 子进程已确认退出（含非零退出、超时 kill、异常路径）：无条件 `dp.finish(terminal=
   'finished', success=<真实判定>)` 释放**本 attempt 自己的槽**，并保留真实释放结果；
   Popen 前失败则 `finish(start_failed)`。绝不泄漏、绝不抢占别人名额。
5. `engineering_success/passed` 仅在 协议成功 ∧ 报告绑定 ∧ `execution_evidence_ok` ∧
   未超时 ∧ 无落盘错误 ∧ bind/释放真实成功 时才为真；CLI exit 0 **不证明**任务成功。

## JSON 流语义（逐行事件）

- 事件类型：`step_start` / `tool_use`（part.type=tool）/ `step_finish` / `text` / 顶层 `error`。
- `step_finish.reason=tool-calls` **不是完成**；协议成功要求：进程 exit 0、最后一个
  `step_finish.reason == 'stop'`、无顶层结构化 error 事件、无逐行 JSON 解析错误。
- 工具 `state.error`/权限拒绝与顶层 error **分开记录**；错误分类（permission/auth/quota/
  transport/protocol_parse_failure/model_execution_failure）**只扫描结构化错误字段**，
  绝不扫描正常 prompt、报告正文或工具 output 内容——正常 Read 正文里出现 429/ECONNRESET
  字样不会误报为失败。
- 最终 `text.part.text` 才是原始报告载体；中间 assistant 文字原样保留进
  `summary.intermediate_text_parts`，**绝不删前言制造绑定**。失败时**绝不生成假九节报告**。

## 证据文件（每 run 落盘，完整保存，不含 token）

`stdout.jsonl`、`stderr.log`、`events.jsonl`、`sent-payload-stdin.bin`（stdin 原字节）、
`response.md`（有报告载体时，写后回读 SHA 比对 `readback_match`）、`report-state.json`、
`summary.json`、`request.json`（argv/shell=false/stdin_payload/超时会话、prompt/contract/
sent_payload SHA-256、entry 配置摘要、`no_paid_fallback:true`、真实起止时间）、
`process.json`（PID/exit_code/timed_out）。`summary.json` 另含逐工具回执（成功/失败/权限拒绝/
缺回执）、`observed_models`、原始 `usage_parts`（`usage_billing_basis='unknown'`，只存不解释，
不当账单）。stdout/stderr/事件/请求/进程/摘要完整保存；不打印 token；证据不含 Cookie、
密钥、令牌或账务原文。

## 诚实边界（不得夸大）

- `execution_evidence_ok` 只表示原始工具调用有成功匹配回执且无失败/权限拒绝/缺回执，
  **不代表业务验收**，也不是独立文件系统真相；零工具纯文本传输可协议合法成功，但没有工程
  执行证据。
- `business_verified` 恒 `false`；`free_quota_verified` 恒 `false`；
  `model_backend_identity_verified` 恒 `false`——无后端身份回执时只写 `requested_model`，
  绝不冒充已验证后端身份或免费账单。`report_bound` 独立报告。
- **已验证的真实世界事实（本轮之前，root 提供）**：OpenCode CLI 1.19.3 于私有路径安装；
  两次**合成**任务调用成功（约 17/19 秒）。这**不等于**本正式入口已现场验证——正式入口的
  真实一次 Read/Write 验收由主脑（root）独立执行；本轮 worker 未运行任何 CLI/命令、未调
  真实模型。离线回归（`tests/test_opencode_direct.py` 等）零网络、零凭据、零真实启动。
- CAPABILITY：`execution_control.CAPABILITY['opencode'] = fine_grained=False、
  read_dirs=False`——整工具 profile；要求逐文件 Edit/逐字 Bash 或外部只读目录的任务在
  preflight 即拒（`cannot express per-file…`/`no external read-only directory…`），
  **不得为过测放宽**。

## CLI

```text
python scripts/opencode_direct.py --workspace <abs ws> --prompt-file <abs> \
  --output-dir <abs, must not exist> --stage S --task-id T \
  --model deepseek-v4.1-flash-free|hungerg-free \
  [--config <entry.json>] [--dispatch-claim TOKEN] [--dispatch-store <abs>] \
  [--dispatch-plan <json>] [--active-tasks <json>] [--timeout-seconds N]
```

退出码：0 = 工程通过（含真实释放）；2 = 任何派发前拒绝（零 Popen）；3 = 已派发但工程判定
未通过（真实终态与释放结果仍如实落盘）。
