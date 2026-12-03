# brain-worker

**Codex CLI 执行端**独立登记 `codex:gpt-6.2-sol` 1 槽，通过显式授权认领。国内三档 AUTO 仍按下列策略运行。见 [Codex 直连](references/codex-direct.md)。

**2026-12-03 用户指令（当前权威，覆盖本文全部历史口径）**：三档常态 strong **3 池/4 槽**（国际 Qwen4-Max-Preview、Claude、ZCode；全部无时段门）、medium **3 池/4 槽**（同层序，仅国际 Qwen4-Max-Preview 受北京时间 22:00（含）–次日 08:00（不含）夜间门，Claude 受工作日高峰门）、weak **7 池/10 槽**。weak 按优先级推进：① `opencode:deepseek-v4.1-flash-free`；② `cursor:auto`；③ `codebuddy:glm-5.3-flash`；④ `claude:deepseek-flash`；⑤ `zcode:GLM-5.3-Flash`；⑥ `qodercn:Qwen-3.8-Max`；⑦ `qodercn:DeepSeek-Flash`。仅第⑥项 CN Qwen-3.8-Max 受上海时区 22:00（含）–次日 08:00（不含）新派门，其余 weak 池不受该时段门。国际 Qwen4-Max-Preview 容量 **1**，Claude **2**，ZCode GLM-5.3 **1**，Cursor **1**，weak 其余各池按代码登记；CN DeepSeek-Flash 为 **weak-only、容量 2、最低优先级**。国内物理总容量 **18**；`ALL_POOL_KEYS` **12 池、容量和 17**。`opencode-go:hungerg-free`、`qoder:HungerG`、`qodercn:HungerG` 均作为 **0 容量 retired 历史键**保留，用于识别和结算旧在途记录，绝不进入任何新派策略、候选、时段门、限额窗口或浮窗活动行；显式新派返回 `unknown_pool`。`qoder:Sonus` 额外登记 1 槽但不参与任何档位新派；`codebuddy:deepseek-v4.1-flash` 保留 1 槽物理登记但不参与任何档位新派。Qoder CN 入口必须显式指定受支持模型；缺少 `--model` 或请求 `HungerG` 均在零 Popen 前拒绝，绝不静默替换。OpenCode 入口只支持 `--model opencode/deepseek-v4.1-flash-free`（`opencode-go` runtime/executor 已移除）。900 秒限额短窗适用于 `qoder:Qwen4-Max-Preview`。唯一策略数字来源为 `scripts/dispatch_mode.py` 与 `scripts/dispatch_pool.py`。

**2026-11-28 历史指令（已被顶部 2026-12-01 覆盖）**：国际内置 `Qwen4-Max-Preview` 更名为 `HungerG`（`qoder:HungerG`）；CN 同期使用的内置名称后来退役，当前 `qodercn:HungerG` 仅保留为 **0 容量历史键**，不再复述其旧候选、容量、层序或时段资格。当时新增 `opencode-go:hungerg-free`（容量 1），并对三档池集合、层序、容量与时段做过阶段调整；这些历史资格均已被 2026-11-29 覆盖。旧 Qwen4 与 Qwen3.8-Max 键保留 0 容量 legacy-retired 语义，仅供旧在途识别与结算。

**2026-11-27 历史用户指令（已被后续策略覆盖）**：`opencode:glm-5.3-flash-free` 已退役。正式入口和所有档位仅保留 OpenCode 的 `deepseek-v4.1-flash-free`。退役池不显示在浮窗，历史在途继续计入总占用并按原流程结算。当时弱档为 4 池、5 槽，国内总容量为 16；这些数字与资格均仅属该历史时点。此处覆盖下方历史口径。

**弱档顺序（2026-12-03）**：OpenCode DeepSeek → Cursor auto → CodeBuddy GLM → Claude → ZCode GLM-5.3-Flash → Qoder CN Qwen-3.8-Max → Qoder CN DeepSeek-Flash。浮窗按同一顺序显示活动池；其中 Qwen-3.8-Max 仅上海夜间可新派，白天跳过。HungerG 三键仅保留历史在途识别，不作为活动行。

**2026-11-14 当前权威：BW-MAC-COMPAT-20261114（macOS 兼容性，S1/S2）**。本仓库在 macOS（darwin/arm64，实测 ZCode 桌面 3.18.2 + ChatGPT 桌面端）上完成兼容性开发：

- **S1 引擎修复**：`dispatch_pool.process_identity` 新增 macOS 创建身份探针（libproc `pbi_start_tvsec/usec`，身份串 `mac:{sec}:{usec}`）——此前 darwin 落 /proc 分支恒 None，PID 复用绑定失效；浮窗单实例补 POSIX flock 闸（`~/.brain-worker/widget-instance.lock`，目录不可写诚实降级放行）；CI 矩阵加 `macos-latest`。另修复主仓回归：`qoder_direct.py` 对 `consume_for_entry` 的失效 `priority_enforced` 参数调用（48ae2a2 遗留，全平台崩溃）。
- **S2 ZCode app-server 传输**：macOS 桌面端自带 CLI 的 `zcode app-server`（ZCode Protocol stdio，实测帧型=无 `jsonrpc` 键行分隔 JSON）成为第二个正式传输 `scripts/zcode_appserver_direct.py`——与 SDK 传输同一 `zcode:GLM-5.3` 池、同一门序列（availability→容量 claim→额度门→bind_child→真实退出结算），权限 fail-closed（`interaction/requestPermission` 默认选官方 deny 选项并逐请求落证，`--allow-tools` 显式名单才 allowOnce；`--tools` 非空即拒；yolo/guarded/auto 一律不提供）；超时 ≠ 429；证据契约与 zcode-direct 同形。离线回归 14 项全绿（`tests/test_zcode_appserver_direct.py`）。SDK bootstrap 直连在 macOS 与 Windows 同法仍需官方源码树构建（桌面端 `zcode.cjs` 实测不能作 bootstrap 模块导入）；本机候选路径探测用 `python3 scripts/zcode_direct.py --suggest-config`（只读 doctor）。详见 [zcode-appserver-direct](references/zcode-appserver-direct.md)。
- **主脑（ChatGPT 桌面端）Mac 用法**：与 Windows GPT 桌面完全同构——零配置 human-relay（主脑读本仓库 SKILL.md，生成完整可复制阶段提示词，用户转发外部桌面 Agent，原始报告回传验收）；不创建 `config.yaml`，不需要任何 API。Mac 本机依赖（仅运行引擎脚本/浮窗时需要）：`python3`（≥3.10）；浮窗需 `brew install python-tk@3.15`（homebrew Python 默认无 tkinter，缺失时浮窗如实报错不假装运行）；测试 `python3 -m pip install pytest`（建议 venv）。引擎根不落 `~/.ccsc` 时用 `BRAIN_WORKER_HOME` 或 `install_desktop_skill.py --engine-root` 指向本机引擎副本；桌面技能安装目标 `~/.zcode/skills`（ZCode 桌面 Mac 同目录，宿主信号 `ZCODE_APP_VERSION`/`ZCODE_DESKTOP_CONTEXT_PROMPT_ENABLED` 实测注入）。
- 桌面端自带 `~/.local/share/zcode-cli/zcode.cjs` 实测只能作 CLI（`app-server`/`commands` 等子命令可用），不能作为 SDK bootstrap 模块导入；此为 S2 新增传输的直接动因，SDK 传输的 macOS 构建路径不变。

**2026-11-16 历史：BW-WEAK-RESTRUCTURE-20261116（用户明确指令；池集合、层序与容量已被顶部 2026-12-01 覆盖）**。当时弱档重构四项：

1. **全部 Qoder 池从弱档去除**——`qodercn:Qwen4-Max-Preview`、`qoder:Qwen4-Max-Preview`、`qoder:Qwen3.8-Flash`、`qodercn:Qwen3.8-Flash` 在 weak 一律 `mode_excluded`（sent=false、零新占位、绝不静默换模型）；两内置 Qwen4-Max-Preview 在 strong/medium 的资格不变，两个 Qwen3.8-Flash 池自此**无任何档位**可新派（登记与历史在途安全语义原样保留）。
2. **弱档 ZCode 只用 GLM-5.3-Flash**——新独立池键 `zcode:GLM-5.3-Flash`（容量 1、无时段门），与 strong/medium 的 `zcode:GLM-5.3`（容量 1）各自独立 1 槽、互不占位；`zcode:GLM-5.3` 自 weak 移除（strong/medium 不变）。**物理总容量 16→17**（MAIN_FORCE+OVERFLOW 求和自动得出）。
3. **Claude Code 调到弱档倒数第二**——`claude:deepseek-flash`（容量 2、工作日高峰门）位于 CodeBuddy GLM 之后、ZCode GLM-5.3-Flash（最后）之前。
4. **`codebuddy:deepseek-v4.1-flash` 从弱档取消**——同 Qoder 池，自此无任何档位可新派（mode_excluded，登记保留）。

**2026-11-22 历史：BW-WEAK-TIER-ENFORCE-20261122（用户明确指令：简化逻辑——弱档只看优先级）**。当时 weak = **纯优先级队列**：按层序取第一个有空位的池（OpenCode DeepSeek > CodeBuddy GLM > Claude > ZCode GLM-5.3-Flash），**不参照 availability、限额短窗、时段门、executor 组合冲突、入口运行时等任何其它判断**；请求组合不是队首 → routing_required 到队首（Cursor/Codex 等宿主直接调 zcode 入口也会被队列接管，绝不跳队直派 zcode）；队列全满 → capacity_full。当时弱档**无任何时段门**（Claude 高峰门从弱档移除，仅存于 medium），物理总容量 **17**；2026-11-29 起 weak 为 8 池/11 槽（该口径已于 2026-12-01 被 6 池/9 槽取代），并保留 CN Qwen-3.8-Max 夜间门例外，本段纯队列／无门说法仅作历史。浮窗弱档空闲只显示当档可新派池，被移出弱档的池有真实在途遗留时整行保留并标「本档不参与」。

当前新派范围（2026-12-03）：strong 常态 **3 池/4 槽**（国际 Qwen4-Max-Preview > Claude > ZCode，全部无时段门）；medium **3 池/4 槽**（同层序；国际 Qwen4-Max-Preview 北京时间夜间门 + Claude 工作日高峰门）；weak **7 池/10 槽**（按优先级：OpenCode DeepSeek > Cursor auto > CodeBuddy GLM > Claude > ZCode GLM-5.3-Flash > Qoder CN Qwen-3.8-Max > Qoder CN DeepSeek-Flash；仅 Qwen-3.8-Max 受上海夜间门）。物理总容量 **18**，`ALL_POOL_KEYS` **12 池、容量和 17**；HungerG 三键为 0 容量 retired 历史键。

**2026-11-15 历史权威：BW-QWEN4-SONUS-REMOVE-20261115（用户明确指令；其弱档与容量口径已被顶部 2026-12-01 覆盖，Sonus 全档去除新派仍有效）**。两项变更：

1. **Sonus 从所有档位去除新派**——唯一权威开关 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = True`（持久事实）。三档（含 strong）可新派集合全部剔除 `qoder:Sonus`：AUTO 不选；显式 reserve/select-and-claim、consume、claim-due 与正式 Qoder `--model Sonus` 一律 `mode_excluded`（sent=false、零新占位、绝不静默换模型）。**遗留 reserved 的 Sonus claim 不再放行 consume**（sonus_legacy_reserved 例外已删除，reserved 安全释放为 start_failed）；已在途 running/unknown 不追杀、不假释放，继续安全计数与自然终态结算。浮窗三档空闲一律整行隐藏；真实在途遗留整行保留并标「不接新派（用户指令）」。容量登记 1、模型字面量、优先级历史层号、宿主递归排除、物理总容量 16 与历史 attempt 全部保留。strong 常态降为 **4 池/5 槽**（两内置 Qwen4-Max-Preview > Claude > ZCode）。
2. **两个 Qoder 内置 Max 官方显示名改为 Qwen4-Max-Preview**——`qoder:Qwen4-Max-Preview` / `qodercn:Qwen4-Max-Preview`（SDK argv `--model` 与池键同一字面串）；旧池键 `qoder:Qwen3.8-Max` / `qodercn:Qwen3.8-Max` 以 0 容量降为 legacy-retired：不再接任何新派、绝不映射到新池，旧池在途 attempt 继续安全计数（计入物理总 16 守卫）与自然终态结算，绝不丢失。带短横线的 `qodercn:Qwen-3.8-Max` 仍是独立**已禁用**自定义池（BW-QODERCN-TOKEN-MAX-DISABLE-20261028），历史身份与禁用语义原样保留，与 CN 内置新名互不冲突。

历史新派范围（BW-WEAK-RESTRUCTURE-20261116 前口径，已被 2026-11-28 HungerG 与弱档 7 池口径覆盖）：strong 常态 4 池/5 槽（两内置 Qwen4-Max-Preview > Claude > ZCode，全部无时段门）；medium **4 池/5 槽**（两内置 Qwen4-Max-Preview > Claude > ZCode）；weak ~~10 池/13 槽~~（**曾改为 5 池/6 槽**，后由 BW-WEAK-RESTRUCTURE-20261116 与 BW-HUNGERG-WEAK-20261128 覆盖）。

（历史命名说明：下文 R3/R2/20261028/20261026/20261024 等历史段落中经 2026-11-15 批量改名同步出现的 `Qwen4-Max-Preview` 字样，在各自历史时点实际为 `Qwen3.8-Max`；Sonus 相关历史描述均按当时口径存档。）

**2026-10-29 历史（已被 2026-11-15 BW-QWEN4-SONUS-REMOVE-20261115 覆盖）：BW-SONUS-REENABLE-20261029-R3（Qoder 国际／Sonus 恢复使用）**。`qoder:Sonus` 恢复常态新派资格，唯一权威开关 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = False`，明确覆盖 BW-SONUS-TEMP-DISABLE-20261028-R2 的全档临时禁用（R2、BW-SONUS-REENABLE-20261028 与 BW-SONUS-TEMP-DISABLE-20261026 均保留为历史）。Sonus 只参与 strong：新派优先级第一（层=1）、独立 1 槽、无时段门；strong **5 池/6 槽**（Sonus > ZCode > Claude > 两内置 Max）；medium 仍 4 池/5 槽、weak 仍 10 池/13 槽，medium/weak 显式 Sonus 继续 `mode_excluded`，绝不静默换模型。strong 下 AUTO、显式 reserve/select-and-claim、consume、claim-due 与正式 Qoder `--model Sonus` 恢复既有正常路径；容量满如实 `capacity_full`，不伪装为额度/认证/时段问题；Sonus 不属于 Qwen Max，不吃 Max 限额标记。恢复只影响之后的新派发：既有 reserved/running/unknown 不追杀、不改派、不假释放；R2 的「全档临时禁用」专项例外实现与回归能力保留，只在开关再次为 True 时生效。浮窗：strong 空闲显示 Sonus 且排第一；medium/weak 空闲隐藏；切档前遗留在 medium/weak 保留整行、显示真实状态并标「本档不参与」直到真实终态。物理总容量 16、Sonus 登记容量 1、模型字面量、宿主递归排除与历史 attempt 全部保留。

**2026-10-28 历史：BW-QODERCN-TOKEN-MAX-DISABLE-20261028（CN Qwen-3.8-Max 当时全档禁用；该资格已被顶部 2026-12-01 的 weak-only 夜间门策略覆盖）**。用户要求禁用 `qodercn:Qwen-3.8-Max`（Qoder CN／Qwen-3.8-Max（自定义模型））在 strong、medium、weak 的全部新派发；不影响 `qodercn:Qwen4-Max-Preview`。AUTO 不选目标，显式 reserve/select-and-claim、无 claim 的正式 CN 入口与票据回收均不得新建占位，按 `mode_excluded` 如实说明“用户要求禁用”，不是额度、认证、时段、容量或永久退役。Luna 原有总禁用门保留。已存在 reserved/running/unknown 不追杀、不假释放、不改派；禁用前合法取得且仍 reserved 的精确 claim 可沿既有生命周期启动、结束，工作区、PID、容量、token、权限与时段校验照旧，例外不泛化。

当时新派范围（历史口径，已被 2026-11-15 / 2026-11-28 覆盖）：strong 常态 5 池/6 槽（Sonus > ZCode > Claude > 两内置 Max，全部无时段门）；medium **4 池/5 槽**（两内置 Max > Claude > ZCode）；weak **10 池/13 槽**（CN 内置 Max > ZCode > Claude > 国际 Max > CodeBuddy DeepSeek > 两 OpenCode > CodeBuddy GLM > 两 Flash）。medium/weak 保留两内置 Max 夜间门与 Claude 高峰门。目标池精确 key、模型名、容量登记 **2**、历史 attempts、宿主递归排除均保留，物理总容量仍 **16**，不是 retired/legacy。浮窗三档空闲隐藏目标；遗留在途整行按真实状态和占用显示，标“已禁用（用户指令）”，真实终态后隐藏；其它池与汇总不变。

下文和 references 中的“CN 自定义 Max 恢复”“三路 Max”、6/5/11 池及旧可新派槽数，凡包含目标池新派资格者，均为已被本次 2026-10-28 禁用覆盖的历史，不构成重新启用授权。共享手动档位机制与其它规则仍适用。

**历史三档描述（新派池数/槽数和 CN 自定义 Qwen-3.8-Max 资格已被顶部 2026-10-28 禁用覆盖；BW-MANUAL-THREE-MODE-DOCS-20261023，2026-10-23 用户明确指令，覆盖本文与 references 中所有「Claude 全天可派」「国际 Qoder Max 全天可派」与一切单一静态层序/时段门口径）**：派发档位是全宿主共享的**手动三档**，唯一策略来源 `scripts/dispatch_mode.py`（档位文件 `~/.brain-worker/dispatch-mode.json`，可用 `BRAIN_WORKER_DISPATCH_MODE_FILE` 覆盖；`dispatch_pool`/`stage_selection`/浮窗每次裁决现读同一份）。**默认 weak**；手动切档原子保存、**只影响之后的新派发**，在途任务（reserved/running/unknown）绝不中断/追杀/改派；缺文件/畸形/非法/不可读一律**安全回落 weak** 并如实报错误短码；Claude 时段门依赖 `deepseek_offpeak` 异常一律 **fail-closed**（当作窗口关闭）。三档口径：**strong** 仅 6 个精确池——`qoder:Sonus`（国际 Qoder／Sonus，独立 1 槽、层=1 全档第一，BW-STRONG-SONUS-20261024）> `zcode:GLM-5.3`（1 槽）> `claude:deepseek-flash`（2 槽）> 三路 Qwen4-Max-Preview（1+1+2 槽），**6 池全部无时段门**，其余池新派发一律 `mode_excluded`；**medium** 仅这 5 池（不含强档专属的 Sonus）但层序为 三 Max > Claude > ZCode，三 Max 仅北京 22:00（含）–08:00（不含）可新派、Claude 恢复既有工作日高峰门、ZCode 无门；**weak**（默认）才有全部 11 个精确池/弱档可新派合计 15 槽（不含 Sonus），层序 两个 CN Max=1 > ZCode=2 > Claude=3 > 国际 Max=4 > CodeBuddy DeepSeek=5 > 两 OpenCode=6 > CodeBuddy GLM=7 > 两 Flash=8，三 Max 夜间门 + Claude 高峰门照常、其余无门。单次 reserve/select/consume/claim-due 事务内档位只读一次。限额短窗、容量、总守卫、工作区单写、权限门、失败轮转、Luna 禁用全部照旧。浮窗展示（BW-WIDGET-LEGACY-VISIBILITY-20261023）：strong 只显示本档参与的 6 个池（Sonus 第一）、medium 只显示 5 池（不含 Sonus），被排除且无任何在途（reserved/running/unknown）的池整行不显示；有遗留在途的排除池（含 strong 留下的 Sonus）整行保留、按真实状态显示并标「本档不参与」直到真实终态；weak 仍显示全部（空闲不含 Sonus）；只影响展示行，占用汇总与新派排除规则不变。本文下方两段「Claude 全天」「国际 Max 全天」旧覆盖段一律为被本段覆盖的历史档案。

**Sonus 再次暂时禁用（BW-SONUS-TEMP-DISABLE-20261028-R2，用户明确指令，历史档案，已被 2026-11-15 BW-QWEN4-SONUS-REMOVE-20261115 去除覆盖）**：`qoder:Sonus` 从 strong/medium/weak **所有档位**的可新派集合中剔除，唯一权威开关 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = True`（可逆：改回 False 即完整恢复三档常态口径）。AUTO 不选它（strong AUTO 首选变为 ZCode=2，strong 实际 4 池/5 槽）；显式 reserve/select-and-claim/consume/claim-due/正式 qoder 入口一律 `mode_excluded`（sent=false、零新占位、绝不静默换模型），文案明确「暂时禁用（用户指令）」，绝不伪装成额度、认证、时段、容量或永久退役。容量登记（独立 1 槽）、模型字面量、优先级表历史层号、宿主递归排除、物理总容量 16 与历史 attempt 全部保留；绝不加入 legacy/retired、绝不清理旧记录。浮窗：三档空闲时 Sonus 整行隐藏；遗留 reserved/running/unknown Sonus 整行保留、真实状态与占用照常并标「暂时禁用（用户指令）」直到真实终态。禁用只针对**新派发**——禁用前合法取得且仍 reserved 的精确 Sonus claim 沿既有完整校验（token/task/workspace/PID/容量/权限）继续启动/结束，例外绝不泛化到其它 mode_excluded 池；已有 running/unknown 不追杀、不改派、不假释放。下方恢复启用与旧禁用段均为历史档案。

**Sonus 恢复启用（BW-SONUS-REENABLE-20261028，用户明确指令，历史档案，已被上方 BW-SONUS-TEMP-DISABLE-20261028-R2 再次禁用覆盖）**：`qoder:Sonus` 恢复原有三档口径——strong 专属、优先级第一（层=1）、独立 1 槽、无时段限制；strong AUTO 在 Sonus 合格且有容量时首选 Sonus；medium/weak 仍不参与新派发，显式请求如实 `mode_excluded`。唯一权威开关 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = False`（True 时的全档禁用特殊分支一律只在 True 时生效）。物理总容量仍 16、容量登记/优先级表/宿主递归排除/历史 attempt 全部保留不变。浮窗：strong 空闲显示 Sonus 且排第一；medium/weak 空闲不显示；切档前遗留在途仍按既有规则整行保留（strong 参与、medium/weak 标「本档不参与」）直到真实终态。下方 2026-10-26 禁用段为历史档案，不再覆盖当前策略。

**Sonus 暂时禁用（BW-SONUS-TEMP-DISABLE-20261026，用户明确指令，历史档案，语义已被 BW-SONUS-TEMP-DISABLE-20261028-R2 按原文重新启用）**：用户要求**暂时禁用** `qoder:Sonus` 参与任何新派发。唯一权威开关是 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = True`（可逆：改回 False 即完整恢复三档原口径）。Sonus 从 strong/medium/weak **所有档位**的可新派集合中剔除：AUTO 不选它（strong AUTO 首选变为 ZCode=2，其余五池优先级/无时段门不变、不重编号）；显式 reserve/select-and-claim/consume/claim-due/正式 qoder 入口一律 `mode_excluded`（sent=false、零新占位、绝不静默换模型），拒绝文案明确写「用户要求的临时禁用」，绝不伪装成额度、认证、时段或永久退役。Sonus 的容量登记（独立 1 槽）、模型字面量、优先级表历史层号、宿主递归排除、物理总容量 **16**（不降为 15，以容纳禁用前遗留的在途 Sonus）与历史 attempt 全部保留；绝不加入 legacy/retired、绝不清理旧记录。浮窗：三档空闲时 Sonus 整行隐藏；遗留 reserved/running/unknown Sonus 整行保留、真实状态与占用照常并标「暂时禁用（用户指令）」直到真实终态（不是失败、不是限额）。遗留生命周期（S2 收紧）：禁用只针对**新派发**——禁用前已合法取得 claim、仍为 reserved 的旧 Sonus token 仍可经 `consume_for_entry` 继续启动/mark running（dispatch_pool 内 Sonus 专项最小例外，工作区/容量/PID/限额等门全部照旧）；新 reserve/select/claim-due 一律零占位拒绝，该例外绝不泛化到其它 mode_excluded 池。

**强档新增 Qoder 国际 / Sonus（BW-STRONG-SONUS-20261024，用户明确指令，历史档案；曾由 BW-SONUS-REENABLE-20261029-R3 恢复，现已被 2026-11-15 全档禁用与顶部 2026-12-01 覆盖，不构成当前常态口径）**：`qoder:Sonus` 是国际 Qoder CLI `--list-models` 只读核验过的精确字面模型名，为 strong 专属独立 1 槽正常主力池——strong 新派 Sonus=1 全档第一、无任何时段门；物理总容量 `DOMESTIC_TOTAL_CAPACITY` 由 15 升为 **16**，weak/medium 可新派容量仍为原 **15**（Sonus 永不进其候选）。medium/weak 显式 Sonus 一律 `mode_excluded`（sent=false、零新占位、绝不静默换模型）；Sonus 不属于 Qwen Max，不套 Max 夜间门、不纳入任何 Max 限额标记，也不是 legacy/未知池。国际 Qoder 入口以精确 `--model Sonus` 绑定/消费 `qoder:Sonus` claim（有空即 claim、满即如实 capacity_full、绝不 fallback）；Qoder 桌面宿主排除集另加 `qoder:Sonus`，ZCode 宿主范围不扩大。其余档位排序、池容量、额度/轮转/Luna/权限语义一律不变。

**历史档案（已被上方 BW-MANUAL-THREE-MODE-DOCS-20261023 覆盖，勿当现行规则引用）**：`claude:deepseek-flash` 曾按 BW-CLAUDE-ALLDAY-QMAX-AFTER-20261023 解除全部派发时段限制、全天可派（`deepseek_offpeak` 只作历史兼容纯函数保留）；国际 `qoder:Qwen4-Max-Preview` 曾按 BW-QODER-INTL-MAX-ALLDAY-20261023 解除北京时间 22:00–08:00 时段限制、全天可派，时段门权威集合当时收窄为两个 CN Max；当时层序为 两个 CN Max=1 > `zcode:GLM-5.3`=2 > Claude=3 > 国际 Max=4 > CodeBuddy DeepSeek=5 > 两 OpenCode=6 > CodeBuddy GLM=7 > 两 Flash=8。三档口径下，Claude 高峰门与三路 Max 夜间门在 medium/weak 恢复、strong 全无门，见上段与 [global-dispatch](references/global-dispatch.md) 顶部三档覆盖段。

`brain-worker` 是一个 Codex Skill，用来固化“主脑 + 苦力 Agent”的分阶段协作方式。

## 项目核心

「牛马」项目以 GPT 作为主脑，负责逻辑推导、规划、任务分解及验收；国内桌面端 agent 通过 CLI 或 API 接入，承担具体执行，以节省 GPT 额度。

后续规划、任务分解、执行器接入和范围判断均以这一核心为依据，避免项目偏离节省 GPT 额度的主旨。

**当前直连口径（2026-12-03；权威细节以 [global-dispatch](references/global-dispatch.md) 与 `scripts/dispatch_pool.py`/`scripts/stage_selection.py` 为准，本文只做简短归并）**：直连派发保留国际 Qoder、Qoder CN、ZCode、Claude、`codebuddy:glm-5.3-flash`、OpenCode CLI 免费精确模型 `opencode:deepseek-v4.1-flash-free` 与 Cursor CLI `auto`（`scripts/cursor_direct.py`）；国际 Qoder 使用 `qoder:Qwen4-Max-Preview`，Qoder CN 必须显式指定受支持模型（如 `Qwen-3.8-Max`、`DeepSeek-Flash`），缺少 `--model` 或请求 `HungerG` 均零 Popen 拒绝且绝不静默替换。HungerG 三键（`opencode-go:hungerg-free`、`qoder:HungerG`、`qodercn:HungerG`）均为 0 容量 retired 历史键。WorkBuddy 与 CodeBuddy 其它旧模型（含旧 GLM）仍 human-relay only、只生成完整可复制提示词由客户人工转交，生成提示词不记成已派发；`codebuddy:deepseek-v4.1-flash` 保留物理登记但不参与任何档位新派。默认按**当前档位**层序路由：strong/medium 为国际 `qoder:Qwen4-Max-Preview` > `claude:deepseek-flash` > `zcode:GLM-5.3`；weak 为 OpenCode DeepSeek > Cursor auto > `codebuddy:glm-5.3-flash` > Claude > ZCode GLM-5.3-Flash > Qoder CN Qwen-3.8-Max > Qoder CN DeepSeek-Flash；明确 executor+model 授权组合优先。国内物理总容量 **18**；`ALL_POOL_KEYS` **12 池、容量和 17**。medium 档仅国际 Qwen4-Max-Preview 受北京时间 22:00（含）–次日 08:00（不含）夜间门、Claude 受工作日高峰门；strong 无时段门；weak 仅 CN Qwen-3.8-Max 受上海夜间门，其余 weak 池无新时段门。CN DeepSeek-Flash 为 weak-only、2 槽、最低优先级。每个新调度轮从仍合格的最高优先候选真实试一次，本轮失败即换下一候选、下一新轮重新从最高优先起；不查余额、不新增持久冷却；权限、容量、同一真实工作区单写入与 unknown 保护照常。`qoder:Qwen4-Max-Preview` 的真实限额标记适用 **900 秒（15 分钟）只读短窗**；HungerG 三键已 retired，不接受新限额标记。原三池（ZCode/Claude/CodeBuddy deepseek）仍为 1800 秒；`qodercn:Qwen-3.8-Max` 不进短窗，但受 weak-only 上海夜间门约束；`qoder:Sonus` 不吃任何 Max 限额标记。

以下为 **2026-10-08 历史决定**（已被上面的当前口径取代，仅存档，不再表述为“当前”）：当时 WorkBuddy 与独立 CodeBuddy CLI 均改为 human-relay only，不再从 Skill/CLI/控制面提交新的直接派发调用；选择它们时只生成完整可复制提示词，由客户人工交给外部 Agent，生成提示词不记成已派发。当时直连派发只保留 Qoder 与 ZCode，默认按可用主力 `zcode:GLM-5.3`/`qoder:Qwen4-Max-Preview` 的 1:1 轮换、明确 executor+model 组合授权优先，主力不可用时改用溢出 Flash 或已授权接续（不再表述为“ZCode 默认优先、Qoder 唯一模型”）。不再启动 WorkBuddy 的认证或测试。历史能力、原错误与模型信息与测试证据保留，仅作为离线证据回放/档案，不作为重新启用授权。

### 桌面入口统一与入口运行时资格门（2026-10-20，BW-UNIFIED-DESKTOP-ENTRY-20261020）

**BW-ZCODE-RESTORE-1-20261022（用户明确指令，历史口径，其层序/总数已被顶部 2026-12-01 口径覆盖（2026-11-16 三档与 2026-11-28 HungerG 亦属历史））**：`zcode:GLM-5.3` 恢复为正常可派主力池——容量严格 **1**、AUTO 层序紧跟三路 Qwen4-Max-Preview 之后：三 Qoder Max(1) > ZCode(2) > claude(3) > CodeBuddy deepseek(4) > 两 OpenCode 免费模型(5) > CodeBuddy GLM(6) > 两区 Flash(7)；同层既有公平规则不变。国内配置合计 **15** 槽（由 MAIN_FORCE+OVERFLOW 求和自动得出）。`executor=zcode`、显式组合与 AUTO 按既有资格门恢复：保留 ZCode 最近真实限额 1800 秒短窗（恰满 1800 秒自动恢复可选，不删原标记、不宣称额度恢复）、availability 诊断、同工作区单写、容量与总守卫；绝不伪造额度健康、不清理历史状态。浮窗重新显示 ZCode 一行，行序与 `POOL_PRIORITY` 一致；当时 `retired_active` 语义仍只适用于真正退役池（含 `qodercn:DeepSeek-Flash`）；该池自 2026-11-29 起已恢复为 weak-only，不再归入退休池。当前宿主排除规则：Qoder 精确排除 `qodercn:Qwen-3.8-Max`、`qodercn:DeepSeek-Flash`、`zcode:GLM-5.3`、`qoder:Sonus`；ZCode 排除所有已注册 `zcode:*` 池（当前为 `zcode:GLM-5.3` 与 `zcode:GLM-5.3-Flash`）；任何 retired 历史键（含 HungerG 三键）不得进入宿主排除集。本文下方旧层序、总数与“ZCode 已退役”等段落均为历史口径。

**BW-CLAUDE-TURN-BUDGET-20261021（当前权威）**：Claude 工程入口默认从固定 40 调整为有界 120 轮，并一次性预置最后 10 轮收尾指令；显式任务覆盖仍受支持且回执记录来源。`error_max_turns` 归类为 `turn_budget_exhausted`，与额度、认证、权限、网络和业务失败分开；CLI `num_turns` 与工具调用数分别记录。若存在成功工具回执或显式受控文件变化，入口生成只含可信事实的 `continuation.json`，绝不冒充原 Agent 九节报告；零进展不生成成果性接续包。墙钟、权限即时停止、连接类有界重试、真实退出释放与 unknown 保留规则不变。

ZCode、Qoder、TRAE 与 TRAE CN 桌面端共用**同一份**入口 `desktop-skill/SKILL.md`，四份安装内容字节一致。默认 `scripts/install_desktop_skill.py install` 仍只安装 ZCode/Qoder；macOS 可显式用 `--hosts trae` 或 `--hosts trae-cn`（也可同时选择两版或四版）安装至 `~/.trae/skills` 或 `~/.trae-cn/skills`，`check` 用相同参数核验。TRAE 的 Python install/check 接口也会在非 macOS 系统拒绝执行。宿主安装字节保持一致。守卫包括：排除集池 key 必须仍是引擎可派发键（G1，`install`/`check` 双拒）、ZCode 所有已注册池均须纳入 ZCode 宿主排除集、Luna 禁用规则与主 Skill 同源（G2）、各宿主安装内容字节一致（G3）。宿主识别信号及排除集见桌面入口；TRAE 按注入的 Skill 源文件路径识别，不能从 cwd 猜测，源路径不可用时按 unknown fail-closed。优先级/时段/容量/池 key 清单仍只在共享代码。`scripts/entry_runtime_probe.py` 对六个执行器运行时做三态（present/missing/unknown）只读探测，复用各入口自己的配置加载器；`stage_selection` 回执新增 `entry_runtime_status`/`entry_runtime_missing` 逐候选可见性，并把**确凿缺失**（入口配置存在而其指向的运行时文件不存在）的候选以 `entry_runtime_missing` 过滤原因挡在资格门外；未配置的引擎副本（无私有入口配置，如裸 CI 环境）与依赖环境的解析失败一律 unknown、绝不挡门，探针自身异常整体降级 unknown（fail-open），绝不影响授权集合回显。

主脑队列纪律（BW-HOST-QUEUE-20261020，四宿主一致）：插话入队不打断、todo 唯一进度真相、不空转交还、长操作后台、互不冲突才并行（同工作区单写入者，同仓并行用 worktree）。详见 canonical 主 Skill「脑的队列与停顿纪律」节。

### 历史持久额度冷却与路由门禁接口（2026-10-08，BW-QUOTA-20261008-S1；当前限额短窗见上）

> 以下为历史接口背景，不构成当前候选或门禁授权。当前策略以 2026-12-01 档位、容量和短窗为准；CodeBuddy GLM 为 weak 第 2 层，CodeBuddy DeepSeek 仅保留登记不新派。

> **当前口径（2026-12-01）**：普通调度轮**不因历史标记新增长冷却**——每个新轮从仍合格的最高优先候选真实试一次、失败本轮换下一、下一新轮重来，不查余额、不加持久冷却（见 [global-dispatch](references/global-dispatch.md) 的每轮优先级重试）。历史 ZCode availability 与旧长期 `main_force_limits` 标记只作诊断，普通入口无需 recovery probe；但**真实结构化限额短窗仍生效**：strong/medium 的 AUTO 候选会按精确池应用 1800 秒（ZCode/Claude/CodeBuddy DeepSeek）或 900 秒（国际 `qoder:Qwen4-Max-Preview`）短窗，weak AUTO 不预筛该历史短窗；显式精确入口仍执行各自限额守卫。HungerG 三键已 retired，不落标、不进入窗口。成功仍按 epoch/attempt CAS 结算，失败保留真实证据，不假装 healthy、不清旧 hold、不伪造成功；容量、工作区和未知在途保护继续生效。下方 2026-10-08 的持久门禁与 1:1 路由描述仅作**历史背景/旧接口回放说明**，不覆盖当前短窗、档位或候选规则。

CodeBuddy/ZCode 的所有真实派发在 Popen 前经过 `scripts/quota_control.py` 的持久门禁（sqlite3 默认共享 store）：明确 429 按带时区 reset/Retry-After/保守无窗口分级冷却，跨进程持久生效；额度分组只来自受信任本机 `quota-routes.json`（CodeBuddy/ZCode 独立为本机 user_confirmed，非账单核实），未知关系进保守共享组；同一真实工作区单一写入执行器；到期仅 recovery_unverified，需单次有界 probe 通过才清。**2026-10-08 用户决定（BW-ZCODE-MANUAL-QUOTA-20261008-S1）：ZCode 额度改由用户手动管理/重置，取消自动额度冷却——`gate_dispatch(runtime='zcode')` 及 ZCode 的 `settle_attempt`/`import_terminal` 跳过全部额度冷却/到期/自动恢复判定（429 分类仍如实提取，但不写 cooldown），缺 routes、落 unknown-shared 或共享组历史冷却都不再挡 ZCode；这是按真实 runtime 的固定策略、不可由任务书关闭，也不提供关闭 CodeBuddy 冷却的开关；CodeBuddy 及其它 runtime 冷却规则完全不变，ZCode 也不得清除/覆盖同组里 CodeBuddy 的冷却。此处只取消额度冷却门禁，ZCode 的工作区单一写入与通道单在途并发占位仍保留（跨 CB/Z 同一真实工作区仍串行、同组跨工作区仍单在途），普通 ZCode 派工不要求 recovery probe。** 中断接续用 `scripts/continuation_contract.py` 冻结受控文件清单与测试证据。详见 [quota-routing](references/quota-routing.md)。

### 全局并发容量池与主力优先级路由（2026-10-08 起，BW-GITHUB-CLOSEOUT-S4；1:1/六名额为历史口径）

> **当前口径（2026-12-03；权威以 [global-dispatch](references/global-dispatch.md) 为准）**：并发容量池按**手动档位**层序路由——strong/medium：国际 `qoder:Qwen4-Max-Preview` > `claude:deepseek-flash` > `zcode:GLM-5.3`；weak：`opencode:deepseek-v4.1-flash-free` > `cursor:auto` > `codebuddy:glm-5.3-flash` > Claude > `zcode:GLM-5.3-Flash` > Qoder CN Qwen-3.8-Max > Qoder CN DeepSeek-Flash；仅 CN Qwen-3.8-Max 受上海夜间门。国内物理总容量 **18**，`ALL_POOL_KEYS` 12 个唯一键、容量和 17。旧跨层 **1:1 轮换与”国内合计 6”属历史口径**（下方 2026-10-08 段落仅存档）。CodeBuddy 精确模型 `deepseek-v4.1-flash` 物理登记 1 槽（BW-WEAK-RESTRUCTURE-20261116 起三档均不参与新派，正式传输仍经 `scripts/codebuddy_live.py`）；OpenCode 精确模型经正式入口 `scripts/opencode_direct.py` 传输（详见 [opencode-direct](references/opencode-direct.md)）；Cursor CLI `auto` 经正式入口 `scripts/cursor_direct.py` 传输（详见 [cursor-direct](references/cursor-direct.md)）；仅其它旧模型与 WorkBuddy 仍 human-relay、不进池。

历史记录（2026-10-08 口径，仅存档；当前见上）：所有会话共享同一持久并发容量池 `scripts/dispatch_pool.py`（纯标准库 sqlite3，默认 `~/.brain-worker/dispatch-pool.sqlite3`，`BRAIN_WORKER_DISPATCH_STORE` 覆盖）：当时主力 `zcode:GLM-5.3` 与 `qoder:Qwen4-Max-Preview` 各最多 2 个真实在途执行器、按 committed 计数做 **best-effort 1:1** 轮换（非严格均衡）；溢出 `qoder:Qwen3.8-Flash` 最多 2 个，**只有两主力池都满**才允许；国内合计 6（**历史口径；当前物理总 17、`ALL_POOL_KEYS` 11 个策略池容量和 16，见上**）。Luna（`luna:native`）只做救援、**无数量上限**：只有六名额全满、宿主真的问过用户、且 300 秒无回复后，经 `claim-due` 原子竞争裁决才可由宿主原生调用（等待超时≠默认无限授权；国内名额释放优先国内并原子取消同 task 的 pending 票据，不双派；原生工具启动后崩溃在写出 agentID 前 → `launch_unknown` 待人工核验、绝不自动重复启动）。Qoder/ZCode 入口在建输出目录、Popen 前**必须消费/校验一个容量 claim**（不能靠提示词或传入布尔跳过），非被选中组合 → `routing_required`/`sent=false`/退出 2、零证据目录、不计轮次；子进程真实结束立即释放名额，存活未知不释放、不被抢占，PID 复用绑定创建时刻。**容量并发 ≠ 额度冷却**：额度门禁仍在 `quota_control`。CodeBuddy 精确模型 `deepseek-v4.1-flash` 登记 1 槽（BW-WEAK-RESTRUCTURE-20261116 起三档均不参与新派，旧「最高优先主力」口径作废）；WorkBuddy 与 CodeBuddy 其它旧模型仍退休为 human-relay only、不进池。历史（仅存档）：生产 `codebuddy_direct` 的旧直连可执行传输曾整体迁到仅测试的 `tests/offline_codebuddy_harness.py::replay_dispatch`；现 `codebuddy_direct.main()` 只对该精确模型移交 `codebuddy_live`、其它模型固定拒绝。详见 [global-dispatch](references/global-dispatch.md)。

### 历史档案：ZCode 独立 availability 与执行器资格路由（2026-10-09，BW-AVAILABILITY-20261009-B2；旧池数与 1:1 已作废）

现场事故（真实 SDK HTTP 429、BigModel Coding Plan、`provider_code=1310`、wrapper 派生 `category=rate_limit`，但服务器真实文本“已达到每周/每月使用上限”且 reset **无时区**）后，ZCode 新增与旧 `cooldowns` **完全独立**的持久 `zcode_availability` 状态（`record_zcode_unavailability` 绝不触碰旧冷却表，CodeBuddy 冷却与 ZCode availability 互不污染）：稳定通道键 `{provider}|{quota_group}`；硬额度只认**同一条真实错误条目内绑定**的 `(受信任 provider bigmodel|zhipu 且 code∈{1308,1310})` 或窄硬上限消息语义（优先于泛化 `rate_limit` 标签），非受信任渠道同码不泛化，报告正文 429/另一条非 429 quota 条目/取消退出码都不触发；硬额度无可信窗口 → **无限期 `hard_hold`**（等显式用户重置或新恢复证据，绝不猜 24h、不复用旧冷却），reset/Retry-After **取最晚合法下限、跳过非法/无时区项**；窄幂等 `zcode-reset`（必须 `--provider`+`--evidence-ref`）只置 `recovery_unverified`（**“可核验”≠healthy**），恢复点/新证据只**原子放行单次有界无副作用 probe**（CAS 单赢家、失败/超时/取消设再探测退避、成功须 `epoch`+`attempt` 双匹配才 `healthy`、迟到成功绝不清除更新失败 epoch），记录**永不宣称真实额度/账务/免费**。ZCode 入口在**容量门之前**过 `zcode_availability_gate`（权威最后原子闸，被拒退出 2/零建目录；证据确认但接续冻结失败/终态未知时仍存不可用事实、不释放活体锁）。`dispatch_pool` 新增 `executor`(auto|qoder|zcode)+`quota_store`/`quota_routes`：**先过滤合格候选再在可用主力间 1:1**，availability 过滤仅在显式传 `quota_store` 时生效（读取异常 fail-closed），显式 Qoder 有空位直接 claim Max、**绝不因历史 committed 计数被改道到 ZCode**，auto 不清库、消费 token 前复检并释放本任务自己的 reserved 占位（不泄漏）。Luna 回复状态机收紧（`domestic` 任何时刻绝不启动 Luna、重复 ask 不重置既有回复/scope/deadline、scope 损坏 fail-closed、未满 6 但 availability 不足时允许带独立客观理由的降级票据且非 capacity 超时不替代显式授权）。离线回归 `tests/test_availability_routing.py`（每用例临时 SQLite、合成 stub、`sent=false`/零模型调用），Windows/Linux CI 矩阵都跑。详见 [quota-routing §3b](references/quota-routing.md)、[global-dispatch](references/global-dispatch.md)、[luna-native](references/luna-native.md)。

### 历史档案：availability 闭环加固与 combo 硬约束（2026-10-09，BW-AVAILABILITY-20261009-B4；旧 Flash 示例与容量已作废）

> 本节仅记录 B2/B4 当时实现与真实历史事故；`qoder:Qwen3.8-Flash`、旧 1:1、Z2/Max2/Flash2、六满与 Luna 流程均不得指导当前派发。当前候选、容量与 Luna 禁用以顶部 2026-12-01 政策为准。

在 B2 语义/额度统计范围/不宣称真实额度不变的前提下，B4 收口 7 个 reproduced 缺口并加受信任主脑的明确 `executor+runtime+model` combo 硬约束（含本阶段真实执行的 `qoder:Qwen3.8-Flash`）：gate 回传被授予行精确 `granted_channel_key`/`availability_epoch`（无行代际 `0` 不再 `None`）、settle 按该键总比较代际杜绝迟到成功误清 healthy；硬额度绑定已核验请求 provider、`_HARD_LIMIT_MESSAGE_RE` 收窄频率语义；新增 `recovery_eligibility_consumed` 使一个真实执行的失败 probe 消耗该代际唯一恢复资格（退避到期不再同 epoch 自动再探、须新证据），`zcode-reset` 绑 `manual_reset_epoch` 幂等且拒旧事件回放、只到 `recovery_unverified`；容量门不接受自报 `probe=true`，改由 `zcode_direct` 的 `probe_ticket` 经 `zcode_probe_ticket_valid` 只读绑定核验才放行唯一一次 probe 启动；`zcode_blocking_rows`/`zcode_availability_status` 改 `_open_readonly`（缺库/缺表返回空、绝不建表/迁移/WAL、读错 fail-closed 绝不静默 healthy），quota_store 统一 param-or-env 使 AUTO 无需额外参数即过滤不可用 ZCode；`zcode_direct` 确认 429 后**先记不可用、后释放容量**、`_preclaim_reconcile` 要求 child+wrapper 双死且创建身份匹配、auto 回收只放执行容量不清 availability；`claim_due` 用 `_scope_allowed_candidates` 尊重原 scope combo（绑 Qoder 只回收 QMax/Flash、绑 ZCode 被阻断保持 pending 绝不 Luna）、已授权组合不因别的候选有空位而被拒；`reply` 保护 settled/claimed/cancelled/launch_unknown、settled 不被迟到/重复回复重开，`ask_record` capacity 降级客观核验、**物理六满与合格候选耗尽分列**、误报不自动 Luna。默认 AUTO 主力优先/容量/1:1、Z2/Max2/Flash2 与 CodeBuddy/WorkBuddy 人工中转策略均不变（并发 2/4 是 Skill 政策、非已核实 Qoder 进程上限）。负例先于修复固化、修复后全绿，离线回归同 `tests/test_availability_routing.py`。详见 [quota-routing §3c](references/quota-routing.md) 及 global-dispatch/zcode-direct/qoder-direct/luna-native。

### 历史档案：availability B5 收口（2026-10-09，BW-AVAILABILITY-20261009-B5；旧组合、容量与 Luna 示例已作废）

B5 只把 B4 仍 reproduced 的 7 个必要缺口用集中回归固化后最小收口（临时 SQLite + mock、零真实库/网络/Git、不改 registry/可信 runner/台账）：**默认持久来源统一**经 `_resolve_quota_store`（显式参数 → `BRAIN_WORKER_QUOTA_STORE` → `default_store_path()`），默认 AUTO 无需额外参数即读共享 availability 过滤不可用 ZCode，只读回核绝不建库/建表/迁移或写额度库、缺库=可用、读错 fail-closed，Q 入口走 env/同一默认源；**唯一恢复资格**：失败 probe 落受信任 429 时 `record_zcode_unavailability`/`settle_zcode_attempt` 原子 `consumed=1`，同代际已过期 reset 重放判 stale 绝不重造资格，仅新的显式 reset 再授一次；**真实 probe 启动异常**：Popen 抛错/child=None 对本次绑定 row/epoch/attempt 以 `executed=False` 结算、归还 `probe_active` 不消耗资格、绝不假称恢复，完整 mock 入口证明一次真实有界 probe=恰好一次启动；**自动回收统一 wrapper 身份**：`reconcile`/`_preclaim_reconcile` 要求 `wrapper_pid`+`wrapper_created` 齐备且 child 与 wrapper 双确认死亡且创建身份匹配才 `reconciled_exit`，缺身份/仍活/PID 复用一律保守保留；**终态冻结→释放**：429 事实先提交、容量名额释放推迟到接续冻结/原错误与输入 hash 保存完成之后，冻结期间持同 workspace writer guard，冻结抛错保留占位标 `placeholders_retained`、绝不 `capacity_released` 与 `placeholders_retained` 同时为真；**combo 用 executor+model**（runtime 非必需）：`scope={executor:qoder, model:Qwen3.8-Flash}` 无 runtime，六满+释放一个 Max 后 reply domestic/`claim_due` 只回收 Flash、绝不误选 Max，select/reserve/consume/ask/reclaim 同一 combo，冲突/未知 model fail-closed，非容量类 Luna 绝不凭超时自动接替。旧“无时区不猜 UTC+8、不复用 24h 当恢复窗口”仍指**旧 `cooldowns`** 历史冷却政策，绝不写成取消新真实失败反重放机制；Qoder 并发 2/4 是本 Skill 政策非官方已核实 CLI 上限。负例先固化、修复后全绿，离线回归同 `tests/test_availability_routing.py`。

### 历史档案：GPT-6 Luna 原生子 Agent（现行已禁用）

GPT-6 Luna（模型标识 `gpt-6-luna`）曾作为宿主原生子 Agent 救援通道设计。现行引擎 `LUNA_DISABLED=True`：不登记为容量池、候选或浮窗行，所有新票据、领取、直接 reserve/select、Agent ID 登记与原生结算入口均返回 `luna_disabled`；旧表和旧记录仅供审计。任何容量满、候选耗尽或 300 秒等待都不得启动 Luna，宿主也不得直接调用原生工具绕过登记。本段后续内容仅为历史设计说明，不构成现行调用授权。

历史设计说明（现行禁用，不构成调用授权）：当时每次考虑调用 Luna 前，须检查环境工具、用户授权与审批要求；能力登记、历史启动成功或工具存在都不是后续调用授权，不把动态规则、过去批准或某次测试参数固化为永久授权或默认参数。

历史设计说明：原生子 Agent 只在所属云环境中执行，不能直接操作用户电脑；涉及用户电脑的本地工作须进入对应本机环境并遵循其工具与权限边界，不得把中转能力归给 Luna。该设计不提供统一 CLI，不把 `gpt-6-luna` 填进 Qoder、ZCode、CodeBuddy 的模型配置，也不宣称通用 CLI/四接口协议已接通。

已有启动证据：根线程报告于 2026-10-07 使用 `collaboration.spawn_agent(model="gpt-6-luna", reasoning_effort="xhigh", fork_turns="none")` 完成一次合成排序验证，子 Agent 正常返回 `[2,5,7]`。这只支持该次原生启动与小任务返回；本机仅按根线程提供的结果登记，未独立回读原始云端调用日志，未重新调用。不证明本地桌面能力、完整业务闭环或套餐/额度节省。后续任务按实际任务标识保留原始交付、核对环境和副作用并由主脑独立验收；详细边界见 [Luna 原生执行端参考](references/luna-native.md)。

Skill 使用与执行派发分别记录：`brain_worker=used/not-used`；外部执行仍记 `external_dispatch=dispatched/not-dispatched`，原生调用另记 `native_dispatch=dispatched/not-dispatched`、实际模型、任务标识与次数。仅更新指导或复用历史证据时，两种派发都记未派发，不计作新的执行轮次。

### 本机 DOTS 默认工作流（2026-10-07 用户要求）

用户通过本机 DOTS 安排任务时，默认先实际读取并应用 brain-worker Skill，完成适用性判断、规划与分工；已授权且具备所需能力的具体执行优先交给已就绪的国内桌面 agent（CLI 或 API），GPT 保留必要的逻辑推导、任务分解和独立验收。简单低成本任务仍先做判断；不适合委派、工具不可用或权限受限时，明确说明原因和实际处理方式。

每次执行前及最终汇报明确记录：brain_worker=used/not-used、实际 SKILL.md 路径、已应用的步骤与证据；另记 external_dispatch=dispatched/not-dispatched 及原因。used 仅用于已实际读取并按 Skill 执行本次适用步骤；只写说明、理解理念或准备提示词不能冒称已使用或已派工。未读取或未应用时记 not-used，并主动提醒用户原因；已使用 Skill 做判断但未派工时，分开说明，不能掩盖执行状态。

此偏好不扩大用户授权、不覆盖安全要求；实际派工仍须确认运行时、模型、工具授权、隔离工作区和报告回读条件。CodeBuddy 当前正式直连模型为 `glm-5.3-flash`，独立 1 槽，是 weak 第 2 层；`deepseek-v4.1-flash` 保留独立 1 槽物理登记但三档均不参与新派。两者额度与容量互不共享，不以历史 DeepSeek 限额证据作为 GLM 前置门。旧 `--codebuddy-quota-evidence` 仅作兼容，缺省不再是派发要求。

已落实范围是本项目说明、对应 Obsidian 笔记、本机 brain-worker 安装版与仓库版的指导及 UI 默认提示。现有对话若缓存旧 Skill，需重新读取更新后的安装版；本规则不是已接通的 DOTS 全局自动路由，也不能保证未加载该 Skill 的其他入口自动执行。

### 本机显式 local 台账模式（适用任务，2026-10-07 用户决定）

适用任务由用户在本机当次会话明确选择 local 台账时，不调用 Hermes 配置或飞书认证/读写。仓库版与安装版 scripts/local_ledger.py、scripts/ledger_core.py 采用同一实现；调用前须由用户显式设置 `BRAIN_WORKER_LEDGER=<本机隔离台账绝对路径>`，禁止落到默认用户目录，也不把这一路径当通用默认值固化给其他人。

该次任务及其验收后的接续阶段，台账门禁使用该本地入口的 status/record/resolve，取代旧飞书专属命令、模板和共享来源要求；后文飞书指令仅用于另外明确选择并授权 feishu 的任务。local 就绪和本地回读足以满足该任务的台账门禁，不要求为此读取或写入飞书，也不把远程台账未同步当成本地记录失败。

这是独立的新本地事件链，未迁移、导入、重算或覆盖历史远程评分；初始50分/步长1/样本0仅是本地初值。mode.json 明确 remote_score_synced=false、remote_write_performed=false、remote_history_imported=false。没有真实执行报告时只做status，不提前评价或计分；验收后以稳定event-id本地record，身份未证实不传--identity-confirmed，补证后本地resolve，写后回读。同阶段幂等，不因补修或重试新建加分样本。

后续明确授权远程同步前，不运行 capability_ledger.py，不配置认证，不外发评分、报告或消息。派工与台账分开验证：台账就绪不是模型已调用或业务完成；执行端按当前直连口径（国际 Qoder、Qoder CN、ZCode、Claude、CodeBuddy 当前可派的 `codebuddy:glm-5.3-flash`（weak 第 3 层、额度独立、缺省候选即含）、OpenCode CLI 免费精确模型 `opencode:deepseek-v4.1-flash-free` 与 Cursor CLI `auto`，均经正式入口）兜底；`codebuddy:deepseek-v4.1-flash` 仅保留独立物理 1 槽登记、不参与新派。GLM 与 deepseek 各自独立物理 1 槽、不共享名额，物理总 **18**（`ALL_POOL_KEYS` 12 池容量和 17；CN DeepSeek-Flash 为 weak-only 2 槽，HungerG 三键均为 0 容量 retired 历史键）。WorkBuddy 与 CodeBuddy 其它旧模型改为生成提示词人工转交（不再直接派发）。

### 本机并行协作调度约定（2026-10-07 用户补充，泛化描述）

目标仍是 GPT 主脑负责必要推导、规划与验收，国内执行器承担具体执行，以节省 GPT 额度。用户在本机并行推进的多条链路（例如某业务任务与 brain-worker/CodeBuddy 修复链路）经父线程互传已验证结果，业务不等待适配器修复；具体的任务标识与台账路径由用户当次指定，本仓库不固化任何单一任务、目录或授权。

用户指定的业务任务顺序（2026-10-08 初版；2026-10-11 改为主力层序；2026-10-17 增补 CodeBuddy 精确模型；2026-10-19 BW-LIMIT30-20261019-S3 覆盖 GLM 证据门）：小范围只读定位一类任务若选 WorkBuddy 或 CodeBuddy 旧模型，则生成完整可复制提示词由客户人工交外部 Agent，不再从入口直接派发；`codebuddy:deepseek-v4.1-flash` 仅保留物理登记，不参与任何档位新派。按当前档位层序作主路径（strong/medium：国际 Qwen4-Max-Preview > Claude > ZCode；weak：OpenCode DeepSeek > Cursor auto > `codebuddy:glm-5.3-flash` > Claude > ZCode GLM-5.3-Flash > Qoder CN Qwen-3.8-Max（仅上海夜间）> Qoder CN DeepSeek-Flash；旧跨层 1:1 轮换属历史口径、已被覆盖），明确 executor+model 授权组合优先；GLM 为 weak 第 2 层（OpenCode DeepSeek 之后、Claude 之前），自 BW-WORKER-WIDGET-20261018-S3 起使用独立 1 槽（不与 deepseek 共享名额）；BW-LIMIT30-20261019-S3 起 GLM 与 DeepSeek 额度独立，不再要求当轮 DeepSeek 真实失败或限额证据。ZCode/Qoder 的模型按各自档案与授权核对。切换先确认原调用终态，或明确停止并核对副作用；未知状态先查，不把"立即接续"变成同一目标的重复在途派发。成功与失败的原件保留。历史曾由独立 CodeBuddy CLI 用旧 GLM 5.3 Flash 先做定位、故障后 ZCode 接续；该历史形状仅存档。

执行端角色（2026-10-07 用户补充，2026-10-08 更新，2026-10-17 增补 CodeBuddy 精确模型，2026-10-19 BW-LIMIT30-20261019-S3 覆盖 GLM 证据门；现行 2026-12-03 档位层序见上，旧静态层序仅属历史）：本机未另行指定执行者时按当前档位层序路由（strong/medium：国际 Qwen4-Max-Preview > `claude:deepseek-flash` > `zcode:GLM-5.3`；weak：OpenCode DeepSeek > Cursor auto > `codebuddy:glm-5.3-flash` > Claude > ZCode GLM-5.3-Flash > Qoder CN Qwen-3.8-Max（仅上海夜间）> Qoder CN DeepSeek-Flash；旧跨层 1:1 轮换属历史口径、已被覆盖）（用户付费套餐，用户反馈有额度且速度快，未独立核实账单或剩余额度）、明确 executor+model 授权组合优先，当前候选耗尽时按档位与当轮失败记录重新规划，绝不使用已退役的两区 Flash 兜底；Qoder 沿用其既有入口配置，不覆盖配置、不新增或替换模型，也不重复询问模型名称；用户反馈当前活动无消耗，尚未独立核实，不当作免费事实。明确用户选择与在途任务不替换：选择变更只应用于验收后的下一轮。GPT 主脑可做规划、推理、确定性输入准备和独立验收；GPT/Luna 工程实施须用户事先明确同意，不自动代做。外派被授权校验、自动审批或环境限制拦住时报告原拒绝，不改成 GPT 代做，也不换执行器或其他入口绕过；普通已终态执行失败是否兜底，按已授权顺序决定。WorkBuddy 与 CodeBuddy 其它旧模型不再直接派发，只做提示词人工转交；`codebuddy:deepseek-v4.1-flash` 不参与新派，`codebuddy:glm-5.3-flash` 为 weak 层3、独立额度补位（不再要求当轮 DeepSeek 限额证据，BW-LIMIT30-20261019-S3）。历史 Flash-only 模型口径仅适用于旧 CodeBuddy 直连档案，不强制其他执行端切换 Flash。

牛马修复链路按错误证据是否到达分级处置，不预设“当前没有新报告”这一状态：若本阶段确有新的真实错误证据，据其定位适配器/Skill 缺口，在独立范围内准备、验收后经父线程反馈；若此刻尚无新的错误报告，则等待父线程转交，不凭历史 429 或猜测重跑测试，不重复调用适用任务，也不修改适用任务占用的文件、工作区或运行对象。修复仅针对报告所证实的适配器/Skill 缺口；双方成果互推，但不把一方未验收状态当作另一方成功基线。

交接按同一 task/stage、request/prompt哈希和session/turn标识串联 request、process退出码、原始stdout/stderr、summary、report-state、已有response/产物及其哈希；保留错误码、权限拒绝、用量和缓存口径、实际副作用。先查可恢复结果，再决定是否需要新调用；消耗、CLI退出0或运行结束均不等于完成。不传凭据，也不凭空补写worker报告。

### CodeBuddy 模型口径（历史段落，仅存档；当前口径见下文“执行器路由”）

**历史（2026-10-07 用户指定，已被 BW-CODEBUDDY-MAIN-S3 与 BW-CODEBUDDY-GLM-FALLBACK-20261018 取代）：** 当时 CodeBuddy 直连曾整体退休为 human-relay only，后续测试曾选旧 GLM 5.3 Flash；这些旧调用形状不再代表当前直连规则。

**当前（2026-12-03）：** `codebuddy:deepseek-v4.1-flash` 物理登记 1 槽，但 BW-WEAK-RESTRUCTURE-20261116 起三档均不参与新派；`codebuddy:glm-5.3-flash` 为**弱档层=3**（Cursor 之后、Claude 之前），自 BW-WORKER-WIDGET-20261018-S3 起使用**独立物理 1 槽**（不与 deepseek 共享名额）。**BW-LIMIT30-20261019-S3 覆盖旧证据门：GLM 与 deepseek 额度独立，缺省候选即含 GLM，规划/正式入口/池不再要求当轮 DeepSeek 限额证据；授权集合含精确 GLM 即可参与。** 其它旧模型与 WorkBuddy 仍人工转交。此口径不证明免费、后端身份或调用必然成功。

主脑负责理解需求、确认项目路径和授权边界、拆分当前阶段、审查风险、验收证据并决定下一步。大量代码阅读、批量修改、测试、迁移、审计和其他耗时执行工作交给执行 Agent——`human-relay` 下由用户转发提示词给外部桌面 Agent，`api-direct` 下由主脑经用户配置的受控工具下发任务。Luna 已删除并强制禁用，任何旧档案、历史成功或等待状态都不构成调用授权，也不替代本机外部执行。

## 快速上手

两个使用场景，共用同一套核心规则：

- **GPT 桌面（Windows，原有用法）与 ChatGPT 桌面（Mac，BW-MAC-COMPAT-20261114）**：零配置——GPT 做主脑，按 `human-relay` 生成完整可复制的阶段提示词，用户转发外部桌面 Agent，报告保存为原始文件后通知主脑，主脑直接读取原文件验收（无法访问时上传）。不需要创建 `config.yaml`，不需要任何 API。
- **Linux**：主脑运行环境 2 选 1（`muse` / `codex-cli`，仅此时需要配置）。`muse` 是用户指定的 Linux 主脑运行环境名称，本仓库不假定其厂商、安装命令或接口。

```bash
git clone https://github.com/flamebird07/brain-worker.git
cd brain-worker
cp config.yaml.example config.yaml   # 仅 Linux 场景选择主脑、或需调整执行方式/台账时；缺省一律按 human-relay + local
```

- 外部执行方式 2 选 1：`human-relay`（默认，零 API 配置：主脑生成提示词，用户转发给外部桌面 Agent）/ `api-direct`（主脑经用户显式配置的受控工具下发；未配置时不得启用；显式选择后缺配置则报告未就绪，不静默回退；仓库不含通用调度器；已有 Qoder CLI 专项直连入口，见下方）。Luna 已删除并强制禁用，不属于任何执行方式。
- 台账后端 2 选 1：`local`（默认，本地 JSONL，纯标准库零配置，开箱即用）/ `feishu`（可选，需自建飞书应用与表格，见 SKILL.md“飞书后端接入（可选）”）。
- **Codex CLI 当主脑**：将本仓库作为 `brain-worker` 技能放在 `~/.agents/skills/` 下，或在项目的 `.agents/skills/` 下安装。启动 `codex` 后输入 `$brain-worker` 和任务。非交互模式可用 `codex exec '$brain-worker 请先做本机派工入口预检'`。派工仍须核对本轮授权和实际接收方。

## 核心规则

### Windows ZCode 自动派工

已登录的本机 ZCode 官方运行时可通过 `scripts/zcode_direct.py` 直接派工、接收原始报告并绑定验收，无需来回复制提示词和报告。把 `scripts/zcode-entry.json.example` 复制为本机配置并填写运行时路径；默认 GLM-5.3-Flash，GLM-5.3 须显式指定和预检。调用方法及限制见 [ZCode 直连参考](references/zcode-direct.md)。它是同进程官方 SDK 入口，不是裸 headless CLI 或通用后台调度器。

### macOS ZCode 自动派工（BW-MAC-COMPAT-20261114-S2）

Mac 可沿用 Windows 的 SDK 入口。构建官方 ZCode bootstrap 后，将
`BRAIN_WORKER_ZCODE_SOURCE` 指向源码目录，运行
`python3 scripts/zcode_direct.py --suggest-config` 取得本机配置骨架。
填入 `scripts/zcode-entry.json` 后用 `--preflight-only` 验证账户和模型。
桌面 CLI 另提供 `app-server` 传输，本机独立启动时未通过 OAuth 选模预检。
两种传输的配置和验证边界见 [ZCode app-server 传输参考](references/zcode-appserver-direct.md)。

Read/Edit/Write 已实测。Bash 命令审批已实现（`--command-contract` 逐字登记且显式 cwd 的精确命令，
以装饰官方公开执行端口为前置闸门 + 官方 `permissionBroker`；只读 Bash 绕过 broker 仍必经
`executionPort.run`，故以装饰执行端口为强制点。官方 `PermissionBrokerRequest` 无 cwd，broker 改用宿主
realpath 冻结的 `trustedWorkingDirectory`；闸门在启动 inner 前用**原声明路径重新解析**并比对登记物理目标
（junction/alias 改指即 `deny-input-target-moved`，登记期穿越别名的声明路径保守拒绝），再真实复核当前 input
文件字节/边界/SHA，登记后文件被改写仍被拦；审批只约束 `toolName === 'Bash'`，其它工具携带同一登记命令也
规则拒绝；拒绝用官方有效错误形状（不谎报 denied/spawn），spawn_error 不计入已执行、attempted/started 单列，
`command_started` 在 started 审计写失败时仍保留；`claimResponse` 至多一次、自动与人工分支输掉即 race-lost 绝不放行；
REPAIR3：官方 Bash handler 硬编码注入 embedded-search `bashPrelude`（无既有会话级开关），旧闸门把它与 `env`/`stdin` 同列
一律 `deny-extra-exec-channel` 会让合法登记命令也无法执行（LIVE-POSITIVE 即 broker 判 `approved-registered` 但
attempted/started/receipt 全 0——不是 GLM/登录故障、不是已执行）；现由 runner 用同树公开解析器
`resolveDefaultEmbeddedSearchBackend` 冻结宿主可信 backend、回灌 `runtimeConfig.embeddedSearchBackend`+
`nativeSearchEnhancementsEnabled:false`，把期望 prelude 规范 SHA 绑进闸门，仅**逐字节匹配冻结 prelude 且真实 Bash trace
（sessionId/turnId/toolCallId 非空、toolName==='Bash'）**才放行，否则 `deny-bash-prelude-mismatch`/`deny-bash-trace-unverified`；
`env`/`stdin`/无绑定 prelude 仍拒、inner=0，`captureCwdAfterSuccess` 内部字段不据此拒、审计只记存在性布尔与结构 hash），但目前仅离线（真实 runner +
bootstrap 双身、真实官方 request 形状含 prelude+captureCwd）验证，**未取得隔离真实现场回执**，
不把离线桩通过写成现场能力，也不宣称执行 Agent 已运行。其“代码/测试范围”靠声明式 input+SHA 证明，
**不是操作系统文件沙箱**，文档不宣称文件级隔离。当 Bash 现场能力尚未独立验收放行、或审批/闸门未就绪
（`ready=true` 只表示组件就绪、不等于现场已验证）时，计划阶段显式把该任务限定为 ZCode 只做读写
（Edit/Write 是写入不是「只读」）、再退回既有 Qoder 串行跑登记测试并保留结果：保留 ZCode 改动、
不反复重试、不靠换入口/模型绕过真实授权拒绝、不自动替换成 GPT/Luna（GPT/Luna 工程实施须用户事先
明确同意）；`fine_grained=false` 限制派发计划无法表达 `grants.edits` 与 `grants.bash` 两种细粒度规则
（非只逐文件），`command_contract` 是另一套本地逐字命令闸门、不授文件沙箱。
Start Plan / Trust Build 免费额度未证实。最终汇报须展示来回总数及每轮任务、返回结果和验收结论。

分层能力记录、现场放行最小条件、独立失败分型与可信 deny 派生的验收口径见
[references/zcode-capability-acceptance.md](references/zcode-capability-acceptance.md)（随技能原样安装）；
本文只做简短入口说明，运行时闸门/执行证据操作细节见 [ZCode 直连参考](references/zcode-direct.md)。

- 阶段按“可独立验收的成果”划分，不按阅读、改文件、跑测试等动作拆分：常规为“范围内完整执行与交付准备 → 主脑验收及必要补证 → 已授权发布与回读”，数量随风险和依赖增减；不预设后续阶段一定成功。
- 同一锁定目标、授权与隔离环境内，执行 Agent 自行闭环调查 → 复现 → 最小修复 → 相关回归 → 交付准备，允许修正自发现的测试/实现错误并重跑、留证；重复失败、需扩大范围或外部状态改变时停止受影响部分，交主脑决策。
- 整体目标验收完成时，主脑明确告知客户业务结果；随后回读确认项目笔记和对应 GitHub 仓库已更新，未完成的同步事项单独说明。
- 外部 Agent 通过完整的阶段提示词接收任务：`human-relay` 下提示词由用户转发，`api-direct` 下由主脑经用户配置的受控工具真实下发。两种方式都不得假称未实际发生的调用，也不把“任务已下发/已接单”当作完成；Luna 原生执行仅为已删除的历史档案，当前强制禁用，不能冒充外部 CLI 或绕过共享调度。
- 发出提示词、工具接单或进度消息都不等于完成。必须等待实际汇报，再由主脑验收。
- 用户在等待期间补充信息属于常态，不会自动触发下一段提示词；只有用户明确要求立即转告当前 Agent，或明确说明 Agent 异常时，才处理对应交接或止损。
- 苦力 Agent 可以在阶段之间更换。新 Agent 的提示词必须包含交接基线、已验证证据、未验证主张、未完成项和需要重新核对的内容。
- 代码任务的汇报必须给出文件范围、原样测试命令、退出码、未完成验证和实际副作用。
- 苦力 Agent 将固定模板保存为 UTF-8 `.txt` 或 `.md` 原始文件，保存后核对 `WORKER_REPORT_START` 独占首行、`WORKER_REPORT_END` 独占末行，给出绝对路径并通知保存完成；主脑可直接读取同机路径的原文件（无法访问、缺失或跨机时上传），不以聊天粘贴正文作为唯一交付。主脑验收前不得生成下一阶段提示词。
- Skill 按“桌面应用 + 已确认模型”共用能力台账（默认本地 JSONL，开箱即用；飞书后端可选）：每次主脑验收后追加带时间的评分事件、更新共享分数和步长。不同对话在生成下一阶段提示词前重新读取最新状态；步长是审查参考（控制复核强度、检查点密度和允许的副作用范围），不限制同阶段子步骤、文件或测试数量，也不改变高风险动作的独立验收要求。

## 桌面状态浮窗（只读牛马看板，2026-10-18）

`pythonw scripts/worker_status_widget.py` 启动一个常驻深色小卡片：默认精简，只列有 `display_state=running` 真实 attempt 的模型行；展开/折叠只由明确单击触发——单击标题栏非按钮区切换，精简态单击运行行=展开并选中该行，展开态单击行=只更新详情选中、绝不折叠，鼠标 Enter/Leave 与子控件间移动绝不改变展开状态（旧 hover 自动展开/200ms 延迟回缩/刷新循环补偿路径已删除），标题/行卡移动超过 3px 只拖动不切换，置顶/关闭/档位按钮/空闲关机勾选/详情滚轮与点击均不误触发；展开显示当前快照可见行（不是固定 12 行：weak 显示当前参与的全部 6 个可新派池（BW-HUNGERG-REMOVE-20261201 起）；2026-11-15 起 `qoder:Sonus` 全档禁用，三档空闲时都隐藏；禁用前遗留的 reserved/running/unknown Sonus 在任何档位临时保留整行，按真实状态显示并标「本档不参与」，真实终态后消失——详见本文顶部权威段）、原有详情与空闲关机勾选/计时，以及仅在展开态显示的底部两行页脚（本地只读状态 + 数据源；精简态无行/有运行行/读取失败一并不参与布局，文本保留，展开原样显示，折叠后高度恢复）；精简/展开同宽 480、高度动态并夹紧屏幕（贴底时展开整体上移、完整内容优先，展开即显示当前快照的全部可见行），标题与行卡可拖动，置顶与关闭两种模式都保留，Windows 单实例。每 2 秒经 `mode=ro` 短事务只读共享调度池 SQLite，按现有主力优先级展示各牛马“运行中/已预留/待核实/空闲/时段外”与总占用 x/17（CodeBuddy 两模型各自独立 1 槽、独立计数；OpenCode 模型行 `opencode:deepseek-v4.1-flash-free` 独立 1 槽、无时段门，行序按弱档层序）。混池待核优先并带「含运行」徽标，绝不冒充全绿；只有预留/待核不进入精简行，但摘要保留总占用/运行数及非零的待核/预留/近期限额/Luna/其他在途提示；只要该行含真实运行 attempt 就不显示历史限额（运行中不显示限额），原始限额证据与短窗计时不改；未选中行时详情框 2 行高、选中后 6 行可滚轮；主行状态绝不只信 DB running：死 PID/复用/探测未知/未绑定子进程的 running 主行显著「待核实」，只有匹配活 PID 才显示「运行中」；reserved 无子进程仍「已预留」；Luna 原生不套本机探针；占位计数与 DB 状态不改。纯标准库零新依赖，不派工、不改库、不查余额、不扫日志；`--once` 输出安全 JSON 供只读验证。显示状态是占位/本机核对事实，不是业务验收。启动方式、界面语义与离线测试见 [桌面状态浮窗参考](references/desktop-widget.md)。

## 默认安全边界

默认不部署、不操作生产、不发送通知、不提交或推送 Git。上传、迁移、删除、发布、外部写入和凭据处理都要单独分阶段并设置验收点。Cookie、密钥、令牌、账务数据、运行状态和未提交改动受到保护。

mock、启动成功、点击成功或局部测试通过不能被表述为真实业务完成。报告必须区分事实、推断、隔离验证、运行环境加载和真实业务回读；读失败或证据不足时保持未知并停止受影响的动作。

## 当前仓库结构

```text
brain-worker/
├── SKILL.md                      # 主脑 + 执行 Agent 分阶段协作规则
├── config.yaml.example           # 用户配置示例（复制为 config.yaml，gitignore）
├── agents/openai.yaml            # Codex 界面显示信息和默认入口提示
└── scripts/
    ├── ledger_core.py            # 台账共享核心（评分/等级/归一/幂等指纹，纯逻辑）
    ├── local_ledger.py           # 本地能力台账（默认后端，纯标准库）
    ├── capability_ledger.py      # 飞书能力台账（可选后端）
    ├── test_ledger_core.py       # 共享核心与双后端一致性离线测试
    ├── test_local_ledger.py      # 本地台账离线测试（真实子进程与文件锁）
    ├── test_capability_config.py # 飞书配置解析离线测试（虚构标识与网络桩）
    └── test_capability_ledger.py # 飞书评分逻辑离线测试
```

Skill 的阶段协作规则可用于不同项目；本地台账脚本纯标准库、零配置，飞书后端需要自建应用与表格权限（见 SKILL.md“飞书后端接入（可选）”）。

## 验证

三层验证，性质不同，不能互相替代：

1. **结构检查**（Skill 结构/frontmatter）：使用 Codex 内置的 skill-creator 验证器：

   ```text
   python <skill-creator>/scripts/quick_validate.py brain-worker
   ```

2. **脚本离线测试**（从仓库根以 `python -m` 运行；全部离线，不请求真实飞书、不写真实台账）：

   ```text
   python -m scripts.test_ledger_core         # 共享核心与双后端一致性（评分/归一/幂等指纹）
   python -m scripts.test_local_ledger        # 本地台账：真实子进程与文件锁（Windows/Linux）
   python -m scripts.test_capability_config   # 飞书配置解析：入口/优先级/缺配置零网络（虚构标识与网络桩）
   python -m scripts.test_capability_ledger   # 飞书评分逻辑：pending/resolve/幂等
   ```

3. **真实调用验证**（需用户自行配置资源后进行，本仓库不包含也不承诺自动化端到端验证）：飞书后端联调（自建应用与表格）、api-direct 受控工具端到端等，均作为独立验收点。

结构检查通过只说明 Skill 结构有效；离线测试通过不等于真实调用成功（配置测试用虚构标识与网络桩，仅证明请求目标构造与失败路径正确）；三者都不代替具体业务项目的代码测试、部署回读或真实业务验收。

阶段提示词采用可整块复制的文本模板，Agent 的报告保存在原始文件中。汇报必须把事实、推断、测试退出码、未完成项、越界检查和阶段状态分开填写；没有内容写“无”或“未运行（原因）”，不能用自由叙述代替关键证据。若粘贴工具压平或截断报告，主脑以原始报告文件为准（同机直接读取或用户上传），不要求 Agent 为格式传递问题重跑业务测试。

能力评估会记录桌面应用、明确模型名称/版本、任务类型、评估与记录时间、样本数、当前评分、下一阶段步长、证据位置和已知限制。只有主脑验收后的报告才能改变评分；运行时模型身份未确认时不计分。跨对话以所选后端的评分事件链为准；若台账不可用，暂停依赖新分数的提示词并如实报告。

阶段被明确中断且已有足够失败证据时也要评价；实际模型尚未确认时先记录待归属事件，用户补充身份后由脚本按原阶段幂等补评。项目目标通过后还要主动检查适用的项目笔记和 GitHub 交付，并分别回读确认。

## 使用范围

适合大量阅读、批量变更、长时间测试、迁移、审计，或用户明确要求主脑与苦力 Agent 分工的任务。简单单步任务不需要启用本 Skill。Skill 本身不安装、不连接业务项目，也不授予生产或外部写入权限。GPT 桌面场景零配置直接用；Linux 场景主脑运行环境 2 选 1（muse / codex-cli）、执行方式 2 选 1（human-relay / api-direct），在 config.yaml 中自行配置，示例见 config.yaml.example。

## Qoder 本机直连（免复制粘贴）

GPT 桌面可直接担任主脑，调用已有官方 Qoder CLI 派工，回读原始报告并验收；不需要额外 Codex CLI 主脑。国际入口默认请求 `Qwen4-Max-Preview`；旧 `Qwen3.8-Flash` 与 HungerG 仅为历史登记，不作默认或溢出候选。

1. 将 `scripts/local-entry.json.example` 复制为 `scripts/local-entry.json`，填写已有官方 node 和 Qoder CLI 文件的绝对路径，登录由官方程序完成。
2. 主脑按 [Qoder 操作参考](references/qoder-direct.md) 嵌入完整九节兼容模板，并调用 `scripts/qoder_direct.py`。
3. 回读协议结果、实际会话、哈希与最终绑定，再核对真实业务。每轮验收后才安排补修或依赖任务。

真实配置、登录态、运行时依赖和业务报告不上传。此入口没有通用取消 API 或后台调度；ZCode 免费额度与接入实验不属于本次交付。新版通用四节模板继续保留，Qoder 驱动按上述九节兼容合同执行。

本地离线回归（无登录、无网络）：

```text
python tests/test_qoder_direct_offline.py
python tests/test_qoder_direct_binding_offline.py
```


## 执行器路由与默认开发者（2026-10-08 初版；2026-10-17 增补 CodeBuddy 主模型；2026-10-18 增补条件 GLM；2026-10-19 BW-OPENCODE-20261019-S3 增补 OpenCode 两免费模型）

**当前直连派发保留国际 Qoder、Qoder CN、ZCode、Claude、CodeBuddy 当前可派的精确模型
`codebuddy:glm-5.3-flash`（weak 第 3 层、额度独立）、
OpenCode CLI 精确模型 `opencode:deepseek-v4.1-flash-free` 与
Cursor CLI `auto`（均为独立 1 槽、无时段门、无额度前提、无付费回退；后者正式入口
`scripts/cursor_direct.py`，`--force` 整工具模式）；
OpenCode 正式入口为 `scripts/opencode_direct.py`；
`opencode-go:hungerg-free` 已 0 容量退役。
`codebuddy:deepseek-v4.1-flash` 仅保留独立 1 槽物理登记，不参与任何档位新派。
CodeBuddy 两者不共享名额、各自独立物理 CodeBuddy 1 槽，物理总 **18**（`ALL_POOL_KEYS` 12 池容量和 17；权威口径见
[global-dispatch](references/global-dispatch.md)）。** 完整序列按当前档位：strong/medium 国际 `qoder:Qwen4-Max-Preview` >
`claude:deepseek-flash` > `zcode:GLM-5.3`；weak `opencode:deepseek-v4.1-flash-free` >
`cursor:auto` > `glm-5.3-flash` > Claude > `zcode:GLM-5.3-Flash` > Qoder CN Qwen-3.8-Max > Qoder CN DeepSeek-Flash；仅 CN Qwen-3.8-Max 受上海夜间门。**BW-LIMIT30-20261019-S3 覆盖旧
补位条件：GLM 与 DeepSeek 额度独立、各 1 独立槽，缺省候选即含 GLM（当前弱档层=3），不再要求
“当轮 DeepSeek 已真实失败且当轮 `summary.json` 明确 429/额度证据”前置门；旧 `--codebuddy-quota-evidence`
若保留仅兼容参数，缺省不阻断派发。WorkBuddy 与 CodeBuddy 其它旧模型仍为 human-relay only；
用户没有授权恢复它们。

`codebuddy_direct.main()` 仅在 `--model deepseek-v4.1-flash` 或 `--model glm-5.3-flash`
时移交 `scripts/codebuddy_live.py`，其它模型仍在读配置/建输出/额度门禁/`Popen` 之前固定拒绝
（`sent=false`、`manual_relay_only`、非成功退出码）。GLM 正式入口不再在读私有配置、创建
outdir、容量认领或 Popen 前要求复验 `--codebuddy-quota-evidence`；两模型调用各自独立池。

当轮 authorization JSON 片段（BW-LIMIT30-20261019-S3 起 `codebuddy_quota_evidence` 仅兼容
可选、不再是 GLM 派发要求；缺失/畸形都不拒绝规划）：

```json
{
  "selection_mode": "auto",
  "quote": "用户本轮原话",
  "authorization_scope": {"task_id": "<task>", "stage": "<stage>"},
  "allowed_candidates": ["codebuddy:deepseek-v4.1-flash", "codebuddy:glm-5.3-flash", "zcode:GLM-5.3"],
  "round_failed_candidates": ["codebuddy:deepseek-v4.1-flash"]
}
```

正式入口（不再需要 `--codebuddy-quota-evidence`，GLM 独立派发）：`python scripts/codebuddy_live.py
--model glm-5.3-flash --workspace <abs> --prompt-file <abs> --output-dir <new abs>
--stage <stage> --task-id <task>`。

配置、登录数据及调用日志不入库，cost=0 不作为免费证明；本档不宣称 GLM 免费、后端身份或调用必然成功。权限拒绝绝不触发换模型。

**历史（2026-10-08 决定，已被当前口径取代，仅存档）：** 当时直连派发只保留 Qoder 与 ZCode
两个入口，WorkBuddy 与 CodeBuddy 一律 human-relay only。该“CodeBuddy 全退休”表述仅适用于
旧模型，不覆盖当前两个精确模型。历史顺序（2026-10-07 及之前，仅作背景）：曾由独立
CodeBuddy CLI 入口先用旧 GLM 5.3 Flash 做小范围只读定位、故障后 ZCode 接续、Qoder 兜底；
该旧直连形状仅存档。ZCode/Qoder 的直接派发不受影响。
