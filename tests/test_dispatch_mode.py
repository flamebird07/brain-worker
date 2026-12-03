"""dispatch_mode 直接离线回归（BW-MANUAL-THREE-MODE-CLOSEOUT-20261023）。

只测 scripts/dispatch_mode.py 的策略事实与状态文件读写：默认 weak、缺文件/畸形 JSON/
非对象/非法值/不可读路径的安全回落、三档允许集/优先级表/时段门、Claude 高峰门依赖
加载/运行异常时 **fail-closed**（当作窗口关闭，绝不 fail-open），以及必查项「一次
reserve / select-and-claim / consume / claim-due 裁决内档位只读一次、切档不令同一事务
前后不一致」的确认。

绝不读写真实用户档位文件（tests/conftest.py 已把默认路径指到临时目录内不存在的文件；
本文件另用显式临时路径/临时 store），绝不 Popen 真实 CLI、绝不联网、绝不碰凭据。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / 'scripts'
for p in (str(SCRIPTS), str(REPO / 'tests')):
    if p not in sys.path:
        sys.path.insert(0, p)

import dispatch_mode as dm  # noqa: E402
import dispatch_pool as dp  # noqa: E402
from dispatch_mode_support import dispatch_mode  # noqa: E402

T0 = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)    # 北京 23:00 周四（夜窗内 + claude 离峰）
PEAK_AM = datetime(2026, 10, 8, 2, 0, 0, tzinfo=timezone.utc)   # 北京 10:00 周四（claude 高峰）
PEAK_PM = datetime(2026, 10, 8, 7, 0, 0, tzinfo=timezone.utc)   # 北京 15:00 周四（claude 高峰）
LUNCH = datetime(2026, 10, 8, 4, 30, 0, tzinfo=timezone.utc)    # 北京 12:30 周四（claude 离峰）
WEEKEND = datetime(2026, 10, 10, 2, 0, 0, tzinfo=timezone.utc)  # 北京 10:00 周六（claude 全天开）
HOLIDAY = datetime(2026, 10, 1, 3, 0, 0, tzinfo=timezone.utc)   # 北京 11:00（法定假日，claude 开）
IN_2200 = datetime(2026, 10, 8, 14, 0, 0, tzinfo=timezone.utc)    # 北京 22:00（夜窗含）
OUT_2159 = datetime(2026, 10, 8, 13, 59, 0, tzinfo=timezone.utc)  # 北京 21:59（夜窗外）
IN_0759 = datetime(2026, 10, 8, 23, 59, 0, tzinfo=timezone.utc)   # 北京 次日 07:59（夜窗内）
OUT_0800 = datetime(2026, 10, 9, 0, 0, 0, tzinfo=timezone.utc)    # 北京 08:00（夜窗不含）

THREE_POOLS = {'zcode:GLM-5.3', 'claude:deepseek-flash',
               'qoder:Qwen4-Max-Preview'}
SONUS_KEY = 'qoder:Sonus'
STRONG_POOLS = THREE_POOLS | {SONUS_KEY}
WEAK_POOLS = {
    'opencode:deepseek-v4.1-flash-free', 'cursor:auto',
    'codebuddy:glm-5.3-flash',
    'claude:deepseek-flash', 'zcode:GLM-5.3-Flash',
    'qodercn:Qwen-3.8-Max', 'qodercn:DeepSeek-Flash'}
ALL_POLICY_POOLS = WEAK_POOLS | {
    'codebuddy:deepseek-v4.1-flash', 'qoder:Qwen3.8-Flash',
    'qodercn:Qwen3.8-Flash', 'zcode:GLM-5.3', 'qoder:Qwen4-Max-Preview'}


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-dm-state-')
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def test_missing_file_falls_back_to_default_weak(self):
        missing = self.base / 'missing.json'
        record = dm.load_mode(missing)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['source'], 'default')
        self.assertIsNone(record['error'])
        self.assertIsNone(record['raw_mode'])
        self.assertEqual(record['default_mode'], 'weak')
        self.assertFalse(missing.exists())  # 永不因读而建文件
        self.assertEqual(dm.current_mode(missing), 'weak')

    def test_corrupt_json_falls_back_to_weak(self):
        p = self.base / 'corrupt.json'
        p.write_text('{not json', encoding='utf-8')
        record = dm.load_mode(p)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['source'], 'error_fallback')
        self.assertEqual(record['error'], 'malformed_json')

    def test_non_object_json_falls_back_to_weak(self):
        p = self.base / 'array.json'
        p.write_text('[1, 2]', encoding='utf-8')
        record = dm.load_mode(p)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['error'], 'not_an_object')

    def test_invalid_mode_value_falls_back_to_weak(self):
        p = self.base / 'ultra.json'
        p.write_text('{"mode": "ultra"}', encoding='utf-8')
        record = dm.load_mode(p)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['source'], 'error_fallback')
        self.assertEqual(record['error'], 'invalid_mode')
        self.assertEqual(record['raw_mode'], 'ultra')

    def test_non_string_mode_falls_back_to_weak(self):
        p = self.base / 'number.json'
        p.write_text('{"mode": 3}', encoding='utf-8')
        record = dm.load_mode(p)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['error'], 'invalid_mode')
        self.assertIsNone(record['raw_mode'])

    def test_unreadable_path_falls_back_to_weak(self):
        directory = self.base / 'unreadable'
        directory.mkdir()
        record = dm.load_mode(directory)
        self.assertEqual(record['mode'], 'weak')
        self.assertEqual(record['source'], 'error_fallback')
        self.assertEqual(record['error'], 'unreadable')

    def test_valid_file_loads_with_normalization(self):
        p = self.base / 'ok.json'
        p.write_text('{"mode": "  Strong  "}', encoding='utf-8')
        record = dm.load_mode(p)
        self.assertEqual(record['mode'], 'strong')
        self.assertEqual(record['source'], 'file')
        self.assertIsNone(record['error'])

    def test_policy_snapshot_and_cli_expose_current_weak_candidates(self):
        p = self.base / 'mode.json'
        dm.save_mode('weak', p)
        expected = dm.allowed_pools_for_mode('weak')
        snapshot = dm.policy_snapshot(p)
        self.assertEqual(snapshot['allowed_pools'], list(expected))
        self.assertEqual(snapshot['priorities'], dm.priority_map_for_mode('weak'))
        self.assertFalse(snapshot['pure_priority_queue'])
        self.assertEqual(snapshot['window_gated_pools'], [dm.QMAX_CN_CUSTOM_POOL_KEY])
        env = dict(os.environ, BRAIN_WORKER_DISPATCH_MODE_FILE=str(p))
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / 'dispatch_mode.py'), '--json'],
            env=env, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, '')
        self.assertEqual(json.loads(proc.stdout), snapshot)

    def test_policy_snapshot_preserves_error_fallback(self):
        p = self.base / 'broken.json'
        p.write_text('{bad json', encoding='utf-8')
        snapshot = dm.policy_snapshot(p)
        self.assertEqual(snapshot['dispatch_mode'], 'weak')
        self.assertEqual(snapshot['dispatch_mode_source'], 'error_fallback')
        self.assertEqual(snapshot['dispatch_mode_error'], 'malformed_json')
        self.assertEqual(snapshot['allowed_pools'], list(dm.WEAK_POOL_KEYS))

    def test_save_rejects_invalid_mode_without_touching_path(self):
        for bad in ('ultra', '', None, 3):
            with self.assertRaises(ValueError, msg=repr(bad)):
                dm.save_mode(bad, self.base / 'never.json')
        self.assertEqual(list(self.base.iterdir()), [])

    def test_save_is_atomic_and_loads_back(self):
        p = self.base / 'dispatch-mode.json'
        record = dm.save_mode('medium', p)
        self.assertEqual(record['mode'], 'medium')
        self.assertEqual(record['source'], 'file')
        loaded = dm.load_mode(p)
        self.assertEqual(loaded['mode'], 'medium')
        # 原子写：同目录绝不残留 .dispatch-mode-*.tmp 半成品。
        self.assertEqual([x.name for x in self.base.iterdir()],
                         ['dispatch-mode.json'])

    def test_current_mode_rereads_file_every_call(self):
        # conftest 已把默认 env 指向不存在的文件（→ weak）；本用例经 env 覆盖到真实
        # 临时文件，验证 current_mode 每次现读、绝不 import 时缓存。
        with dispatch_mode('strong') as path:
            self.assertEqual(dm.current_mode(), 'strong')
            dm.save_mode('medium', path)
            self.assertEqual(dm.current_mode(), 'medium')
            dm.save_mode('weak', path)
            self.assertEqual(dm.current_mode(), 'weak')
        self.assertEqual(dm.current_mode(), 'weak')  # env 恢复后回到缺文件默认


class ModePolicyTests(unittest.TestCase):
    def test_mode_constants(self):
        self.assertEqual(dm.MODES, ('strong', 'medium', 'weak'))
        self.assertEqual(dm.DEFAULT_MODE, 'weak')

    def test_normalize_mode(self):
        self.assertEqual(dm.normalize_mode('Strong'), 'strong')
        self.assertEqual(dm.normalize_mode(' MEDIUM '), 'medium')
        self.assertEqual(dm.normalize_mode('weak'), 'weak')
        for bad in ('ultra', '', '  ', None, 3, b'weak'):
            self.assertEqual(dm.normalize_mode(bad), 'weak', repr(bad))

    def test_allowed_sets_per_mode(self):
        # Sonus 从所有档位去除；strong/medium 可新派集合均为 3 池。
        self.assertEqual(set(dm.allowed_pools_for_mode('strong')), THREE_POOLS)
        self.assertEqual(set(dm.allowed_pools_for_mode('medium')), THREE_POOLS)
        # Qwen Max 与 CN DeepSeek 仅属 weak；codebuddy deepseek、zcode:GLM-5.3、
        # 两 Flash 仍不在弱档。
        self.assertEqual(set(dm.allowed_pools_for_mode('weak')), WEAK_POOLS)
        for m in ('strong', 'medium', 'weak'):
            self.assertNotIn(SONUS_KEY, dm.allowed_pools_for_mode(m), m)
        # 非法档位按默认 weak 口径给弱档 7 池；缺省读当前档（conftest 隔离下 weak）。
        self.assertEqual(set(dm.allowed_pools_for_mode('ultra')), WEAK_POOLS)
        self.assertEqual(set(dm.allowed_pools_for_mode()), WEAK_POOLS)

    def test_strong_priority_table(self):
        # 强档新派：国际 Qoder Qwen4-Max-Preview 第一，Claude 第二，ZCode 最后。
        self.assertEqual(dm.priority_map_for_mode('strong'), {
            SONUS_KEY: 1,
            'zcode:GLM-5.3': 3,
            'claude:deepseek-flash': 2,
            'qoder:Qwen4-Max-Preview': 1,
        })
        # medium/weak 层表完全不含 Sonus（档位排除，绝不给层号）。
        self.assertNotIn(SONUS_KEY, dm.priority_map_for_mode('medium'))
        self.assertNotIn(SONUS_KEY, dm.priority_map_for_mode('weak'))
        self.assertIsNone(dm.priority_for_pool(SONUS_KEY, 'medium'))
        self.assertIsNone(dm.priority_for_pool(SONUS_KEY, 'weak'))
        self.assertEqual(dm.priority_for_pool(SONUS_KEY, 'strong'), 1)

    def test_medium_priority_table(self):
        self.assertEqual(dm.priority_map_for_mode('medium'), {
            'qoder:Qwen4-Max-Preview': 1,
            'claude:deepseek-flash': 2,
            'zcode:GLM-5.3': 3,
        })

    def test_weak_priority_table(self):
        self.assertEqual(dm.priority_map_for_mode('weak'), {
            'opencode:deepseek-v4.1-flash-free': 1,
            'cursor:auto': 2,
            'codebuddy:glm-5.3-flash': 3,
            'claude:deepseek-flash': 4,
            'zcode:GLM-5.3-Flash': 5,
            'qodercn:Qwen-3.8-Max': 6,
            'qodercn:DeepSeek-Flash': 7,
        })

    def test_priority_maps_are_copies(self):
        first = dm.priority_map_for_mode('weak')
        first['claude:deepseek-flash'] = 99
        self.assertEqual(dm.priority_map_for_mode('weak')['claude:deepseek-flash'], 4)

    def test_pool_key_literals_match_dispatch_pool(self):
        # 键名漂移守卫：dispatch_mode 的独立字面量必须与 dispatch_pool 真实池表一致。
        # ALL_POOL_KEYS 为全档位策略池并集 12 池（weak 7 池 + 其余 5 池）。
        self.assertEqual(set(dm.ALL_POOL_KEYS),
                         set(dp.WEAK_POOL_KEYS)
                         | ((set(dp.MAIN_FORCE_KEYS) | set(dp.OVERFLOW_KEYS))
                            - set(dp.WEAK_POOL_KEYS)
                            - set(dm.STRONG_ONLY_POOL_KEYS)))
        self.assertTrue(set(dm.ALL_POOL_KEYS) <= set(dp.CAPACITY))
        self.assertTrue(set(dm.STRONG_ONLY_POOL_KEYS) <= set(dp.CAPACITY))
        # KNOWN = 策略并集 ∪ strong 专属 Sonus（12 池）；MAIN|OVERFLOW 正常池枚举与 KNOWN 相等。
        self.assertEqual(set(dm.KNOWN_POLICY_POOL_KEYS),
                         ALL_POLICY_POOLS | {SONUS_KEY})
        self.assertEqual(set(dp.MAIN_FORCE_KEYS) | set(dp.OVERFLOW_KEYS),
                         set(dm.KNOWN_POLICY_POOL_KEYS))
        self.assertIn(dp.ZCODE_FLASH_POOL_KEY, dp.CAPACITY)
        self.assertIn(dp.ZCODE_FLASH_POOL_KEY, dp.MAIN_FORCE_KEYS)
        self.assertEqual(set(dm.NARROW_POOL_KEYS), THREE_POOLS)
        self.assertEqual(set(dm.STRONG_POOL_KEYS), STRONG_POOLS)
        self.assertEqual(dm.STRONG_ONLY_POOL_KEYS, (SONUS_KEY,))
        self.assertEqual(dm.SONUS_POOL_KEY, dp.SONUS_POOL_KEY)
        self.assertEqual(dp.capacity_for(SONUS_KEY), 1)
        self.assertNotIn(SONUS_KEY, dp.LEGACY_RETIRED_POOL_KEYS)
        # Sonus 绝不吃任何 Qwen Max 限额标记/窗口池（不连坐 Max 夜间门/限额标记）。
        self.assertNotIn(SONUS_KEY, dp.QUOTA_LIMITABLE_POOLS)
        self.assertNotIn(SONUS_KEY, dp.QUOTA_LIMIT_WINDOW_POOLS)
        self.assertNotIn(SONUS_KEY, dm.MAX_POOL_KEYS)
        self.assertEqual(set(dm.MAX_POOL_KEYS),
                         {'qoder:Qwen4-Max-Preview', 'qodercn:Qwen-3.8-Max'})
        # 物理总 18，策略并集 12 池容量合计 17；弱档 7 池容量合计 10。
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertEqual(dp.capacity_for('zcode:GLM-5.3-Flash'), 1)
        self.assertEqual(dp.capacity_for('opencode-go:hungerg-free'), 0)
        self.assertIn('opencode-go:hungerg-free', dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertEqual(dp.capacity_for('qoder:HungerG'), 0)
        self.assertIn('qoder:HungerG', dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertEqual(dp.capacity_for('qodercn:HungerG'), 0)
        self.assertIn('qodercn:HungerG', dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertEqual(dp.capacity_for('qodercn:DeepSeek-Flash'), 2)
        self.assertEqual(len(dm.ALL_POOL_KEYS), 12)
        self.assertEqual(len(set(dm.ALL_POOL_KEYS)), 12)
        all_slots = sum(dp.capacity_for(k) for k in dm.ALL_POOL_KEYS)
        self.assertEqual(all_slots, 17, all_slots)
        weak_slots = sum(dp.capacity_for(k) for k in dm.WEAK_POOL_KEYS)
        self.assertEqual(weak_slots, 10, weak_slots)

    def test_gated_pools_per_mode(self):
        self.assertEqual(tuple(dm.window_gated_pools_for_mode('strong')), ())
        self.assertEqual(set(dm.window_gated_pools_for_mode('medium')),
                         {'qoder:Qwen4-Max-Preview', 'claude:deepseek-flash'},
                         'medium')
        self.assertEqual(tuple(dm.window_gated_pools_for_mode('weak')),
                         (dm.QMAX_CN_CUSTOM_POOL_KEY,), 'weak')

    def test_night_window_boundaries(self):
        # 北京 22:00（含）开、21:59 关；08:00（不含）关、07:59 开。
        self.assertTrue(dm.night_window_open(IN_2200))
        self.assertFalse(dm.night_window_open(OUT_2159))
        self.assertTrue(dm.night_window_open(IN_0759))
        self.assertFalse(dm.night_window_open(OUT_0800))
        self.assertTrue(dm.night_window_open(T0))
        self.assertFalse(dm.night_window_open(PEAK_AM))

    def test_strong_mode_has_no_windows(self):
        # BW-STRONG-SONUS-20261024：strong 对 Sonus 同样不加任何时段门。
        # BW-WEAK-RESTRUCTURE-20261116: 覆盖面改为全档位策略池并集 12 池 + Sonus。
        for now in (PEAK_AM, PEAK_PM, LUNCH, T0, WEEKEND, OUT_0800):
            for pk in ALL_POLICY_POOLS | {SONUS_KEY}:
                self.assertFalse(dm.window_blocks_for_mode(pk, now, 'strong'),
                                 (pk, now))

    def test_medium_weak_windows(self):
        maxes = ('qoder:Qwen4-Max-Preview',)
        ungated = ('zcode:GLM-5.3', 'codebuddy:deepseek-v4.1-flash',
                   'opencode:deepseek-v4.1-flash-free',
                   'codebuddy:glm-5.3-flash', 'qoder:Qwen3.8-Flash',
                   'qodercn:Qwen3.8-Flash', 'qodercn:DeepSeek-Flash')
        for pk in maxes:
            for now in (PEAK_AM, LUNCH, WEEKEND, OUT_0800):
                self.assertTrue(dm.window_blocks_for_mode(pk, now, 'medium'),
                               (pk, 'medium', now))
            self.assertFalse(dm.window_blocks_for_mode(pk, T0, 'medium'), (pk,))
        for pk in ungated + maxes + (dm.CLAUDE_POOL_KEY,):
            for now in (PEAK_AM, LUNCH, WEEKEND, OUT_0800, T0):
                self.assertFalse(dm.window_blocks_for_mode(pk, now, 'weak'),
                                 (pk, 'weak', now))
        for now in (PEAK_AM, LUNCH, WEEKEND, OUT_0800):
            self.assertTrue(dm.window_blocks_for_mode(
                dm.QMAX_CN_CUSTOM_POOL_KEY, now, 'weak'), now)
        for now in (IN_2200, IN_0759, T0):
            self.assertFalse(dm.window_blocks_for_mode(
                dm.QMAX_CN_CUSTOM_POOL_KEY, now, 'weak'), now)
        self.assertFalse(dm.window_blocks_for_mode(
            dm.QMAX_CN_CUSTOM_POOL_KEY, T0, 'medium'))
        self.assertTrue(
            dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, PEAK_AM, 'medium'), 'medium')
        self.assertTrue(
            dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, PEAK_PM, 'medium'), 'medium')
        for now in (LUNCH, T0, WEEKEND, HOLIDAY):
            self.assertFalse(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, now, 'medium'),
                ('medium', now))
        for pk in ungated:
            for now in (PEAK_AM, T0, WEEKEND):
                self.assertFalse(dm.window_blocks_for_mode(pk, now, 'medium'),
                                 (pk, 'medium', now))


class ClaudeGateFailClosedTests(unittest.TestCase):
    """必查项 1：Claude 高峰门依赖（deepseek_offpeak）加载/运行异常时必须
    fail-closed（当作窗口关闭），绝不 fail-open。"""

    def test_dependency_import_failure_closes_window(self):
        with unittest.mock.patch.dict(sys.modules, {'deepseek_offpeak': None}):
            self.assertFalse(dm._claude_peak_open(T0))
            # 即便此刻本应离峰放行（北京 23:00），依赖坏了也一律当作窗口关闭。
            # BW-WEAK-TIER-ENFORCE-20261122：weak 纯优先级队列无时段门——fail-closed
            # 语义只属于 medium（weak 的 window_blocks_for_mode 恒 False）。
            for now in (T0, LUNCH):
                self.assertTrue(
                    dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, now, 'medium'), now)
            # strong 档不调用该门：依赖故障绝不波及 strong 的「无门」口径。
            self.assertFalse(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, T0, 'strong'))

    def test_dependency_runtime_failure_closes_window(self):
        import deepseek_offpeak as offpeak
        with unittest.mock.patch.object(offpeak, 'can_dispatch',
                                        side_effect=RuntimeError('boom')):
            self.assertFalse(dm._claude_peak_open(T0))
            self.assertTrue(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, T0, 'medium'))
            self.assertTrue(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, PEAK_AM, 'medium'))

    def test_gate_delegates_to_offpeak_when_healthy(self):
        import deepseek_offpeak as offpeak
        with unittest.mock.patch.object(offpeak, 'can_dispatch',
                                        return_value=False):
            self.assertFalse(dm._claude_peak_open(T0))
            self.assertTrue(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, T0, 'medium'))
        with unittest.mock.patch.object(offpeak, 'can_dispatch',
                                        return_value=True):
            self.assertTrue(dm._claude_peak_open(PEAK_AM))
            self.assertFalse(
                dm.window_blocks_for_mode(dm.CLAUDE_POOL_KEY, PEAK_AM, 'medium'))
        # 真实纯时间判定：工作日高峰关、午休/夜间/周末/假日开。
        self.assertFalse(dm._claude_peak_open(PEAK_AM))
        self.assertFalse(dm._claude_peak_open(PEAK_PM))
        self.assertTrue(dm._claude_peak_open(LUNCH))
        self.assertTrue(dm._claude_peak_open(T0))
        self.assertTrue(dm._claude_peak_open(WEEKEND))
        self.assertTrue(dm._claude_peak_open(HOLIDAY))

    def test_gate_dependency_failure_does_not_leak_to_other_pools(self):
        # Max 的夜间门与其它池的「无门」都不依赖 deepseek_offpeak：
        # 依赖故障只关 claude 一个池。
        with unittest.mock.patch.dict(sys.modules, {'deepseek_offpeak': None}):
            self.assertTrue(
                dm.window_blocks_for_mode('qoder:Qwen4-Max-Preview', PEAK_AM,
                                          'medium'))
            self.assertFalse(
                dm.window_blocks_for_mode('qoder:Qwen4-Max-Preview', T0, 'medium'))
            for pk in ('zcode:GLM-5.3',
                       'qodercn:Qwen3.8-Flash'):
                self.assertFalse(
                    dm.window_blocks_for_mode(pk, PEAK_AM, 'medium'), pk)
        # BW-WEAK-TIER-ENFORCE-20261122：weak 纯队列无门——依赖故障不影响其恒 False。
        for pk in ('qoder:Qwen4-Max-Preview', 'claude:deepseek-flash'):
            self.assertFalse(dm.window_blocks_for_mode(pk, PEAK_AM, 'weak'), pk)


class _AdjudicationBase(unittest.TestCase):
    """单次裁决只读一次档位的共用脚手架：独立临时 store + 真实 workspace 目录。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-dm-single-')
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self.saved_env = os.environ.pop('BRAIN_WORKER_DISPATCH_STORE', None)
        if self.saved_env is not None:
            self.addCleanup(os.environ.__setitem__,
                            'BRAIN_WORKER_DISPATCH_STORE', self.saved_env)

    def _ws(self, task):
        d = self.base / 'ws' / str(task)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _counting_current_mode(self):
        """包装 dm.current_mode 计数（真实读文件，只记录调用次数与返回值）。"""
        original = dm.current_mode
        calls = []

        def counting():
            value = original()
            calls.append(value)
            return value

        return calls, counting

    def _reserve(self, task, runtime, model, executor, glm=False):
        r = dp.reserve(self.store, task_id=task, runtime=runtime, model=model,
                       workspace=str(self._ws(task)), prompt_sha256='p',
                       executor=executor, codebuddy_glm_allowed=glm,
                       now=T0, _preclaim=False)
        self.assertTrue(r.get('reserved') or r.get('allowed'), (task, r))
        return r


class SingleModeReadPerAdjudicationTests(_AdjudicationBase):
    """必查项 2：reserve / select-and-claim / consume / claim-due 一次事务内档位
    **只读一次**并全程线程传递——切档只影响下一次裁决，绝不令同一事务前后不一致。"""

    def test_reserve_reads_mode_exactly_once(self):
        # 中档 T0 为北京 23:00 夜窗内，真实 reserve 国际 Qoder Qwen4-Max-Preview。
        calls, counting = self._counting_current_mode()
        with dispatch_mode('medium'), \
                unittest.mock.patch.object(dm, 'current_mode', counting):
            r = self._reserve('r1', 'qoder', 'Qwen4-Max-Preview', 'qoder')
        self.assertTrue(r.get('reserved') or r.get('allowed'), r)
        self.assertEqual(calls, ['medium'], calls)

    def test_select_and_claim_reads_mode_exactly_once(self):
        # 中档请求 ZCode，AUTO 路由到同档优先的国际 Qwen4-Max-Preview；整段只读一次档位。
        calls, counting = self._counting_current_mode()
        with dispatch_mode('medium'), \
                unittest.mock.patch.object(dm, 'current_mode', counting):
            r = dp.select_and_claim(self.store, task_id='s1', runtime='zcode',
                                    model='GLM-5.3', executor='auto',
                                    workspace=str(self._ws('s1')),
                                    prompt_sha256='p', now=T0, _preclaim=False)
        self.assertTrue(r.get('routing_required'), r)
        self.assertEqual(r['selected']['pool_key'], 'qoder:Qwen4-Max-Preview', r)
        self.assertEqual(calls, ['medium'], calls)

    def test_consume_reads_mode_exactly_once(self):
        # 中档真实 reserve + consume 国际 Qoder Qwen4-Max-Preview。
        with dispatch_mode('medium'):
            tok = self._reserve('c1', 'qoder', 'Qwen4-Max-Preview', 'qoder')['token']
        calls, counting = self._counting_current_mode()
        with dispatch_mode('medium'), \
                unittest.mock.patch.object(dm, 'current_mode', counting):
            out = dp.consume_for_entry(self.store, task_id='c1',
                                       runtime='qoder', model='Qwen4-Max-Preview',
                                       workspace=str(self._ws('c1')),
                                       prompt_sha256='p', claim_token=tok,
                                       wrapper_pid=4321, wrapper_created='w1',
                                       now=T0)
        self.assertTrue(out['allowed'], out)
        self.assertEqual(calls, ['medium'], calls)

    def test_claim_due_reads_mode_exactly_once(self):
        # Luna 状态机回归只在测试进程内显式解锁（与 test_dispatch_pool.py 同口径），
        # 用后恢复真值；生产常量仍固定禁用。
        saved_disabled = dp.LUNA_DISABLED
        had_cap = dp.LUNA_KEY in dp.CAPACITY
        saved_cap = dp.CAPACITY.get(dp.LUNA_KEY)
        dp.LUNA_DISABLED = False
        dp.CAPACITY[dp.LUNA_KEY] = None

        def _restore_luna():
            dp.LUNA_DISABLED = saved_disabled
            if had_cap:
                dp.CAPACITY[dp.LUNA_KEY] = saved_cap
            else:
                dp.CAPACITY.pop(dp.LUNA_KEY, None)

        self.addCleanup(_restore_luna)
        # 物理总容量 18：按各池真实登记槽位填满，验证 claim-due 的总额守卫与
        # 同一裁决内只读一次档位。历史/禁用池登记也照常计入真实在途。
        with closing(dp.connect(self.store)) as conn:
            i = 0
            for pool, cap in dp.CAPACITY.items():
                if not cap:
                    continue
                runtime, model = pool.split(':', 1)
                for _ in range(cap):
                    tok = f'full-{i}'
                    conn.execute(
                        'INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                        'state, reserved_at_utc) VALUES(?,?,?,?,?,?,?)',
                        (tok, tok, runtime, model, pool, 'reserved', dp._iso(T0)))
                    i += 1
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM attempts WHERE state IN "
                "('reserved','running','unknown')").fetchone()['n']
        self.assertEqual(active, dp.DOMESTIC_TOTAL_CAPACITY, active)
        scope = {'task_id': 'L', 'stage': 's1', 'chat_id': 'c1',
                 'workspace': str(self._ws('L')), 'prompt_sha256': 'p' * 64}
        asked = dp.ask_record(self.store, task_id='L', scope=scope,
                              ask_message_id='m1', now=T0)
        self.assertTrue(asked['recorded'], asked)
        # 未到期裁决（not_due 分支同样先完成整段回收/档位裁决再判断 deadline）。
        calls, counting = self._counting_current_mode()
        with unittest.mock.patch.object(dm, 'current_mode', counting):
            r = dp.claim_due(self.store, task_id='L',
                             now=T0 + timedelta(seconds=10), _preclaim=False)
        self.assertFalse(r['claimed'], r)
        self.assertTrue(r.get('not_due'), r)
        self.assertEqual(calls, ['weak'], calls)


class SonusRemoved20261115Tests(_AdjudicationBase):
    """BW-QWEN4-SONUS-REMOVE-20261115：Sonus 从所有档位去除新派的离线回归。

    口径：SONUS_TEMP_DISABLED=True（持久事实）——三档（含 strong）可新派集合全部剔除
    Sonus；AUTO/显式 reserve/select-and-claim/claim-due/正式入口一律 mode_excluded
    （sent=false、零新占位、文案明确「removed from new dispatch ... user instruction」）；
    strong 新派 3 池/4 槽；容量登记/优先级表历史层号/物理总容量 18/历史 attempt
    全部保留；遗留 reserved 的 Sonus 精确 claim 不再放行
    consume（安全释放 start_failed，真实释放、不泄漏容量）；running/unknown 在途不追杀、
    不假释放。"""

    def test_flag_and_registration_facts(self):
        self.assertTrue(dm.SONUS_TEMP_DISABLED)
        # 登记全部保留：池字面量、独立 1 槽、优先级表历史层号、非 legacy/retired。
        self.assertEqual(dm.SONUS_POOL_KEY, 'qoder:Sonus')
        self.assertEqual(dp.capacity_for(SONUS_KEY), 1)
        self.assertEqual(dm.STRONG_PRIORITY[SONUS_KEY], 1)
        self.assertNotIn(SONUS_KEY, dp.LEGACY_RETIRED_POOL_KEYS)
        # Sonus 去除后 strong/medium 均为 3 池/4 槽，weak 为 7 池/10 槽。
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertEqual(sum(dp.capacity_for(k)
                             for k in dm.allowed_pools_for_mode('strong')), 4)
        self.assertEqual(sum(dp.capacity_for(k)
                             for k in dm.allowed_pools_for_mode('medium')), 4)
        self.assertEqual(sum(dp.capacity_for(k)
                             for k in dm.allowed_pools_for_mode('weak')), 10)
        self.assertEqual(len(dm.allowed_pools_for_mode('strong')), 3)
        self.assertEqual(len(dm.allowed_pools_for_mode('medium')), 3)
        self.assertEqual(len(dm.allowed_pools_for_mode('weak')), 7)
        # 强档无时段门。Sonus 的历史层号不参与派发。
        strong = dm.priority_map_for_mode('strong')
        self.assertEqual(strong[SONUS_KEY], 1)
        self.assertEqual(strong['zcode:GLM-5.3'], 3)
        self.assertEqual(strong['claude:deepseek-flash'], 2)
        self.assertEqual(strong[dm.QMAX_INTL_POOL_KEY], 1)
        self.assertNotIn(dm.QMAX_CN_POOL_KEY, strong)
        self.assertEqual(tuple(dm.window_gated_pools_for_mode('strong')), ())
        for m in ('strong', 'medium', 'weak'):
            self.assertNotIn(SONUS_KEY, dm.allowed_pools_for_mode(m), m)

    def test_all_modes_explicit_sonus_refused_with_zero_placeholders(self):
        for m in ('strong', 'medium', 'weak'):
            with dispatch_mode(m):
                r = dp.reserve(self.store, task_id=f'x-{m}', runtime='qoder',
                               model='Sonus', workspace=str(self._ws(f'x-{m}')),
                               prompt_sha256='p', executor='qoder', now=T0)
            self.assertFalse(r.get('allowed'), (m, r))
            self.assertFalse(r.get('sent'), (m, r))
            self.assertIsNone(r.get('token'), (m, r))
            self.assertEqual(r.get('reason'), 'mode_excluded', (m, r))
            # 去除文案：明确写 removed from new dispatch（用户指令），绝不伪装成
            # 额度/认证/时段/容量问题。
            self.assertIn('removed from new dispatch', r['reasons'][0], (m, r))
            self.assertIn('user instruction', r['reasons'][0], (m, r))
            with closing(dp.connect(self.store)) as conn:
                n = conn.execute('SELECT COUNT(*) AS n FROM attempts').fetchone()['n']
            self.assertEqual(n, 0, (m, n))

    def test_strong_auto_routes_zcode_to_available_hungerg(self):
        # 强档 AUTO 应把 ZCode 入口的请求路由给空闲的国际 Qoder HungerG。
        with dispatch_mode('strong'):
            r = dp.select_and_claim(self.store, task_id='a1', runtime='zcode',
                                    model='GLM-5.3', executor='auto',
                                    workspace=str(self._ws('a1')),
                                    prompt_sha256='p', now=T0, _preclaim=False)
        self.assertTrue(r.get('routing_required'), r)
        self.assertEqual(r['selected']['pool_key'], dm.QMAX_INTL_POOL_KEY, r)

    def test_legacy_reserved_sonus_claim_released_not_consumed(self):
        # 去除前合法取得且仍 reserved 的精确 Sonus claim：consume 不再放行（BW-QWEN4-
        # SONUS-REMOVE-20261115 删除 sonus_legacy_reserved 例外）——本 token reserved 被
        # 安全释放为 start_failed（真实释放、不泄漏容量），绝不 mark running。
        # 用开关临时回 False 真实 reserve 出该遗留 claim（走完整校验，避免直插漂移），
        # 再回 True 消费——绝不放开去除期间的新 reserve。
        with dispatch_mode('strong'), \
                unittest.mock.patch.object(dm, 'SONUS_TEMP_DISABLED', False):
            r = dp.reserve(self.store, task_id='se1', runtime='qoder',
                           model='Sonus', workspace=str(self._ws('se1')),
                           prompt_sha256='p', executor='qoder', now=T0)
        self.assertTrue(r.get('allowed'), r)
        tok = r['token']
        self.assertTrue(dm.SONUS_TEMP_DISABLED)  # 消费时开关已回到去除口径
        with dispatch_mode('strong'):
            out = dp.consume_for_entry(self.store, task_id='se1', runtime='qoder',
                                       model='Sonus', workspace=str(self._ws('se1')),
                                       prompt_sha256='p', claim_token=tok,
                                       wrapper_pid=4321, wrapper_created='w1', now=T0)
        self.assertFalse(out.get('allowed'), out)
        self.assertEqual(out.get('reason'), 'mode_excluded', out)
        self.assertTrue(out.get('capacity_released'), out)
        with closing(dp.connect(self.store)) as conn:
            row = conn.execute('SELECT state FROM attempts WHERE token=?',
                               (tok,)).fetchone()
        self.assertEqual(row['state'], 'start_failed', row)

    def test_legacy_running_sonus_kept_untouched(self):
        # 真实在途 running 的 Sonus 遗留：不追杀、不假释放——重复启动只被拒绝，占位
        # 与计数保持原状，等待自然终态结算。
        with closing(dp.connect(self.store)) as conn:
            conn.execute(
                'INSERT INTO attempts(token, task_id, runtime, model, pool_key, state, '
                "reserved_at_utc, started_at_utc) VALUES(?,?,?,?,?,?,?,?)",
                ('sonus-run-tok', 'se2', 'qoder', 'Sonus',
                 dp.SONUS_POOL_KEY, 'running', dp._iso(T0), dp._iso(T0)))
        conn = dp.connect(self.store)
        self.assertEqual(dp._domestic_active(conn), 1)
        self.assertEqual(dp._count_active(conn, SONUS_KEY), 1)
        # 自然终态结算照常（reserved CAS 取消路径真实释放）。
        finish = dp.finish(self.store, token='sonus-run-tok',
                           terminal='cancelled', now=T0)
        self.assertTrue(finish.get('released'), finish)

    def test_strong_claim_due_never_lands_sonus(self):
        import json
        scope = {'task_id': 'cd', 'stage': 's', 'chat_id': 'c',
                 'workspace': str(self._ws('cd')), 'prompt_sha256': 'p' * 64,
                 'allowed_candidates': [SONUS_KEY]}
        with closing(dp.connect(self.store)) as conn:
            conn.execute('INSERT INTO luna_tickets(task_id, scope, state, '
                         'asked_at_utc, deadline_utc, updated_at_utc) '
                         'VALUES(?,?,?,?,?,?)',
                         ('cd', json.dumps(scope, sort_keys=True), 'pending',
                          dp._iso(T0), dp._iso(T0), dp._iso(T0)))
        with dispatch_mode('strong'), \
                unittest.mock.patch.object(dp, 'LUNA_DISABLED', False):
            out = dp.claim_due(self.store, task_id='cd', now=T0, _preclaim=False)
        # Sonus 不在任何档位可派集合 → claim-due 绝不落 Sonus（改落当前 strong 档
        # 下一可用主力或如实失败，绝不新派 Sonus）。
        self.assertNotEqual(out.get('pool_key'), SONUS_KEY, out)

    def test_other_mode_excluded_pools_release_semantics_unchanged(self):
        """对照：非 Sonus 的 mode_excluded 池 consume 仍按既有语义把本 token reserved
        释放为 start_failed 并拒绝——Sonus 去除不影响该口径。
        BW-WEAK-RESTRUCTURE-20261116: CodeBuddy 两模型已从所有档位移除新派资格，改用
        zcode:GLM-5.3（strong/medium 可新派、weak mode_excluded）复现同一条 release
        语义：strong 真实 reserve → 切 weak 消费 → mode_excluded + start_failed。"""
        with dispatch_mode('strong'):
            r = dp.reserve(self.store, task_id='z1', runtime='zcode',
                           model='GLM-5.3',
                           workspace=str(self._ws('z1')), prompt_sha256='p',
                           executor='zcode', now=T0)
        self.assertTrue(r.get('allowed'), r)
        tok = r['token']
        with dispatch_mode('weak'):
            out = dp.consume_for_entry(self.store, task_id='z1', runtime='zcode',
                                       model='GLM-5.3',
                                       workspace=str(self._ws('z1')),
                                       prompt_sha256='p', claim_token=tok,
                                       wrapper_pid=5321, wrapper_created='c1', now=T0)
        self.assertFalse(out.get('allowed'), out)
        self.assertEqual(out.get('reason'), 'mode_excluded', out)
        self.assertTrue(out.get('capacity_released'), out)
        with closing(dp.connect(self.store)) as conn:
            state = conn.execute('SELECT state FROM attempts WHERE token=?',
                                 (tok,)).fetchone()['state']
        self.assertEqual(state, 'start_failed', state)


class Qwen4RenameLegacyCompatTests(_AdjudicationBase):
    """旧 Qoder 池键兼容回归。

    口径：旧 Qwen Max 键与 qodercn:HungerG 均以 0 容量 legacy-retired 登记——
    任何新派一律拒绝；旧池在途 attempt 继续安全计数（计入物理总守卫 18）并可自然
    终态结算，绝不丢失；带短横线的 qodercn:Qwen-3.8-Max 仍为独立 weak-only 夜间池。
    """

    def test_legacy_registration_facts(self):
        for legacy in (dm.QMAX_INTL_LEGACY_POOL_KEY, dm.QMAX_CN_LEGACY_POOL_KEY,
                       dm.QMAX_INTL_RETIRED_POOL_KEY, dm.QMAX_CN_RETIRED_POOL_KEY,
                       dm.QMAX_CN_POOL_KEY):
            self.assertIn(legacy, dp.LEGACY_RETIRED_POOL_KEYS)
            self.assertIn(legacy, dp.QWEN_MAX_LEGACY_POOL_KEYS)
            self.assertEqual(dp.capacity_for(legacy), 0)
            self.assertNotIn(legacy, dm.MAX_POOL_KEYS)
            for m in ('strong', 'medium', 'weak'):
                self.assertNotIn(legacy, dm.allowed_pools_for_mode(m), (m, legacy))
        # 国际 Qwen4-Max-Preview 1 槽且在强/中档（不在弱档）；CN HungerG 已 0 容量 retired。
        self.assertEqual(dp.capacity_for(dm.QMAX_INTL_POOL_KEY), 1)
        self.assertEqual(dp.capacity_for(dm.QMAX_CN_POOL_KEY), 0)
        self.assertIn(dm.QMAX_INTL_POOL_KEY, dm.allowed_pools_for_mode('strong'))
        self.assertIn(dm.QMAX_INTL_POOL_KEY, dm.allowed_pools_for_mode('medium'))
        self.assertNotIn(dm.QMAX_INTL_POOL_KEY, dm.allowed_pools_for_mode('weak'))
        self.assertEqual(dm.QMAX_INTL_POOL_KEY, 'qoder:Qwen4-Max-Preview')
        self.assertEqual(dm.QMAX_CN_POOL_KEY, 'qodercn:HungerG')
        # 带短横线自定义池独立保留：weak 专属夜间池，不与旧内置名冲突。
        self.assertEqual(dm.QMAX_CN_CUSTOM_POOL_KEY, 'qodercn:Qwen-3.8-Max')
        self.assertNotIn(dm.QMAX_CN_CUSTOM_POOL_KEY, dm.USER_DISABLED_POOL_KEYS)
        self.assertIn(dm.QMAX_CN_CUSTOM_POOL_KEY, dm.allowed_pools_for_mode('weak'))
        self.assertNotIn(dm.QMAX_CN_CUSTOM_POOL_KEY,
                         dm.allowed_pools_for_mode('strong'))
        self.assertNotIn(dm.QMAX_CN_CUSTOM_POOL_KEY,
                         dm.allowed_pools_for_mode('medium'))
        self.assertNotEqual(dm.QMAX_CN_CUSTOM_POOL_KEY, dm.QMAX_CN_POOL_KEY)

    def test_legacy_pool_no_new_dispatch(self):
        for legacy in (dm.QMAX_INTL_LEGACY_POOL_KEY, dm.QMAX_CN_LEGACY_POOL_KEY,
                       dm.QMAX_INTL_RETIRED_POOL_KEY, dm.QMAX_CN_RETIRED_POOL_KEY,
                       dm.QMAX_CN_POOL_KEY):
            runtime, model = legacy.split(':', 1)
            r = dp.reserve(self.store, task_id=f'lx-{model}', runtime=runtime,
                           model=model, workspace=str(self._ws(f'lx-{model}')),
                           prompt_sha256='p', executor=runtime, now=T0)
            self.assertFalse(r.get('allowed'), (legacy, r))
            self.assertFalse(r.get('sent'), (legacy, r))
            self.assertIsNone(r.get('token'), (legacy, r))
        with closing(dp.connect(self.store)) as conn:
            n = conn.execute('SELECT COUNT(*) AS n FROM attempts').fetchone()['n']
        self.assertEqual(n, 0)

    def test_legacy_inflight_counts_and_settles(self):
        # 旧池在途 attempt：安全计数（计入物理总守卫）且可自然终态结算，绝不丢失。
        with closing(dp.connect(self.store)) as conn:
            conn.execute(
                'INSERT INTO attempts(token, task_id, runtime, model, pool_key, state, '
                "reserved_at_utc, started_at_utc) VALUES(?,?,?,?,?,?,?,?)",
                ('legacy-run', 'lgt1', 'qoder', 'Qwen3.8-Max',
                 'qoder:Qwen3.8-Max', 'running', dp._iso(T0), dp._iso(T0)))
        conn = dp.connect(self.store)
        self.assertEqual(dp._domestic_active(conn), 1)
        self.assertEqual(dp._count_active(conn, 'qoder:Qwen3.8-Max'), 1)
        # 旧池在途占位参与总守卫：物理总 18——连同旧池直插满 18 行后，新国内
        # claim 被拒；改在 strong 档验证 capacity_full 总守卫。
        with closing(conn):
            for i in range(17):
                conn.execute(
                    'INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                    "state, reserved_at_utc) VALUES(?,?,?,?,?,?,?)",
                    (f'fill-{i}', f'fill-{i}', 'zcode', 'GLM-5.3',
                     'zcode:GLM-5.3', 'reserved', dp._iso(T0)))
        with dispatch_mode('strong'):
            r = dp.reserve(self.store, task_id='blocked', runtime='zcode',
                           model='GLM-5.3', workspace=str(self._ws('blocked')),
                           prompt_sha256='p', executor='zcode', now=T0)
        self.assertFalse(r.get('allowed'), r)
        self.assertEqual(r.get('reason'), 'capacity_full', r)
        self.assertTrue(r.get('domestic_full'), r)
        # 自然终态结算照常（真实释放、计数随之下降）。
        finish = dp.finish(self.store, token='legacy-run',
                           terminal='cancelled', now=T0)
        self.assertTrue(finish.get('released'), finish)
        self.assertEqual(dp._domestic_active(dp.connect(self.store)), 17)

    def test_custom_max_weak_night_identity_preserved(self):
        # Qwen Max 为 weak 专属夜间池；规划阶段已确定精确池时按计划原子预留，
        # 夜间可消费，强/中档不再放行。
        with dispatch_mode('weak'):
            r = dp.reserve(self.store, task_id='cm1', runtime='qodercn',
                           model='Qwen-3.8-Max', workspace=str(self._ws('cm1')),
                           prompt_sha256='p', executor='qodercn', now=T0,
                           _planned_mode='weak')
        self.assertTrue(r.get('allowed'), r)
        tok = r['token']
        with dispatch_mode('weak'):
            out = dp.consume_for_entry(
                self.store, task_id='cm1', runtime='qodercn',
                model='Qwen-3.8-Max', workspace=str(self._ws('cm1')),
                prompt_sha256='p', claim_token=tok,
                wrapper_pid=7321, wrapper_created='k1', now=T0)
        self.assertTrue(out.get('allowed'), out)


if __name__ == '__main__':
    unittest.main()
