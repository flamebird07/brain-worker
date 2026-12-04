# 桌面状态浮窗（只读牛马看板）

**2026-12-04 派工策略（Windows 与 macOS 共用）**。强档独立配置，4 池/5 槽，顺序为 Qoder 国际 Qwen4-Max → Claude Code → ZCode GLM-5.4 → Codex CLI GPT-6 Luna，全天可派。中档与弱档共用 7 池/9 槽，顺序为 OpenCode DeepSeek → Cursor auto → CodeBuddy GLM → Claude Code → ZCode GLM-5.3-Flash → Qoder CN Qwen-3.8-Max → Qoder CN DeepSeek-Flash。中档直接沿用弱档候选、层序与容量，全天可派。弱档按北京时间，Claude Code 在工作日 09:00–12:00 和 14:00–18:00 暂停新派，Qoder CN Qwen-3.8-Max 仅 22:00（含）至次日 08:00（不含）可新派。Qwen-3.8-Max 在中档和弱档共用 1 槽，国内物理容量为 17 槽。Windows 和 macOS 的派工入口与浮窗统一读取 `scripts/dispatch_mode.py`，在各自主机保存当前档位。

**模型名称**。强档使用精确池键 `qoder:Qwen4-Max` 和 `zcode:GLM-5.4`。旧池键 `qoder:Qwen4-Max-Preview` 和 `zcode:GLM-5.3` 用于历史在途的识别与结算。

**2026-12-03 历史策略（已被 2026-12-04 档位更新覆盖）**：strong/medium 均为 3 池/4 槽（国际 Qwen4-Max-Preview、Claude、ZCode），浮窗显示 3 个活动池；weak 为 7 池/10 槽（OpenCode DeepSeek、Cursor CLI auto、CodeBuddy GLM、Claude、ZCode GLM-5.3-Flash、Qoder CN Qwen-3.8-Max、Qoder CN DeepSeek-Flash），浮窗显示 7 个活动池。物理总容量 18，总占用显示 x/17。`opencode-go:hungerg-free`、`qoder:HungerG`、`qodercn:HungerG` 均退出所有新派策略，仅为 0 容量 retired 历史键，不显示为活动行（浮窗不再有 `OpenCode Go／HungerG Free` 行）；真实历史在途仍按 retired 事实识别并安全结算。strong 无时段门；medium 仅国际 Qwen4-Max-Preview 受北京时间夜间门、Claude 受工作日高峰门；weak 仅 CN Qwen-3.8-Max 受上海夜间门。900 秒短窗仅适用于国际 Qwen4-Max-Preview。下文旧池数、总占用、HungerG 活动行均为历史档案。

**2026-11-27 历史指令（池数已被顶部 2026-12-01 覆盖）**：`opencode:glm-5.3-flash-free` 已退役。正式入口和所有档位仅保留 OpenCode 的 `deepseek-v4.1-flash-free`。退役池不显示在浮窗，历史在途继续计入总占用并按原流程结算。当时弱档 4 池、5 槽、国内总容量 16 的口径均已作废。

**当前弱档可见行为：7 个活动池**（OpenCode DeepSeek / Cursor CLI auto / CodeBuddy GLM / Claude / ZCode GLM-5.3-Flash / Qoder CN Qwen-3.8-Max / Qoder CN DeepSeek-Flash）：被移出弱档的池空闲时整行隐藏，有真实在途遗留时整行保留标「本档不参与」；总占用显示 x/17。行序即队列序，CN Qwen-3.8-Max 行受上海夜间门；HungerG 三键仅 retired 历史在途识别，不是活动池。
**弱档顺序（2026-12-03，层号 1..7）**：OpenCode DeepSeek → Cursor CLI auto → CodeBuddy GLM → Claude → ZCode GLM-5.3-Flash → Qoder CN Qwen-3.8-Max → Qoder CN DeepSeek-Flash。

macOS 版沿用同一共享派发数据库。标题栏省去右上角关闭叉，可用 ⌘Q 退出。
不显示空闲自动关机及计时。强、中、弱按钮使用浅色文字和深色背景，
当前档位以蓝色底标记。Windows 版保留右上角关闭和空闲自动关机。
正式派工和浮窗使用同一个共享调度库。可以把代码放到隔离副本中执行，
正式派工仍沿用主机共享库，临时调度库用于离线测试。


**2026-11-15 历史档案：BW-QWEN4-SONUS-REMOVE-20261115（Sonus 全档不新派仍有效；Max 命名与 Qwen-3.8-Max 资格已被顶部 2026-12-01 覆盖）**。`qoder:Sonus` 从 strong/medium/weak **所有档位**去除新派（`SONUS_TEMP_DISABLED = True` 持久事实；AUTO/显式 reserve/select/consume/claim-due/正式入口一律 `mode_excluded`；遗留 reserved 不再放行 consume，安全释放 start_failed；running/unknown 在途不追杀、不假释放，继续安全计数与结算；浮窗三档空闲整行隐藏）。两个 Qoder 内置 Max 官方显示名改为 **Qwen4-Max-Preview**（`qoder:Qwen4-Max-Preview` / `qodercn:Qwen4-Max-Preview`，SDK argv 与池键同字面串）；旧池键 `qoder:Qwen3.8-Max` / `qodercn:Qwen3.8-Max` 以 0 容量降为 legacy-retired（不接新派、绝不映射到新池，在途照常计数与自然终态结算）。带短横线的 `qodercn:Qwen-3.8-Max` 仍为独立已禁用自定义池，历史身份与禁用语义不变。本段覆盖本文及更早各段中一切 Sonus 新派资格与「Qwen3.8-Max（经 2026-11-15 批量改名同步显示为 Qwen4-Max-Preview）」的现行表述；历史段落仅作存档。

**2026-10-29 历史档案（BW-SONUS-REENABLE-20261029-R3，已被 2026-11-15 禁用与顶部 2026-12-01 覆盖）**：用户要求**恢复使用** `qoder:Sonus`（Qoder 国际／Sonus）的常态新派，唯一权威开关 `scripts/dispatch_mode.py` 的 `SONUS_TEMP_DISABLED = False`，覆盖 BW-SONUS-TEMP-DISABLE-20261028-R2 的全档临时禁用（R2 及更早的恢复/禁用均保留为历史）。strong 空闲显示 Sonus 且排第一（可见 5 池、可新派 6 槽）；medium/weak 空闲隐藏 Sonus（4/10 池、5/13 槽）；切档前遗留的真实 reserved/running/unknown Sonus 在 medium/weak 整行保留，按真实状态和占用显示并标“本档不参与”，直到真实终态后隐藏，不是假释放、不改派、不追杀。静态登记行与容量 1、物理总容量 16 保留。“暂时禁用（用户指令）”展示只在开关再次为 True 时生效。汇总占用、PID 待核、在途判定、精简/展开规则不变。

**2026-10-28 历史档案（BW-QODERCN-TOKEN-MAX-DISABLE-20261028，已被顶部 2026-12-01 覆盖）**：用户要求从所有档位禁用 `qodercn:Qwen-3.8-Max`（Qoder CN／Qwen-3.8-Max）新派，不影响无连字符的 `qodercn:Qwen4-Max-Preview`。三档空闲时目标整行隐藏；存在真实 reserved/running/unknown 时整行保留，按真实状态和占用显示并标“已禁用（用户指令）”，直到真实终态后隐藏，不是假释放、不改派、不追杀。静态登记行与容量 2 保留，物理总容量 16 不变（Sonus 恢复使用后 strong 空闲可见 5 池/6 槽）。汇总占用、PID 待核、在途判定、精简/展开规则不变。下文旧 6/5/11 池与“CN 自定义 Max 恢复/三路 Max”描述已被本次禁用覆盖，仅作历史。

> 2026-10-19 历史记录：Luna 已从 brain-worker 删除并强制禁用，旧数据只保留为历史审计。
> 当时 13 个静态登记行、7 个 weak 池及 Sonus 可派等描述均非当前口径。

一个小巧的 Windows/macOS 桌面浮窗，实时只读显示各牛马（跨对话调度池）的工作状态。
**纯标准库 + 本机已有 Python/Tk，无任何新依赖；不新增服务/HTTP/API，不查余额，不调度、
不派工、不杀进程、不改共享库一个字节。** 默认是精简小卡片，只列有真实运行 attempt 的模型行；
单击标题栏展开**当前快照可见行**。强档显示 4 个候选池，中档和弱档各显示 7 个候选池；
行定义总计 14 行（含 Sonus、Qwen4、CodeBuddy 两模型、OpenCode、Cursor、两区 Flash 与 ZCode 两档等），可见行按当前档过滤。被本档排除且无真实 reserved/running/unknown 在途的池整行隐藏；有真实在途时
整行保留并标「本档不参与」，直到真实终态。Sonus 全档不新派，空闲整行隐藏，遗留在途仅按真实
状态显示；`opencode-go:hungerg-free`、`qoder:HungerG`、`qodercn:HungerG` 只保留 0 容量历史识别，不作活动行。鼠标 Enter/Leave 与跨控件移动
对展开状态零副作用，也没有 200ms 自动收回；完整点击语义见「窗口操作与点击展开/收起」。

弱档的 Claude 与 Qoder CN Qwen-3.8-Max 在各自行显示北京时间时段，开放时仍可见。中档全天开放。

## 最简单启动

**Windows**：

```text
pythonw scripts/worker_status_widget.py
```

`pythonw` 无控制台窗口；用 `python` 也可以。

**macOS（BW-MAC-COMPAT-20261114-S1 起）**：

```bash
python3 scripts/worker_status_widget.py &
```

- **依赖**：homebrew Python 默认不含 tkinter，GUI 启动前需 `brew install python-tk@3.15`
  （与已装 python@3.15 小版本一致；缺失时浮窗窗口起不来，`--once` 命令行快照不受影响）。
- **窗口形态**：无边框小型状态条窗口（可拖动、可置顶、单击展开），**不是菜单栏图标，
  也没有 Dock 应用图标**；`⌘Q` 退出。找不到窗口时先查屏幕边缘遮挡，或 `pkill -f
  worker_status_widget.py` 后重启回到默认位置。
- **单实例**：POSIX flock 闸（锁文件 `~/.brain-worker/widget-instance.lock`，对等
  Windows 命名 mutex）；重复启动如实提示「浮窗已在运行（单实例）」并退出，锁目录
  不可写时诚实降级放行（不加第二道闸）。

可选参数（两平台同）：

- `--store <路径>`：显式指定调度池 SQLite。缺省沿用 `dispatch_pool` 的权威默认
  （`~/.brain-worker/dispatch-pool.sqlite3`，`BRAIN_WORKER_DISPATCH_STORE` 环境覆盖）。
  路径不存在时如实显示“读取失败 · 待核”，**绝不建库/建表**。
- `--interval <秒>`：刷新间隔，默认 2 秒、最小 1 秒。
- `--once`：不启动 GUI，只读取一次并输出安全 JSON（不含 token/prompt/argv/秘密），
  供主脑/脚本做真实只读验证；快照不可用时退出码 2。

桌面双击入口（Windows `.bat`/快捷方式指向 `pythonw` 命令、macOS 可做成 `.command`
或登录项）由 root 阶段完成；本文件只登记启动方式。

## 跨平台优先级一致性与同步（Mac/Windows，2026-11-16）

浮窗行序在两台机器上**必须一致**，机制是单一来源、无平台分叉：

- 优先级唯一数字来源是 `scripts/dispatch_mode.py`（`PRIORITY_BY_MODE`）；
  `dispatch_pool`/`stage_selection`/浮窗**每次裁决现读**，任何机器上都不缓存、
  不抄写、不按平台分叉。行序守卫由离线回归固化
  （`tests/test_worker_status_widget.py` 行序用例）。
- 因此「更新 Windows 的优先级」= **让 Windows 跑同一份引擎代码**，不存在在
  Windows 单独改数字的步骤。Mac/Windows 共用同一 GitHub 仓库
  （flamebird07/brain-worker），改一处提交推送后，另一台拉取即同步。

**Windows 侧同步步骤**（在 Windows 机器上执行；对应 2026-11-15 的 Qwen4 层序
更新，`origin/main` 已含）：

```text
cd <Windows 上的 brain-worker 仓库副本>
git pull origin main
python scripts/install_desktop_skill.py install   # 四宿主同源安装并逐字节校验
python scripts/install_desktop_skill.py check     # 校验 ready
```

随后重启浮窗（旧窗口关闭后重新启动），行序即与新优先级一致。验证方式（任一平台）：

```text
python3 scripts/worker_status_widget.py --once
```

对比输出 `rows` 的顺序与 `scripts/dispatch_mode.py` 中当前档位的优先级表一致即可；
不需要也不应该在两台机器上分别维护优先级数字。

## 数据从哪来

数据只来自**跨对话共享的调度池 SQLite**（`dispatch_pool` 的 attempts 等既有表），
经 `stage_selection._open_store_ro` 的 `mode=ro` 短事务只读快照——与阶段规划入口同一
套拒绝语义：缺库、缺表、被锁定、WAL 存在但缺 `-shm` 都如实拒绝/待核，绝不创建
sidecar、绝不 migrate、绝不回落成空表冒充空闲。

浮窗**不直接探测任何模型、不查余额、不扫原始日志**；“每 2 秒更新”只是定时重读这份
本地数据库快照，不是每秒抓日志或轮询外部系统。

### 刷新与数据源核对

- GUI 启动时按 `--store` > 本进程继承的 `BRAIN_WORKER_DISPATCH_STORE` >
  `~/.brain-worker/dispatch-pool.sqlite3` 解析并固定绝对路径。底部页脚（本地只读状态 +
  数据源路径及来源）只在**展开态**显示；精简态（无行/有运行行/读取失败）整段页脚不参与
  布局，但文本仍保留在控件中，单击展开即按原内容显示。`--once` 使用同一默认解析函数，
  但它是另一个进程，可能继承不同环境；应将 JSON 的 `store` 与窗口路径核对。
- Windows 单实例命中时，新启动直接退出，不向旧窗口转交 `--store` 或环境变量。
  修改终端环境、重复双击或执行 `--once` 均不能证明旧 GUI 已切换数据源。
- 后台顺序执行只读快照、入队、等待 2 秒；Tk 主线程首次 80ms、之后每 150ms 排空
  队列，只应用最新快照。有真实 `display_state=running` 的 Claude attempt 时，
  `view_rows` → `_set_rows` pack 行卡 → `_apply_mode` pack 行区 → `_fit_window`
  更新几何；真实结束后撤行，不延长运行态。两次消费间已结束的运行快照不会回放。
- 2 秒是后台等待间隔，不是端到端刷新时限：还包含读库、PID 探测及 Tk 主线程耗时
  （只读连接的锁等待上限为 30 秒）。页脚“已应用”是界面处理时间，不是历史截图
  或用户实际看见的证明。GUI 回调异常显示 `render_failed` 待核并撤下旧运行行，
  `finally` 保持下一次消费续调；不展示异常原文，不写池、不释放占位。
- 2026-10-24 有界回归使用隔离 SQLite、注入 PID 探针和独立隐藏 Tk 窗口驱动生产
  回调，覆盖 Claude idle→running→finished、队列只取最新、异常恢复和数据源常驻。
  确认的是当前刷新链路与异常续调缺口；13:18:20 的 `--once` running 读回只证明
  当时共享池可见。没有历史 GUI 截图、环境或回调异常证据，不能认定这些缺口就是
  COOKIE-FOUR-REPAIR-20261024/F3 的历史根因，也不能用事故后代码或进程倒推。

## 界面语义（重要：显示 ≠ 业务验收）

- 行状态：**运行中 / 已预留（排队）/ 待核实 / 空闲 / 时段外**。
  - 占用计数以 attempts 表 `reserved/running/unknown` 为权威：子进程死了、PID 复用、
    创建身份对不上都**仍占位**，浮窗绝不代替 reconcile 释放名额。
  - **主行状态绝不只信 DB `running`**（BW-WORKER-WIDGET-20261018-S3 root 审查修正）：
    只有探针确认「活 PID + 创建身份匹配」才显示运行中；死 PID、PID 复用/身份不符、
    探测失败/未知、running 却未绑定子进程，主行一律显著「待核实」。同池混合时
    **待核优先**，绝不被另一个真 running 掩盖成绿灯。`reserved` 未绑子进程仍如实
    显示「已预留」；当前无 Luna 原生活动行或本机探针分支。DB 原状态在详情里如实回显，占位计数不变。
  - “待核实”表示**本机进程状态未知或身份不明**，是诚实的不确定，不是业务裁决。
  - “时段外”只表示该池当前不接受**新派**（medium 国际 Qwen4-Max-Preview、weak CN Qwen-3.8-Max 的上海夜间门 /
    medium Claude 工作日高峰门）；已有在途任务照常显示，绝不被时段遮盖。受夜间门的行显示固定窗口
    `时段外（22:00–次日08:00）`；Claude（deepseek-flash）显示**下一个连续可派区间** `时段外（下次HH:MM–…）`，由
    `worker_status_widget` 复用 `deepseek_offpeak` 的纯函数按 UTC+8 工作日/周末/法定假日
    计算（无网络日历）：如北京周四 10:00 挡下 → `时段外（下次12:00–14:00）`，15:00 挡下 →
    `时段外（下次18:00–次日09:00）`；周末/法定假日整天放行，放行区间连续跨过整个周末/假期时
    **绝不硬截成“次日09:00”**，改用 `MM-DD HH:MM` 写明目标日期消歧（如周五 15:00 →
    `下次18:00–10-12 09:00`，国庆前 9-30 15:00 → `下次18:00–10-08 09:00`）；未知年度工作日
    高峰保守关闭并仍给出该日内下一个放行区间。offpeak 不可用或无法解析时退回纯“时段外”。
    行卡状态标签 `wraplength` 换行、绝不截断关键名称与占用数。
- 默认精简视图只列**有 `display_state=running` 真实 attempt** 的模型行（不是只信 DB
  `running`）；同一池同时有真运行与待核时仍出现，但主状态保持红色「待核实」并带绿色
  「含运行」徽标，绝不冒充全绿。只有预留/待核的池不进入精简行，其数量保留在摘要。
  无真运行时显示简短空态「当前没有运行中的牛马」（待核/预留数量另行如实提示）；
  读取失败显著「待核」，绝不假装空闲。单击标题栏展开当前快照可见行（按上述档位可见性
  规则，不是固定 13 行，也不是强/中档无条件全部 11 行）。
- 顶部摘要常驻真实“总占用 x/17”与运行行数；待核、预留、近期限额、其他在途
  只在**非零**时按固定顺序出现，零项不占位，动态切换不留多余分隔点。Luna 当前强制禁用，
  不作活动行。精简隐藏非运行行不会丢掉这些安全提示；历史池真有在途时以“其他在途 N”明示且不影响总占用计数。
  国内物理总槽 **17**（权威常量
  `DOMESTIC_TOTAL_CAPACITY`；含 `zcode:GLM-5.3` 与 weak 专用 `zcode:GLM-5.3-Flash` 各 1、
  国际 Qwen4-Max-Preview 1、CN 自定义 Qwen-3.8-Max 2 与 DeepSeek-Flash 2、`qoder:Sonus` 额外登记 1 槽但不新派、
  两 CodeBuddy 各 1、claude 2、OpenCode 入口 1、Cursor auto 1、两区 Flash 各 2；`ALL_POOL_KEYS` 12 池/17 槽，
  Sonus 的额外 1 槽不在该集合内）。
  CodeBuddy 两个模型（DeepSeek-V4.1-Flash 与 GLM-5.3-Flash，额度独立）**不共享名额、各自独立 1 槽**；
  当前只有 GLM 参与 weak 第 2 层，DeepSeek 仅保留物理登记、不新派，旧「共用同一物理 1 槽、总 13」口径作废。
  OpenCode 仅保留 `opencode:deepseek-v4.1-flash-free` 一个活动行（独立 1 槽、无时段门），
  Cursor 仅保留 `cursor:auto`（独立 1 槽、无时段门）；
  `opencode-go:hungerg-free` 已 0 容量退役，不再有 `OpenCode Go／HungerG Free` 行；Luna 不参与容量或活动行。
- 当前活动行完整显示精确名称；`opencode-go:hungerg-free`、`qoder:HungerG`、`qodercn:HungerG`
  均是 0 容量 retired 历史标签，只在真实历史在途需要识别时保留，绝不作活动行。
  当前活动名包括 `Qoder 国际／Qwen4-Max-Preview`（pool_key `qoder:Qwen4-Max-Preview`）、
  `Qoder CN／Qwen-3.8-Max`（pool_key `qodercn:Qwen-3.8-Max`）与
  `Qoder CN／DeepSeek-Flash`（pool_key `qodercn:DeepSeek-Flash`），精确 runtime/model
  pool_key 不变。主界面（精简/展开同宽）480（BW-WIDGET-CLICK-COMPACT-20261029 由 560
  收窄），关键名称、组合状态徽标与占用数绝不截断。
- CodeBuddy 使用国际账号（BW-HOVER-REPAIR-20261019-S7）：两个 CodeBuddy 模型行的
  用户可见名称必须以 `CodeBuddy 国际／` 开头——`CodeBuddy 国际／DeepSeek-V4.1-Flash`
  与 `CodeBuddy 国际／GLM-5.3-Flash`，旧的 `CodeBuddy／...` 可见标签不再出现。
  **仅改用户可见名称**：内部 pool key（`codebuddy:deepseek-v4.1-flash`、
  `codebuddy:glm-5.3-flash`）、runtime 名、模型名、两个独立 1 槽、优先级、限额状态、
  30 分钟展示规则、调度与数据库均不变；其它执行器名称不变。
- “上轮调用通过 / 未通过 / 待核”只读 attempts 的真实 `success` 字段：缺失=待核，
  `finished` 不一概当绿灯；这是**最近一次调用的记录**，不是永久健康状态，更不是
  业务验收。“上轮限额”：非 deepseek 池仍仅在主力限额标记绑定该池最新 attempt 时显示（保持既有规则）；
  精确 `codebuddy:deepseek-v4.1-flash` 池改为按**半小时真实窗口**展示（见下），二者均不实时查额度。
- CodeBuddy 两个精确池（`codebuddy:deepseek-v4.1-flash`、`codebuddy:glm-5.3-flash`）
  已纳入展示专用 `QUOTA_DISPLAY_ONLY_POOLS`（不改变调度限额组）：正式入口在终态错误原始
  字节落盘后、finish 释放前，仅按 `_cb_failure_facts` 的结构化 429/硬限额证据经
  `record_main_force_limit` 落 `main_force_limits`（绑真实 attempt + 证据 sha256）；成功/
  认证/网络/权限/正文中的 429 字样不误标，两池独立落标（DeepSeek 限额不污染 GLM）。
  **BW-WIDGET-QUOTA30-20261019-S3 半小时展示期限**：仅对精确 `codebuddy:deepseek-v4.1-flash`
  池的真实限额标记，从**绑定 attempt 的 `ended_at_utc`**（终态尚未落盘则回退标记 `recorded_at_utc`）
  起 `0<=age<1800` 秒展示限额提示；**恰好 1800 秒及更久只撤下历史提示，绝不声称额度恢复**；
  **不再用最新 `attempt_token` 相等**让新预留/新失败把半小时内真实限额提前隐藏。再次实际限额由现有
  入口更新同一标记与其绑定 attempt（更晚的 `ended_at_utc`），自然重新计时；缺失/无时区/未来/无法解析的
  时间戳一律不伪造有效窗口。`codebuddy:glm-5.3-flash` 及所有其它池**保持原有“绑定最新 attempt”规则与
  既有期限不变**。展示层（BW-WIDGET-HOVER-20261019-S2 用户明确纠正：**运行中就不该显示限额**）：
  只要该行含真实 `display_state=running` attempt，主状态只显示「运行中」（未知+真运行的混合池仍保持
  红色「待核实」优先），该行徽标、详情与摘要限额计数都**不再出现历史限额**；无在途时主状态才醒目
  橙色显示「上轮限额」。历史限额原始证据（`prev_limited`）与 30 分钟计时保持原样，运行结束后未满
  30 分钟重新如实展示，**绝不声称额度恢复**；也绝不遮住真实待核/运行/预留状态、不挤掉占用数或名称。
  底部详情仅对精确 `codebuddy:deepseek-v4.1-flash`
  池说明其为**近 30 分钟内的真实限额/429 错误记录**；其它池详情保留原有“标记仍绑定该池最新 attempt 的历史
  限额记录、非实时额度”说明，**绝不冒称 30 分钟窗口**。二者均仅代表历史期限、不代表实时余额、不猜恢复时间、
  BW-QWEN-MAX-LIMIT15-20261028：仅国际 `qoder:Qwen4-Max-Preview`（HungerG 键不可再落标）加入 900 秒历史限额短窗——从绑定 attempt 的 `ended_at_utc`（回退 `recorded_at_utc`）起 0<=age<900 秒显示“上轮限额”，并在适用限额守卫的规划/精确入口阻断新派发（weak AUTO 不预筛历史短窗，是否可选以引擎回执为准），恰满 900 秒及更久只撤下提示、不删证据、不宣称恢复；详情文案明确写“15 分钟历史限额短窗”。原三池（CodeBuddy deepseek/ZCode/Claude）仍为 30 分钟。
  不新增持久冷却；仍按档位与入口适用短窗裁决下一轮，不因新
  调用成功而假造或删除原限额原件（仅展示期限）。该显示**不改** `state`/占用计数/空闲关机判定原语义，也不将
  历史限额算作活任务。
- 展开视图显示当前快照可见行（按档位可见性规则，见文首；不是固定 13 行）、原有任务
  详情、空闲自动关机勾选与计时；点击行在底部详情区
  显示当前任务完整 ID、阶段与最近时间。未选中行时详情框只占 2 行高，选中后 6 行并可
  滚轮，避免大块空白。精简视图不显示详情，也不显示底部两行页脚（本地只读状态与数据源），
  但仍显示已开启的关机倒计时；展开后页脚按原内容显示，折叠后随布局撤下、高度恢复。
  展开/折叠只切视图，绝不勾选/停用/重置关机计时。界面不显示 token、argv、
  prompt、原始错误正文或任何秘密。
- 勾选行状态（BW-WIDGET-IDLE-20261018-S2）：`未开启 / 空闲中 · 剩余 mm:ss 关机 /
  有任务在途 · 结束后重新计30分 / 读取失败（快照过期、字段缺失同理）· 恢复后重新
  计30分 / 检测到新调用 · 重新计30分 / 已满30分钟 · 正在最终复核 / 关机指令已发出 /
  自动关机执行失败 · 已停用 · 不自动重试`。引用时间均为本地墙钟展示；倒计时本身用
  monotonic 计时，系统时钟跳变不会提前触发。

## 空闲自动关机（BW-WIDGET-IDLE-20261018-S2）

- 展开视图的勾选框「空闲30分钟自动关机」：**默认不勾选、不持久化**，关闭或重启
  浮窗即停用。勾选后**从当刻开始**，连续 30 分钟“有效空闲”才关机，界面显示剩余
  时间；取消勾选立即取消计划。精简视图仍显示已开启的计时（如 `空闲关机 29:59`；
  暂停时显示 `计时暂停`，到期复核显示 `复核中`），单击标题栏展开后可在勾选框随时取消；
  展开/折叠本身绝不勾选/停用/重置 controller。
- “有效空闲”= 只读快照 ok、字段齐全、未过期，且**无任何在途**——国内 17 个物理名额、
  所有 retired 历史池的 `reserved/running/unknown`（含 PID 身份待核）都算在途，一律不关机；
  Luna 当前禁用，不构成可派名额；活任务结束后**重新计满 30 分钟**。
- 为不漏掉两个刷新间隔内开始又结束的**短调用**，`read_snapshot` 在同一个既有
  `mode=ro` 只读事务内附带最小活动签名（attempts 的 MAX(rowid)/COUNT 与最近
  reserved/started/ended 时间；不输出 token/prompt/错误正文）。签名变化即重置计时，
  绝不只看 `active==0`。
- 读取失败/字段缺失/快照过期 → 暂停并清零；恢复后必须重新完整 30 分钟，**绝不用
  旧绿灯关机**。倒计时用 monotonic 时钟，不受系统时钟跳变影响。
- 到期不直接关机：先**同步取得一份新只读快照最终复核**（无在途且活动签名未变化）
  才触发；复核发现突然来任务/签名变化/读取失败 → 放弃并重新计时。
- 真实动作只有一个：系统既有 `shutdown.exe /s /t 0`（**不加 /f、不重启、不执行任何
  业务动作、不动别人安排的关机**），且只由 Windows 用户勾选到期后的 GUI 路径触发；
  import、`--once`、未勾选、关闭浮窗都不会触发。无需额外守护服务或开机自启。
- 成功后**至多触发一次**；系统动作失败 → 界面显著显示失败并自动解除勾选，绝不
  每 2 秒无限重试（重新勾选视为用户新一轮授权）。控制器为纯逻辑（时钟/关机回调/
  UTC 均可注入），测试全部注入 mock，绝不真跑 shutdown。

## 窗口操作与点击展开/收起

- **默认精简、单击切换（BW-WIDGET-CLICK-COMPACT-20261029）**：初始为精简态。展开/折叠
  的**唯一触发**是明确单击——标题栏非按钮区（标题、圆点、只读标签或小箭头 ▸/▾）单击
  切换；精简态单击运行行=展开并选中该行，展开态单击行=只刷新详情选中、绝不折叠。
  鼠标 Enter/Leave 以及子控件之间移动对展开状态**零副作用**（所有 Enter/Leave 实例绑定
  与旧 hover 自动展开/200ms 延迟回缩/刷新循环补偿路径已整体删除；控件 class 级 active
  视觉不受影响）。标题/行卡按下后移动超过 3px 只算拖动、绝不切换；置顶/关闭/档位按钮/
  空闲关机勾选框/详情文本点击与滚轮均不触发展开或收起。
- **同宽防追鼠标**：精简/展开都是 480 宽（由 560 收窄），关闭按钮横向位置不随高度变化；
  高度按内容动态计算并夹紧在当前屏幕内。**完整内容优先**：底部贴边时展开整体上移
  （标题 y 可变），展开即显示当前快照的全部可见行，绝不为固定标题裁掉行；右边贴边时
  向左夹紧，保持稳定与可关闭。
- **紧凑收回高度恢复（BW-HOVER-REPAIR-20261019-S6）**：布局重排由模块级
  `apply_layout(frames, expanded, has_rows, idle_compact)` 统一决定各区块 pack。用户
  现场发现：模型行隐藏后外框尺寸没恢复（Root 真实 Tk 复现：展开 710、行隐藏后仍
  643）。根因是紧凑态无可见行时 `rows_frame` 仍被 pack，空/残留的 `rows_frame`
  保留展开时撑起的请求高度，收起只撤下底部区块却收不回紧凑内容高度。
  **修复**：紧凑且无可见行时**绝不 pack `rows_frame`**（改由 `empty_card` 顶上），使
  实际窗口高度恢复到紧凑内容需要的高度；有一条或多条运行行时 `rows_frame` 正常参与
  布局并按真实行数缩高；展开仍显示当前快照的全部可见行。仅调整布局 pack 决策，不改
  点击事件、数据、调度、关机或模型顺序。真实 Tk 高度回归见 `TestRealTkLayoutHeight`
  （同时断言可见模型行数与 shell 请求高度，覆盖零运行/一条运行/展开收回恢复/动态刷新）。
- **拖动**：标题栏与整张行卡都可拖动（按下后移动超过 3px 才视为拖动，单击仍按上述
  点击语义切换或选中）；拖动期间不重排，松开后重新夹紧屏幕边界。
- **置顶/关闭**：`置顶:开/关` 切换总在最前；`×` 在精简和展开两种模式都可见，**仅关闭
  浮窗本身**——不触碰任何 worker、不终止任何进程、不写任何状态。已移除旧的手动
  “— 收起 / ▢ 展开”按钮与 230 像素收起条逻辑。
- Windows 命名 mutex 单实例（ctypes 已显式声明 64 位 `HANDLE`（`c_void_p`）返回与
  `CreateMutexW`/`CloseHandle` argtypes，避免句柄截断/泄漏）：重复双击不会叠出多个
  浮窗；mutex 创建失败时诚实降级放行，绝不伪称单实例已验证。
- 真实 GUI 行为（Enter/Leave 零副作用、标题/行卡单击与拖动、动态行、屏幕边界、关机
  默认关闭）由 root 阶段本机独立验证；本文件只登记实现语义。

## 离线验证

```text
python tests/test_worker_status_widget.py
```

临时 SQLite + 合成 rows + 注入时钟/PID 探针；不连真实池、不调真实模型；点击语义用例
在可显示环境启动透明+鼠标穿透映射的真实 Tk（无显示环境自动跳过，不伪报通过）。覆盖两 CodeBuddy 独立计数与单 OpenCode 模型独立 1 槽（该历史 fixture 总 17，不是当前容量；当前物理总 17、`ALL_POOL_KEYS` 容量和 16）、死 PID/复用/探测未知/未绑定 running 主行
待核、混合池待核不被真 running 掩盖、真活才运行中、reserved 无子进程仍已预留、
跨时段在途不被遮盖、success 缺失不伪装通过、旧限额不压更新成功、缺库/锁定/损坏
如实待核且读取前后库字节与行数不变、历史兼容验证 Luna 旧记录不计国内总数（当前无 Luna 原生活动行/探针分支）、import 不
启动 GUI 等。BW-WIDGET-QUOTA30-20261019-S3 另覆盖：deepseek 精确池真实限额按绑定 attempt
`ended_at_utc`（回退 `recorded_at_utc`）起 1799 有效/1800 撤下、原始失败时间非 import
时间、新预留/新失败不提前隐藏、重复限额重计时、时区偏移正确、naive/缺失/未来/坏时间戳不误报、
其它池保持原 token 规则、在途/待核与限额组合提示同时可辨。BW-WIDGET-IDLE-20261018-S2 另覆盖：勾选默认关闭、1799/1800 边界、
取消勾选、历史兼容用例以在途/Luna/退休占位阻断并重新计满（当前 Luna 强制禁用、无活动行）、短调用漏采样重置、读取错误/陈旧/
字段缺失恢复后重新 30 分、时钟跳变不提前、最终复核突然来任务/签名变化/读取失败
放弃、成功至多一次、系统动作失败停用不循环、真实 `shutdown.exe /s /t 0` 参数仅以
mock subprocess 验证（绝不真跑）。BW-WIDGET-HOVER-20261019-S1 另增纯视图用例
（不启动 Tk）：精简只含有 `display_state=running` 的行、DB running 但 PID 待核不进
精简、混池待核优先且带「含运行」徽标、零运行/读取失败不冒充空闲、摘要保留总占用/待核/限额（Luna 仅为历史兼容摘要字段，当前无活动行）、展开保留全部行。BW-WIDGET-HOVER-20261019-S2 另增：真实运行中
（含未知+真运行混池）主状态/徽标/详情/摘要限额计数均不出现历史限额、运行结束后未满
30 分钟重新展示、恰好 1800 秒撤下、DeepSeek 限额不串到 GLM。BW-WIDGET-CLICK-COMPACT-20261029
改为点击切换并删除旧 hover 路径：纯决策 truth table（标题单击切换、拖动阈值不切换、
精简点行展开+选中、展开点行只选中、旧 hover 函数已移除）+ 真实 Tk 生产 `run_gui`
驱动用例（event_generate 合成 Enter/Leave/Button/Motion/MouseWheel）：Enter/Leave 与
子控件移动零副作用、全树无 Enter/Leave 实例绑定、Button-1 只挂标题/行卡、标题单击切换
与拖动不切换、行点击两态语义、档位/置顶/勾选/详情滚轮不切换、480 宽装下最长名称+三
徽标+两行状态不截断。真实鼠标人工观感仍由 root 阶段独立验证。
