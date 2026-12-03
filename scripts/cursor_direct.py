"""cursor_direct — Cursor CLI 正式直连入口（BW-CURSOR-CLI-20261203）。

只服务 **cursor:auto**（`cursor-agent --model auto`）。其它 model 在任何副作用之前拒绝；
绝不自动付费回退、绝不跨模型重派。

设计边界（严格对齐本轮用户任务，不新增服务/库/表/后台重试/余额查询）：
- 容量：复用 `dispatch_pool.consume_for_entry`（executor='cursor'）→ `mark_running` →
  `bind_child`（真实 PID + 创建身份）→ 已知终态 `finish`。bind 未明确成功绝不写 stdin、
  不假释放；未知进程保留 unknown；已确认退出（含异常退出）也释放本 attempt 自己的槽。
- 传输：`shell=False`，每 run 只调用一次 CLI；argv 为
  `cursor-agent -p --force --trust --model auto --output-format stream-json`，完整九节契约 +
  任务原文经 **stdin** 发送（不裁剪）。stdout/stderr/events/request/process/response/summary
  全部落盘留证。
- 权限：用户明确指令使用 `--force`（等价 `-f/--yolo`，全工具）并 `--trust` 当前工作区，
  与仓库内 Claude `bypassPermissions` 口径一致。这是整工具开关，不是逐文件沙箱。
- 凭据：沿用本机既有 Cursor 登录（`~/.cursor` 等），入口绝不复制、不注入、不输出任何
  凭据；凭据绝不进 argv/request/异常/证据。
- stream-json：逐行 type=system/user/assistant/tool_call/result/thinking/retry/connection。
  协议成功要求：进程 exit 0、末尾出现 `result` 事件且 `is_error=false`、无 JSON 解析错误。
  `tool_call.subtype=started` 不是完成；只有 `completed` 才算回执。工具 error / 权限拒绝
  与顶层协议错误分开记录；正常 read 正文里的 429/ECONNRESET 不误报。
  最终 `result.result` 才是原始报告载体；缺失时回退到最后一个 assistant 文本，绝不删前言
  制造绑定。失败绝不生成假九节报告。CLI exit 0 不证明任务成功。
- 工程成功需要真实成功工具回执（execution_evidence_ok）；`business_verified` 恒 false，
  `report_bound` 独立；没有后端身份回执时只写 requested_model，不冒充已验证身份/账单。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import dispatch_pool as dp  # noqa: E402
import execution_control as ec  # noqa: E402
import install_desktop_skill as ids  # noqa: E402
import prompt_contract as pc  # noqa: E402
import qoder_direct as qd  # noqa: E402

RUNTIME = dp.CURSOR_RUNTIME
MODELS = (dp.CURSOR_MODEL,)
DEFAULT_MODEL = MODELS[0]
POOL_KEY = dp.CURSOR_POOL_KEY
DEFAULT_CONFIG = _SCRIPTS_DIR / 'cursor-entry.json'
EXAMPLE_CONFIG = _SCRIPTS_DIR / 'cursor-entry.json.example'

DEFAULT_TIMEOUT_SECONDS = 1800
DEFAULT_NO_PROGRESS_TIMEOUT_SECONDS = 300
POST_KILL_GRACE_SECONDS = 60

# 只扫描**结构化错误字段**（错误结果、工具 error），绝不扫描正常 prompt/report/工具
# output 正文；因此正常 Read 内容里的 429/ECONNRESET 不会误报。
_PERMISSION_RE = re.compile(r'permission|denied|not\s+allowed|forbidden|rejected', re.I)
_AUTH_RE = re.compile(r'\b(?:401|403)\b|unauthori[sz]ed|authentication|api[\s_-]*key|'
                      r'credential|login\s+required|invalid\s+token', re.I)
_QUOTA_RE = re.compile(r'\b429\b|quota|rate[\s_-]*limit|usage[\s_-]*limit|'
                       r'credit|insufficient[\s_-]*balance', re.I)
_TRANSPORT_RE = re.compile(r'econnreset|econnrefused|etimedout|eai_again|socket|'
                           r'network|unreachable|dns|tls|ssl', re.I)

_PERMISSION_RESULT_CASES = frozenset({
    'permissiondenied', 'writepermissiondenied', 'rejected', 'denied',
})


class NoProgressExpired(Exception):
    """Cursor 子进程仍存活，但连续一段时间没有任何有效 JSON 事件。"""


def _json_progress_count(raw) -> int:
    """只计数可解析且带 type 的 JSONL 事件；普通噪声/半行不冒充进展。"""
    if not raw:
        return 0
    if isinstance(raw, str):
        raw = raw.encode('utf-8', errors='replace')
    count = 0
    for line in raw.split(b'\n')[:-1]:
        try:
            event = json.loads(line.decode('utf-8', errors='replace'))
        except (ValueError, AttributeError):
            continue
        if isinstance(event, dict) and isinstance(event.get('type'), str):
            count += 1
    return count


def _communicate_with_no_progress_watch(proc, payload, total_seconds, idle_seconds,
                                        monotonic=time.monotonic, *,
                                        stdout_path=None):
    """用短等待片段观察 stdout JSONL；总墙钟和无进展墙钟彼此独立。"""
    started = monotonic()
    last_progress = started
    observed = 0
    first = True
    while True:
        current = monotonic()
        total_left = total_seconds - (current - started)
        idle_left = (idle_seconds - (current - last_progress)
                     if idle_seconds else float('inf'))
        if total_left <= 0:
            raise subprocess.TimeoutExpired(getattr(proc, 'args', 'cursor-agent'),
                                            total_seconds)
        if idle_left <= 0:
            raise NoProgressExpired()
        wait_for = max(0.05, min(1.0, total_left, idle_left))
        try:
            return proc.communicate(input=payload if first else None, timeout=wait_for)
        except subprocess.TimeoutExpired as exc:
            first = False
            partial = stdout_path.read_bytes() if stdout_path is not None else (exc.output or b'')
            progress = _json_progress_count(partial)
            if progress > observed:
                observed = progress
                last_progress = monotonic()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def installed_engine_entry_config() -> Path:
    """本用户已安装 brain-worker 引擎下的 cursor-entry.json 缺省路径（只用于缺省配置
    缺失时的发现回退；由 Path.home() 推导，绝不硬编码用户名/本机路径）。"""
    return ids._default_engine_root() / 'scripts' / 'cursor-entry.json'


def _read_entry_config(candidate: Path) -> dict:
    try:
        cfg = json.loads(candidate.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'invalid entry config {candidate}: {exc}') from exc
    if not isinstance(cfg, dict):
        raise ValueError('entry config must be a JSON object')
    return cfg


def load_entry_config(path=None) -> dict:
    """加载入口配置（可选，fail-closed）。显式 --config 最高优先且绝不回退；未显式指定时
    仓库相邻 `scripts/cursor-entry.json` 优先，其次已安装引擎同名配置，都没有 → 空配置
    （executable 走 CURSOR_EXE/PATH 发现）。"""
    if path is not None:
        candidate = Path(path)
        if not candidate.is_file():
            raise ValueError(f'entry config not found: {candidate}')
        return _read_entry_config(candidate)
    if DEFAULT_CONFIG.is_file():
        return _read_entry_config(DEFAULT_CONFIG)
    engine_cfg = installed_engine_entry_config()
    if engine_cfg.is_file():
        return _read_entry_config(engine_cfg)
    return {}


def resolve_executable(cfg=None, environ=None) -> str:
    """解析 Cursor CLI 可执行文件：配置 executable/exe → 环境变量 CURSOR_EXE →
    PATH 中的 cursor-agent。缺失即抛错，0 副作用。"""
    cfg = cfg or {}
    env = os.environ if environ is None else environ
    raw = cfg.get('executable') or cfg.get('exe') or env.get('CURSOR_EXE') or 'cursor-agent'
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('config executable must be a non-empty string')
    raw = raw.strip()
    p = Path(raw)
    if p.is_absolute():
        if not p.is_file():
            raise ValueError(f'Cursor CLI executable not found: {p}')
        return str(p)
    found = shutil.which(raw, path=env.get('PATH'))
    if not found:
        raise ValueError(f'Cursor CLI executable {raw!r} not found on PATH; configure '
                         '"executable" with an absolute path or install cursor-agent')
    return found


def build_argv(executable: str, model: str) -> list[str]:
    """正式 CLI 参数。任务正文不进 argv，经 stdin 发送。模型钉死 auto。"""
    if str(model) not in MODELS:
        raise ValueError(f'unsupported Cursor model {model!r}; only {list(MODELS)!r}')
    return [str(executable), '-p', '--force', '--trust', '--model', str(model),
            '--output-format', 'stream-json']


def build_subprocess_env(environ=None, *, workspace=None) -> dict:
    """宿主 environ 副本；固定 PWD 到工作区。**不重定向 HOME/~/.cursor**——入口沿用
    用户既有登录，绝不复制或输出凭据；也不注入任何 API key。"""
    env = dict(os.environ if environ is None else environ)
    env.pop('OLDPWD', None)
    if workspace is not None:
        env['PWD'] = str(workspace)
    else:
        env.pop('PWD', None)
    return env


def _tool_case_name(tool_call) -> str:
    tool = tool_call.get('tool') if isinstance(tool_call, dict) else None
    if isinstance(tool, dict):
        case = tool.get('case')
        if isinstance(case, str) and case:
            return case[:-8] if case.endswith('ToolCall') else case
    return ''


def _tool_value(tool_call) -> dict:
    tool = tool_call.get('tool') if isinstance(tool_call, dict) else None
    if isinstance(tool, dict):
        value = tool.get('value')
        if isinstance(value, dict):
            return value
    return {}


def _tool_result_case(tool_call) -> tuple[str, str]:
    """返回 (result_case, error_text)。result_case 为 success/error/rejected/.../''。"""
    value = _tool_value(tool_call)
    result = value.get('result')
    if not isinstance(result, dict):
        return '', ''
    # 兼容两种嵌套：{result:{case,value}}（当前 bundle）与 {case,value}（防御形态）。
    case = result.get('result') if isinstance(result.get('result'), dict) else result
    name = case.get('case')
    inner = case.get('value')
    if isinstance(inner, dict):
        error = inner.get('error') or inner.get('reason') or ''
    else:
        error = inner if isinstance(inner, str) else ''
    return (name if isinstance(name, str) else ''), (
        error if isinstance(error, str) else _error_field_text(error))


def _error_field_text(value) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _assistant_text(event) -> str:
    message = event.get('message')
    if not isinstance(message, dict):
        return ''
    content = message.get('content')
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ''
    parts = []
    for item in content:
        if isinstance(item, dict) and item.get('type') == 'text':
            text = item.get('text')
            if isinstance(text, str):
                parts.append(text)
    return ''.join(parts)


def parse_events(stdout_bytes: bytes) -> dict:
    """解析 Cursor CLI stream-json 逐行事件。

    协议成功：进程退出 0（由调用方并入）、出现末尾 result 事件且 is_error=false、
    无顶层 JSON 解析错误。工具 error/权限拒绝单独记录，不冒充顶层协议错误；正常
    read 正文不做任何关键词扫描。最终 result.result 是报告载体；缺失时回退到最后
    一个 assistant 文本。
    """
    text = (stdout_bytes or b'').decode('utf-8', errors='replace')
    events, parse_errors = [], []
    event_types = {}
    session_ids, observed_models = [], []
    assistant_parts = []
    tool_calls = []
    top_errors = []
    result_event = None
    usage_parts = []

    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as exc:
            parse_errors.append(f'line {lineno}: invalid JSON ({exc})')
            continue
        if not isinstance(event, dict):
            parse_errors.append(f'line {lineno}: event is not a JSON object')
            continue
        events.append(event)
        etype = event.get('type')
        etype_key = str(etype)
        event_types[etype_key] = event_types.get(etype_key, 0) + 1
        sid = event.get('session_id') or event.get('sessionId')
        if isinstance(sid, str) and sid.strip():
            session_ids.append(sid)
        model = event.get('model')
        if isinstance(model, str) and model.strip():
            observed_models.append(model)

        if etype == 'assistant':
            part = _assistant_text(event)
            if part:
                assistant_parts.append(part)
        elif etype == 'tool_call':
            tool_call = event.get('tool_call') or {}
            name = _tool_case_name(tool_call)
            value = _tool_value(tool_call)
            args = value.get('args') if isinstance(value.get('args'), dict) else {}
            call_id = event.get('call_id')
            subtype = event.get('subtype')
            result_case, err_text = _tool_result_case(tool_call)
            lowered = result_case.lower()
            if subtype == 'completed':
                is_error = lowered != 'success' or not call_id or not name
                tool_calls.append({
                    'call_id': call_id, 'tool': name,
                    'status': 'completed' if not is_error else 'error',
                    'result_case': result_case or None,
                    'error': err_text or None,
                    'error_class': ('permission'
                                    if lowered in _PERMISSION_RESULT_CASES
                                    or _PERMISSION_RE.search(err_text or '') else
                                    ('error' if is_error else None)),
                    'file_path': args.get('path') or args.get('file_path'),
                    'command': args.get('command'),
                    'completed': not is_error,
                    'missing_receipt': not bool(result_case and call_id and name),
                })
            elif subtype == 'started':
                tool_calls.append({
                    'call_id': call_id, 'tool': name, 'status': 'started',
                    'result_case': None, 'error': None, 'error_class': None,
                    'file_path': args.get('path') or args.get('file_path'),
                    'command': args.get('command'),
                    'completed': False, 'missing_receipt': True,
                })
        elif etype == 'result':
            result_event = event
            usage = event.get('usage')
            if isinstance(usage, dict):
                usage_parts.append(usage)
            if event.get('is_error'):
                top_errors.append(event)
        elif etype in ('error',):
            top_errors.append(event)

    completed = [c for c in tool_calls if c.get('completed')]
    failed = [c for c in tool_calls if c.get('error') is not None
              or c.get('status') == 'error']
    # started 与 completed 按 call_id 配对：只有始终没有 completed/error 回执的
    # started 才是真缺失回执（正常工具一定有 started→completed 两条事件）。
    finished_ids = {c['call_id'] for c in tool_calls
                    if c['status'] != 'started' and not c['missing_receipt']}
    missing = [c for c in tool_calls
               if c['missing_receipt']
               and (c['status'] != 'started' or c['call_id'] not in finished_ids)]
    permission_denials = [c for c in tool_calls if c.get('error_class') == 'permission']
    write_receipts = [c for c in completed
                      if str(c.get('tool') or '').lower() in ('edit', 'write')]
    read_receipts = [c for c in completed
                     if str(c.get('tool') or '').lower() in ('read',)]
    successful_ids = [c.get('call_id') for c in completed
                      if c.get('call_id') is not None]
    result_ok = bool(result_event is not None and result_event is events[-1]
                     and result_event.get('is_error') is False)
    protocol_success = bool(result_ok and not top_errors and not parse_errors)
    result_text = (result_event or {}).get('result')
    if isinstance(result_text, str) and result_text:
        final_text = result_text
        intermediate_texts = assistant_parts
    else:
        final_text = assistant_parts[-1] if assistant_parts else ''
        intermediate_texts = assistant_parts[:-1]
    session_id = session_ids[0] if session_ids else None
    execution_evidence_ok = bool(completed) and not failed and not permission_denials \
        and not missing

    structured_texts = []
    for ev in top_errors:
        for key in ('error', 'message', 'result', 'detail'):
            if key in ev:
                structured_texts.append(_error_field_text(ev[key]))
    for c in failed:
        if c.get('error'):
            structured_texts.append(c['error'])
    joined = '\n'.join(structured_texts)
    classification = {
        'permission': bool(permission_denials)
        or bool(_PERMISSION_RE.search(joined)),
        'auth': bool(_AUTH_RE.search(joined)),
        'quota': bool(_QUOTA_RE.search(joined)),
        'transport': bool(_TRANSPORT_RE.search(joined)),
        'protocol_parse_failure': bool(parse_errors),
        'structured_error_events': len(top_errors),
    }
    classification['model_execution_failure'] = bool(
        not protocol_success and not any(classification[k] for k in
                                         ('permission', 'auth', 'quota', 'transport',
                                          'protocol_parse_failure')))

    return {
        'events': events,
        'event_types': event_types,
        'parse_errors': parse_errors,
        'result_event': result_event,
        'result_subtype': (result_event or {}).get('subtype'),
        'protocol_success': bool(protocol_success),
        'top_level_errors': top_errors,
        'tool_calls': tool_calls,
        'successful_tool_receipts': successful_ids,
        'write_receipts': write_receipts,
        'read_receipts': read_receipts,
        'failed_tool_receipts': failed,
        'missing_tool_receipts': missing,
        'permission_denials': permission_denials,
        'execution_evidence_ok': execution_evidence_ok,
        'execution_evidence_scope': ('tool receipts only; not business acceptance and '
                                     'not independent file-system truth'),
        'response_text': final_text,
        'intermediate_text_parts': intermediate_texts,
        'text_part_count': len(intermediate_texts) + bool(final_text),
        'session_id': session_id,
        'observed_models': sorted(set(observed_models)),
        'usage_parts': usage_parts,
        'failure_classification': classification,
    }


def _build_actual(*, task_id, stage, model, workspace, prompt_sha256, argv):
    """execution_control 预检实际值：--force 是整工具开关（非逐文件沙箱），如实反映。"""
    allowed = ['Bash', 'Edit', 'Write', 'Read', 'Grep', 'Glob', 'Delete', 'MCP']
    grants = ec.grants_from_rules(allowed_rules=allowed, add_dirs=[],
                                  disallowed_rules=[], tools_items=allowed)
    return {'task_id': task_id, 'stage': stage, 'runtime': RUNTIME,
            'model': model, 'workspace': str(workspace), 'cwd': str(workspace),
            'prompt_sha256': prompt_sha256, 'argv': list(argv), 'shell': False,
            'grants': grants}


def _write_json(path: Path, obj) -> None:
    path.write_bytes(json.dumps(obj, ensure_ascii=False, indent=2).encode('utf-8'))


def run(cfg, *, workspace, prompt_file, out_dir, stage, task_id, model,
        prompt_sha256=None, claim_token=None, now=None, popen_factory=subprocess.Popen,
        environ=None, dispatch_store=None, child_prober=None, bind_child_pid=True,
        plan=None, active_tasks=None, timeout_seconds=None,
        no_progress_timeout_seconds=None, clock_injected=None) -> dict:
    """正式 Cursor 传输。任何前置/预检失败零 Popen；每个 run 只调用一次 CLI。"""
    if clock_injected is None:
        clock_injected = now is not None
    now = now or dp.utcnow()
    timeout_seconds = (DEFAULT_TIMEOUT_SECONDS if timeout_seconds is None
                       else int(timeout_seconds))
    no_progress_timeout_seconds = (
        DEFAULT_NO_PROGRESS_TIMEOUT_SECONDS if no_progress_timeout_seconds is None
        else int(no_progress_timeout_seconds))

    # (0) 精确模型硬门 + 有界超时：任何副作用之前拒绝。
    if str(model) not in MODELS:
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'reason': 'cli_model_rejected',
                'reasons': [f'--model must be one of {list(MODELS)!r}; no paid fallback '
                            f'or other Cursor model is accepted, got {model!r}']}
    if timeout_seconds <= 0:
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'reason': 'timeout_out_of_bounds',
                'reasons': ['timeout_seconds must be positive; a bounded wall clock is '
                            'mandatory for a Cursor real-slot writer']}
    if no_progress_timeout_seconds < 0:
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'reason': 'no_progress_timeout_out_of_bounds',
                'reasons': ['no_progress_timeout_seconds must be zero (disabled) or '
                            'positive']}

    # (1) outdir 必须不存在；绝不覆写旧证据。
    out = Path(out_dir)
    if out.exists():
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'reason': 'output_dir_exists',
                'reasons': [f'output dir {str(out)!r} already exists; refusing to '
                            'overwrite prior evidence']}

    # (2) 提示词/argv/可执行文件/配置：全部在认领与 Popen 之前。
    try:
        workspace = Path(workspace).resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace must be a directory')
        prompt_bytes = Path(prompt_file).read_bytes()
        actual_prompt_sha = _sha(prompt_bytes)
        if prompt_sha256 and str(prompt_sha256).lower() != actual_prompt_sha:
            raise ValueError(f'prompt sha256 recheck failed: file hashes '
                             f'{actual_prompt_sha} but caller asserted {prompt_sha256!r}')
        task_text = prompt_bytes.decode('utf-8')
        executable = resolve_executable(cfg, environ)
        argv = build_argv(executable, str(model))
        contract_text = pc.build_contract(stage, str(workspace), runtime=RUNTIME,
                                          model=str(model))
        sent_payload = pc.compose_task_payload(contract_text, task_text).encode('utf-8')
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'reason': 'precheck_failed', 'error_class': type(exc).__name__,
                'reasons': [f'prompt/config/argv precheck failed before any claim: '
                            f'{exc!r}']}

    # (3) dispatch plan 精确预检（认领之前，0 Popen）。
    if plan is not None:
        try:
            actual = _build_actual(task_id=task_id, stage=stage, model=str(model),
                                   workspace=workspace,
                                   prompt_sha256=actual_prompt_sha, argv=argv)
            pf = ec.preflight(plan, actual, active_tasks=active_tasks)
        except Exception as exc:  # noqa: BLE001
            return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                    'reason': 'dispatch_plan_invalid', 'error_class': type(exc).__name__,
                    'reasons': [f'dispatch plan validation failed: {exc!r}']}
        if not pf.get('ok'):
            return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                    'reason': 'dispatch_plan_rejected', 'preflight': pf,
                    'reasons': pf.get('reasons') or []}

    # (4) 原子容量认领（executor='cursor'）。
    gate = dp.consume_for_entry(
        dispatch_store, task_id=task_id, runtime=RUNTIME, model=str(model),
        workspace=str(workspace), prompt_sha256=actual_prompt_sha, stage=stage,
        claim_token=claim_token, now=now, executor=RUNTIME, wrapper_pid=os.getpid())
    if not gate.get('allowed'):
        return {'dispatch_failed': True, 'sent': False, 'dispatched': False,
                'gate': gate}
    claim = gate['token']
    pool_key = dp.pool_key(RUNTIME, str(model))

    started = False
    child_verified = False
    child_done = False
    timed_out = False
    stalled_no_progress = False
    proc = None
    stdout_bytes = b''
    stderr_bytes = b''
    exit_code = None
    started_at_utc = now
    finished_at_utc = now
    child_env = {}
    stdout_path = None
    try:
        out.mkdir(parents=True, exist_ok=False)
        child_env = build_subprocess_env(environ, workspace=workspace)
        started_at_utc = now if clock_injected else _now_utc()
        stdout_path = out / 'stdout.jsonl' if popen_factory is subprocess.Popen else None
        if stdout_path is not None:
            with stdout_path.open('wb') as stdout:
                proc = popen_factory(argv, cwd=str(workspace), stdin=subprocess.PIPE,
                                     stdout=stdout, stderr=subprocess.PIPE, env=child_env,
                                     start_new_session=os.name == 'posix')
        else:
            proc = popen_factory(argv, cwd=str(workspace), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env)
        started = True
        dp.mark_running(dispatch_store, claim, wrapper_pid=os.getpid(),
                        now=started_at_utc)
        if bind_child_pid:
            bound = None
            if getattr(proc, 'pid', None) is not None:
                bound = dp.bind_child(dispatch_store, claim, int(proc.pid),
                                      wrapper_pid=os.getpid(), now=started_at_utc)
            child_verified = bool(isinstance(bound, dict) and bound.get('bound') is True)
            if not child_verified:
                try:
                    (out / 'sent-payload-stdin.bin').write_bytes(sent_payload)
                    _write_json(out / 'process.json', {
                        'reason': 'bind_child_failed',
                        'child_pid': getattr(proc, 'pid', None),
                        'note': 'child PID binding not confirmed; stdin not written, '
                                'process not killed, capacity held as unknown'})
                except OSError:
                    pass
                try:
                    unknown_guard = dp.mark_unknown(dispatch_store, claim,
                                                    now=started_at_utc)
                except Exception as uexc:  # noqa: BLE001
                    unknown_guard = {'marked': False, 'error': type(uexc).__name__}
                return {'dispatch_failed': False, 'sent': False, 'dispatched': True,
                        'launch_unknown': True, 'started': True, 'token': claim,
                        'pool_key': pool_key, 'child_verified': False,
                        'bind_required': True, 'unknown_guard': unknown_guard,
                        'business_verified': False}
        try:
            if popen_factory is subprocess.Popen:
                stdout_bytes, stderr_bytes = _communicate_with_no_progress_watch(
                    proc, sent_payload, timeout_seconds, no_progress_timeout_seconds,
                    stdout_path=stdout_path)
            else:
                stdout_bytes, stderr_bytes = proc.communicate(input=sent_payload,
                                                              timeout=timeout_seconds)
        except (subprocess.TimeoutExpired, NoProgressExpired) as timeout_exc:
            timed_out = isinstance(timeout_exc, subprocess.TimeoutExpired)
            stalled_no_progress = isinstance(timeout_exc, NoProgressExpired)
            try:
                if stdout_path is not None and os.name == 'posix':
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            try:
                stdout_bytes, stderr_bytes = proc.communicate(
                    timeout=POST_KILL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                try:
                    (out / 'sent-payload-stdin.bin').write_bytes(sent_payload)
                    _write_json(out / 'process.json', {
                        'reason': 'post_kill_grace_stuck',
                        'timeout_seconds': timeout_seconds,
                        'no_progress_timeout_seconds': no_progress_timeout_seconds,
                        'stalled_no_progress': stalled_no_progress,
                        'post_kill_grace_seconds': POST_KILL_GRACE_SECONDS,
                        'child_pid': getattr(proc, 'pid', None),
                        'note': 'child still not reaped after kill + bounded grace; '
                                'settled as unknown, capacity not released, originals kept'})
                except OSError:
                    pass
                try:
                    unknown_guard = dp.mark_unknown(dispatch_store, claim, now=now)
                except Exception as uexc:  # noqa: BLE001
                    unknown_guard = {'marked': False, 'error': type(uexc).__name__}
                return {'dispatch_failed': False, 'sent': False, 'dispatched': True,
                        'launch_unknown': True, 'started': True, 'token': claim,
                        'pool_key': pool_key, 'child_verified': child_verified,
                        'timed_out': timed_out, 'post_kill_grace_stuck': True,
                        'stalled_no_progress': stalled_no_progress,
                        'unknown_guard': unknown_guard, 'business_verified': False}
        exit_code = getattr(proc, 'returncode', None)
        finished_at_utc = now if clock_injected else _now_utc()
        child_done = True
    except BaseException as exc:  # noqa: BLE001 - 终态处理必须兜底
        if started:
            if not child_done:
                try:
                    unknown_guard = dp.mark_unknown(dispatch_store, claim, now=now)
                except Exception as uexc:  # noqa: BLE001
                    unknown_guard = {'marked': False, 'error': type(uexc).__name__}
                return {'dispatch_failed': False, 'sent': False, 'dispatched': True,
                        'launch_unknown': True, 'started': True, 'token': claim,
                        'pool_key': pool_key, 'unknown_guard': unknown_guard,
                        'error_class': type(exc).__name__, 'business_verified': False}
            exit_code = getattr(proc, 'returncode', None) if exit_code is None else exit_code
        else:
            try:
                start_release = dp.finish(dispatch_store, claim,
                                          terminal='start_failed', now=now,
                                          wrapper_pid=os.getpid())
            except Exception as fexc:  # noqa: BLE001
                start_release = {'released': False, 'error': type(fexc).__name__}
            return {'dispatch_failed': False, 'sent': False, 'dispatched': False,
                    'started': False, 'token': claim, 'pool_key': pool_key,
                    'capacity_release': start_release,
                    'error_class': type(exc).__name__, 'business_verified': False}

    # 已确认退出：解析/留证/释放全部进受保护流程；释放无条件执行并保留真实结果。
    ec_exit = exit_code if exit_code is not None else -1
    parsed = {}
    binding = {}
    report_text = ''
    evidence = {}
    summary = None
    downstream_error = None
    try:
        if stdout_path is not None:
            stdout_bytes = stdout_path.read_bytes()
        else:
            (out / 'stdout.jsonl').write_bytes(stdout_bytes)
        (out / 'stderr.log').write_bytes(stderr_bytes)
        (out / 'events.jsonl').write_bytes(stdout_bytes)
        (out / 'sent-payload-stdin.bin').write_bytes(sent_payload)
        parsed = parse_events(stdout_bytes)
        protocol_success = bool(parsed['protocol_success'] and ec_exit == 0
                                and not timed_out and not stalled_no_progress)
        if ec_exit != 0:
            parsed['parse_errors'].append(f'process exited non-zero: {ec_exit}')
        if timed_out:
            parsed['parse_errors'].append(
                f'bounded child wall-clock timeout after {timeout_seconds}s '
                '(settled as failure, never healthy)')
        if stalled_no_progress:
            parsed['parse_errors'].append(
                f'stalled_no_progress after {no_progress_timeout_seconds}s without '
                'a valid JSON event (settled as failure, never healthy)')
        report_text = parsed.get('response_text') or ''
        if report_text:
            (out / 'response.md').write_bytes(report_text.encode('utf-8'))
            disk = (out / 'response.md').read_bytes()
            readback_match = _sha(disk) == _sha(report_text.encode('utf-8'))
            body = qd.analyze_report(report_text, stage, str(workspace))
            binding = qd.finalize_binding(
                body['body_ok'], body.get('reasons'),
                protocol_success=protocol_success,
                session_id=parsed.get('session_id'),
                requested_session_id=None,
                readback_match=bool(readback_match))
            report_state = {**body, 'readback_match': readback_match,
                            'protocol_success': protocol_success,
                            'session_id': parsed.get('session_id'),
                            'binding': binding, 'bound': binding['bound'],
                            'reasons': binding['reasons']}
        else:
            binding = {'bound': False,
                       'reasons': ['no result/assistant text report carrier']}
            report_state = {'bound': False, 'protocol_success': protocol_success,
                            'reasons': ['no final report carrier',
                                        *parsed.get('parse_errors', [])],
                            'carrier_missing': True}
        _write_json(out / 'report-state.json', report_state)

        execution_evidence_ok = bool(parsed.get('execution_evidence_ok'))
        summary = {
            'runtime': RUNTIME, 'model': str(model), 'pool_key': pool_key,
            'requested_model': str(model),
            'model_backend_identity_verified': False,
            'identity_source': ('entry runtime + requested model; not a verified '
                                'backend/account identity'),
            'exit_code': exit_code, 'timed_out': timed_out,
            'stalled_no_progress': stalled_no_progress,
            'termination_reason': ('stalled_no_progress' if stalled_no_progress else
                                   ('wall_clock_timeout' if timed_out else None)),
            'protocol_success': protocol_success,
            'result_subtype': parsed.get('result_subtype'),
            'report_bound': bool(binding.get('bound')),
            'business_verified': False,
            'session_id': parsed.get('session_id'),
            'observed_models': parsed.get('observed_models'),
            'event_types': parsed.get('event_types'),
            'text_part_count': parsed.get('text_part_count'),
            'intermediate_text_parts': parsed.get('intermediate_text_parts'),
            'tool_calls': parsed.get('tool_calls'),
            'successful_tool_receipts': parsed.get('successful_tool_receipts'),
            'write_receipts': parsed.get('write_receipts'),
            'read_receipts': parsed.get('read_receipts'),
            'failed_tool_receipts': parsed.get('failed_tool_receipts'),
            'missing_tool_receipts': parsed.get('missing_tool_receipts'),
            'permission_denials': parsed.get('permission_denials'),
            'execution_evidence': {
                'ok': execution_evidence_ok,
                'scope': parsed.get('execution_evidence_scope'),
            },
            'parse_errors': parsed.get('parse_errors'),
            'failure_classification': parsed.get('failure_classification'),
            'usage_parts_raw': parsed.get('usage_parts'),
            'usage_billing_basis': 'unknown; raw usage saved without interpretation',
            'output_dir': str(out),
        }
        _write_json(out / 'request.json', {
            'started_at_utc': started_at_utc.isoformat(),
            'finished_at_utc': finished_at_utc.isoformat(),
            'workspace': str(workspace), 'cwd': str(workspace),
            'runtime': RUNTIME, 'model': str(model), 'pool_key': pool_key,
            'task_id': task_id, 'stage': stage,
            'argv': argv, 'shell': False, 'stdin_payload': True,
            'timeout_seconds': timeout_seconds,
            'no_progress_timeout_seconds': no_progress_timeout_seconds,
            'prompt_sha256': actual_prompt_sha,
            'contract_sha256': _sha(contract_text.encode('utf-8')),
            'contract_sha256_caliber': 'utf-8 bytes of the contract prepended to stdin',
            'sent_payload_sha256': _sha(sent_payload),
            'entry_config': {'executable': cfg.get('executable') or cfg.get('exe')},
            'permission_mode': 'force (all tools; not a per-file sandbox)',
            'no_paid_fallback': True,
            'one_cli_invocation_per_run': True,
        })
        _write_json(out / 'process.json', {
            'pid': getattr(proc, 'pid', None),
            'exit_code': exit_code,
            'timed_out': timed_out,
            'stalled_no_progress': stalled_no_progress,
            'termination_reason': ('stalled_no_progress' if stalled_no_progress else
                                   ('wall_clock_timeout' if timed_out else None)),
            'started_at_utc': started_at_utc.isoformat(),
            'finished_at_utc': finished_at_utc.isoformat(),
        })
        evidence = {'stdout_jsonl': str(out / 'stdout.jsonl'),
                    'stderr_log': str(out / 'stderr.log'),
                    'events_jsonl': str(out / 'events.jsonl'),
                    'sent_payload_stdin': str(out / 'sent-payload-stdin.bin'),
                    'response_md': str(out / 'response.md') if report_text else None,
                    'report_state': str(out / 'report-state.json'),
                    'summary_json': str(out / 'summary.json'),
                    'request_json': str(out / 'request.json'),
                    'process_json': str(out / 'process.json')}
    except Exception as exc:  # noqa: BLE001 - 落盘失败不外泄；终态仍按真实退出释放
        downstream_error = type(exc).__name__
        parsed = parsed or {'protocol_success': False, 'parse_errors': [],
                            'execution_evidence_ok': False, 'usage_parts': []}
        binding = binding or {'bound': False, 'reasons': ['downstream write error']}
        report_text = report_text or ''

    protocol_success = bool(parsed.get('protocol_success') and ec_exit == 0
                            and not timed_out and not stalled_no_progress)
    execution_evidence_ok = bool(parsed.get('execution_evidence_ok'))
    success = bool(protocol_success and binding.get('bound') and execution_evidence_ok
                   and not downstream_error and (child_verified or not bind_child_pid))
    try:
        release = dp.finish(dispatch_store, claim, terminal='finished', success=success,
                            now=finished_at_utc, prober=child_prober)
    except Exception as fexc:  # noqa: BLE001
        release = {'released': False, 'error': type(fexc).__name__}
    bind_ok = child_verified if bind_child_pid else True
    release_ok = bool(isinstance(release, dict) and release.get('released') is True)
    passed = bool(success and not downstream_error and bind_ok and release_ok)
    if summary is not None:
        summary.update(passed=passed, engineering_success=passed,
                       capacity_released=release_ok)
        try:
            _write_json(out / 'summary.json', summary)
        except OSError:
            passed = False
            evidence.pop('summary_json', None)
    return {'sent': True, 'dispatched': True, 'started': started,
            'child_verified': child_verified, 'token': claim, 'exit_code': exit_code,
            'pool_key': pool_key, 'protocol_success': protocol_success,
            'stalled_no_progress': stalled_no_progress,
            'report_bound': bool(binding.get('bound')),
            'execution_evidence_ok': execution_evidence_ok,
            'timed_out': timed_out, 'evidence': evidence, 'launched': True,
            'capacity_release': release,
            'started_at_utc': started_at_utc.isoformat(),
            'finished_at_utc': finished_at_utc.isoformat(),
            'passed': passed, 'business_verified': False,
            'requested_model': str(model),
            'model_backend_identity_verified': False,
            'failure_classification': parsed.get('failure_classification'),
            'report_text_sha256': (_sha(report_text.encode('utf-8'))
                                   if report_text else None)}


def build_parser():
    ap = argparse.ArgumentParser(prog='cursor_direct', allow_abbrev=False)
    ap.add_argument('--workspace', required=True)
    ap.add_argument('--prompt-file', required=True, dest='prompt_file')
    ap.add_argument('--output-dir', required=True, dest='output_dir')
    ap.add_argument('--stage', required=True)
    ap.add_argument('--task-id', required=True, dest='task_id')
    ap.add_argument('--model', required=True,
                    help=f'one of {list(MODELS)}; no paid fallback or other model')
    ap.add_argument('--config', default=None,
                    help='optional entry config JSON (executable); an explicit path must '
                         'exist and is never fallen back from; defaults to '
                         'scripts/cursor-entry.json when present, else the installed '
                         'brain-worker engine copy, else CURSOR_EXE or PATH cursor-agent')
    ap.add_argument('--dispatch-claim', dest='dispatch_claim', default=None)
    ap.add_argument('--dispatch-store', dest='dispatch_store', default=None)
    ap.add_argument('--dispatch-plan', dest='dispatch_plan', default=None)
    ap.add_argument('--active-tasks', dest='active_tasks', default=None)
    ap.add_argument('--timeout-seconds', dest='timeout_seconds', type=int,
                    default=None,
                    help=f'bounded wall clock (default {DEFAULT_TIMEOUT_SECONDS}s); '
                         'zero/negative values are refused')
    ap.add_argument('--no-progress-timeout-seconds',
                    dest='no_progress_timeout_seconds', type=int, default=None,
                    help=f'kill and fail after this many seconds without a valid JSON '
                         f'event (default {DEFAULT_NO_PROGRESS_TIMEOUT_SECONDS}s); '
                         'zero explicitly disables the idle watchdog')
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if str(args.model) not in MODELS:
        print(json.dumps({'dispatch_failed': True, 'sent': False, 'dispatched': False,
                          'reason': 'cli_model_rejected',
                          'reasons': [f'--model must be one of {list(MODELS)!r}, got '
                                      f'{args.model!r}']}, ensure_ascii=False))
        return 2
    if args.timeout_seconds is not None and args.timeout_seconds <= 0:
        print(json.dumps({'dispatch_failed': True, 'sent': False, 'dispatched': False,
                          'reason': 'timeout_out_of_bounds',
                          'reasons': ['--timeout-seconds must be positive']},
                         ensure_ascii=False))
        return 2
    if (args.no_progress_timeout_seconds is not None
            and args.no_progress_timeout_seconds < 0):
        print(json.dumps({'dispatch_failed': True, 'sent': False, 'dispatched': False,
                          'reason': 'no_progress_timeout_out_of_bounds',
                          'reasons': ['--no-progress-timeout-seconds must be zero or '
                                      'positive']}, ensure_ascii=False))
        return 2
    try:
        cfg = load_entry_config(args.config)
    except ValueError as exc:
        print(json.dumps({'dispatch_failed': True, 'sent': False, 'dispatched': False,
                          'reason': 'config_invalid', 'reasons': [str(exc)]},
                         ensure_ascii=False))
        return 2
    try:
        if args.active_tasks and not args.dispatch_plan:
            raise ValueError('--active-tasks requires --dispatch-plan')
        plan = ec.load_plan(args.dispatch_plan) if args.dispatch_plan else None
        active_tasks = (json.loads(Path(args.active_tasks).read_text(encoding='utf-8'))
                        if args.active_tasks else None)
    except (OSError, ValueError) as exc:
        print(json.dumps({'dispatch_failed': True, 'sent': False, 'dispatched': False,
                          'reason': 'dispatch_plan_invalid', 'reasons': [str(exc)]},
                         ensure_ascii=False))
        return 2
    out = run(cfg, workspace=args.workspace, prompt_file=Path(args.prompt_file),
              out_dir=Path(args.output_dir), stage=args.stage, task_id=args.task_id,
              model=args.model,
              claim_token=args.dispatch_claim, dispatch_store=args.dispatch_store,
              plan=plan, active_tasks=active_tasks,
              timeout_seconds=args.timeout_seconds,
              no_progress_timeout_seconds=args.no_progress_timeout_seconds)
    print(json.dumps(out, ensure_ascii=False))
    if not out.get('dispatched'):
        return 2
    return 0 if out.get('passed') else 3


if __name__ == '__main__':
    raise SystemExit(main())
