"""Run one exact Codex CLI task through the shared dispatch capacity gate."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
from pathlib import Path

if __package__:
    from . import dispatch_pool as dp, execution_control as ec, prompt_contract as pc
    from .qoder_direct import analyze_report, finalize_binding
else:
    import dispatch_pool as dp
    import execution_control as ec
    import prompt_contract as pc
    from qoder_direct import analyze_report, finalize_binding

RUNTIME = dp.CODEX_RUNTIME
MODEL = dp.CODEX_MODEL
DEFAULT_CONFIG = Path(__file__).resolve().with_name('codex-entry.json')
HOMEBREW_EXECUTABLE = '/opt/homebrew/bin/codex'
DEFAULT_TIMEOUT_SECONDS = 1800
STOP_GRACE_SECONDS = 5


def validate_config(cfg):
    if not isinstance(cfg, dict) or cfg.keys() - {'executable', 'model'}:
        raise ValueError('entry config accepts only executable and model')
    if cfg.get('model', MODEL) != MODEL:
        raise ValueError(f'entry model must be exactly {MODEL}')
    return cfg


def load_entry_config(path=None):
    candidate = DEFAULT_CONFIG if path is None else Path(path)
    try:
        return validate_config(json.loads(candidate.read_text(encoding='utf-8')))
    except FileNotFoundError:
        if path is not None:
            raise
        return {}


def executable_path(cfg):
    if 'executable' not in cfg:
        return Path(shutil.which('codex') or HOMEBREW_EXECUTABLE).absolute()
    executable = cfg['executable']
    if not isinstance(executable, str) or not Path(executable).is_absolute():
        raise ValueError('executable must be an absolute path')
    return Path(executable)


def resolve_executable(cfg):
    path = executable_path(cfg)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f'Codex CLI is not executable at {path}')
    return str(path)


def build_argv(executable, model):
    if model != MODEL:
        raise ValueError(f'--model must be exactly {MODEL}')
    return [
        executable, 'exec', '--model', MODEL, '--json', '--ephemeral',
        '--ignore-user-config', '--ignore-rules', '--sandbox', 'workspace-write',
        '--skip-git-repo-check',
        '-c', 'approval_policy="never"', '-c', 'model_provider="openai"',
        '--disable', 'hooks', '--disable', 'multi_agent', '--disable', 'multi_agent_v2',
        '-',
    ]


def parse_events(stdout):
    """Extract session, result and original CLI errors from Codex JSONL."""
    session_id = None
    response = None
    starts = 0
    completed = 0
    errors = []
    model_mismatch = False
    successful_commands = 0
    successful_file_changes = 0
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            errors.append({'type': 'invalid_jsonl'})
            continue
        if not isinstance(event, dict) or not isinstance(event.get('type'), str):
            errors.append({'type': 'invalid_event'})
            continue

        kind = event['type']
        if kind in ('thread.started', 'turn.started', 'turn.completed'):
            if 'model' in event and event['model'] != MODEL:
                model_mismatch = True
        if kind == 'thread.started':
            session_id = event.get('thread_id')
        elif kind == 'turn.started':
            starts += 1
        elif kind == 'turn.completed':
            completed += 1
        elif kind in ('error', 'turn.failed'):
            errors.append(event)
        elif kind == 'item.completed' and isinstance(event.get('item'), dict):
            item = event['item']
            if item.get('type') == 'agent_message' and isinstance(item.get('text'), str):
                response = item['text']
            if (item.get('type') == 'command_execution' and item.get('status') == 'completed'
                    and type(item.get('exit_code')) is int and item['exit_code'] == 0):
                successful_commands += 1
            if (item.get('type') == 'file_change' and item.get('status') == 'completed'
                    and isinstance(item.get('changes'), list) and item['changes']):
                successful_file_changes += 1

    return {
        'session_id': session_id,
        'response': response,
        'errors': errors,
        'model_mismatch': model_mismatch,
        'successful_commands': successful_commands,
        'successful_file_changes': successful_file_changes,
        'turn_completed': starts == completed == 1,
    }


def reject(reason, **details):
    return dict(sent=False, dispatched=False, passed=False, reason=reason, **details)


def write_json(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


def stop_process(proc):
    # The Homebrew launcher is Node, so stop its native CLI and tools as a group.
    try:
        if os.name == 'posix':
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    return proc.communicate(timeout=STOP_GRACE_SECONDS)


def run(cfg, *, workspace, prompt_file, out_dir, stage, task_id, model,
        dispatch_store=None, claim_token=None, timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
        plan=None, active_tasks=None):
    if model != MODEL:
        return reject('cli_model_rejected', requested_model=MODEL)
    if type(timeout_seconds) is not int or timeout_seconds <= 0:
        return reject('timeout_out_of_bounds')
    if not task_id.strip() or not stage.strip():
        return reject('missing_context')
    out = Path(out_dir).resolve()
    if out.exists():
        return reject('output_dir_exists')
    try:
        validate_config(cfg)
        argv = build_argv(resolve_executable(cfg), model)
        workspace = str(Path(workspace).resolve(strict=True))
        if not Path(workspace).is_dir():
            raise ValueError('workspace must be a directory')
        raw_prompt = Path(prompt_file).read_bytes()
        prompt_sha = pc.sha256_hex(raw_prompt)
        contract = pc.build_contract(stage, workspace, runtime=RUNTIME, model=MODEL)
        payload = pc.compose_task_payload(contract, raw_prompt.decode('utf-8')).encode('utf-8')
        if active_tasks is not None:
            plan = ec.validate_plan(dict(plan, active_tasks=active_tasks))
        if plan is not None:
            actual = {
                'task_id': task_id, 'stage': stage, 'runtime': RUNTIME, 'model': MODEL,
                'workspace': workspace, 'cwd': workspace, 'prompt_sha256': prompt_sha,
                'argv': argv, 'grants': {},
            }
            preflight = ec.preflight(plan, actual, active_tasks=active_tasks)
            if not preflight['ok']:
                return reject('dispatch_plan_rejected', preflight=preflight)
    except (ValueError, OSError) as exc:
        return reject('precheck_failed', error=str(exc))

    owner = os.getpid()
    gate = dp.consume_for_entry(
        dispatch_store, task_id=task_id, runtime=RUNTIME, model=MODEL, workspace=workspace,
        prompt_sha256=prompt_sha, stage=stage, claim_token=claim_token, executor=RUNTIME,
        wrapper_pid=owner,
    )
    if not gate['allowed']:
        return reject(gate['reason'], gate=gate)
    token = gate['token']
    request = {
        'runtime': RUNTIME, 'model': MODEL, 'pool_key': dp.CODEX_POOL_KEY,
        'task_id': task_id, 'stage': stage, 'workspace': workspace, 'cwd': workspace,
        'argv': argv, 'prompt_sha256': prompt_sha, 'sent_payload_sha256': pc.sha256_hex(payload),
        'contract_sha256': pc.sha256_hex(contract.encode('utf-8')),
        'timeout_seconds': timeout_seconds, 'attempt_token': token,
    }
    proc = None
    bound = False
    sent = False
    reason = None
    stdout = stderr = b''
    stop_unconfirmed = False
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        write_json(out / 'request.json', request)
        (out / 'sent-payload-stdin.bin').write_bytes(payload)
        proc = subprocess.Popen(argv, cwd=workspace, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=os.name == 'posix')
        child = dp.bind_child(dispatch_store, token, proc.pid, wrapper_pid=owner)
        bound = child['bound'] is True
        if bound:
            sent = True
            stdout, stderr = proc.communicate(input=payload, timeout=timeout_seconds)
        else:
            reason = 'bind_child_failed'
    except subprocess.TimeoutExpired as exc:
        reason = 'wall_clock_timeout'
        stdout, stderr = exc.output or b'', exc.stderr or b''
    except BaseException as exc:
        reason = type(exc).__name__
    finally:
        if proc is not None and reason and proc.returncode is None:
            try:
                stdout, stderr = stop_process(proc)
            except subprocess.TimeoutExpired as exc:
                stdout, stderr = exc.output or stdout, exc.stderr or stderr
                stop_unconfirmed = True
            except OSError:
                stop_unconfirmed = True
        exit_code = proc.returncode if proc is not None else None
        try:
            if proc is None:
                settlement = dp.finish(dispatch_store, token, terminal='start_failed',
                                       wrapper_pid=owner)
            elif exit_code is None or stop_unconfirmed:
                settlement = dp.mark_unknown(dispatch_store, token)
            else:
                # Capacity tracks the actual process lifetime. Report and protocol checks follow.
                terminal = 'finished' if bound else 'cancelled'
                settlement = dp.finish(dispatch_store, token, terminal=terminal,
                                       wrapper_pid=owner,
                                       success=False if reason or exit_code != 0 else None)
        except Exception as exc:
            settlement = {'released': False, 'error': type(exc).__name__}

    result = {
        'sent': sent, 'dispatched': proc is not None, 'token': token,
        'pool_key': dp.CODEX_POOL_KEY, 'requested_model': MODEL, 'exit_code': exit_code,
        'capacity_release': settlement, 'reason': reason, 'passed': False,
        'business_verified': False, 'model_backend_identity_verified': False,
    }
    if proc is None:
        return result
    try:
        (out / 'stdout.jsonl').write_bytes(stdout)
        (out / 'stderr.log').write_bytes(stderr)
        write_json(out / 'process.json', {'pid': proc.pid, 'exit_code': exit_code,
                                          'child_bound': bound, 'reason': reason})
        parsed = parse_events(stdout)
        protocol_success = (exit_code == 0 and reason is None and parsed['turn_completed']
                              and not parsed['errors'] and not parsed['model_mismatch'])
        response = parsed.pop('response')
        report_path = out / 'response.md'
        if response is not None:
            response_bytes = response.encode('utf-8')
            report_path.write_bytes(response_bytes)
            report = analyze_report(response, stage, workspace)
            binding = finalize_binding(
                report['body_ok'], report['reasons'], protocol_success=protocol_success,
                session_id=parsed['session_id'], requested_session_id=None,
                readback_match=report_path.read_bytes() == response_bytes,
            )
        else:
            binding = {'bound': False, 'reasons': ['no agent_message received']}
        write_json(out / 'report-state.json', binding)
        execution_evidence_ok = bool(parsed['successful_commands']
                                     or parsed['successful_file_changes'])
        if reason is None:
            if not protocol_success:
                reason = 'model_mismatch' if parsed['model_mismatch'] else 'cli_failed'
            elif not binding['bound']:
                reason = 'report_binding_failed'
            elif not execution_evidence_ok:
                reason = 'execution_evidence_missing'
            elif not settlement.get('released'):
                reason = 'capacity_settlement_unverified'
        result.update(
            parsed, reason=reason, output_dir=str(out),
            execution_evidence_ok=execution_evidence_ok,
            protocol_success=protocol_success, report_bound=binding['bound'],
            passed=reason is None,
        )
        write_json(out / 'summary.json', result)
    except (OSError, ValueError) as exc:
        result.update(passed=False, reason='evidence_failed', evidence_error=type(exc).__name__)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='codex_direct', allow_abbrev=False)
    parser.add_argument('--model', required=True, action='append')
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--prompt-file', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--stage', required=True)
    parser.add_argument('--task-id', required=True)
    parser.add_argument('--config')
    parser.add_argument('--dispatch-claim')
    parser.add_argument('--dispatch-store')
    parser.add_argument('--dispatch-plan')
    parser.add_argument('--active-tasks')
    parser.add_argument('--timeout-seconds', type=int, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)
    if args.model != [MODEL]:
        outcome = reject('cli_model_rejected', requested_model=MODEL)
    else:
        try:
            cfg = load_entry_config(args.config)
            if args.active_tasks and not args.dispatch_plan:
                raise ValueError('--active-tasks requires --dispatch-plan')
            plan = ec.load_plan(args.dispatch_plan) if args.dispatch_plan else None
            active = (json.loads(Path(args.active_tasks).read_text(encoding='utf-8'))
                      if args.active_tasks else None)
        except (ValueError, OSError) as exc:
            outcome = reject('config_or_plan_invalid', error=str(exc))
        else:
            outcome = run(cfg, workspace=args.workspace, prompt_file=args.prompt_file,
                          out_dir=args.output_dir, stage=args.stage, task_id=args.task_id,
                          model=MODEL, dispatch_store=args.dispatch_store,
                          claim_token=args.dispatch_claim, timeout_seconds=args.timeout_seconds,
                          plan=plan, active_tasks=active)
    print(json.dumps(outcome, ensure_ascii=False))
    return 0 if outcome['passed'] else 3 if outcome['dispatched'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
