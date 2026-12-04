# Codex CLI 正式直连

`codex:gpt-6-luna` 只参与强档，位于 Qoder、Claude、ZCode 之后，独立 1 槽。旧 `codex:gpt-6.2-sol` 保留历史结算，旧在途继续占同一槽。国内总守卫为 17 槽。Codex 占位与国内占位共用任务去重、真实工作区单写入及子进程生命周期保护。

## 入口和模型

默认从 PATH 查找 `codex`，其次检查 Apple Silicon Homebrew 路径 `/opt/homebrew/bin/codex`。可用 `scripts/codex-entry.json` 或 `--config <JSON 文件>` 覆盖，配置示例见 [codex-entry.json.example](../scripts/codex-entry.json.example)。`executable` 必须是可执行文件的绝对路径。可省略配置中的 `model`。提供时，它与必填的 `--model` 都必须逐字等于 `gpt-6-luna`，否则在启动前拒绝。

实际启动形状如下。工作目录由入口设为已解析的任务工作区，stdin 传入九节报告契约和 UTF-8 任务原文。

```sh
/opt/homebrew/bin/codex exec --model gpt-6-luna --json --ephemeral \
  --ignore-user-config --ignore-rules --sandbox workspace-write --skip-git-repo-check \
  -c 'approval_policy="never"' -c 'model_provider="openai"' \
  --disable hooks --disable multi_agent --disable multi_agent_v2 -
```

入口固定本轮请求模型、OpenAI provider 和 workspace-write 沙箱，使用 CLI 既有认证。任务需要逐文件 Edit、逐命令 Bash 或外部只读目录授权时，规划和入口控制面会拒绝。可用 `--dispatch-plan` 提交任务级快照校验。入口记录请求模型以及 CLI 事件中暴露的模型漂移，后端模型身份由独立证据确认。原生 Luna 救援保持禁用。

## 通过容量门派工

强档使用 `stage_selection.py --claim` 时，AUTO 的授权集合包含精确池键即可按优先级选择。显式点名时可选择 `fixed`，将本轮用户授权原话填入 `quote`，指定 `user_direct_selection: true`、`runtime: "codex"`、`model: "gpt-6-luna"`，并在 `allowed_candidates` 中包含精确池键。按惯例绑定 `task_id`、`stage`、工作区和任务文件原始字节的 SHA-256。先预览时，一并传回 `--expected-engine-revision`。

控制面可用 `dispatch_pool.py reserve` 或 `select-and-claim`，参数均须含 `--executor codex --runtime codex --model gpt-6-luna`，并绑定同一任务、阶段、工作区和提示词 SHA-256。

```sh
python3 scripts/codex_direct.py --model gpt-6-luna \
  --workspace "$WORKSPACE" --prompt-file "$PROMPT" --output-dir "$OUTPUT_DIR" \
  --stage "$STAGE" --task-id "$TASK_ID" --dispatch-claim "$CLAIM_TOKEN"
```

省略 `--dispatch-claim` 时，正式入口仍通过 `consume_for_entry` 原子认领精确池。使用非默认库时，规划、预留和入口应指向同一 SQLite 路径。浮窗中、弱档仅在摘要计入档外占用。强档显示 Codex 行及其真实占用。`dispatch_pool.py status` 始终在 `pools` 下显示该池容量。

## 失败和回读

入口每次最多启动一个子进程。默认墙钟上限为 1800 秒，可用正数 `--timeout-seconds` 覆盖。macOS 超时停止本次子进程组，确认退出后释放名额，无法确认时保留待核占位。CLI 不可用、模型错误、限额和超时都结束本次调用，保留 CLI 原始错误，禁止自动换路或换模型。若显式预留后在启动前预检失败，可对该次仍未消费的 token 使用 `finish --terminal cancelled` 归还预留。

回读证据包括 `request.json`、实际 stdin、`stdout.jsonl`、`stderr.log`、`process.json`、原样 `response.md`、`report-state.json` 和 `summary.json`。成功须满足 CLI 终态、报告绑定、至少一条成功命令或文件改动回执，以及容量结算。主脑负责独立业务验收。退出码 0 表示入口验收通过，2 表示未启动，3 表示启动后失败。
