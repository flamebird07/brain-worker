"""Offline Qoder --sdk daemon fixture; no network or model calls."""
import json
import os
import sys
import time
import uuid
from pathlib import Path


def send(frame):
    sys.stdout.write(json.dumps(frame, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def recv():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


mode = os.environ.get('STUB_MODE', 'ok')
if mode == 'not_json':
    sys.stdout.write('not-json-output')
    raise SystemExit(0)
spec = json.loads(os.environ.get('BRAIN_FAKE_CN_SPEC', '{}'))
session_id = spec.get('session_id', 'sess_stub_direct')
worker_args = []
while True:
    frame = recv()
    if not frame:
        break
    request = frame.get('request') or {}
    kind = request.get('type')
    request_id = frame.get('request_id')
    if kind == 'daemon.initialize':
        assert request.get('auth') == {'type': 'qodercli'}
        assert 'QODER_SDK_AUTH_PAYLOAD_FILE' not in os.environ
        assert 'QODER_SDK_ACCESS_TOKEN' not in os.environ
        capabilities = request['capabilities']
        if mode == 'missing_capability':
            capabilities = ['multi_session_v2']
        send({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': request_id, 'response': {
                'daemon_protocol_version': 2, 'capabilities': capabilities}}})
    elif kind == 'daemon.open_session':
        worker_args = request['worker_args']
        for flag in ('--session-id', '--resume'):
            if flag in worker_args:
                session_id = worker_args[worker_args.index(flag) + 1]
                break
        send({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': request_id,
            'response': {'session_id': session_id}}})
    elif kind == 'initialize':
        send({'type': 'control_response', 'session_id': session_id,
              'response': {'subtype': 'success', 'request_id': request_id,
                           'response': {}}})
        if mode == 'auth_required':
            send({'type': 'result', 'subtype': 'error_during_execution',
                  'is_error': True, 'session_id': session_id, 'num_turns': 0,
                  'terminal_reason': 'auth_required', 'modelUsage': {},
                  'errors': ['Authentication required. Log in with qodercli login '
                             'or provide valid SDK credentials.']})
            send({'type': 'control_response', 'session_id': session_id,
                  'response': {'subtype': 'error', 'request_id': request_id,
                               'error': 'Authentication required.'}})
            continue
        model = os.environ.get('STUB_MODEL')
        if model is None:
            model = (worker_args[worker_args.index('--model') + 1]
                     if '--model' in worker_args else 'HungerG')
        send({'type': 'system', 'subtype': 'init', 'session_id': session_id,
              'uuid': str(uuid.uuid4()), 'model': model})
    elif kind == 'daemon.close_session':
        send({'type': 'control_response', 'session_id': session_id,
              'response': {'subtype': 'success', 'request_id': request_id,
                           'response': {}}})
    elif kind == 'daemon.shutdown':
        send({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': request_id, 'response': {}}})
        break
    elif frame.get('type') == 'user':
        prompt = frame['message']['content'][0]['text']
        if os.environ.get('PC_STDIN_FILE'):
            Path(os.environ['PC_STDIN_FILE']).write_bytes(prompt.encode('utf-8'))
        if os.environ.get('BARRIER_DIR'):
            barrier = Path(os.environ['BARRIER_DIR'])
            task_id = os.environ['TASK_ID']
            (barrier / ('started-' + task_id)).write_text(str(time.time()))
            deadline = time.time() + 40
            while time.time() < deadline:
                if len(list(barrier.glob('started-*'))) >= int(os.environ['BARRIER_TOTAL']):
                    break
                time.sleep(0.03)
            (barrier / ('finished-' + task_id)).write_text(str(time.time()))
            if os.environ.get('WORKSPACE'):
                (Path(os.environ['WORKSPACE']) / 'output.py').write_text(
                    '# task ' + task_id + '\n', encoding='utf-8')
        if spec:
            cwd = worker_args[worker_args.index('--cwd') + 1]
            target = Path(spec['config_dir']) / 'projects' / spec.get(
                'workspace_key', 'synthetic-workspace-key') / (session_id + '.jsonl')
            target.parent.mkdir(parents=True, exist_ok=True)
            for event in spec.get('events', []):
                target.open('a', encoding='utf-8').write(json.dumps(
                    {**event, 'sessionId': session_id, 'cwd': cwd},
                    ensure_ascii=False) + '\n')
            time.sleep(float(spec.get('hold', 0)))
            if spec.get('sentinel'):
                Path(spec['sentinel']).write_text('late', encoding='utf-8')
        if mode == 'native_permission':
            send({'type': 'control_request', 'session_id': session_id,
                  'request_id': 'permission-1', 'request': {
                      'subtype': 'can_use_tool', 'tool_name': 'Read',
                      'tool_use_id': 'tool-1', 'input': {}}})
            recv()
            continue
        envelope = {'type': 'result', 'subtype': 'success', 'is_error': False,
                    'stop_reason': 'end_turn', 'session_id': session_id,
                    'modelUsage': 'stub-usage', 'total_credits': 0}
        if os.environ.get('STUB_ENVELOPE_FILE'):
            envelope = json.loads(Path(os.environ['STUB_ENVELOPE_FILE']).read_text(
                encoding='utf-8'))
            envelope['session_id'] = session_id
        elif mode != 'empty' and os.environ.get('STUB_REPORT_FILE'):
            envelope['result'] = Path(os.environ['STUB_REPORT_FILE']).read_text(
                encoding='utf-8')
        elif spec:
            envelope['result'] = 'synthetic daemon result'
        if mode == 'bad_stop':
            envelope['stop_reason'] = 'max_tokens'
        if mode == 'no_session':
            envelope.pop('session_id', None)
        if mode == 'resume_mismatch':
            envelope['session_id'] = 'sess_stub_direct'
        send(envelope)
