from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import qoder_daemon as qd


FAKE_DAEMON = r'''
import json, os, sys, uuid

def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def recv():
    return json.loads(sys.stdin.readline())

mode = os.environ.get("FAKE_DAEMON_MODE", "ok")
session_id = "11111111-2222-3333-4444-555555555555"
while True:
    frame = recv()
    if not frame:
        break
    request = frame.get("request", {})
    kind = request.get("type")
    if kind == "daemon.initialize":
        assert request["daemon_protocol_version"] == 2
        assert request["auth"] == {"type": "qodercli"}
        assert "QODER_SDK_AUTH_PAYLOAD_FILE" not in os.environ
        assert "QODER_SDK_ACCESS_TOKEN" not in os.environ
        assert set(request["capabilities"]) == {"multi_session_v2", "daemon_queries_v1"}
        send({"type": "control_response", "response": {"subtype": "success",
              "request_id": frame["request_id"], "response": {
              "daemon_protocol_version": 2, "daemon_version": "fake",
              "capabilities": request["capabilities"]}}})
    elif kind == "daemon.open_session":
        assert os.path.realpath(frame["request"]["cwd"]) == os.path.realpath(os.getcwd())
        assert "--permission-prompt-tool" in frame["request"]["worker_args"]
        if mode == "top_level_session":
            send({"type": "control_response", "session_id": session_id,
                  "response": {"subtype": "success", "request_id": frame["request_id"]}})
        else:
            send({"type": "control_response", "response": {"subtype": "success",
                  "request_id": frame["request_id"], "response": {"session_id": session_id}}})
    elif kind == "initialize":
        assert request["appendSystemPrompt"] == "contract"
        send({"type": "control_response", "session_id": session_id,
              "response": {"subtype": "success", "request_id": frame["request_id"],
                           "response": {}}})
        if mode == "auth_required":
            send({"type": "result", "subtype": "error_during_execution",
                  "is_error": True, "session_id": session_id, "num_turns": 0,
                  "terminal_reason": "auth_required", "modelUsage": {},
                  "errors": ["Authentication required. Log in with qodercli login "
                             "or provide valid SDK credentials."]})
            send({"type": "control_response", "session_id": session_id,
                  "response": {"subtype": "error", "request_id": frame["request_id"],
                               "error": "Authentication required."}})
            continue
        send({"type": "system", "subtype": "init", "session_id": session_id,
              "uuid": str(uuid.uuid4()), "capabilities": ["msg_lifecycle_v1"],
              "model": os.environ.get("FAKE_DAEMON_MODEL", "HungerG")})
    elif kind == "daemon.close_session":
        assert frame["session_id"] == session_id
        send({"type": "control_response", "session_id": session_id,
              "response": {"subtype": "success", "request_id": frame["request_id"],
                           "response": {}}})
    elif kind == "daemon.shutdown":
        send({"type": "control_response", "response": {"subtype": "success",
              "request_id": frame["request_id"], "response": {}}})
        break
    elif frame.get("type") == "user":
        assert frame["session_id"] == session_id
        uuid.UUID(frame["uuid"])
        assert frame["message"]["content"][0]["text"] == "task"
        send({"type": "command_lifecycle", "session_id": session_id,
              "command_uuid": frame["uuid"], "state": "started", "uuid": str(uuid.uuid4())})
        if mode == "permission":
            send({"type": "control_request", "session_id": session_id,
                  "request_id": "permission-1", "request": {"subtype": "can_use_tool",
                  "tool_name": "Bash", "tool_use_id": "tool-1", "input": {"command": "id"}}})
            reply = recv()
            assert reply["session_id"] == session_id
            assert reply["response"]["subtype"] == "error"
            assert reply["response"]["code"] == "PERMISSION_DENIED"
            while True:
                if recv().get("request", {}).get("type") == "daemon.close_session":
                    break
            break
        send({"type": "command_lifecycle", "session_id": session_id,
              "command_uuid": frame["uuid"], "state": "completed", "uuid": str(uuid.uuid4())})
        terminal = {"type": "result", "subtype": "success", "session_id": session_id,
                    "uuid": str(uuid.uuid4()), "is_error": False, "stop_reason": "end_turn",
                    "result": "done", "num_turns": 1}
        if mode == "terminal_mismatch":
            terminal["session_id"] = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        elif mode == "missing_session":
            terminal.pop("session_id")
        send(terminal)
'''


class DaemonTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bw-qoder-daemon-')
        self.root = Path(self.tmp.name)
        self.fake = self.root / 'fake-daemon.py'
        self.fake.write_text(FAKE_DAEMON, encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def run_session(self, mode='ok', *, expected_model=None, actual_model=None,
                    expected_transport_model=None):
        out = self.root / mode
        out.mkdir()
        env = dict(os.environ, FAKE_DAEMON_MODE=mode,
                   QODER_SDK_AUTH_PAYLOAD_FILE='/nonexistent/host-payload.json',
                   QODER_SDK_ACCESS_TOKEN='host-token-must-not-be-inherited')
        if actual_model is not None:
            env['FAKE_DAEMON_MODEL'] = actual_model
        transport = qd.DaemonSession(
            [sys.executable, str(self.fake)], cwd=self.root, env=env,
            stderr=subprocess.DEVNULL, output_dir=out).start()
        error = None
        try:
            transport.run('task', 'contract',
                          ['--print', '--permission-prompt-tool', 'stdio'],
                          expected_model=expected_model,
                          expected_transport_model=expected_transport_model)
        except Exception as exc:
            error = exc
        return transport, out, error

    def test_v2_session_roundtrip_and_clean_shutdown(self):
        transport, out, error = self.run_session()
        self.assertIsNone(error)
        self.assertEqual(transport.returncode, 0)
        self.assertEqual(transport.result['result'], 'done')
        self.assertEqual(transport.system_init['subtype'], 'init')
        self.assertEqual([x['state'] for x in transport.lifecycle],
                         ['started', 'completed'])
        self.assertEqual(json.loads((out / 'stdout.json').read_text())['result'], 'done')
        self.assertTrue((out / 'sent-daemon-frames.jsonl').is_file())
        self.assertTrue((out / 'daemon-wire.jsonl').is_file())

    def test_top_level_open_session_id_matches_qoder_1_1_87(self):
        transport, _, error = self.run_session('top_level_session')
        self.assertIsNone(error)
        self.assertEqual(transport.session_id, '11111111-2222-3333-4444-555555555555')
        self.assertEqual(transport.result['result'], 'done')
        self.assertEqual(transport.returncode, 0)

    def test_matching_session_model_is_recorded(self):
        transport, _, error = self.run_session(expected_model='hungerg')
        self.assertIsNone(error)
        self.assertEqual(transport.model_identity, {
            'requested': 'hungerg', 'actual': 'HungerG', 'match': True,
            'source': 'session system/init model'})

    def test_official_model_alias_matches_transport_id(self):
        transport, _, error = self.run_session(
            expected_model='HungerG', expected_transport_model='hmodel',
            actual_model='hmodel')
        self.assertIsNone(error)
        self.assertEqual(transport.model_identity, {
            'requested': 'HungerG', 'transport_model': 'hmodel',
            'actual': 'hmodel', 'match': True,
            'source': 'session system/init model'})

    def test_model_alias_does_not_allow_auto_fallback(self):
        transport, out, error = self.run_session(
            expected_model='HungerG', expected_transport_model='hmodel',
            actual_model='Auto')
        self.assertIsInstance(error, qd.DaemonProtocolError)
        self.assertFalse(transport.model_identity['match'])
        sent = [json.loads(line) for line in
                (out / 'sent-daemon-frames.jsonl').read_text().splitlines()]
        self.assertFalse(any(frame.get('type') == 'user' for frame in sent))

    def test_model_fallback_is_rejected_before_user_frame(self):
        transport, out, error = self.run_session(
            expected_model='HungerG', actual_model='Auto')
        self.assertIsInstance(error, qd.DaemonProtocolError)
        self.assertIn('session initialized', str(error))
        self.assertFalse(transport.model_identity['match'])
        self.assertIsNone(transport.result)
        sent = [json.loads(line) for line in
                (out / 'sent-daemon-frames.jsonl').read_text().splitlines()]
        self.assertFalse(any(frame.get('type') == 'user' for frame in sent))

    def test_auth_terminal_result_is_saved_without_user_frame(self):
        transport, out, error = self.run_session(
            'auth_required', expected_model='HungerG')
        self.assertIsNone(error)
        self.assertEqual(transport.result['terminal_reason'], 'auth_required')
        self.assertEqual(json.loads((out / 'stdout.json').read_text())['errors'],
                         ['Authentication required. Log in with qodercli login '
                          'or provide valid SDK credentials.'])
        sent = [json.loads(line) for line in
                (out / 'sent-daemon-frames.jsonl').read_text().splitlines()]
        self.assertFalse(any(frame.get('type') == 'user' for frame in sent))

    def test_permission_request_is_denied_and_stops_daemon(self):
        transport, out, error = self.run_session('permission')
        self.assertIsNotNone(error)
        self.assertIsNone(transport.result)
        self.assertEqual(len(transport.permission_denials), 1)
        self.assertEqual(transport.permission_denials[0]['tool_name'], 'Bash')
        self.assertIsNotNone(transport.returncode)
        self.assertTrue((out / 'permission-requests.jsonl').is_file())

    def test_invalid_terminal_session_fails_and_cleans_up(self):
        for mode in ('terminal_mismatch', 'missing_session'):
            with self.subTest(mode=mode):
                transport, out, error = self.run_session(mode)
                self.assertIsInstance(error, qd.DaemonProtocolError)
                self.assertIn('session_id', str(error))
                self.assertIsNone(transport.result)
                self.assertEqual(transport.returncode, 0)
                sent = [json.loads(line) for line in
                        (out / 'sent-daemon-frames.jsonl').read_text().splitlines()]
                methods = [frame.get('request', {}).get('type') for frame in sent]
                self.assertIn('daemon.close_session', methods)
                self.assertIn('daemon.shutdown', methods)

    def test_missing_required_capability_fails_closed(self):
        fake = self.root / 'missing-capability.py'
        fake.write_text('''import json,sys
f=json.loads(sys.stdin.readline())
print(json.dumps({"type":"control_response","response":{"subtype":"success",
"request_id":f["request_id"],"response":{"daemon_protocol_version":2,
"capabilities":["multi_session_v2"]}}}),flush=True)
sys.stdin.read()
''', encoding='utf-8')
        out = self.root / 'missing'
        out.mkdir()
        transport = qd.DaemonSession([sys.executable, str(fake)], cwd=self.root,
                                     env=dict(os.environ), stderr=subprocess.DEVNULL,
                                     output_dir=out).start()
        with self.assertRaisesRegex(qd.DaemonProtocolError, 'missing capabilities'):
            transport.run('task', 'contract', [])
        self.assertIsNone(transport.session_id)


if __name__ == '__main__':
    unittest.main()
