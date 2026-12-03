"""BW-CURSOR-CLI-20261203 离线回归：cursor_direct 正式直连入口。

零真实 CLI / 零网络 / 零账号：注入假 Popen + 独立临时 dispatch store，驱动
consume_for_entry → mark_running → bind_child → communicate → finish 整条生命周期。
断言：模型硬门只有 `auto`（其它值在任何副作用前拒绝、0 Popen）、argv 精确形状
（`-p --force --trust --model auto --output-format stream-json`，任务正文只走 stdin）、
outdir 必须不存在、显式 config 缺失即 fail-closed、stream-json 语义（assistant/result/
tool_call，工具 error/权限拒绝/缺失回执单独记录、正常 read 正文不误报）、无 result 载体
不绑定报告、非零退出不算协议成功、既有 Cursor 登录不被重定向、失败不假释放。
真实 Cursor 调用与账号额度由 root 本机执行验证；本文件只证明离线设计正确。
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / 'scripts'
for _p in (str(SCRIPTS), str(REPO / 'tests')):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import cursor_direct as cd          # noqa: E402
import dispatch_pool as dp          # noqa: E402
import prompt_contract as pc        # noqa: E402
from dispatch_mode_support import dispatch_mode  # noqa: E402

STAGE = 'BW-CURSOR-TEST-S1'
MODEL = 'auto'
POOL = 'cursor:auto'
SID = 'cursor-sess-1'
# 北京时间 2026-12-03 12:00（周四白天）：Cursor 无时段门，照常可派。
NOW = __import__('datetime').datetime(2026, 12, 3, 4, 0, 0,
                                       tzinfo=__import__('datetime').timezone.utc)


def report_body(workspace=None, stage=STAGE):
    lines = [pc.REPORT_START,
             f'阶段编号与执行方式：{stage}；direct。',
             f'实际项目绝对路径：{workspace}',
             '汇报时间与执行环境：offline stub']
    for h in pc.SECTION_HEADERS:
        lines.append(f'{h}\n- 字段：值')
    lines += [pc.CLOSING_LINE, pc.REPORT_END]
    return '\n'.join(lines)


def jsonl(events):
    return ('\n'.join(json.dumps(e) for e in events)).encode('utf-8')


def ev_init():
    return {'type': 'system', 'subtype': 'init', 'session_id': SID,
            'model': 'auto'}


def ev_assistant(text, sid=SID):
    return {'type': 'assistant', 'session_id': sid,
            'message': {'role': 'assistant',
                        'content': [{'type': 'text', 'text': text}]}}


def ev_tool_started(call='c1', case='readToolCall', path='a.txt'):
    return {'type': 'tool_call', 'subtype': 'started', 'call_id': call,
            'session_id': SID,
            'tool_call': {'tool': {'case': case,
                                   'value': {'args': {'path': path}}}}}


def ev_tool_done(call='c1', case='readToolCall', path='a.txt',
                 result_case='success', error=None):
    value = {'args': {'path': path},
             'result': {'result': {'case': result_case,
                                   'value': ({'error': error}
                                             if error is not None else {'ok': True})}}}
    return {'type': 'tool_call', 'subtype': 'completed', 'call_id': call,
            'session_id': SID,
            'tool_call': {'tool': {'case': case, 'value': value}}}


def ev_result(text, is_error=False, subtype='success'):
    return {'type': 'result', 'subtype': subtype, 'is_error': is_error,
            'duration_ms': 5, 'result': text, 'session_id': SID}


def success_stream(body):
    return jsonl([ev_init(), ev_assistant('preamble'),
                  ev_tool_started(), ev_tool_done(),
                  ev_assistant(body), ev_result(body)])


class FakePopen:
    def __init__(self, stdout=b'', stderr=b'', returncode=0, pid=4242,
                 timeout=False, raise_init=False, sink=None):
        self._stdout, self._stderr = stdout, stderr
        self._rc, self.pid = returncode, pid
        self._timeout = timeout
        self._raise_init = raise_init
        self.sink = sink
        self.argv = self.cwd = self.env = None
        self.returncode = None
        self.stdin_data = None
        self.killed = False

    def __call__(self, argv, *, cwd=None, stdin=None, stdout=None, stderr=None,
                 env=None):
        if self.sink is not None:
            self.sink.append(self)
        self.argv, self.cwd, self.env = list(argv), str(cwd), env
        if self._raise_init:
            raise OSError('boom before handle')
        return self

    def communicate(self, input=None, timeout=None):
        if self._timeout:
            self._timeout = False
            raise subprocess.TimeoutExpired(self.argv[0], timeout or 1)
        if input is not None:
            self.stdin_data = input
        if self.returncode is None:
            self.returncode = self._rc
        return self._stdout, self._stderr

    def kill(self):
        self.killed = True
        self.returncode = -9


class PureTests(unittest.TestCase):
    def test_build_argv_is_exact_and_model_is_pinned(self):
        self.assertEqual(cd.build_argv('/x/cursor-agent', 'auto'), [
            '/x/cursor-agent', '-p', '--force', '--trust', '--model', 'auto',
            '--output-format', 'stream-json'])
        with self.assertRaises(ValueError):
            cd.build_argv('/x/cursor-agent', 'gpt-5')

    def test_parse_success_stream(self):
        body = report_body('/w')
        parsed = cd.parse_events(success_stream(body))
        self.assertTrue(parsed['protocol_success'], parsed['parse_errors'])
        self.assertEqual(parsed['session_id'], SID)
        self.assertEqual(parsed['response_text'], body)
        self.assertTrue(parsed['execution_evidence_ok'])
        self.assertEqual(parsed['successful_tool_receipts'], ['c1'])
        self.assertEqual(parsed['observed_models'], ['auto'])

    def test_incomplete_result_and_tool_receipts_do_not_pass(self):
        result = ev_result(report_body('/w'))
        del result['is_error']
        self.assertFalse(cd.parse_events(jsonl([ev_init(), result]))['protocol_success'])
        late = cd.parse_events(jsonl([ev_result('report'), ev_assistant('extra')]))
        self.assertFalse(late['protocol_success'])
        missing_tool_result = ev_tool_done()
        missing_tool_result['tool_call']['tool']['value'].pop('result')
        parsed = cd.parse_events(jsonl([ev_tool_started(), missing_tool_result,
                                       ev_result('report')]))
        self.assertFalse(parsed['execution_evidence_ok'])
        self.assertTrue(parsed['missing_tool_receipts'])

    def test_watchdog_counts_only_complete_jsonl_events(self):
        event = jsonl([ev_init()])
        self.assertEqual(cd._json_progress_count(b'invalid\n' + event), 0)
        self.assertEqual(cd._json_progress_count(event + b'\n' + event), 1)

    def test_parse_tool_error_permission_and_missing_receipt(self):
        raw = jsonl([
            ev_init(),
            ev_tool_started('c1'), ev_tool_done('c1', result_case='error',
                                                error='boom'),
            ev_tool_started('c2'), ev_tool_done('c2', result_case='permissionDenied',
                                                error='permission denied'),
            ev_tool_started('c3'),
            ev_result('', is_error=False),
        ])
        parsed = cd.parse_events(raw)
        self.assertEqual(len(parsed['failed_tool_receipts']), 2)
        self.assertEqual(len(parsed['permission_denials']), 1)
        self.assertEqual(len(parsed['missing_tool_receipts']), 1)
        self.assertFalse(parsed['execution_evidence_ok'])
        self.assertTrue(parsed['failure_classification']['permission'])

    def test_normal_tool_output_429_is_not_misreported(self):
        raw = jsonl([
            ev_init(),
            ev_tool_started(), ev_tool_done(),
            ev_result(report_body('/w')),
        ])
        parsed = cd.parse_events(raw)
        self.assertFalse(parsed['failure_classification']['quota'])
        self.assertFalse(parsed['failure_classification']['transport'])

    def test_env_keeps_home_and_does_not_leak_credentials_to_argv(self):
        env = cd.build_subprocess_env({'HOME': '/home/u', 'PATH': '/bin',
                                       'OLDPWD': '/old'}, workspace='/w')
        self.assertEqual(env['HOME'], '/home/u')
        self.assertEqual(env['PWD'], '/w')
        self.assertNotIn('OLDPWD', env)
        argv = cd.build_argv('cursor-agent', 'auto')
        self.assertNotIn('token', ' '.join(argv).lower())


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.store = self.base / 'dispatch.sqlite3'
        self.ws = self.base / 'ws'
        self.ws.mkdir()
        self.occ_ws = self.base / 'occ-ws'
        self.occ_ws.mkdir()
        self.out = self.base / 'out'
        self.prompt = self.base / 'prompt.md'
        self.prompt.write_text('真实任务原文：只读检查并给出证据。', encoding='utf-8')
        self.sink = []
        self._mode = dispatch_mode('weak')
        self._mode.__enter__()
        self.addCleanup(self._mode.__exit__, None, None, None)

    def sha(self):
        return hashlib.sha256(self.prompt.read_bytes()).hexdigest()

    def claim(self, task='t1'):
        # 弱档纯优先级队列：层1 OpenCode DeepSeek 仍有空位时，层2 cursor 不能被
        # 直接显式 claim。测试入口不是要验证排队语义，先按真实形态占住层1。
        occ = dp.reserve(self.store, task_id='occ-open', runtime='opencode',
                         model=dp.OPENCODE_DEEPSEEK_MODEL,
                         workspace=str(self.occ_ws), prompt_sha256=self.sha(),
                         stage=STAGE, executor='opencode', now=NOW,
                         _preclaim=False)
        self.assertTrue(occ.get('allowed'), occ)
        r = dp.reserve(self.store, task_id=task, runtime='cursor', model=MODEL,
                       workspace=str(self.ws), prompt_sha256=self.sha(),
                       stage=STAGE, executor='cursor', now=NOW, _preclaim=False)
        self.assertTrue(r.get('allowed'), r)
        return r['token']

    def active(self):
        return dp.status(self.store, now=NOW)['pools'][POOL]['active']

    def run_entry(self, fake, *, task='t1', model=MODEL, cfg=None, **over):
        kwargs = dict(workspace=str(self.ws), prompt_file=self.prompt,
                      out_dir=self.out, stage=STAGE, task_id=task, model=model,
                      prompt_sha256=self.sha(), claim_token=self.claim(task),
                      now=NOW, popen_factory=fake,
                      environ={'PATH': '/bin', 'HOME': '/home/u',
                               'PWD': str(self.base)},
                      dispatch_store=self.store,
                      child_prober=lambda pid: {'state': 'dead', 'created': 'c1'})
        kwargs.update(over)
        return cd.run(cfg if cfg is not None else {'executable': sys.executable},
                      **kwargs)

    def test_rejects_other_model_before_claim_or_popen(self):
        fake = FakePopen(b'', sink=self.sink)
        out = cd.run({'executable': sys.executable}, workspace=str(self.ws),
                     prompt_file=self.prompt, out_dir=self.out, stage=STAGE,
                     task_id='t1', model='gpt-5', prompt_sha256=self.sha(),
                     now=NOW, popen_factory=fake, environ={'PATH': '/bin'},
                     dispatch_store=self.store)
        self.assertTrue(out['dispatch_failed'])
        self.assertFalse(out['sent'])
        self.assertEqual(out['reason'], 'cli_model_rejected')
        self.assertEqual(self.sink, [])
        self.assertEqual(self.active(), 0)

    def test_success_full_lifecycle_releases_own_slot(self):
        body = report_body(str(self.ws.resolve()))
        fake = FakePopen(success_stream(body), sink=self.sink)
        out = self.run_entry(fake)
        self.assertTrue(out['sent'], out)
        self.assertTrue(out['child_verified'], out)
        self.assertTrue(out['protocol_success'], out)
        self.assertTrue(out['report_bound'], out)
        self.assertTrue(out['execution_evidence_ok'], out)
        self.assertTrue(out['passed'], out)
        self.assertFalse(out['business_verified'])
        self.assertFalse(out['model_backend_identity_verified'])
        self.assertEqual(out['pool_key'], POOL)
        self.assertEqual(self.active(), 0)
        self.assertEqual(fake.argv, [sys.executable, '-p', '--force', '--trust',
                                     '--model', 'auto', '--output-format',
                                     'stream-json'])
        self.assertEqual(fake.cwd, str(self.ws.resolve()))
        self.assertEqual(fake.env['HOME'], '/home/u')
        self.assertEqual(fake.env['PWD'], fake.cwd)
        self.assertEqual(len(self.sink), 1)
        sent = fake.stdin_data
        self.assertIn(pc.REPORT_START.encode(), sent)
        self.assertIn('真实任务原文'.encode(), sent)
        self.assertIn('runtime=cursor；请求模型=auto'.encode(), sent)
        ev = out['evidence']
        for key in ('stdout_jsonl', 'stderr_log', 'events_jsonl',
                    'sent_payload_stdin', 'response_md', 'report_state',
                    'summary_json', 'request_json', 'process_json'):
            self.assertTrue(Path(ev[key]).is_file(), key)
        self.assertEqual(Path(ev['sent_payload_stdin']).read_bytes(), sent)
        summary = json.loads(Path(ev['summary_json']).read_text(encoding='utf-8'))
        self.assertFalse(summary['business_verified'])
        self.assertFalse(summary['model_backend_identity_verified'])

    def test_bind_failure_keeps_capacity_unknown(self):
        fake = FakePopen(b'', sink=self.sink)
        with mock.patch.object(dp, 'bind_child', return_value={'bound': False}):
            out = self.run_entry(fake)
        self.assertTrue(out['launch_unknown'], out)
        self.assertFalse(out['sent'])
        self.assertEqual(self.active(), 1)
        self.assertIsNone(fake.stdin_data)

    def test_missing_result_carrier_is_not_bound(self):
        raw = jsonl([ev_init(), ev_tool_started(), ev_tool_done()])
        out = self.run_entry(FakePopen(raw, sink=self.sink))
        self.assertFalse(out['protocol_success'])
        self.assertFalse(out['report_bound'])
        self.assertFalse(out['passed'])
        self.assertFalse((self.out / 'response.md').exists())
        self.assertEqual(self.active(), 0)

    def test_nonzero_exit_is_not_protocol_success(self):
        body = report_body(str(self.ws.resolve()))
        out = self.run_entry(FakePopen(success_stream(body), returncode=1,
                                       sink=self.sink))
        self.assertFalse(out['protocol_success'])
        self.assertFalse(out['passed'])
        self.assertEqual(self.active(), 0)

    def test_bounded_timeout_settles_as_failure(self):
        body = report_body(str(self.ws.resolve()))
        fake = FakePopen(success_stream(body), timeout=True, sink=self.sink)
        out = self.run_entry(fake, timeout_seconds=1)
        self.assertTrue(out['timed_out'])
        self.assertFalse(out['protocol_success'])
        self.assertFalse(out['passed'])
        self.assertTrue(fake.killed)
        self.assertEqual(self.active(), 0)

    def test_explicit_missing_config_is_fail_closed(self):
        with self.assertRaises(ValueError):
            cd.load_entry_config(str(self.base / 'no-such-cursor-entry.json'))

    def test_existing_output_dir_is_refused(self):
        self.out.mkdir()
        fake = FakePopen(b'', sink=self.sink)
        out = cd.run({'executable': sys.executable}, workspace=str(self.ws),
                     prompt_file=self.prompt, out_dir=self.out, stage=STAGE,
                     task_id='t1', model=MODEL, prompt_sha256=self.sha(),
                     now=NOW, popen_factory=fake, environ={'PATH': '/bin'},
                     dispatch_store=self.store)
        self.assertTrue(out['dispatch_failed'])
        self.assertFalse(out['sent'])
        self.assertEqual(self.sink, [])
        self.assertEqual(self.active(), 0)


if __name__ == '__main__':
    unittest.main()
