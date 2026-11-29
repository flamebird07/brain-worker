"""CN Qwen Max 弱档夜间门与 CN 尾部优先级的离线回归。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / 'scripts'
for p in (str(SCRIPTS), str(REPO / 'tests')):
    if p not in sys.path:
        sys.path.insert(0, p)

import dispatch_mode as dm  # noqa: E402
import dispatch_pool as dp  # noqa: E402
from dispatch_mode_support import dispatch_mode  # noqa: E402
import stage_selection as ss  # noqa: E402
import install_desktop_skill as installer  # noqa: E402

CODEBUDDY = 'codebuddy:glm-5.3-flash'
QMAX = 'qoder:HungerG'
CN_MAX = 'qodercn:Qwen-3.8-Max'
CN_CUSTOM_MAX = 'qodercn:Qwen-3.8-Max'
CN_DS = 'qodercn:DeepSeek-Flash'
CLAUDE = 'claude:deepseek-flash'
ZCODE = 'zcode:GLM-5.3'
OPENCODE_DS = 'opencode:deepseek-v4.1-flash-free'
NIGHT = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)
DAY = datetime(2026, 10, 8, 2, 0, 0, tzinfo=timezone.utc)
SHA = 'p' + '0' * 63


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-custom-max-')
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self._seed_n = 0
        z = mock.patch.object(dp, '_zcode_availability_blocked', lambda *a, **k: None)
        pid = mock.patch.object(dp, 'process_identity',
                                return_value={'state': 'alive', 'created': 'c1'})
        z.start()
        pid.start()
        self.addCleanup(z.stop)
        self.addCleanup(pid.stop)
        self.addCleanup(self._tmp.cleanup)
        with closing(dp.connect(self.store)) as conn:
            dp._rotation_row(conn)
            conn.execute('PRAGMA journal_mode=DELETE')

    def ws(self, tid):
        d = self.base / 'ws' / str(tid)
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    def seed(self, pk, n=1, state='reserved'):
        runtime, model = pk.split(':', 1)
        with closing(dp.connect(self.store)) as conn:
            for _ in range(n):
                self._seed_n += 1
                tok = f'tok-{self._seed_n}'
                conn.execute(
                    'INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                    'state, child_pid, reserved_at_utc) VALUES(?,?,?,?,?,?,?,?)',
                    (tok, f'task-{tok}', runtime, model, pk, state, None, dp._iso(NIGHT)))
            conn.execute('PRAGMA journal_mode=DELETE')

    def fill_above(self, pk):
        priority = dm.priority_for_pool(pk, 'weak')
        for candidate in dm.WEAK_POOL_KEYS:
            if dm.priority_for_pool(candidate, 'weak') < priority:
                active = dp.status(self.store, now=NIGHT)['pools'][candidate]['active']
                self.seed(candidate, max(0, dp.capacity_for(candidate) - active))

    def fill_except(self, pk):
        for candidate in dm.WEAK_POOL_KEYS:
            if candidate != pk:
                active = dp.status(self.store, now=NIGHT)['pools'][candidate]['active']
                self.seed(candidate, max(0, dp.capacity_for(candidate) - active))

    def select(self, requested, now):
        with closing(dp.connect(self.store)) as conn:
            elig = dp._eligible_main_forces(conn, False, now)
            return dp._select_main_force(conn, requested, now, eligible=elig)

    def reserve(self, tid, runtime, model, executor='auto', now=NIGHT, ws=None):
        return dp.reserve(self.store, task_id=tid, runtime=runtime, model=model,
                          workspace=ws or self.ws(tid), prompt_sha256=SHA, stage='s',
                          now=now, executor=executor, _preclaim=False)

    def claim(self, tid, runtime, model, executor='auto', now=NIGHT):
        return dp.select_and_claim(
            self.store, task_id=tid, runtime=runtime, model=model,
            workspace=self.ws(tid), prompt_sha256=SHA, stage='s',
            now=now, executor=executor, _preclaim=False)

    def auth(self, allowed):
        return {'selection_mode': 'auto', 'quote': '用户真实原话',
                'authorization_scope': {'task_id': 'T', 'stage': 's2'},
                'allowed_candidates': allowed}

    def plan(self, allowed, now=NIGHT):
        return ss.plan_stage_selection(
            self.auth(allowed), previous=None, store_path=self.store,
            task_id='T', stage='s2', workspace=self.ws('T'), now=now)

    def ticket(self, task='ticket', now=NIGHT):
        scope = {'task_id': task, 'stage': 's', 'chat_id': 'c',
                 'workspace': self.ws(task), 'prompt_sha256': SHA,
                 'executor': 'qodercn', 'model': 'Qwen-3.8-Max',
                 'allowed_candidates': [CN_CUSTOM_MAX]}
        with closing(dp.connect(self.store)) as conn:
            conn.execute('INSERT INTO luna_tickets(task_id, scope, state, asked_at_utc, '
                         'deadline_utc, updated_at_utc) VALUES(?,?,?,?,?,?)',
                         (task, json.dumps(scope, sort_keys=True), 'pending',
                          dp._iso(now), dp._iso(now), dp._iso(now)))
        return scope


class CustomMaxPriorityTests(_Base):
    def test_qwen_only_in_weak_after_all_other_pools(self):
        self.assertNotIn(CN_CUSTOM_MAX, dm.USER_DISABLED_POOL_KEYS)
        for mode in ('strong', 'medium'):
            self.assertNotIn(CN_CUSTOM_MAX, dm.allowed_pools_for_mode(mode))
            with dispatch_mode(mode):
                self.assertEqual(self.reserve('m', 'qodercn', 'Qwen-3.8-Max',
                                              executor='qodercn')['reason'],
                                 'mode_excluded')
        self.assertEqual(dm.priority_for_pool(CN_CUSTOM_MAX, 'weak'), 7)
        self.assertEqual(dm.priority_for_pool(CN_DS, 'weak'), 8)
        self.assertEqual(dp.capacity_for('qodercn:HungerG'), 0)
        self.assertNotIn('qodercn:HungerG', dm.WEAK_PRIORITY)

    def test_night_window_is_shanghai_inclusive_exclusive(self):
        for hour, minute, expected in ((13, 59, False), (14, 0, True), (21, 59, True),
                                       (22, 0, True), (23, 59, True), (0, 0, False),
                                       (15, 59, True), (16, 0, True)):
            now = datetime(2026, 10, 8, hour, minute, tzinfo=timezone.utc)
            self.assertEqual(dm.night_window_open(now), expected, now)
        self.assertEqual(dm.SHANGHAI_UTC_OFFSET.total_seconds(), 8 * 3600)

    def test_explicit_day_refused_and_night_claims_exact(self):
        self.fill_above(CN_CUSTOM_MAX)
        with dispatch_mode('weak'):
            for operation in (self.reserve, self.claim):
                day = operation('day', 'qodercn', 'Qwen-3.8-Max', executor='qodercn', now=DAY)
                self.assertFalse(day['allowed'], day)
                self.assertEqual(day['reason'], 'main_force_window_closed', day)
                self.assertFalse(day.get('routing_required'), day)
            night = self.reserve('night', 'qodercn', 'Qwen-3.8-Max', executor='qodercn')
            self.assertTrue(night['allowed'], night)
            self.assertEqual(night['pool_key'], CN_CUSTOM_MAX)
            self.assertIn(CN_CUSTOM_MAX, dm.window_gated_pools_for_mode('weak'))

    def test_auto_skips_qwen_by_day_and_uses_it_last_at_night(self):
        with dispatch_mode('weak'):
            day = self.claim('auto-day', 'zcode', 'GLM-5.3-Flash', now=DAY)
            self.assertTrue(day.get('routing_required'), day)
            self.assertEqual(day['selected']['pool_key'], dp.OPENCODE_GO_POOL_KEY, day)
        for pk in dm.allowed_pools_for_mode('weak'):
            if pk != CN_CUSTOM_MAX:
                self.seed(pk, dp.capacity_for(pk))
        with dispatch_mode('weak'):
            night = self.claim('auto-night', 'zcode', 'GLM-5.3-Flash', now=NIGHT)
            self.assertTrue(night.get('routing_required'), night)
            self.assertEqual(night['selected']['pool_key'], CN_CUSTOM_MAX, night)
            claimed = self.claim('exact-night', 'qodercn', 'Qwen-3.8-Max',
                                 executor='qodercn', now=NIGHT)
            self.assertTrue(claimed['allowed'], claimed)

    def test_cn_tail_capacities_and_fallbacks(self):
        self.assertEqual(dp.capacity_for(CN_CUSTOM_MAX), 2)
        self.assertEqual(dp.capacity_for(CN_DS), 2)
        self.assertEqual(dp.capacity_for(CN_CUSTOM_MAX), 2)
        self.fill_above(CN_CUSTOM_MAX)
        with dispatch_mode('weak'):
            retired = self.claim('retired', 'qodercn', 'HungerG', executor='qodercn')
            self.assertFalse(retired['allowed'], retired)
            self.assertEqual(retired['reason'], 'unknown_pool', retired)
            self.assertIsNone(retired.get('token'), retired)
            cn = self.claim('cn1', 'qodercn', 'Qwen-3.8-Max', executor='qodercn')
            self.assertTrue(cn['allowed'], cn)
            cn2 = self.claim('cn2', 'qodercn', 'Qwen-3.8-Max', executor='qodercn')
            self.assertTrue(cn2['allowed'], cn2)
            ds = self.claim('ds1', 'qodercn', 'DeepSeek-Flash', executor='qodercn')
            self.assertTrue(ds['allowed'], ds)
            self.assertEqual(ds['pool_key'], CN_DS)
            ds2 = self.claim('ds2', 'qodercn', 'DeepSeek-Flash', executor='qodercn')
            self.assertTrue(ds2['allowed'], ds2)
            self.assertEqual(self.claim('ds3', 'qodercn', 'DeepSeek-Flash',
                                        executor='qodercn')['reason'], 'capacity_full')
            self.assertEqual(self.claim('cn3', 'qodercn', 'Qwen-3.8-Max',
                                        executor='qodercn')['reason'], 'capacity_full')
        for mode in ('strong', 'medium'):
            with dispatch_mode(mode):
                out = self.claim('ds-excluded', 'qodercn', 'DeepSeek-Flash', executor='qodercn')
                self.assertEqual(out['reason'], 'mode_excluded', out)

    def test_strong_medium_unchanged_without_qwen(self):
        with dispatch_mode('strong'):
            self.assertEqual(self.claim('s', 'zcode', 'GLM-5.3', executor='auto')['selected']
                             ['pool_key'], QMAX)
        with dispatch_mode('medium'):
            self.assertEqual(self.claim('m', 'zcode', 'GLM-5.3', executor='auto')['selected']
                             ['pool_key'], QMAX)


class SameOrderAndGuardsTests(_Base):
    def test_stage_preview_and_atomic_entry_same_order(self):
        r = self.plan(dm.allowed_pools_for_mode('weak'))
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], dp.OPENCODE_GO_POOL_KEY, r)
        self.assertEqual(r['candidate_filters'][CN_CUSTOM_MAX], 'eligible', r)
        out = self.claim('t1', dp.OPENCODE_GO_RUNTIME, dp.OPENCODE_GO_MODEL)
        self.assertEqual(out['pool_key'], dp.OPENCODE_GO_POOL_KEY, out)
        self.assertEqual(out['selected'], {'runtime': dp.OPENCODE_GO_RUNTIME,
                                           'model': dp.OPENCODE_GO_MODEL}, out)

    def test_capacity_eighteen_authority(self):
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertEqual(sum(dp.MAIN_FORCE_CAPACITY.values())
                         + sum(dp.OVERFLOW_CAPACITY.values()), 18)
        self.assertEqual(sum(dp.capacity_for(k) for k in dm.ALL_POOL_KEYS), 17)
        self.assertEqual(sum(dp.capacity_for(k)
                             for k in dm.allowed_pools_for_mode('weak')), 11)
        for mode, count, slots in (('strong', 3, 4), ('medium', 3, 4), ('weak', 8, 11)):
            pools = dm.allowed_pools_for_mode(mode)
            self.assertEqual((len(pools), sum(dp.capacity_for(pk) for pk in pools)),
                             (count, slots), mode)
        self.assertIn(CN_DS, installer.HOST_EXCLUDED['qoder'])

    def test_workspace_single_write_guard_unchanged(self):
        self.fill_above(CODEBUDDY)
        shared = self.ws('shared')
        r1 = self.reserve('w1', 'codebuddy', 'glm-5.3-flash', executor='codebuddy', ws=shared)
        self.assertTrue(r1.get('allowed'), r1)
        r2 = self.reserve('w2', 'codebuddy', 'glm-5.3-flash', executor='codebuddy', ws=shared)
        self.assertFalse(r2.get('allowed'), r2)
        self.assertEqual(r2['reason'], 'workspace_in_flight')

    def test_unknown_inflight_still_holds_capacity(self):
        self.fill_except(CN_CUSTOM_MAX)
        self.seed(CN_CUSTOM_MAX, 2, state='unknown')
        with dispatch_mode('weak'):
            r = self.claim('u', 'qodercn', 'Qwen-3.8-Max', executor='qodercn')
            self.assertEqual(r['reason'], 'capacity_full', r)


class LegacyAndTicketTests(_Base):
    def legacy_claim(self, task):
        self.fill_above(CN_CUSTOM_MAX)
        with dispatch_mode('weak'):
            claim = self.reserve(task, 'qodercn', 'Qwen-3.8-Max', executor='qodercn')
        self.assertTrue(claim['allowed'], claim)
        return claim['token']

    def consume(self, task, token, **changes):
        args = dict(task_id=task, runtime='qodercn', model='Qwen-3.8-Max',
                    workspace=self.ws(task), prompt_sha256=SHA, stage='s',
                    claim_token=token, wrapper_pid=4321, wrapper_created='c1', now=NIGHT)
        args.update(changes)
        return dp.consume_for_entry(self.store, **args)

    def test_legacy_exact_claim_consumes_once_and_finishes(self):
        for mode in dm.MODES:
            task = 'legacy-' + mode
            token = self.legacy_claim(task)
            out = self.consume(task, token)
            self.assertTrue(out['allowed'], out)
            duplicate = self.consume(task, token)
            self.assertFalse(duplicate['allowed'], duplicate)
            self.assertFalse(duplicate.get('capacity_released'))
            bound = dp.bind_child(self.store, token, child_pid=9876, child_created='child',
                                  wrapper_pid=4321, wrapper_created='c1', now=NIGHT)
            self.assertTrue(bound['bound'], bound)
            with mock.patch.object(dp, 'process_identity',
                                   return_value={'state': 'dead', 'created': None}):
                ended = dp.finish(self.store, token, terminal='finished', success=True,
                                  wrapper_pid=4321, wrapper_created='c1', now=NIGHT)
            self.assertTrue(ended['released'], ended)

    def test_legacy_claim_drift_and_workspace_guard_remain(self):
        token = self.legacy_claim('old')
        for drift in ({'task_id': 'wrong'}, {'runtime': 'qoder'}, {'model': 'HungerG'},
                      {'workspace': self.ws('wrong')}, {'prompt_sha256': 'wrong'},
                      {'stage': 'wrong'}, {'chat_id': 'wrong'}):
            self.assertEqual(self.consume('old', token, **drift)['reason'], 'claim_invalid')
        with closing(dp.connect(self.store)) as conn:
            dp._insert_claim(conn, task_id='other', stage='s', chat_id=None,
                             runtime='qodercn', model='Qwen-3.8-Max', pk=CN_CUSTOM_MAX,
                             workspace=self.ws('old'), prompt_sha256=SHA,
                             token=None, now=NIGHT, origin='offline-legacy-fixture')
        self.assertEqual(self.consume('old', token)['reason'], 'workspace_in_flight')

    def test_running_unknown_and_reserved_never_mutated_by_refusal(self):
        for state in dp.ACTIVE_STATES:
            self.seed(CN_CUSTOM_MAX, state=state)
        with closing(dp.connect(self.store)) as conn:
            before = [tuple(row) for row in conn.execute('SELECT * FROM attempts')]
        with dispatch_mode('weak'):
            for now in (DAY,):
                self.assertEqual(self.reserve('new', 'qodercn', 'Qwen-3.8-Max',
                                              executor='qodercn', now=now)['reason'],
                                 'main_force_window_closed')
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual([tuple(row) for row in conn.execute('SELECT * FROM attempts')], before)

    def test_claim_due_rechecks_window_and_consumes_at_night(self):
        self.fill_above(CN_CUSTOM_MAX)
        scope = self.ticket()
        with dispatch_mode('weak'), mock.patch.object(dp, 'LUNA_DISABLED', False):
            for now, expected in ((DAY, 'main_force_window_closed'),
                                  (NIGHT, 'domestic_reclaim')):
                out = dp.claim_due(self.store, task_id='ticket', scope=scope,
                                   now=now, _preclaim=False)
                if expected == 'domestic_reclaim':
                    self.assertTrue(out['claimed'], out)
                    self.assertEqual(out['pool_key'], CN_CUSTOM_MAX)
                else:
                    self.assertTrue(out['main_force_window_closed'], out)
                    self.assertEqual(out['state'], 'pending', out)
                    self.assertFalse(out['claimed'], out)

    def test_claim_due_luna_gate_remains_after_policy(self):
        self.ticket()
        with mock.patch.object(dp, 'LUNA_DISABLED', True):
            out = dp.claim_due(self.store, task_id='ticket', now=NIGHT, _preclaim=False)
        self.assertEqual(out['reason'], 'luna_disabled', out)
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(conn.execute('SELECT state FROM luna_tickets').fetchone()[0],
                             'pending')

    def test_formal_cn_entry_mode_and_window_refusal_before_config(self):
        import qoder_direct as qd
        prompt = self.base / 'prompt.txt'
        prompt.write_text('offline refusal', encoding='utf-8')
        missing_cfg = str(self.base / 'no-such-cn-config.json')
        for mode, now, reason in (('strong', NIGHT, 'mode_excluded'),
                                  ('medium', NIGHT, 'mode_excluded'),
                                  ('weak', DAY, 'main_force_window_closed')):
            output = self.base / f'output-{mode}'
            argv = ['qoder_direct.py', '--runtime', 'qodercn', '--model', 'Qwen-3.8-Max',
                    '--workspace', self.ws('entry'), '--prompt-file', str(prompt),
                    '--stage', 's', '--output-dir', str(output), '--dispatch-store', self.store,
                    '--cn-config', missing_cfg, '--tools', 'Read']
            stdout = io.StringIO()
            window = mock.patch.object(
                qd.dmode, 'window_blocks_for_mode',
                side_effect=lambda pk, _now, m: m == 'weak' and pk == CN_CUSTOM_MAX)
            with dispatch_mode(mode), mock.patch.object(sys, 'argv', argv), window, \
                    mock.patch.object(qd.subprocess, 'Popen') as popen, redirect_stdout(stdout):
                code = qd.main()
            self.assertEqual(code, 2)
            receipt = json.loads(stdout.getvalue())
            self.assertFalse(receipt['sent'], receipt)
            self.assertEqual(receipt['reason'], reason, receipt)
            popen.assert_not_called()
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
