"""Owned Qoder CLI --sdk daemon transport (NDJSON protocol version 2)."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import uuid
from pathlib import Path

DAEMON_PROTOCOL_VERSION = 2
SDK_VERSION = '1.0.61'
REQUIRED_CAPABILITIES = ('multi_session_v2', 'daemon_queries_v1')
MAX_FRAME_BYTES = 32 * 1024 * 1024


class DaemonProtocolError(RuntimeError):
    pass


def encode_frame(frame: dict) -> bytes:
    text = json.dumps(frame, ensure_ascii=False, separators=(',', ':'))
    text = text.replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    return (text + '\n').encode('utf-8')


def append_jsonl(path: Path, value: dict) -> None:
    with path.open('ab') as handle:
        handle.write(encode_frame(value))


class DaemonSession:
    def __init__(self, argv, *, cwd, env, stderr, output_dir, on_started=None):
        self.argv = list(argv)
        self.cwd = str(cwd)
        self.env = {**dict(env), 'QODER_AGENT_SDK_DAEMON': '1'}
        self.env.pop('QODER_SDK_AUTH_PAYLOAD_FILE', None)
        self.env.pop('QODER_SDK_ACCESS_TOKEN', None)
        self.stderr = stderr
        self.output_dir = Path(output_dir)
        self.on_started = on_started
        self.child = None
        self.session_id = None
        self.result = None
        self.system_init = None
        self.model_identity = None
        self.error = None
        self.permission_denials = []
        self.lifecycle = []
        self.frames = []
        self._pending = {}
        self._condition = threading.Condition(threading.RLock())
        self._write_lock = threading.Lock()
        self._reader = None
        self._stopping = False
        self._terminated = False
        self.watch_denial_observed = False

    @property
    def pid(self):
        return None if self.child is None else self.child.pid

    @property
    def returncode(self):
        return None if self.child is None else self.child.returncode

    def start(self):
        self.child = subprocess.Popen(
            self.argv, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.stderr, bufsize=0)
        if self.on_started is not None:
            self.on_started(self.child)
        self._reader = threading.Thread(target=self._read_output, daemon=True)
        self._reader.start()
        return self

    def _read_output(self):
        try:
            while True:
                line = self.child.stdout.readline(MAX_FRAME_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_FRAME_BYTES:
                    raise DaemonProtocolError('daemon frame exceeds 32 MiB')
                try:
                    frame = json.loads(line.decode('utf-8'))
                except (UnicodeDecodeError, ValueError) as exc:
                    raw_path = self.output_dir / 'stdout.json'
                    if not raw_path.exists():
                        raw_path.write_bytes(line)
                    raise DaemonProtocolError(f'malformed daemon NDJSON frame: {exc}') from exc
                if not isinstance(frame, dict):
                    raise DaemonProtocolError('daemon frame is not a JSON object')
                with self._condition:
                    self.frames.append(frame)
                append_jsonl(self.output_dir / 'daemon-wire.jsonl', frame)
                try:
                    self._accept(frame)
                except DaemonProtocolError as exc:
                    with self._condition:
                        if self.error is None:
                            self.error = exc
                        self._wake_pending_locked(exc)
        except Exception as exc:
            with self._condition:
                if self.error is None:
                    self.error = exc
                self._wake_pending_locked(exc)
        finally:
            with self._condition:
                if not self._stopping or (self.result is None and self.error is None):
                    self._wake_pending_locked(
                        self.error or DaemonProtocolError('daemon stdout closed'))

    def _wake_pending_locked(self, error):
        for pending in self._pending.values():
            pending['error'] = error
        self._condition.notify_all()

    def _accept(self, frame):
        kind = frame.get('type')
        if kind == 'keep_alive':
            return
        if kind == 'protocol_error':
            raise DaemonProtocolError(f'daemon protocol error: {frame}')
        if kind == 'control_response':
            response = frame.get('response') or {}
            request_id = response.get('request_id')
            with self._condition:
                pending = self._pending.get(request_id)
                if pending is not None:
                    if response.get('subtype') == 'success':
                        pending['response'] = response.get('response') or {}
                        pending['frame'] = frame
                    else:
                        pending['error'] = DaemonProtocolError(
                            f"{frame.get('request', {}).get('type', 'daemon request')}: "
                            f"{response.get('code', 'DAEMON_ERROR')}: {response.get('error')}")
                    self._condition.notify_all()
            return
        if kind == 'control_request':
            self._handle_control_request(frame)
            return
        if kind == 'result' and (not isinstance(frame.get('session_id'), str)
                                 or not frame.get('session_id')
                                 or frame.get('session_id') != self.session_id):
            raise DaemonProtocolError('result session_id does not match open_session')
        if frame.get('session_id') is not None and frame.get('session_id') != self.session_id:
            return
        if kind == 'system' and frame.get('subtype') == 'init':
            self.system_init = frame
            with self._condition:
                self._condition.notify_all()
        elif kind == 'command_lifecycle':
            self.lifecycle.append(frame)
        elif kind == 'result':
            self.result = frame
            with self._condition:
                self._condition.notify_all()
        elif kind == 'status_event' and frame.get('status') == 'daemon.session_updated':
            data = frame.get('data') or {}
            if data.get('state') == 'failed':
                raise DaemonProtocolError(f'daemon session failed: {data.get("error")}')

    def _handle_control_request(self, frame):
        request = frame.get('request') or {}
        subtype = request.get('subtype') or request.get('type')
        request_id = frame.get('request_id')
        response = {'type': 'control_response',
                    'response': {'subtype': 'success', 'request_id': request_id}}
        if frame.get('session_id') is not None:
            response['session_id'] = frame['session_id']
        if subtype == 'can_use_tool':
            denial = {'observed_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                      'request_id': request_id, 'session_id': frame.get('session_id'),
                      'tool_name': request.get('tool_name'),
                      'tool_use_id': request.get('tool_use_id'),
                      'input': request.get('input') or {}}
            self.permission_denials.append(denial)
            append_jsonl(self.output_dir / 'permission-requests.jsonl', denial)
            response['response'].update({
                'subtype': 'error', 'code': 'PERMISSION_DENIED', 'retryable': False,
                'error': 'brain-worker denies interactive permission requests under dont_ask'})
            self._write(response)
            self.terminate()
            return
        if subtype in ('daemon.auth.fetch_job_token', 'daemon.auth.fetch_service_account_token'):
            response['response'].update({
                'subtype': 'error', 'code': 'AUTH_CALLBACK_UNSUPPORTED', 'retryable': False,
                'error': 'brain-worker does not handle credential callbacks'})
        else:
            response['response'].update({
                'subtype': 'error', 'code': 'METHOD_NOT_FOUND', 'retryable': False,
                'error': f'unsupported daemon control request: {subtype}'})
        self._write(response)

    def _write(self, frame):
        payload = encode_frame(frame)
        append_jsonl(self.output_dir / 'sent-daemon-frames.jsonl', frame)
        with self._write_lock:
            if self.child is None or self.child.stdin is None:
                raise DaemonProtocolError('daemon stdin is unavailable')
            self.child.stdin.write(payload)
            self.child.stdin.flush()

    def _request(self, method, params=None, *, session_id=None, timeout=60,
                 return_frame=False):
        request_id = 'sdk_daemon_' + uuid.uuid4().hex
        frame = {'type': 'control_request', 'request_id': request_id,
                 'request': {'type': f'daemon.{method}', **(params or {})}}
        if session_id is not None:
            frame['session_id'] = session_id
        pending = {'response': None, 'frame': None, 'error': None}
        with self._condition:
            reader_can_reply = (self._stopping and self._reader is not None
                                and self._reader.is_alive())
            if self.error is not None and not reader_can_reply:
                raise self.error
            self._pending[request_id] = pending
        try:
            self._write(frame)
            deadline = time.monotonic() + timeout
            with self._condition:
                while pending['response'] is None and pending['error'] is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise DaemonProtocolError(f'daemon {method} timed out')
                    self._condition.wait(remaining)
                if pending['error'] is not None:
                    raise pending['error']
                if return_frame:
                    return pending['frame']
                return pending['response']
        finally:
            with self._condition:
                self._pending.pop(request_id, None)

    def _session_request(self, request, timeout=60):
        request_id = uuid.uuid4().hex
        frame = {'type': 'control_request', 'request_id': request_id,
                 'session_id': self.session_id, 'request': request}
        pending = {'response': None, 'error': None}
        with self._condition:
            self._pending[request_id] = pending
        try:
            self._write(frame)
            deadline = time.monotonic() + timeout
            with self._condition:
                while (pending['response'] is None and pending['error'] is None
                       and self.result is None):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise DaemonProtocolError('session control request timed out')
                    self._condition.wait(remaining)
                if self.result is not None:
                    return pending['response']
                if pending['error'] is not None:
                    raise pending['error']
                return pending['response']
        finally:
            with self._condition:
                self._pending.pop(request_id, None)

    def _save_result(self):
        if self.result is not None:
            (self.output_dir / 'stdout.json').write_bytes(
                encode_frame(self.result).rstrip(b'\n'))

    def _wait_for_session_init(self, timeout=90):
        deadline = time.monotonic() + timeout
        with self._condition:
            while self.system_init is None and self.result is None and self.error is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DaemonProtocolError('session initialize timed out before system/init')
                self._condition.wait(remaining)
            if self.result is not None:
                self._save_result()
                return False
            if self.error is not None:
                raise self.error
            if self.system_init is None:
                raise DaemonProtocolError('session initialize ended without system/init')
            return True

    def run(self, prompt, contract, worker_args, *, config_dir=None, on_tick=None,
            expected_model=None, expected_transport_model=None):
        try:
            initialized = self._request('initialize', {
                'daemon_protocol_version': DAEMON_PROTOCOL_VERSION,
                'sdk_version': SDK_VERSION,
                'capabilities': list(REQUIRED_CAPABILITIES),
                'auth': {'type': 'qodercli'}})
            if initialized.get('daemon_protocol_version') != DAEMON_PROTOCOL_VERSION:
                raise DaemonProtocolError('unsupported daemon protocol version')
            missing = [c for c in REQUIRED_CAPABILITIES
                       if c not in initialized.get('capabilities', [])]
            if missing:
                raise DaemonProtocolError(f'daemon missing capabilities: {missing}')
            params = {'worker_args': list(worker_args), 'cwd': self.cwd}
            if config_dir is not None:
                params['config_dir'] = str(config_dir)
            opened_frame = self._request('open_session', params, return_frame=True)
            opened_envelope = opened_frame.get('response') or {}
            opened = opened_envelope.get('response') or {}
            self.session_id = opened.get('session_id') or opened_frame.get('session_id')
            if not isinstance(self.session_id, str) or not self.session_id:
                raise DaemonProtocolError('daemon open_session returned no session_id')
            self._session_request({
                'type': 'initialize', 'modelPolicyProvider': False,
                'supportsCatalogReadyInitialize': True,
                'supportsAvailableModelsUpdate': True,
                'supportsCommandsChanged': True,
                'appendSystemPrompt': contract}, timeout=90)
            if not self._wait_for_session_init():
                return
            actual_model = self.system_init.get('model')
            expected_ids = [value for value in (expected_model, expected_transport_model)
                            if isinstance(value, str) and value]
            actual_key = actual_model.casefold() if isinstance(actual_model, str) else ''
            self.model_identity = {
                'requested': expected_model,
                'actual': actual_model,
                'match': bool(actual_key and any(
                    value.casefold() == actual_key for value in expected_ids)),
                'source': 'session system/init model'}
            if expected_transport_model is not None:
                self.model_identity['transport_model'] = expected_transport_model
            if expected_model:
                if not isinstance(actual_model, str) or not actual_model:
                    raise DaemonProtocolError('session model identity is unavailable')
                if not self.model_identity['match']:
                    raise DaemonProtocolError(
                        f'requested model {expected_model!r} but session initialized '
                        f'with {actual_model!r}')
            command_uuid = str(uuid.uuid4())
            self._write({'type': 'user', 'session_id': self.session_id,
                         'uuid': command_uuid, 'parent_tool_use_id': None,
                         'message': {'role': 'user',
                                     'content': [{'type': 'text', 'text': prompt}]}})
            while self.result is None and self.error is None and not self.permission_denials:
                if self.child.poll() is not None:
                    raise DaemonProtocolError(
                        f'daemon exited before result (code={self.child.returncode})')
                if on_tick is not None and on_tick() is not None:
                    self.watch_denial_observed = self.child.poll() is None
                    if self.watch_denial_observed:
                        self.terminate()
                    raise DaemonProtocolError('session permission watch observed a denial')
                time.sleep(0.05)
            if self.permission_denials:
                raise DaemonProtocolError('daemon permission request denied')
            if self.error is not None:
                raise self.error
            if self.result is not None:
                if self.result.get('session_id') != self.session_id:
                    raise DaemonProtocolError('result session_id does not match open_session')
                self._save_result()
        except Exception as exc:
            self.error = exc
            raise
        finally:
            self.close()

    def close(self):
        if self.child is None:
            return
        self._stopping = True
        if self.session_id is not None and self.child.poll() is None:
            try:
                self._request('close_session', session_id=self.session_id, timeout=5)
            except Exception:
                pass
        if self.child.poll() is None:
            try:
                self._request('shutdown', timeout=5)
            except Exception:
                pass
        try:
            self.child.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.terminate()
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=5)
        if self._reader is not None:
            self._reader.join(timeout=5)
        if self.child.stdout is not None:
            self.child.stdout.close()

    def terminate(self):
        if self.child is not None and self.child.poll() is None and not self._terminated:
            self._terminated = True
            self.child.terminate()
            try:
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=3)
