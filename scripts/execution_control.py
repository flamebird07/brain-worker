"""execution_control — brain-worker 任务级控制面（标准库，无常驻调度服务）。

提供三件事，全部是主脑快照式预检，不是原子跨进程锁：

1. `preflight(plan, actual, active_tasks=..., max_concurrency=...)`：把计划 JSON 与
   实际入口选择、工具 grant、cwd 等做精确集合比对。允许的 Edit/原样 Bash/外部只读
   目录必须逐项有对应计划 grant，不得新增未计划 grant，也不得缺 grant；绑定 task_id、
   stage、workspace、model、prompt hash。含并发与共享写入/依赖冲突检查：默认并发 1，
   可显式 4；相同文件在独立 workspace 可并行，共享服务/外部对象写不能隔离即拒绝；
   同 task_id 在途不能改 prompt/重发。所有预检失败都必须在 Popen 之前退出 2。

2. `diagnose(facts)` / `classify_*`：六类 failure_types —— quota_429（必须观测到具体
   429 状态/错误码，quota 类别本身不够）、permission_rule_denied、
   permission_client_missing（从 ZCode 原始 events.jsonl 工具错误提取，即使 summary
   permission_denials=0）、protocol_parse_failure、model_execution_failure、
   test_failure（只来自实际测试退出码）。只检查错误/拒绝/工具失败结构，绝不扫描正常
   prompt/report 里的 429 字样；证据原文、码、reset hint 原样保留；平台/渠道/账号来源
   未知不推断；多类可共存。

3. `run-test` CLI：已登记测试执行器，只跑注册表里的精确 argv，日志固定 workspace/handoff，
   返回真正退出码/stdout/stderr/evidence.json；fingerprint 绑定全部输入文件 bytes + argv +
   cwd + 必要环境。只有相同 fingerprint 且退出 0 且日志 sha 回读一致才可 reuse；禁止
   shell=True、猜命令、覆盖旧证据；输入或日志逃出 workspace 一律拒绝。测试用 unittest，无
   pytest 依赖。

调用方（三执行入口）先自行建好实际 argv，再调用本模块预检，预检 ok 才 Popen。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import dispatch_pool as dp
else:
    import dispatch_pool as dp

FAILURE_TYPES = ('quota_429', 'permission_rule_denied', 'permission_client_missing',
                 'protocol_parse_failure', 'model_execution_failure',
                 'authentication_failure', 'tools_channel_disabled', 'test_failure')

# 各运行时的真实能力：fine_grained 表示能否表达逐文件 Edit(/原样 Bash()) 规则；
# read_dirs 表示是否有外部只读目录 grant。ZCode 只有整工具开关，不能假称细粒度文件权限。
# 当前正式直连 runtime 包括 qoder、qodercn、claude、zcode 与精确模型 codebuddy
# （codebuddy 仅 deepseek-v4.1-flash 放行）；WorkBuddy 与 codebuddy 其它旧模型仍人工转交。
CAPABILITY = {
    'qoder': {'fine_grained': True, 'read_dirs': True},
    'qodercn': {'fine_grained': True, 'read_dirs': True},
    'codebuddy': {'fine_grained': True, 'read_dirs': False},
    'zcode': {'fine_grained': False, 'read_dirs': False},
    # BW-OPENCODE-20261019：OpenCode CLI 走普通隔离整工具模式（read/edit 允许，其它工具
    # 默认 deny），不能表达逐文件 Edit/Bash 规则，也没有外部只读目录 grant。绝不假称
    # 它是逐文件沙箱；精确 grants 需求下由控制面如实标 permission_incompatible。
    'opencode': {'fine_grained': False, 'read_dirs': False},
    # BW-CURSOR-CLI-20261203：Cursor CLI 走 `--force` 整工具模式（全工具一次放行，不是
    # 逐文件沙箱、也没有外部只读目录 grant）。精确 grants 需求下由控制面如实标
    # permission_incompatible，绝不假称支持。
    'cursor': {'fine_grained': False, 'read_dirs': False},
    'codex': {'fine_grained': False, 'read_dirs': False},
    # BW-CLAUDE-DEEPSEEK-S2：Claude Code CLI 支持逐文件 Edit(...)/原样 Bash(...) 细粒度授权
    # 与 --add-dir 外部只读目录，故 fine_grained/read_dirs 均为 True。这只是让控制面接受
    # claude 计划/精确工具授权；其它被退休组合的拒绝逻辑完全不受影响。
    'claude': {'fine_grained': True, 'read_dirs': True},
}

# WorkBuddy 与 CodeBuddy 旧模型的直接派发仍属 retired/manual-relay：控制面对**新**的
# 直接派发计划明确拒绝（同时检查 plan 与 actual 的真实 runtime），只允许生成可复制提示词
# 交外部 Agent。codebuddy 的精确恢复模型由下方 REACTIVATED_CODEBUDDY_MODEL 单独放行。
# 此处不删除/清理历史 sqlite 行、锁、既有认证/模型配置，也不杀旧进程；历史诊断、额度结算
# 与已存在占位保持可用，Qoder/CN/ZCode/Claude 正常派发不受影响。
RETIRED_DIRECT_RUNTIMES = ('codebuddy', 'workbuddy')
# BW-CODEBUDDY-MAIN-S3：仅独立 CodeBuddy CLI 的**这一精确模型**恢复为正式主力，控制面对
# 它放行（其余仍退休）。WorkBuddy、CodeBuddy 其它旧模型（含旧 GLM）一律继续走 manual-relay
# 拒绝，旧回归用例对它们的覆盖不变。
REACTIVATED_CODEBUDDY_MODEL = 'deepseek-v4.1-flash'
# BW-CODEBUDDY-GLM-FALLBACK-20261018：同一控制面放行第二个**精确**模型 GLM-5.3-Flash。
# 它只是额度条件成立时的低层补位（BW-WORKER-WIDGET-20261018-S3 起独立 1 槽、不与
# deepseek 共享名额），是否真的有当轮证据/自身槽空位由 stage_selection 与
# 正式 codebuddy_live 入口独立复验；控制面仅负责"这是被授权的精确组合、不是旧模型"。
REACTIVATED_CODEBUDDY_MODELS = ('deepseek-v4.1-flash', 'glm-5.3-flash')

# 控制面五状态（不用第六 verified）：待派发/执行中/卡住/待验收/完成。
TASK_STATES = ('pending', 'executing', 'blocked', 'awaiting_acceptance', 'completed')
# 仍占用 task_id、且门禁（同任务去重/锁定提示词、同工作区写入冲突、共享写冲突）不能被
# 绕过的“在途”状态。awaiting_acceptance 表示子进程已退出、只等业务验收，仍保护原任务/
# 原工作区，但**不再占用一个真实进程并发槽**（见 LIVE_PROCESS_STATES）。
HELD_STATES = ('executing', 'awaiting_acceptance', 'blocked')
# 真正可能持有活子进程、占用并发容量槽的状态。容量（活进程槽）与业务占位（待验收）分离：
# 已退出、仅待验收的任务不计入并发上限，从而允许为另一个工作区分配新执行器；跨会话真实
# 容量池由 dispatch_pool 原子管理，本快照预检绝不把三个池当成统一的 max_concurrency 旧
# 快照来卡死新派工。原任务/原工作区的保护仍由 HELD_STATES 独立维持。
LIVE_PROCESS_STATES = ('executing', 'blocked')
# 只有 completed 且 acceptance_result=passed 的依赖才可用；failed/cancelled/未知不放行。
DEPENDENCY_PASS_RESULT = 'passed'

PLAN_REQUIRED = ('task_id', 'stage', 'runtime', 'model', 'workspace', 'cwd',
                 'prompt_sha256', 'grants')
GRANT_KEYS = ('edits', 'bash', 'read_dirs')
# 计划与实际必须“双向精确集合相等”的规则/可见性口径（缺计划项或未计划新增都拒）。
PLAN_LIST_KEYS = ('tool_visibility', 'visible_tools', 'allowed_tools', 'disallowed_tools')
# ZCode 工具结果里“缺少 Bash 权限客户端”的原始文案片段（仅匹配错误/工具失败结构）。
CLIENT_MISSING_MARKERS = (
    'No permission client configured for Bash',
    'No permission client configured',
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_dir(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def validate_plan(plan) -> dict:
    """结构校验并补默认值；非法一律抛异常（调用方在 Popen 前退出 2）。"""
    if not isinstance(plan, dict):
        raise ValueError('dispatch plan must be a JSON object')
    missing = [k for k in PLAN_REQUIRED if k not in plan]
    if missing:
        raise ValueError(f'dispatch plan missing keys: {missing}')
    grants = plan['grants']
    if not isinstance(grants, dict):
        raise ValueError('dispatch plan grants must be an object')
    for key in GRANT_KEYS:
        value = grants.get(key, [])
        if not isinstance(value, list) or any(
                not isinstance(x, str) or not x or x != x.strip() for x in value):
            raise ValueError(f'grants.{key} must be a list of non-empty, untrimmed strings')
        grants[key] = value
    runtime = plan['runtime']
    if runtime not in CAPABILITY:
        raise ValueError(f'unknown runtime {runtime!r}; one of {sorted(CAPABILITY)}')
    if runtime == dp.CODEX_RUNTIME and plan['model'] != dp.CODEX_MODEL:
        raise ValueError(f'Codex plans require model {dp.CODEX_MODEL}')
    if not isinstance(plan['prompt_sha256'], str) or len(plan['prompt_sha256']) != 64:
        raise ValueError('prompt_sha256 must be a 64-char hex digest')
    for key in ('depends_on', 'shared_writes'):
        value = plan.get(key, [])
        if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
            raise ValueError(f'{key} must be a list of non-empty strings')
        plan[key] = value
    # 计划与实际须双向精确集合相等的规则/可见性口径。
    for key in PLAN_LIST_KEYS:
        value = plan.get(key, [])
        if not isinstance(value, list) or any(not isinstance(x, str) or not x
                                              or x != x.strip() for x in value):
            raise ValueError(f'{key} must be a list of non-empty, untrimmed strings')
        plan[key] = value
    plan.setdefault('max_concurrency', 1)
    plan.setdefault('isolation', 'independent_workspace')
    if not isinstance(plan['max_concurrency'], int) or plan['max_concurrency'] < 1:
        raise ValueError('max_concurrency must be a positive int')
    # active_tasks 是任务快照数组（可为空数组，表示确认无在途工作）；缺失不等于“没有”。
    if 'active_tasks' not in plan:
        if plan['max_concurrency'] > 1:
            raise ValueError('parallel dispatch (max_concurrency>1) must declare an '
                             'explicit active_tasks snapshot; absence is NOT treated as '
                             '“no in-flight work”')
        plan['active_tasks'] = []
    if not isinstance(plan['active_tasks'], list) or any(
            not isinstance(t, dict) or 'task_id' not in t or 'state' not in t
            for t in plan['active_tasks']):
        raise ValueError('active_tasks must be a list of {task_id, state, ...} objects')
    for task in plan['active_tasks']:
        if task['state'] not in TASK_STATES:
            raise ValueError(f"active_tasks state {task['state']!r} not in {TASK_STATES}")
    return plan


def load_plan(path) -> dict:
    plan = json.loads(Path(path).read_text(encoding='utf-8'))
    return validate_plan(plan)


def plan_hash(plan) -> str:
    canon = json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return _sha256_bytes(canon.encode('utf-8'))


def grants_from_rules(allowed_rules, add_dirs=None, disallowed_rules=None,
                      tools_items=None):
    """把实际 argv 里的规则/目录/可见工具拆成可比对的集合。Edit(...)/Bash(...) 归入
    对应 grant 类别，其余 bare 名称视为工具可见性；同时原样保留完整 allow/deny 规则与
    --tools 可见工具集合，供双向精确集合比对（不能只比“新增”而漏“缺失”）。"""
    allowed_rules = list(allowed_rules or [])
    disallowed_rules = list(disallowed_rules or [])
    tools_items = list(tools_items or [])
    edits = [r for r in allowed_rules if r.startswith('Edit(')]
    bash = [r for r in allowed_rules if r.startswith('Bash(')]
    visibility = [r for r in allowed_rules if not r.startswith(('Edit(', 'Bash('))]
    return {'edits': edits, 'bash': bash,
            'read_dirs': list(add_dirs or []), 'tool_visibility': visibility,
            'allowed_tools': allowed_rules, 'disallowed_tools': disallowed_rules,
            'visible_tools': tools_items}


def _set_diff_reasons(label, planned, applied) -> list:
    """双向精确集合比对：既报未计划新增（权限扩大），也报缺计划项（授权不足）。"""
    planned = set(planned or [])
    applied = set(applied or [])
    reasons = []
    extra = sorted(applied - planned)
    absent = sorted(planned - applied)
    if extra:
        reasons.append(f'{label}: unplanned/expansion (permission widened): {extra}')
    if absent:
        reasons.append(f'{label}: missing planned grant/visibility: {absent}')
    return reasons


def _counts_domestic_concurrency(task) -> bool:
    """快照并发闸只统计国内 qoder/zcode 的活进程槽。Luna 是救援通道、无上限、绝不占用
    国内六名额，已退休的 CodeBuddy/WorkBuddy 直连与其它非国内池 likewise 排除——否则
    旧的全局快照 max 会把 Luna/旧 CB/其它池当成统一容量闸，误拒本可进入真实国内闸的新
    qoder/zcode 派工（S5 复现：domestic=0、6 个 Luna executing 却报 concurrency 6
    exceeded）。BW-CLAUDE-DEEPSEEK-S2：claude:deepseek-flash 是独立第 11 槽，其容量由
    dispatch_pool 的 claude 原子池强制（容量 1），不并入本国内 qoder/zcode 快照并发闸。
    runtime 缺失/未知保守计入：真实国内容量上限由 dispatch_pool 原子池权威
    强制，本闸只是业务快照二级保护，保守计入不会放松原子池。"""
    rt = task.get('runtime')
    if isinstance(rt, str):
        low = rt.strip().lower()
        if low in ('luna', 'claude', dp.CODEX_RUNTIME) or low in RETIRED_DIRECT_RUNTIMES:
            return False
    return True


def check_parallel(plan, active_tasks, max_concurrency, actual_prompt_sha=None) -> list:
    reasons = []
    # 并发上限只统计真正可能持有活子进程的**国内**任务（executing/blocked 且属 qoder/zcode）：
    # 已退出、仅待业务验收（awaiting_acceptance）的任务不占用活进程槽；Luna/退休 CB/其它池
    # 不计入国内闸（Luna 无上限）。真实国内容量由 dispatch_pool 原子池权威强制。
    # 同任务/同工作区/共享写保护仍由下面的 HELD_STATES 循环独立维持，不因容量分离而放宽。
    plan_has_independent_capacity = str(plan.get('runtime', '')).strip().lower() in (
        'luna', dp.CODEX_RUNTIME)
    live = [t for t in active_tasks
            if t.get('state') in LIVE_PROCESS_STATES
            and _counts_domestic_concurrency(t)]
    # 独立的 Codex 槽由 dispatch_pool 强制；历史 Luna 快照仍排除。
    if not plan_has_independent_capacity and len(live) + 1 > max_concurrency:
        reasons.append(f'concurrency limit {max_concurrency} exceeded '
                       f'({len(live)} domestic task(s) holding a live-process slot: '
                       f'{sorted(t.get("task_id") for t in live)}; Luna/retired/other-pool '
                       f'tasks are excluded and Luna capacity is unlimited)')
    plan_ws = _norm_dir(plan['workspace'])
    plan_shared = set(plan['shared_writes'])
    plan_writes = bool(plan['grants']['edits'] or plan['grants']['bash']
                       or plan.get('visible_tools') and any(
                           v in ('Edit', 'Write', 'Bash')
                           for v in plan.get('visible_tools', [])))
    for task in active_tasks:
        tid = task.get('task_id')
        if tid == plan['task_id'] and task.get('state') in HELD_STATES:
            # 同 task_id 门禁不能被 awaiting_acceptance/blocked 绕过：锁定提示词不可改，
            # 也不可重发。核验“看板(board)记录的 hash”与“本次实际下发 hash”是否一致。
            board_prompt = task.get('prompt_sha256')
            incoming = actual_prompt_sha if actual_prompt_sha is not None \
                else plan['prompt_sha256']
            if board_prompt is not None and incoming != board_prompt:
                reasons.append(f'task_id {tid} is {task.get("state")} with a different '
                               f'board prompt than the dispatched prompt; cannot change '
                               f'the locked prompt or resubmit')
            else:
                reasons.append(f'task_id {tid} already in flight ({task.get("state")}); '
                               f'cannot resubmit')
            continue
        if task.get('state') not in HELD_STATES:
            continue
        t_ws = _norm_dir(task.get('workspace', ''))
        if t_ws == plan_ws and (plan_writes or task.get('writes')):
            reasons.append(f'workspace write conflict with {tid} at {plan["workspace"]}; '
                           f'parallel tasks need independent copies')
        overlap = plan_shared & set(task.get('shared_writes') or [])
        if overlap:
            reasons.append(f'shared external object/service write with {tid}: '
                           f'{sorted(overlap)} cannot be isolated; must serialize')
    # 依赖：五状态里没有 verified；只有 completed 且 acceptance_result=passed 才可用。
    by_id = {t.get('task_id'): t for t in active_tasks}
    for dep in plan['depends_on']:
        match = by_id.get(dep)
        if match is None:
            reasons.append(f'dependency {dep} is unknown; cannot dispatch')
            continue
        if match.get('state') != 'completed':
            reasons.append(f'dependency {dep} is not completed '
                           f'(state {match.get("state")!r})')
        elif match.get('acceptance_result') != DEPENDENCY_PASS_RESULT:
            reasons.append(f'dependency {dep} completed but acceptance_result='
                           f'{match.get("acceptance_result")!r} is not '
                           f'{DEPENDENCY_PASS_RESULT!r}; failed/cancelled/unknown '
                           f'does not unblock')
    return reasons


def _zcode_controlled_file_reasons(plan, actual) -> list:
    """ZCode 精确 Edit 的受控文件 profile 独立复核（CAPABILITY 仍保持 fine_grained=False）。

    仅接受本次可信入口已冻结并绑定的 file_scope profile，且必须经独立复核：契约 canonical SHA
    与内容一致（未篡改/未加宽）、workspace 与计划一致、契约 writable 精确覆盖 plan.grants.edits
    （双向相等、仅 Edit(<单文件>) 形式、无通配符）、实际工具面严格 ⊆ {Read,Edit,Write}、无
    Bash/read_dirs/command_contract/resume。绝不因 caller 传入某个布尔就跳过校验。"""
    import zcode_file_scope as zfs  # 同目录，仅标准库；懒导入避免无关入口承担加载成本
    reasons = []
    scope = actual.get('file_scope')
    sha = actual.get('file_scope_sha256')
    if not isinstance(scope, dict) or not isinstance(sha, str) or len(sha) != 64:
        return ['ZCode precise Edit requires a verified and bound file_scope profile '
                '(actual.file_scope + actual.file_scope_sha256); none present or malformed']
    if set(scope) != {'workspace', 'readable_files', 'writable_files'}:
        return ['actual.file_scope is not a canonical file_scope profile '
                '(must carry exactly workspace/readable_files/writable_files)']
    if zfs.canonical_sha(scope) != sha:
        reasons.append('file_scope profile canonical SHA does not match its frozen content '
                       '(grants altered or contract widened by the caller)')
    if not scope.get('writable_files'):
        reasons.append('file_scope profile grants no writable_files; precise Edit cannot be covered')
    try:
        scope_ws = zfs._normcase(os.path.realpath(scope['workspace']))
        plan_ws = zfs._normcase(os.path.realpath(plan['workspace']))
    except (TypeError, ValueError):
        scope_ws = plan_ws = None
    if scope_ws != plan_ws:
        reasons.append('file_scope workspace does not resolve to the plan workspace')
    # 精确覆盖：只 Edit(<单文件>) 形式、无通配符、writable 与 edits 双向相等（复用同源口径）。
    reasons.extend(zfs.plan_edit_coverage_reasons(plan['grants']['edits'], scope,
                                                  plan['workspace']))
    a_grants = actual.get('grants') or {}
    if a_grants.get('bash') or plan['grants']['bash']:
        reasons.append('controlled file-scope mode forbids Bash grants')
    if a_grants.get('read_dirs') or plan['grants']['read_dirs']:
        reasons.append('controlled file-scope mode forbids external read_dirs grants')
    rule_tokens = set()
    for key in ('allowed_tools', 'tool_visibility', 'visible_tools'):
        rule_tokens.update(plan.get(key) or [])
        rule_tokens.update(a_grants.get(key) or [])
    for token in rule_tokens:
        if token in ('Read', 'Edit', 'Write') or token.startswith('Edit('):
            continue
        reasons.append(f'controlled file-scope mode allows only Read/Edit/Write, saw: {token!r}')
    if actual.get('command_contract') is not None:
        reasons.append('controlled file-scope mode forbids a command_contract')
    if actual.get('resume_session_id'):
        reasons.append('controlled file-scope mode forbids session resume (continuity is not '
                       'an authorization)')
    return reasons


def preflight(plan, actual, *, active_tasks=None, max_concurrency=None) -> dict:
    """精确集合比对 + 并发/冲突检查。返回 dict，含 ok/reasons/plan_hash/sent。
    这是主脑快照预检，不是原子跨进程锁：调用方在返回 not ok 时必须退出 2、零 Popen。
    active_tasks 若未显式传入，取自 plan['active_tasks']（validate_plan 已要求并行时
    显式声明，缺失不当作“无在途工作”）。"""
    # 退休门禁：先按 plan 与 actual 的真实 runtime 判断是否为已退休的直连
    # (CodeBuddy/WorkBuddy)。命中则明确拒绝，只允许人工转交提示词，绝不派发。
    retired_reasons = []
    for label, obj in (('plan', plan), ('actual', actual)):
        rt = obj.get('runtime') if isinstance(obj, dict) else None
        mdl = obj.get('model') if isinstance(obj, dict) else None
        if rt == dp.OPENCODE_RUNTIME and mdl == dp.OPENCODE_GLM_MODEL:
            retired_reasons.append(f'{label} OpenCode model {mdl!r} is retired')
        if isinstance(rt, str) and rt.lower() in RETIRED_DIRECT_RUNTIMES:
            # BW-CODEBUDDY-MAIN-S3 + BW-CODEBUDDY-GLM-FALLBACK-20261018：仅当
            # runtime=codebuddy 且 model 精确等于两个已恢复模型之一时放行；其它 CodeBuddy
            # 旧模型（含其它旧 GLM 组合）与 WorkBuddy 一律继续拒绝（旧 manual-relay 回归
            # 不变）。GLM 的额度条件/独立容量槽由调度与正式入口另外强制，控制面放行不等于授权。
            if rt.lower() == 'codebuddy' and isinstance(mdl, str) \
                    and mdl in REACTIVATED_CODEBUDDY_MODELS:
                continue
            retired_reasons.append(
                f'{label} runtime {rt!r} is retired to manual relay: no new '
                f'CodeBuddy/WorkBuddy direct dispatch is accepted from the control '
                f'plane; emit a copy-paste prompt for an external agent instead')
    if retired_reasons:
        plan_runtime = plan.get('runtime') if isinstance(plan, dict) else None
        if not isinstance(plan_runtime, str) or plan_runtime not in CAPABILITY:
            # 未知退休运行时（如 workbuddy）不在 CAPABILITY，validate_plan 会抛；
            # 短路返回拒绝结构，仍带 sent=False/manual_relay_only，不派发。
            return {'ok': False, 'reasons': retired_reasons, 'will_dispatch': False,
                    'sent': False, 'manual_relay_only': True, 'plan_hash': None,
                    'task_id': plan.get('task_id') if isinstance(plan, dict) else None,
                    'stage': plan.get('stage') if isinstance(plan, dict) else None,
                    'runtime': plan_runtime, 'max_concurrency': None,
                    'active_task_count': 0, 'is_atomic_lock': False, 'argv_sha256': None,
                    'preflight_at': _now(),
                    'note': 'retired-direct-runtime refusal: manual relay only'}
        # codebuddy 仍在 CAPABILITY：把退休理由作为首要原因带入完整预检，后续字段/
        # 能力/并发检查照常追加（历史诊断/额度口径不丢），ok 必为 False。
    plan = validate_plan(dict(plan))
    if active_tasks is None:
        active_tasks = plan.get('active_tasks') or []
    if max_concurrency is None:
        max_concurrency = plan['max_concurrency']
    reasons = list(retired_reasons)

    for field in ('task_id', 'stage', 'runtime', 'model', 'workspace', 'cwd'):
        if plan.get(field) != actual.get(field):
            reasons.append(f'{field} mismatch: plan {plan.get(field)!r} vs '
                           f'actual {actual.get(field)!r}')
    if plan.get('prompt_sha256') != actual.get('prompt_sha256'):
        reasons.append('prompt_sha256 mismatch: the dispatched prompt must match the plan '
                       '(in-flight prompt is locked)')

    cap = CAPABILITY[plan['runtime']]
    a_grants = actual.get('grants') or {}
    fine_needed = bool(plan['grants']['edits'] or plan['grants']['bash'])
    controlled_file_profile = False
    if fine_needed and not cap['fine_grained']:
        # 通用能力表保持 ZCode fine_grained=False。只有本次可信入口已验证并绑定、且经独立
        # 复核“file_scope 契约精确覆盖 plan.grants.edits + workspace + 实际允许工具”的受控文件
        # profile 才接受 ZCode 精确 Edit；Bash/read_dirs/通配符/无匹配契约一律继续拒绝，绝不因
        # 调用方给一个布尔 flag 就关闭校验，也不允许删改精确 grants 或填任意宽契约绕过。
        if (plan['runtime'] == 'zcode' and not plan['grants']['bash']
                and not plan['grants']['read_dirs']):
            controlled_reasons = _zcode_controlled_file_reasons(plan, actual)
            reasons.extend(controlled_reasons)
            # 受控文件 profile 用“契约↔edits 精确覆盖 + canonical SHA + 工作区/工具”做权威校验，
            # 它比通用 grants.edits 字面集合相等更强（相对/绝对形式一致化后比对），故此处对
            # edits 走覆盖校验而非字面集合相等；bash/read_dirs 仍按通用双向相等兜底。
            controlled_file_profile = not controlled_reasons
        else:
            reasons.append(f"runtime {plan['runtime']} cannot express per-file Edit or "
                           f"verbatim Bash grants; adopt an isolated workspace with "
                           f"tool-visibility only, or refuse")
    if plan['grants']['read_dirs'] and not cap['read_dirs']:
        reasons.append(f"runtime {plan['runtime']} has no external read-only directory "
                       f"grant; refuse")

    # grant 三类双向精确集合相等（缺计划/未计划新增都拒）。
    for key in GRANT_KEYS:
        if controlled_file_profile and key == 'edits':
            continue
        reasons.extend(_set_diff_reasons(f'grants.{key}', plan['grants'][key],
                                         a_grants.get(key)))
    # 完整规则/可见性口径双向相等：bare 可见性、--tools 可见工具、allow 全量、deny 全量。
    for key in PLAN_LIST_KEYS:
        reasons.extend(_set_diff_reasons(key, plan[key], a_grants.get(key)))

    argv = actual.get('argv')
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
        reasons.append('actual argv must be built (list[str]) before preflight')
    if actual.get('shell') is True:
        reasons.append('shell=True is never allowed for dispatch')

    reasons.extend(check_parallel(plan, active_tasks, max_concurrency,
                                  actual_prompt_sha=actual.get('prompt_sha256')))

    ok = not reasons
    return {'ok': ok, 'reasons': reasons, 'will_dispatch': ok, 'sent': False,
            'manual_relay_only': bool(retired_reasons),
            'plan_hash': plan_hash(plan), 'task_id': plan['task_id'],
            'stage': plan['stage'], 'runtime': plan['runtime'],
            'max_concurrency': max_concurrency,
            'active_task_count': len(active_tasks),
            'is_atomic_lock': False,
            'argv_sha256': (_sha256_bytes(json.dumps(argv).encode('utf-8'))
                            if isinstance(argv, list) else None),
            'preflight_at': _now(),
            'note': 'brain snapshot preflight, not an atomic cross-process lock; '
                    'argv is recorded (argv_sha256) for traceability but is not diffed '
                    'against a planned argv — exact-authorization is enforced via the '
                    'grants/visible_tools/allowed_tools/deny set comparison above'}


def preflight_from_plan_file(plan_path, actual, *, active_tasks_path=None,
                             max_concurrency=None) -> dict:
    plan = load_plan(plan_path)
    active_tasks = None
    if active_tasks_path:
        active_tasks = json.loads(Path(active_tasks_path).read_text(encoding='utf-8'))
    return preflight(plan, actual, active_tasks=active_tasks,
                     max_concurrency=max_concurrency)


# 错误文本开头的独立 429 错误码（"429 ..."/"429："/"HTTP 429"）。仅认开头作为独立
# 错误码、随后为分隔/结尾者；不认 id/正文中间的 429 数字，也不以 category=quota 推断。
import re as _re
_LEADING_429_RE = _re.compile(r'^\s*(?:HTTP[\s/]*)?429(?=$|[\s:：，,、；;.。！!])',
                              _re.IGNORECASE)
_RESET_HINT_RE = _re.compile(r'将在[^。，,；;]*?重置')


def _leading_429_text(text) -> bool:
    return isinstance(text, str) and bool(_LEADING_429_RE.match(text))


def explicit_429(errors, errors_info) -> bool:
    """认：错误结构里明确的 status==429 / code==429（dict 字段），或错误文本条目
    **开头**的独立 429 / HTTP 429 码（与原 CodeBuddy 口径一致，含带 reset hint 的
    "429 上游限流，将在…重置"）。只 category=quota、或 id/正文中间的 429 数字一律不算。
    绝不扫描正常 prompt/report 正文里的 429 字样（调用方只把错误/拒绝结构传进来）。"""
    def hit(container):
        if isinstance(container, list):
            for item in container:
                if isinstance(item, dict) and (item.get('status') == 429
                                               or item.get('code') == 429):
                    return True
                if isinstance(item, str) and _leading_429_text(item):
                    return True
        return False
    return hit(errors_info) or hit(errors)


_AUTH_MARKER_RE = _re.compile(
    r'custom\s+model\s+authentication\s+failed'
    r'|authentication\s+required\.?\s*log\s+in\s+with\s+qodercli\s+login'
    r'|auth_payload_required\s*:\s*daemon\s+has\s+no\s+credentials'
    r'|login\s+expired'
    r'|login\s+is\s+no\s+longer\s+valid'
    r'|you\s+have\s+been\s+signed\s+out',
    _re.IGNORECASE)


def _auth_marker_text(text) -> bool:
    return isinstance(text, str) and bool(_AUTH_MARKER_RE.search(text.strip()))


def explicit_authentication_failure(errors, errors_info) -> bool:
    """仅认结构化失败错误载体里明确的认证失败文案（如 Qoder 的
    "Custom model authentication failed. Please check if your API Key is
    correctly configured and valid."）。只按已有载体形状取文本：条目字符串、
    dict 的 message 字段、以及 dict 下嵌套 error.errors/message 的一层 message；
    不递归扫描任意键。凭据不可用、且不凭 401/403/429 数字、取消退出码
    (4294967295) 或 quota 字样推断认证失败。"""
    def hit(container):
        if not isinstance(container, list):
            return False
        for item in container:
            if isinstance(item, str):
                if _auth_marker_text(item):
                    return True
            elif isinstance(item, dict):
                if _auth_marker_text(item.get('message')):
                    return True
                nested = item.get('error')
                if isinstance(nested, dict):
                    if _auth_marker_text(nested.get('message')):
                        return True
                    inner = nested.get('errors')
                    if (isinstance(inner, dict)
                            and _auth_marker_text(inner.get('message'))):
                        return True
        return False
    return hit(errors_info) or hit(errors)


def extract_reset_hint(errors, errors_info):
    """从错误/拒绝结构文本里原样提取“将在 … 重置”窗口；无则 None，不臆造。"""
    pool = []
    for container in (errors, errors_info):
        if isinstance(container, list):
            for item in container:
                if isinstance(item, str):
                    pool.append(item)
                elif isinstance(item, dict):
                    for key in ('details', 'message', 'reason'):
                        val = item.get(key)
                        if isinstance(val, str):
                            pool.append(val)
    for text in pool:
        match = _RESET_HINT_RE.search(text)
        if match:
            return match.group(0)
    return None


def _event_payload(line) -> dict:
    payload = line.get('payload')
    return payload if isinstance(payload, dict) else {}


def permission_client_missing_from_events(events_lines) -> list:
    """从 ZCode 原始 events.jsonl 提取“缺少 Bash 权限客户端”的证据行，即使 summary
    permission_denials=0。识别真实结构：
    - type=permission_resolved, payload.decision=deny, payload.reason 含 marker；
    - type=tool_call_result/tool_result 且 isError/error/result（或顶层 is_error/content）
      显示该 marker。
    只检查权限/工具失败结构；绝不扫描 model_request 携带的历史消息/prompt/report 正文，
    以免把正常文本里的“缺 client”“429”误报。"""
    hits = []
    for line in events_lines:
        if not isinstance(line, dict):
            continue
        etype = line.get('type')
        if etype == 'model_request' or etype is None:
            continue  # 不扫描正常请求/历史文本
        payload = _event_payload(line)
        reason = payload.get('reason')
        if (etype == 'permission_resolved' and payload.get('decision') == 'deny'
                and isinstance(reason, str)
                and any(m in reason for m in CLIENT_MISSING_MARKERS)):
            hits.append(line)
            continue
        if etype in ('tool_call_result', 'tool_result', 'tool_error'):
            texts = []
            if payload.get('isError') or line.get('is_error'):
                for candidate in (payload.get('error'), payload.get('result'),
                                  line.get('content')):
                    if isinstance(candidate, str):
                        texts.append(candidate)
                    elif isinstance(candidate, dict):
                        texts.append(json.dumps(candidate, ensure_ascii=False))
            joined = ' '.join(texts)
            if any(m in joined for m in CLIENT_MISSING_MARKERS):
                hits.append(line)
    return hits


def permission_rule_denied_from_events(events_lines) -> list:
    """从同一批原始事件里提取“权限规则拒绝”（decision=deny 但原因不是缺客户端），
    与缺客户端分类分开；ZCode 规则拒绝也要提取。不扫描 model_request 正文。"""
    hits = []
    for line in events_lines:
        if not isinstance(line, dict):
            continue
        etype = line.get('type')
        if etype == 'model_request' or etype is None:
            continue
        payload = _event_payload(line)
        if (etype == 'permission_resolved' and payload.get('decision') == 'deny'):
            reason = payload.get('reason') or ''
            if not any(m in reason for m in CLIENT_MISSING_MARKERS):
                hits.append(line)
    return hits


def diagnose(facts) -> dict:
    """把调用方从错误/拒绝/工具失败结构中提炼的布尔标记映射为 failure_types。
    绝不扫描正常 prompt/report 文本；不推断平台/渠道/账号来源；账单未知。"""
    types = []
    if facts.get('quota_429'):
        types.append('quota_429')
    if facts.get('permission_rule_denied'):
        types.append('permission_rule_denied')
    if facts.get('permission_client_missing'):
        types.append('permission_client_missing')
    if facts.get('protocol_parse_failure'):
        types.append('protocol_parse_failure')
    if facts.get('model_execution_failure'):
        types.append('model_execution_failure')
    # 只有调用方从真实结构化失败错误载体（如 result_errors/result_errors_info）中
    # 识别到明确认证失败文案后传入的布尔标记；本函数不扫描 prompt/report 文本，
    # 也不凭 401/403/429 数字或取消退出码推断认证失败。
    if facts.get('authentication_failure'):
        types.append('authentication_failure')
    # PROMO-VERIFY-A1 2026-11-09：工具通道禁用空转可出现在 protocol_success=true 的终态
    # （假成功），与既有失败终态分型并存；标记由调用方从结构化事实传入。
    if facts.get('tools_channel_disabled'):
        types.append('tools_channel_disabled')
    # 两个业务证据分类：只接受调用方从结构化执行证据门禁结果（如
    # zcode_execution_evidence 的 status）传入的布尔标记，不从提示/报告文本推断。
    if facts.get('no_required_execution'):
        types.append('no_required_execution')
    if facts.get('execution_claim_mismatch'):
        types.append('execution_claim_mismatch')
    test_exit = facts.get('test_exit_code')
    if isinstance(test_exit, int) and test_exit != 0:
        types.append('test_failure')
    return {'failure_types': types,
            'reset_hint': facts.get('reset_hint'),
            'evidence': facts.get('evidence') or {},
            'billing_basis': 'unknown; raw usage preserved, cost 0/placeholder is not '
                             'evidence of free, cache tokens not re-added',
            'source_attribution': 'platform/channel/account source unknown; not inferred',
            'note': 'report-body format failure is NOT counted as code failure; '
                    'normal prompt/report 429 text is never scanned'}


# ---------------------------------------------------------------- run-test 已登记执行器
def compute_fingerprint(argv, cwd, input_files, env) -> str:
    files = {}
    for path in input_files:
        norm = os.path.normpath(str(path))
        files[norm] = _sha256_bytes(Path(path).read_bytes())
    payload = {'argv': [str(a) for a in argv], 'cwd': _norm_dir(cwd),
               'files': files, 'env': dict(sorted((env or {}).items()))}
    canon = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return _sha256_bytes(canon.encode('utf-8'))


def _within(root, target) -> bool:
    root_n = os.path.normcase(os.path.abspath(str(root)))
    target_n = os.path.normcase(os.path.abspath(str(target)))
    return target_n == root_n or target_n.startswith(root_n + os.sep)


def _real_within(root, target) -> bool:
    """用 realpath 解析 symlink/junction 后再判是否在工作区内，防止软链/目录联接越界。"""
    root_n = os.path.normcase(os.path.realpath(str(root)))
    target_n = os.path.normcase(os.path.realpath(str(target)))
    return target_n == root_n or target_n.startswith(root_n + os.sep)


def run_registered_test(registry_path, name, workspace, evidence_root) -> dict:
    """只跑注册表里登记的 argv/cwd/inputs；日志固定写到 workspace/handoff 下；
    证据写 evidence_root/<name>/<fingerprint>/，绝不覆盖旧证据。reuse 条件：相同
    fingerprint + 上次退出 0 + 两份日志都存在且 SHA 回读一致 + argv/cwd/输入哈希等
    元数据吻合。任何越界、空输入、损坏/缺失证据在真正运行前拒绝或不 reuse。"""
    ws_root = os.path.realpath(str(workspace))
    registry = json.loads(Path(registry_path).read_text(encoding='utf-8'))
    runs = registry.get('runs') if isinstance(registry, dict) else None
    if not isinstance(runs, dict) or name not in runs:
        raise ValueError(f'registered test {name!r} not found; only registered argv runs')
    spec = runs[name]
    argv = spec.get('argv')
    if not isinstance(argv, list) \
            or not argv or not all(isinstance(x, str) for x in argv):
        raise ValueError('registered argv must be a non-empty list[str] (no shell)')
    if spec.get('shell') is True:
        raise ValueError('shell=True is refused for registered tests')
    cwd = os.path.realpath(str(spec.get('cwd', ws_root)))
    if not _real_within(ws_root, cwd):
        raise ValueError(f'cwd escapes workspace: {cwd}')
    # 注册 spec 必须声明完整 code/test/fixture 输入（不得空），且都解析在工作区内。
    inputs = spec.get('inputs')
    if not isinstance(inputs, list) or not inputs:
        raise ValueError('registered spec must declare a non-empty inputs list '
                         '(code/test/fixture files) bound into the fingerprint')
    for path in inputs:
        if not _real_within(ws_root, path):
            raise ValueError(f'input escapes workspace: {path}')
        if not Path(path).is_file():
            raise ValueError(f'input file missing: {path}')
    # evidence_root 必须落在真实解析后的工作区内（含 symlink/junction 不能绕）。
    ev_root = os.path.realpath(str(evidence_root))
    if not _real_within(ws_root, ev_root):
        raise ValueError(f'evidence_root escapes workspace: {ev_root}')
    env = spec.get('env') or {}
    if not isinstance(env, dict):
        raise ValueError('registered env must be an object')
    run_env = os.environ.copy()
    run_env.update({str(k): str(v) for k, v in env.items()})
    log_dir = Path(ws_root) / 'handoff' / 'logs' / name
    if not _real_within(ws_root, log_dir):
        raise ValueError(f'log dir escapes workspace: {log_dir}')
    # 继承 env 只保存 hash（不泄明文凭据），并绑定运行环境必要版本口径。
    env_canon = json.dumps(dict(sorted(run_env.items())), sort_keys=True,
                           ensure_ascii=False, separators=(',', ':'))
    env_sha = _sha256_bytes(env_canon.encode('utf-8'))
    runtime_version = '%d.%d.%d' % sys.version_info[:3]

    fingerprint = compute_fingerprint(argv, cwd, inputs,
                                      {'env_sha256': env_sha, 'runtime_version': runtime_version})
    fp_dir = Path(ev_root) / name / fingerprint
    if not _real_within(ev_root, fp_dir):
        raise ValueError('test evidence path escapes evidence_root')
    input_hashes = {os.path.normcase(os.path.realpath(str(p))):
                    _sha256_bytes(Path(p).read_bytes()) for p in inputs}
    # reuse：既有 run 子目录里，证据 JSON 可解析、退出 0、两份日志都存在且 SHA 一致、
    # 且 argv/cwd/输入哈希/环境指纹等元数据与本次一致才 reuse；损坏/缺失都新起 attempt。
    for run_dir in sorted(fp_dir.glob('run-*')) if fp_dir.is_dir() else []:
        prior = run_dir / 'evidence.json'
        stdout_p = run_dir / 'stdout.log'
        stderr_p = run_dir / 'stderr.log'
        if not (prior.is_file() and stdout_p.is_file() and stderr_p.is_file()):
            continue
        try:
            prev = json.loads(prior.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            continue
        meta_ok = (prev.get('fingerprint') == fingerprint
                   and prev.get('argv') == argv
                   and os.path.normcase(os.path.realpath(str(prev.get('cwd')))) == os.path.normcase(cwd)
                   and prev.get('inputs') == input_hashes
                   and prev.get('env_sha256') == env_sha
                   and prev.get('runtime_version') == runtime_version)
        if (meta_ok and prev.get('exit_code') == 0 and prev.get('inputs_unchanged') is True
                and _sha256_bytes(stdout_p.read_bytes()) == prev.get('stdout_sha256')
                and _sha256_bytes(stderr_p.read_bytes()) == prev.get('stderr_sha256')):
            return {'reused': True, 'fingerprint': fingerprint, 'name': name,
                    'exit_code': prev['exit_code'], 'evidence': str(prior),
                    'failure_types': prev.get('failure_types', []),
                    'stdout': stdout_p.read_text(encoding='utf-8'),
                    'stderr': stderr_p.read_text(encoding='utf-8')}

    # 无可 reuse 证据：新建 run 子目录（带序号，绝不覆盖旧证据），日志固定 workspace/handoff。
    log_dir.mkdir(parents=True, exist_ok=True)
    fp_dir.mkdir(parents=True, exist_ok=True)
    seq = len(list(fp_dir.glob('run-*')))
    run_dir = fp_dir / f'run-{seq:06d}-{fingerprint[:8]}'
    if run_dir.exists():
        raise ValueError(f'evidence run dir already exists (refusing to overwrite): '
                         f'{run_dir}')
    run_dir.mkdir(parents=True, exist_ok=False)
    child = subprocess.Popen(argv, cwd=cwd, env=run_env, shell=False,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = child.communicate()
    stdout_text = out.decode('utf-8', 'replace')
    stderr_text = err.decode('utf-8', 'replace')
    (run_dir / 'stdout.log').write_bytes(out)
    (run_dir / 'stderr.log').write_bytes(err)
    (log_dir / f'{run_dir.name}.stdout.log').write_bytes(out)
    (log_dir / f'{run_dir.name}.stderr.log').write_bytes(err)
    diag = diagnose({'test_exit_code': child.returncode})
    inputs_unchanged = all(Path(p).is_file() and _sha256_bytes(Path(p).read_bytes()) == h
                           for p, h in input_hashes.items())
    evidence = {'name': name, 'fingerprint': fingerprint, 'argv': argv, 'cwd': cwd,
                'inputs': input_hashes, 'inputs_unchanged': inputs_unchanged,
                'env_keys': sorted(env.keys()), 'env_sha256': env_sha,
                'runtime_version': runtime_version, 'exit_code': child.returncode,
                'stdout_sha256': _sha256_bytes(out), 'stderr_sha256': _sha256_bytes(err),
                'failure_types': diag['failure_types'], 'ran_at': _now(), 'shell': False}
    (run_dir / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False,
                                                       indent=2), encoding='utf-8')
    return {'reused': False, 'fingerprint': fingerprint, 'name': name,
            'exit_code': child.returncode, 'evidence': str(run_dir / 'evidence.json'),
            'failure_types': diag['failure_types'],
            'stdout': stdout_text, 'stderr': stderr_text}


def build_argparser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description='brain-worker task-level control plane')
    sub = ap.add_subparsers(dest='command', required=True)
    pp = sub.add_parser('preflight', help='plan vs actual exact-set preflight (exit 2 on reject)')
    pp.add_argument('--plan', required=True)
    pp.add_argument('--actual', required=True,
                    help='JSON file describing the actual chosen entry (grants/argv/etc.)')
    pp.add_argument('--active-tasks', dest='active_tasks', default=None)
    pp.add_argument('--max-concurrency', dest='max_concurrency', type=int, default=None)
    rt = sub.add_parser('run-test', help='run a registered test via exact argv')
    rt.add_argument('--registry', required=True)
    rt.add_argument('--name', required=True)
    rt.add_argument('--workspace', required=True)
    rt.add_argument('--evidence-root', dest='evidence_root', required=True)
    return ap


def main(argv=None) -> int:
    ap = build_argparser()
    args = ap.parse_args(argv)
    if args.command == 'preflight':
        actual = json.loads(Path(args.actual).read_text(encoding='utf-8'))
        active_tasks = None
        if args.active_tasks:
            active_tasks = json.loads(Path(args.active_tasks).read_text(encoding='utf-8'))
        try:
            plan = load_plan(args.plan)
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
            print(json.dumps({'ok': False, 'reasons': [str(exc)], 'sent': False,
                              'exit_code': 2}, ensure_ascii=False))
            return 2
        result = preflight(plan, actual, active_tasks=active_tasks,
                           max_concurrency=args.max_concurrency)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['ok'] else 2
    if args.command == 'run-test':
        try:
            outcome = run_registered_test(args.registry, args.name, args.workspace,
                                          args.evidence_root)
        except (ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
            print(json.dumps({'ran': False, 'refused': True, 'reason': str(exc),
                              'exit_code': 2}, ensure_ascii=False))
            return 2
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
        return outcome['exit_code']
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
