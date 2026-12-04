"""Offline Codex entry tests with a temporary pool and a synthetic CLI."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import codex_direct as cd
import dispatch_mode as dm
import dispatch_pool as dp
import entry_runtime_probe as erp
import prompt_contract as pc
import stage_selection as ss
import worker_status_widget as wsw
from dispatch_mode_support import dispatch_mode


class CodexDirectTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp).resolve()
        self.store = self.root / 'pool.db'
        self.quota = self.root / 'quota.db'
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        self.other = self.root / 'other'
        self.other.mkdir()
        self.prompt = self.root / 'prompt.txt'
        self.prompt.write_bytes('合成任务\r\n'.encode())
        self.out = self.root / 'output'
        self.facts = dict(task_id='COD-1', stage='S1', workspace=str(self.workspace),
                          prompt_sha256=pc.sha256_hex(self.prompt.read_bytes()),
                          runtime=dp.CODEX_RUNTIME, model=dp.CODEX_MODEL)
        self.enterContext(patch.dict(os.environ, {'BRAIN_WORKER_QUOTA_STORE': str(self.quota)}))
        self.enterContext(dispatch_mode('strong'))
        with contextlib.closing(dp.connect(self.store)) as conn:
            dp._rotation_row(conn)

    def reserve(self, **overrides):
        return dp.reserve(self.store, executor='codex', **(self.facts | overrides))

    def run_entry(self, cfg=None, **overrides):
        return cd.run({'executable': sys.executable} if cfg is None else cfg, **({
            'workspace': self.workspace, 'prompt_file': self.prompt, 'out_dir': self.out,
            'stage': 'S1', 'task_id': 'COD-1', 'model': cd.MODEL, 'dispatch_store': self.store,
        } | overrides))

    def test_exact_pool_has_one_independent_slot_in_strong_only(self):
        for mode in ('medium', 'weak'):
            with self.subTest(mode=mode), dispatch_mode(mode):
                self.assertNotIn(dp.CODEX_POOL_KEY, dm.allowed_pools_for_mode(mode))
                self.assertEqual(self.reserve()['reason'], dp.MODE_EXCLUDED)
        self.assertEqual(dm.priority_for_pool(dp.CODEX_POOL_KEY, 'strong'), 4)
        claim = self.reserve()
        self.assertTrue(claim['allowed'], claim)
        snapshot = dp.status(self.store)
        self.assertEqual(snapshot['pools'][dp.CODEX_POOL_KEY],
                         {'capacity': 1, 'active': 1, 'free': 0})
        self.assertEqual(snapshot['domestic']['active'], 0)
        denied = self.reserve(task_id='COD-2', workspace=str(self.other))
        self.assertEqual(denied['reason'], 'capacity_full')

    def test_legacy_sol_child_occupies_slot_until_settled(self):
        with contextlib.closing(dp.connect(self.store)) as conn:
            legacy = dp._insert_claim(
                conn, task_id='previous', stage='S1', chat_id=None,
                prompt_sha256=self.facts['prompt_sha256'], workspace=str(self.other),
                runtime='codex', model='gpt-6.2-sol', pk=dp.LEGACY_CODEX_POOL_KEY,
                token=None, now=dp.utcnow(), origin='test_history')
            conn.execute('UPDATE attempts SET child_pid=? WHERE token=?', (os.getpid(), legacy))
        self.assertEqual(self.reserve()['reason'], 'capacity_full')
        snap = dp.status(self.store)
        self.assertEqual(snap['pools'][dp.CODEX_POOL_KEY]['free'], 0)
        self.assertEqual(snap['domestic']['active'], 0)
        self.assertEqual(wsw.read_snapshot(self.store)['codex_active'], 1)

    def test_select_and_claim_mode_exclusion_and_unknown_fail_closed(self):
        for mode in ('strong', 'medium', 'weak'):
            with self.subTest(mode=mode), dispatch_mode(mode):
                for api in (dp.reserve, dp.select_and_claim):
                    for runtime, model, executor, reason in (
                        ('codex', 'gpt-6.2-sol', 'codex', 'unknown_pool'),
                        ('codex', 'typo', 'auto', 'unknown_pool'),
                        ('luna', 'native', 'codex', 'luna_disabled'),
                        ('unregistered', 'unknown', 'auto', 'unknown_pool'),
                    ):
                        result = api(self.store, executor=executor, **(self.facts | {
                            'runtime': runtime, 'model': model,
                        }))
                        self.assertEqual(result['reason'], reason, result)
                claim = dp.select_and_claim(self.store, executor='codex', **self.facts)
                if mode == 'strong':
                    self.assertTrue(claim['allowed'], claim)
                    dp.finish(self.store, claim['token'], terminal='cancelled')
                else:
                    self.assertEqual(claim['reason'], dp.MODE_EXCLUDED)

    def test_auto_stage_uses_codex_last_even_with_domestic_budget_full(self):
        auth = {
            'selection_mode': 'auto', 'quote': '授权强档四个模型',
            'authorization_scope': {'task_id': 'COD-1', 'stage': 'S1'},
            'allowed_candidates': list(dm.allowed_pools_for_mode('strong')),
        }
        args = dict(store_path=self.store, quota_store=self.quota, task_id='COD-1',
                    stage='S1', workspace=str(self.workspace))
        with patch.object(erp, 'probe_runtime', return_value=erp.PRESENT):
            preview = ss.plan_stage_selection(auth, **args)
            self.assertIsNotNone(preview['selected'], preview)
            self.assertEqual(preview['selected']['pool_key'], dp.QMAX_POOL_KEY, preview)
            with dispatch_mode('weak'):
                weak = ss.plan_stage_selection(auth, **args)
            self.assertEqual(weak['candidate_filters'][dp.CODEX_POOL_KEY], dp.MODE_EXCLUDED)
            with contextlib.closing(dp.connect(self.store)) as conn, conn:
                for i in range(dp.DOMESTIC_TOTAL_CAPACITY):
                    dp._insert_claim(conn, task_id=f'legacy-{i}', stage='S1', chat_id=None,
                                     prompt_sha256='test', workspace=str(self.other / str(i)),
                                     runtime='qoder', model='Qwen3.8-Max', pk='qoder:Qwen3.8-Max',
                                     token=None, now=dp.utcnow(), origin='test_history')
            receipt = ss.plan_and_claim_stage(auth, prompt_sha256=self.facts['prompt_sha256'],
                                              **args)
            self.assertEqual(receipt['selected']['pool_key'], dp.CODEX_POOL_KEY, receipt)
            self.assertTrue(receipt['dispatch_claim']['allowed'], receipt)
            self.assertTrue(dp.status(self.store)['domestic']['full'])

    def test_claim_token_binds_prompt_and_workspace_and_can_only_be_consumed_once(self):
        claim = self.reserve()
        token = claim['token']
        for facts in (self.facts | {'prompt_sha256': 'wrong'},
                      self.facts | {'model': 'gpt-6.2-sol'}):
            result = dp.consume_for_entry(self.store, claim_token=token, executor='codex', **facts)
            self.assertEqual(result['reason'], 'claim_invalid')
        other = dp.reserve(self.store, executor='auto', **(self.facts | {
            'task_id': 'other', 'runtime': dp.CURSOR_RUNTIME, 'model': dp.CURSOR_MODEL,
        }))
        self.assertEqual(other['reason'], 'workspace_in_flight')
        with dispatch_mode('strong'):
            self.assertTrue(dp.consume_for_entry(self.store, claim_token=token, executor='codex',
                                                 **self.facts)['allowed'])
        duplicate = dp.consume_for_entry(self.store, claim_token=token, executor='codex',
                                         **self.facts)
        self.assertEqual(duplicate['reason'], 'consume_conflict')

    def test_widget_preserves_domestic_count_and_idle_protection(self):
        self.reserve()
        for mode in dm.MODES:
            with self.subTest(mode=mode), dispatch_mode(mode):
                snap = wsw.read_snapshot(self.store)
                rows = [r for r in snap['rows'] if r['pool_key'] == dp.CODEX_POOL_KEY]
                if mode == 'strong':
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]['state'], 'reserved')
                    self.assertTrue(rows[0]['participates'])
                else:
                    self.assertEqual(rows, [])
                self.assertEqual(snap['codex_active'], 1)
                self.assertEqual(snap['domestic_active'], 0)
                self.assertEqual(snap['retired_active'], 0)
                self.assertEqual(wsw.IdleShutdownController()._classify(snap)[0], 'busy')

    def test_wrong_config_or_cli_model_and_missing_cli_have_no_side_effects(self):
        args = ['--workspace', str(self.workspace), '--prompt-file', str(self.prompt),
                '--output-dir', str(self.out), '--stage', 'S1', '--task-id', 'COD-1',
                '--dispatch-store', str(self.store)]
        with patch.object(cd, 'load_entry_config') as load, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cd.main(args + ['--model', 'gpt-6.2-sol', '--model', cd.MODEL]), 2)
            load.assert_not_called()
        with patch.object(cd.subprocess, 'Popen') as launch:
            for result in (
                self.run_entry(model='GPT-6.2-SOL'),
                self.run_entry({'executable': sys.executable, 'model': 'gpt-6.2-sol'}),
                self.run_entry({'executable': str(self.root / 'missing')}),
                self.run_entry(timeout_seconds=0),
            ):
                self.assertFalse(result['sent'], result)
            launch.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertEqual(dp.status(self.store)['pools'][dp.CODEX_POOL_KEY]['active'], 0)

    def test_start_failure_releases_its_consumed_claim(self):
        claim = self.reserve()
        with patch.object(cd.subprocess, 'Popen', side_effect=PermissionError):
            result = self.run_entry(claim_token=claim['token'])
        self.assertFalse(result['sent'])
        self.assertEqual(result['capacity_release']['terminal'], 'start_failed')
        self.assertTrue(result['capacity_release']['released'])

    def run_synthetic(self, code, **overrides):
        # Real OS lifecycle with an offline Python child. Only the runtime launch
        # is replaced, leaving argv, cwd, stdin, claim binding and SQLite real.
        launch = subprocess.Popen
        def synthetic_cli(argv, **kwargs):
            self.assertEqual(argv, cd.build_argv(sys.executable, cd.MODEL))
            self.assertEqual(argv[1:6], ['exec', '--model', cd.MODEL, '--json', '--ephemeral'])
            self.assertEqual(argv.count('--model'), 1)
            self.assertEqual(argv[-1], '-')
            self.assertEqual(kwargs['cwd'], str(self.workspace))
            return launch([sys.executable, '-c', code], **kwargs)
        with patch.object(cd.subprocess, 'Popen', side_effect=synthetic_cli) as popen:
            result = self.run_entry(**overrides)
        popen.assert_called_once()
        return result

    def test_formal_entry_sends_exact_payload_and_releases_on_success(self):
        report = pc.NINE_SECTION_TEMPLATE.replace('阶段编号与执行方式：', '阶段编号与执行方式：S1')
        report = report.replace('实际项目绝对路径：', f'实际项目绝对路径：{self.workspace}')
        report = report.replace('汇报时间与执行环境：', '汇报时间与执行环境：offline')
        events = [
            {'type': 'thread.started', 'thread_id': 'stub'},
            {'type': 'turn.started', 'model': cd.MODEL},
            {'type': 'item.completed', 'item': {'type': 'command_execution',
                                                'status': 'completed', 'exit_code': 0}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': report}},
            {'type': 'turn.completed'},
        ]
        raw = '\n'.join(json.dumps(event, ensure_ascii=True) for event in events)
        code = ('import sys\n'
                f'assert sys.stdin.buffer.read().endswith({self.prompt.read_bytes()!r})\n'
                f'print({raw!r})\n')
        result = self.run_synthetic(code, claim_token=self.reserve()['token'])
        self.assertTrue(result['passed'], result)
        self.assertFalse(result['business_verified'])
        self.assertEqual((self.out / 'response.md').read_bytes(), report.encode())
        request = json.loads((self.out / 'request.json').read_bytes())
        self.assertEqual(request['prompt_sha256'], self.facts['prompt_sha256'])
        self.assertEqual(request['sent_payload_sha256'],
                         pc.sha256_hex((self.out / 'sent-payload-stdin.bin').read_bytes()))

    def test_cli_quota_failure_is_preserved_and_releases_without_retry(self):
        raw = '{"type":"turn.failed","error":{"message":"HTTP 429: usage limit"}}'
        result = self.run_synthetic(f'import sys; print({raw!r}); sys.exit(1)')
        self.assertFalse(result['passed'], result)
        self.assertEqual(result['exit_code'], 1)
        self.assertTrue(result['capacity_release']['released'])
        self.assertEqual(result['errors'][0]['error']['message'], 'HTTP 429: usage limit')
        self.assertEqual((self.out / 'stdout.jsonl').read_bytes().strip(), raw.encode())

    def test_timeout_reaps_child_and_releases_without_retry(self):
        result = self.run_synthetic('import time; time.sleep(30)', timeout_seconds=1)
        self.assertEqual(result['reason'], 'wall_clock_timeout')
        self.assertFalse(result['passed'])
        self.assertTrue(result['capacity_release']['released'], result)

    def test_model_drift_in_cli_events_fails_even_with_zero_exit(self):
        events = '{"type":"turn.started","model":"gpt-6.2-sol"}\n{"type":"turn.completed"}'
        result = self.run_synthetic(f'print({events!r})')
        self.assertEqual(result['reason'], 'model_mismatch')
        self.assertFalse(result['protocol_success'])
        self.assertTrue(result['capacity_release']['released'])


if __name__ == '__main__':
    unittest.main()
