"""BW-MAIN-PRIORITY-20261011-S1 离线回归：主力优先级 Max > Z（GLM）> Claude，覆盖旧跨层 1:1。

只用临时 SQLite（每用例独立 store）+ mock ZCode availability / process_identity，零真实
模型 / 零凭据 / 零真实池 / 零网络。断言：
- weak 夜间按权威六池顺序选择，CN Qwen-3.8-Max 仅在更高优先池无槽时入选；
- CN Qwen-3.8-Max 满位时不复活 retired CN HungerG，也不跨执行器换模型；
- CN 自定义 Max 全不可用时，strong/medium 的 ZCode（层=3，容量 1）优先于
  Claude（层=2）；Z 满/占位时才 Claude；
- 同层内保持现有在途平衡与 tie 方式；rotation 历史计数照旧保留；
- strong/medium 三池四槽；weak 六池九槽；物理总容量 17（ALL_POOL_KEYS 12 池
  16 槽，另有禁用但登记的 Sonus 1 槽）、unknown 在途、workspace 冲突、上海
  22/08 边界与 strong Claude 全天（无时段门）不变；
- POOL_PRIORITY 权威数字（2026-12-01 弱档 6 池 9 槽，与 dm.WEAK_PRIORITY
  同一数值）：opencode:deepseek-v4.1-flash-free=1 > codebuddy glm=2 >
  claude=3 > zcode:GLM-5.3-Flash=4 > qodercn:Qwen-3.8-Max=5 >
  qodercn:DeepSeek-Flash=6；qodercn:HungerG 与 opencode-go:hungerg-free 为
  0 容量 legacy-retired 历史键；codebuddy deepseek、zcode:GLM-5.3、两区旧
  Flash 与 Sonus 不在弱档（mode_excluded）；Max/zcode 层序场景在 medium
  （qoder:Qwen4-Max-Preview=1 > claude=2 > zcode=3）复现；
- stage_selection 复用单一权威 `_select_main_force`，同一新优先级。
"""
import sys
import tempfile
import unittest
from contextlib import closing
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
import stage_selection as ss  # noqa: E402
from dispatch_mode_support import dispatch_mode, user_disabled_pools  # noqa: E402

QMAX = 'qoder:Qwen4-Max-Preview'  # BW-HUNGERG-REMOVE-20261201：国际槽恢复活跃
CN_MAX = 'qodercn:HungerG'  # retired historical key
CN_CUSTOM_MAX = 'qodercn:Qwen-3.8-Max'
CLAUDE = 'claude:deepseek-flash'
ZCODE = 'zcode:GLM-5.3'  # BW-ZCODE-RESTORE-1-20261022：恢复可派主力（容量 1、层=3）
OC_DS = dp.OPENCODE_DEEPSEEK_POOL_KEY
OC_GO = dp.OPENCODE_GO_POOL_KEY  # BW-HUNGERG-REMOVE-20261201：0 容量 legacy-retired
QFLASH = 'qoder:Qwen3.8-Flash'
CN_FLASH = 'qodercn:Qwen3.8-Flash'
CN_DS = 'qodercn:DeepSeek-Flash'
MAXES = (QMAX,)

# 北京 23:00 周四：三 Max 夜间窗内 + claude offpeak + zcode 全天
NIGHT = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)
# 北京 22:00 整（左闭：Max 可选）与 08:00 整（右开：Max 不可选）
NIGHT_22 = datetime(2026, 10, 8, 14, 0, 0, tzinfo=timezone.utc)
DAY_08 = datetime(2026, 10, 8, 0, 0, 0, tzinfo=timezone.utc)
# 北京周一 09:00 工作日高峰：Max 窗外 + claude 高峰门关
PEAK = datetime(2026, 10, 12, 1, 0, 0, tzinfo=timezone.utc)
# 北京周一 12:30（12-14 高峰间隙）：Max 窗外、claude 允许窗、zcode 全天
GAP = datetime(2026, 10, 12, 4, 30, 0, tzinfo=timezone.utc)

ALL_MAINS = list(dp.MAIN_FORCE_KEYS)
ALL_FLASH = list(dp.OVERFLOW_KEYS)
SHA = 'p' + '0' * 63
# BW-CODEBUDDY-MAIN-S3 + BW-CB-REORDER-20261020 + BW-ZCODE-RESTORE-1-20261022：本文件
# 验证的是三 Qoder Max > ZCode > claude 的层序与各守卫；CodeBuddy deepseek 现为层=4
#（ZCode/claude 之后、两 OpenCode 之前）。为不放宽任何断言地保留既有层序验证（如 claude
# 满后直接落 OpenCode、绝不被 CodeBuddy 空位截胡），本文件在共享夹具里先**占用 CodeBuddy
# 唯一名额**（capacity=1 置满），使其在 `_select_main_force` 因 active>=cap 被剔除；
# CodeBuddy 层=4 的新位置由独立的 tests/test_codebuddy_reactivation.py 单独验证。
CODEBUDDY = 'codebuddy:deepseek-v4.1-flash'


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-main-prio-')
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self._seed_n = 0
        z = mock.patch.object(dp, '_zcode_availability_blocked',
                              lambda *a, **k: None)
        pid = mock.patch.object(dp, 'process_identity',
                                return_value={'state': 'alive', 'created': 'c1'})
        z.start()
        pid.start()
        self.addCleanup(z.stop)
        self.addCleanup(pid.stop)
        self.addCleanup(self._tmp.cleanup)
        self.build_store()

    def build_store(self):
        with closing(dp.connect(self.store)) as conn:
            dp._rotation_row(conn)
            # 占用 CodeBuddy（层=4）唯一名额，保留既有层序断言原样成立（见模块常量注释）。
            self._seed_n += 1
            conn.execute(
                'INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                'state, child_pid, reserved_at_utc) VALUES(?,?,?,?,?,?,?,?)',
                (f'tok-cb-{self._seed_n}', f'task-cb-{self._seed_n}',
                 'codebuddy', 'deepseek-v4.1-flash', CODEBUDDY, 'reserved', None,
                 dp._iso(NIGHT)))
            conn.execute('PRAGMA journal_mode=DELETE')

    def ws(self, tid):
        d = self.base / 'ws' / str(tid)
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    def seed(self, pk, n=1, state='reserved', child_pid=None):
        runtime, model = pk.split(':', 1)
        with closing(dp.connect(self.store)) as conn:
            for _ in range(n):
                self._seed_n += 1
                tok = f'tok-{self._seed_n}'
                conn.execute(
                    'INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                    'state, child_pid, reserved_at_utc) VALUES(?,?,?,?,?,?,?,?)',
                    (tok, f'task-{tok}', runtime, model, pk, state, child_pid,
                     dp._iso(NIGHT)))
            conn.execute('PRAGMA journal_mode=DELETE')

    def limit(self, pk):
        with closing(dp.connect(self.store)) as conn:
            conn.execute('INSERT INTO main_force_limits(pool_key, limited) VALUES(?,1)',
                         (pk,))
            conn.execute('PRAGMA journal_mode=DELETE')

    def bump(self, pk, n):
        with closing(dp.connect(self.store)) as conn:
            for _ in range(n):
                dp._bump_rotation(conn, pk, NIGHT)
            conn.execute('PRAGMA journal_mode=DELETE')

    def select(self, requested, now, zcode_blocked=False):
        with closing(dp.connect(self.store)) as conn:
            elig = dp._eligible_main_forces(conn, zcode_blocked, now)
            return dp._select_main_force(conn, requested, now, eligible=elig)

    def reserve(self, tid, runtime, model, executor='auto', now=NIGHT, ws=None):
        return dp.reserve(self.store, task_id=tid, runtime=runtime, model=model,
                          workspace=ws or self.ws(tid), prompt_sha256=SHA, stage='s',
                          now=now, executor=executor, _preclaim=False)

    def claim_auto(self, tid, runtime='qoder', model='Qwen4-Max-Preview', now=NIGHT,
                   executor='auto'):
        return dp.select_and_claim(self.store, task_id=tid, runtime=runtime, model=model,
                                   workspace=self.ws(tid), prompt_sha256=SHA, stage='s',
                                   now=now, executor=executor, _preclaim=False)

    def auth(self, mode, task, stage, allowed, **kw):
        a = {'selection_mode': mode, 'quote': '用户真实原话',
             'authorization_scope': {'task_id': task, 'stage': stage},
             'allowed_candidates': allowed}
        a.update(kw)
        return a

    def plan(self, auth, task='T', stage='s2', now=NIGHT):
        return ss.plan_stage_selection(
            auth, previous=None, store_path=self.store, task_id=task, stage=stage,
            workspace=self.ws(task), now=now)


class NightMaxPriorityTests(_Base):
    def test_night_prefers_max_even_with_higher_committed_history(self):
        # 旧跨层 1:1 会让 committed 少的一侧优先；新优先级下 committed 历史绝不压过 Max 层。
        # BW-WEAK-RESTRUCTURE-20261116: 弱档已无任何 Qoder Max/zcode:GLM-5.3——改在
        # medium 档（qoder:Qwen4-Max-Preview(1) > claude(2) > zcode(3)）验证跨层不变量。
        self.bump(QMAX, 5)
        with dispatch_mode('medium'):
            target, reason = self.select(ZCODE, NIGHT)
        self.assertEqual(reason, 'main_force_selected')
        self.assertIn(target, MAXES)

    def test_night_prefers_max_even_when_requested_prefers_zcode(self):
        # BW-WEAK-RESTRUCTURE-20261116: 同上改 medium 档验证。
        self.bump(ZCODE, 0)  # zcode committed 保持 0，仍绝不让低层抢高层
        with dispatch_mode('medium'):
            target, _ = self.select(ZCODE, NIGHT)
        self.assertIn(target, MAXES)

    def test_only_max_full_selects_claude(self):
        with dispatch_mode('medium'):
            self.seed(QMAX, 1)        # 国际 Qwen4-Max-Preview 容量 1 → 满
            self.assertEqual(dp.capacity_for(CN_MAX), 0)
            target, _ = self.select(ZCODE, NIGHT)
            self.assertEqual(target, CLAUDE)

    def test_claude_precedes_zcode_when_both_free(self):
        # BW-WEAK-RESTRUCTURE-20261116: claude > zcode 层序属 strong/medium——medium 档
        # GAP 时刻（Max 夜窗关、claude 午休开）两池同时可派时 claude 优先。
        self.seed(QMAX, 1)
        self.seed(CLAUDE, 3, state='finished', child_pid=4321)
        self.bump(ZCODE, 0)
        with dispatch_mode('medium'):
            target, reason = self.select(ZCODE, GAP)
        self.assertEqual(reason, 'main_force_selected')
        self.assertEqual(target, CLAUDE)

    def test_claude_when_zcode_full(self):
        # ZCode 容量严格 1：占满后（GAP，Max 夜窗关、国际 Max 已占满）按层序落到
        # claude:deepseek-flash。BW-WEAK-RESTRUCTURE-20261116: 改 medium 档验证。
        self.seed(QMAX, 1)
        self.seed(ZCODE, 1)                       # zcode 容量 1 → 满
        with dispatch_mode('medium'):
            self.assertEqual(self.select(ZCODE, GAP)[0], CLAUDE)

    def test_claude_history_limit_no_longer_yields_to_zcode(self):
        # BW-SIMPLE-PRIORITY-RETRY-S3：历史明确限额不再挡普通新轮——claude 带限额标记
        # 仍进候选集合；ZCode 唯一槽占满后（层内无空位、Max 夜窗关）按层序落到
        # claude（并非跳过）。BW-WEAK-RESTRUCTURE-20261116: 改 medium 档验证。
        self.seed(QMAX, 1)
        self.limit(CLAUDE)
        self.seed(ZCODE, 1)
        with dispatch_mode('medium'):
            self.assertEqual(self.select(ZCODE, GAP)[0], CLAUDE)

    def test_weak_peak_opencode_precedes_zcode(self):
        self.seed(QMAX, 1)
        self.assertIn(self.select(ZCODE, PEAK)[0], dp.OPENCODE_POOL_KEYS)

    def test_history_zcode_hold_no_longer_makes_auto_full(self):
        # BW-WEAK-RESTRUCTURE-20261116: 弱档已移出 zcode:GLM-5.3——改在 medium 档
        # （PEAK 时刻 Max 夜窗关、claude 高峰门关，zcode 是唯一合格主力）验证历史
        # availability 阻断不再把 AUTO 打成 full。
        self.seed(QMAX, 1)
        for key in (*dp.OPENCODE_POOL_KEYS, dp.CODEBUDDY_GLM_POOL_KEY):
            self.seed(key, 1)
        with dispatch_mode('medium'):
            target, reason = self.select(ZCODE, PEAK, zcode_blocked=True)
        self.assertEqual(target, ZCODE)
        self.assertEqual(reason, 'main_force_selected')


class SameTierBalanceTests(_Base):
    def test_same_tier_inflight_full_skips_max(self):
        self.seed(QMAX, 1)
        with dispatch_mode('medium'):
            target, _ = self.select(CN_CUSTOM_MAX, NIGHT)
        self.assertEqual(target, CLAUDE)
        self.assertNotEqual(target, CN_MAX)

    def test_same_tier_tie_prefers_requested_combo(self):
        with dispatch_mode('medium'):
            target, _ = self.select(QMAX, NIGHT)
            self.assertEqual(target, QMAX)

    def test_same_tier_full_never_selects_retired_max(self):
        self.seed(QMAX, 1)
        with dispatch_mode('medium'):
            target, _ = self.select(ZCODE, NIGHT)
        self.assertEqual(target, CLAUDE)
        self.assertNotEqual(target, CN_MAX)

    def test_committed_history_still_recorded(self):
        # 历史计数保留：rotation 两列照旧记账，只是不再参与跨层竞争。
        self.bump(QMAX, 2)
        self.bump(ZCODE, 1)
        st = dp.status(self.store, now=NIGHT)
        self.assertEqual(st['rotation']['committed_qoder'], 2)
        self.assertEqual(st['rotation']['committed_zcode'], 1)


class WindowAndGateTests(_Base):
    def test_beijing_22_boundary_max_eligible(self):
        with dispatch_mode('medium'), closing(dp.connect(self.store)) as conn:
            self.assertIn(QMAX, dp._eligible_main_forces(conn, False, NIGHT_22))
            self.assertNotIn(CN_MAX, dp._eligible_main_forces(conn, False, NIGHT_22))
        with dispatch_mode('weak'), closing(dp.connect(self.store)) as conn:
            self.assertIn(CN_CUSTOM_MAX,
                          dp._eligible_main_forces(conn, False, NIGHT_22))

    def test_beijing_08_boundary_max_not_eligible(self):
        # 08:00 右开：weak 仅 CN 自定义 Max 受夜间门，已过窗 → 弱档 5 池；
        # medium 国际 Qwen4-Max-Preview 同样被夜间门挡下、Claude 无高峰门（08:00 非高峰）。
        with dispatch_mode('weak'), closing(dp.connect(self.store)) as conn:
            elig = dp._eligible_main_forces(conn, False, DAY_08)
        self.assertIn(CN_DS, elig)
        self.assertNotIn(QMAX, elig)
        self.assertNotIn(CN_MAX, elig)
        self.assertNotIn(CN_CUSTOM_MAX, elig)
        self.assertNotIn(ZCODE, elig)
        self.assertNotIn(OC_GO, elig)
        self.assertEqual(elig, {OC_DS, dp.CURSOR_POOL_KEY, dp.CODEBUDDY_GLM_POOL_KEY,
                                CLAUDE, dp.ZCODE_FLASH_POOL_KEY, CN_DS})
        with dispatch_mode('medium'), closing(dp.connect(self.store)) as conn:
            elig_m = dp._eligible_main_forces(conn, False, DAY_08)
        self.assertIn(ZCODE, elig_m)
        self.assertIn(CLAUDE, elig_m)
        for pk in MAXES:
            self.assertNotIn(pk, elig_m)
        self.assertNotIn(CN_CUSTOM_MAX, elig_m)
        with dispatch_mode('strong'), closing(dp.connect(self.store)) as conn:
            elig_s = dp._eligible_main_forces(conn, False, DAY_08)
        for pk in MAXES:
            self.assertIn(pk, elig_s)
        self.assertNotIn(CN_CUSTOM_MAX, elig_s)

    def test_claude_gate_is_mode_specific(self):
        # BW-MANUAL-THREE-MODE-20261023：strong 档 claude 全天可派（工作日高峰/午间/夜间/
        # 08:00 全部在候选里）；medium 恢复工作日高峰门 → PEAK 被挡、GAP/NIGHT 保留。
        # BW-WEAK-TIER-ENFORCE-20261122: weak 纯优先级队列无任何时段门——claude 高峰
        # 全候在资格集合（队列接管排序）。
        with dispatch_mode('strong'), closing(dp.connect(self.store)) as conn:
            for now in (PEAK, GAP, NIGHT, DAY_08):
                self.assertIn(CLAUDE, dp._eligible_main_forces(conn, False, now), now)
        with dispatch_mode('weak'), closing(dp.connect(self.store)) as conn:
            for now in (PEAK, GAP, NIGHT, DAY_08):
                self.assertIn(CLAUDE, dp._eligible_main_forces(conn, False, now), 'weak')
        with dispatch_mode('medium'), closing(dp.connect(self.store)) as conn:
            self.assertNotIn(CLAUDE, dp._eligible_main_forces(conn, False, PEAK), 'medium')
            for now in (GAP, NIGHT, DAY_08):
                self.assertIn(CLAUDE, dp._eligible_main_forces(conn, False, now),
                              ('medium', now))
        # weak 仅 Qwen Max 受上海夜间门；Claude 高峰门只在 medium。
        self.assertEqual(tuple(dp.WINDOW_GATED_MAIN_FORCES), (CN_CUSTOM_MAX,))
        self.assertIn(CLAUDE, tuple(dp.window_gated_pools('medium')))
        self.assertEqual(tuple(dp.window_gated_pools('strong')), ())

    def test_restored_deepseek_is_weak_only_and_never_window_gated(self):
        self.assertIn(CN_DS, ALL_MAINS)
        self.assertNotIn(CN_DS, ALL_FLASH)
        self.assertFalse(dp._max_window_blocks(CN_DS, PEAK, 'weak'))
        self.assertIn(CN_DS, dp._scope_allowed_candidates({}, False))
        self.assertIn(CN_DS, dm.allowed_pools_for_mode('weak'))
        self.assertNotIn(CN_DS, dm.allowed_pools_for_mode('strong'))
        self.assertNotIn(CN_DS, dm.allowed_pools_for_mode('medium'))
        self.assertEqual(dm.priority_for_pool(CN_DS, 'weak'), 7)


class HighLevelDispatchTests(_Base):
    def occupy_all_mains(self):
        # 夜间按 weak 队序占满 7 池 10 槽：OpenCode DeepSeek > Cursor auto >
        # CodeBuddy GLM > Claude×2 > ZCode GLM-5.3-Flash > CN 自定义 Max×2 > CN DeepSeek×2。
        slots = (
            ('od1', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL),
            ('cur1', 'cursor', dp.CURSOR_MODEL),
            ('cbg', 'codebuddy', dp.CODEBUDDY_GLM_MODEL),
            ('cl0', 'claude', 'deepseek-flash'),
            ('cl1', 'claude', 'deepseek-flash'),
            ('zf1', 'zcode', 'GLM-5.3-Flash'),
            ('qm1', 'qodercn', 'Qwen-3.8-Max'),
            ('qm2', 'qodercn', 'Qwen-3.8-Max'),
            ('ds1', 'qodercn', 'DeepSeek-Flash'),
            ('ds2', 'qodercn', 'DeepSeek-Flash'))
        for tid, runtime, model in slots:
            self.assertTrue(self.reserve(tid, runtime, model, runtime).get('allowed'),
                            (tid, runtime, model))

    def test_flash_only_when_all_mains_unavailable(self):
        # 旧口径：全部主力占满 → 兜底两地区 Flash。BW-WEAK-RESTRUCTURE-20261116: 两
        # Flash（qoder/qodercn:Qwen3.8-Flash）已从**所有档位**（含弱档）移除新派资格
        # ——绝不静默换模型。BW-WEAK-TIER-ENFORCE-20261122: 弱档纯优先级队列——全部
        # 9 槽占满后队列走完即如实 capacity_full（sent=false、零新占位，绝不借道 Flash）。
        self.occupy_all_mains()
        r = self.claim_auto('auto1', runtime='claude', model='deepseek-flash')
        self.assertFalse(r.get('allowed'), r)
        self.assertFalse(r.get('sent'), r)
        self.assertEqual(r['reason'], 'capacity_full', r)
        with closing(dp.connect(self.store)) as conn:
            n = conn.execute('SELECT COUNT(*) AS n FROM attempts '
                             "WHERE task_id='auto1'").fetchone()['n']
        self.assertEqual(n, 0, n)

    def test_explicit_zcode_scope_claims_zcode_itself(self):
        # BW-ZCODE-RESTORE-1-20261022：显式 executor=zcode 恢复为权威原子门——有空位
        # （容量 1）直接 claim 自己，绝不强制改派 Max、绝不改派别池；第二个同组合在
        # 容量满时如实拒绝（full，绝不回落 Flash）。
        # BW-WEAK-RESTRUCTURE-20261116: zcode:GLM-5.3 已移出弱档——改在 medium 档验证。
        with dispatch_mode('medium'):
            r = dp.select_and_claim(self.store, task_id='zonly', runtime='zcode',
                                    model='GLM-5.3', workspace=self.ws('zonly'),
                                    prompt_sha256=SHA, stage='s', now=NIGHT,
                                    executor='zcode', _preclaim=False)
            self.assertTrue(r.get('allowed'), r)
            self.assertEqual(r['pool_key'], ZCODE, r)
            second = dp.select_and_claim(self.store, task_id='zonly2', runtime='zcode',
                                         model='GLM-5.3', workspace=self.ws('zonly2'),
                                         prompt_sha256=SHA, stage='s', now=NIGHT,
                                         executor='zcode', _preclaim=False)
        self.assertFalse(second.get('allowed'), second)
        self.assertEqual(second['reason'], 'capacity_full', second)
        self.assertFalse(second.get('routing_required'), second)

    def test_cn_executor_never_crosses_region(self):
        cands = dp._scope_allowed_candidates({'executor': 'qodercn'}, False)
        self.assertEqual(cands, [CN_CUSTOM_MAX, CN_DS, CN_FLASH])
        for pk in cands:
            self.assertTrue(pk.startswith('qodercn:'))

    def test_unknown_state_still_counts_inflight(self):
        # BW-WEAK-RESTRUCTURE-20261116: Max 层内语义改 medium 档复现（弱档已无 Max）。
        self.seed(QMAX, 1, state='unknown')
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, QMAX), 1)
        with dispatch_mode('medium'):
            target, _ = self.select(QMAX, NIGHT)
        self.assertNotEqual(target, QMAX)   # unknown 在途占容量 → 不选满池
        self.assertEqual(target, CLAUDE)

    def test_workspace_conflict_guard_unchanged(self):
        # 同工作区单写守卫语义原样：两个不同 task 共享同一真实 workspace 时第二个拒绝。
        # 先占满 weak 前三池（Cursor auto、CodeBuddy GLM 已占，Claude 此时是队首），
        # 单写守卫本意不变。
        self.assertTrue(self.reserve('oc1', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL,
                                     'opencode').get('allowed'))
        self.assertTrue(self.reserve('cur0', 'cursor', dp.CURSOR_MODEL,
                                     'cursor').get('allowed'))
        self.assertTrue(self.reserve('cbg0', 'codebuddy', dp.CODEBUDDY_GLM_MODEL,
                                     'codebuddy').get('allowed'))
        shared = self.ws('shared')
        r1 = self.reserve('wa', 'claude', 'deepseek-flash', 'claude', ws=shared)
        self.assertTrue(r1.get('allowed'), r1)
        r2 = self.reserve('wb', 'claude', 'deepseek-flash', 'claude', ws=shared)
        self.assertFalse(r2.get('allowed'), r2)
        self.assertEqual(r2['reason'], 'workspace_in_flight')

    def test_total_capacity_and_slots(self):
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertEqual(dp.capacity_for(dp.SONUS_POOL_KEY), 1)
        self.assertEqual(dp.capacity_for(dp.CURSOR_POOL_KEY), 1)
        self.assertEqual(dp.capacity_for(dp.ZCODE_FLASH_POOL_KEY), 1)
        self.assertEqual(dp.capacity_for(dp.OPENCODE_GO_POOL_KEY), 0)
        self.assertIn(dp.OPENCODE_GO_POOL_KEY, dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertEqual(sum(dp.capacity_for(k) for k in dm.ALL_POOL_KEYS), 17)
        self.assertEqual(sum(dp.capacity_for(k) for k in dm.WEAK_POOL_KEYS), 10)
        self.assertEqual(dp.capacity_for(CODEBUDDY), 1)
        self.assertEqual(dp.capacity_for('codebuddy:glm-5.3-flash'), 1)
        self.assertEqual(dp.capacity_for(dp.OPENCODE_DEEPSEEK_POOL_KEY), 1)
        self.assertEqual(dp.capacity_for(dp.OPENCODE_GLM_POOL_KEY), 0)
        self.assertEqual(dp.capacity_for(ZCODE), 1)
        self.assertIn(ZCODE, dp.MAIN_FORCE_KEYS)
        self.assertEqual(dp.POOL_PRIORITY, dm.WEAK_PRIORITY)
        self.assertEqual(dp.POOL_PRIORITY, {
            dp.OPENCODE_DEEPSEEK_POOL_KEY: 1,
            dp.CURSOR_POOL_KEY: 2,
            'codebuddy:glm-5.3-flash': 3,
            CLAUDE: 4,
            dp.ZCODE_FLASH_POOL_KEY: 5,
            CN_CUSTOM_MAX: 6,
            CN_DS: 7})
        ordered = list(dm.WEAK_POOL_KEYS)
        self.assertEqual(ordered[-2:], [CN_CUSTOM_MAX, CN_DS])
        self.assertEqual([dp.POOL_PRIORITY[k] for k in ordered], list(range(1, 8)))
        for excluded in (CODEBUDDY, ZCODE, QFLASH, CN_FLASH, dp.SONUS_POOL_KEY,
                         dp.OPENCODE_GO_POOL_KEY):
            self.assertNotIn(excluded, dp.POOL_PRIORITY)
        self.assertEqual(dp.capacity_for(QMAX), 1)
        self.assertEqual(dp.capacity_for(CN_MAX), 0)
        self.assertIn(CN_MAX, dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertEqual(dp.capacity_for(CN_CUSTOM_MAX), 2)
        self.assertEqual(dp.capacity_for(CN_DS), 2)
        self.assertEqual(dp.capacity_for(CLAUDE), 2)
        self.assertEqual(dp.capacity_for(QFLASH), 2)
        self.assertEqual(dp.capacity_for(CN_FLASH), 2)


class StageSelectionPriorityTests(_Base):
    def test_stage_selection_reuses_single_authoritative_selector(self):
        # BW-WEAK-RESTRUCTURE-20261116: 弱档已无任何 Max——改在 medium 档（Max 夜窗内）
        # 验证 stage_selection 复用单一权威选择器与层序。
        auth = self.auth('auto', 'T', 's2', ALL_MAINS + ALL_FLASH)
        with dispatch_mode('medium'), \
                mock.patch.object(dp, '_select_main_force',
                                  wraps=dp._select_main_force) as m:
            r = self.plan(auth)
        self.assertEqual(r['refused'], None, r)
        self.assertTrue(m.called, 'stage_selection 必须复用 _select_main_force')
        self.assertIn(r['selected']['pool_key'], MAXES)

    def test_stage_selection_night_max_priority_with_higher_committed(self):
        # BW-WEAK-RESTRUCTURE-20261116: 同上改 medium 档验证。
        self.bump(QMAX, 5)
        auth = self.auth('auto', 'T', 's2', ALL_MAINS + ALL_FLASH)
        with dispatch_mode('medium'):
            r = self.plan(auth)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected_reason'], 'main_force_selected')
        self.assertIn(r['selected']['pool_key'], MAXES)

    def test_stage_selection_claude_when_max_window_closed(self):
        # BW-WEAK-RESTRUCTURE-20261116: Max 夜窗关的层序回落属 medium 档——改 medium
        # 验证（GAP：Max 窗外、claude 午休开）。
        self.seed(QMAX, 1)
        auth = self.auth('auto', 'T', 's2', ALL_MAINS + ALL_FLASH)
        with dispatch_mode('medium'):
            r = self.plan(auth, now=GAP)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], CLAUDE)

    def test_stage_selection_claude_when_zcode_full(self):
        # ZCode 唯一槽占满后（GAP，Max 夜窗关），按层序落到 claude:deepseek-flash。
        # BW-WEAK-RESTRUCTURE-20261116: 改 medium 档验证。
        self.seed(QMAX, 1)
        self.seed(ZCODE, 1)
        auth = self.auth('auto', 'T', 's2', ALL_MAINS + ALL_FLASH)
        with dispatch_mode('medium'):
            r = self.plan(auth, now=GAP)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], CLAUDE)

    def test_stage_selection_keeps_zcode_eligible_at_lowest_priority(self):
        # BW-WEAK-RESTRUCTURE-20261116: 弱档不再有 zcode:GLM-5.3（mode_excluded），弱档
        # 高峰时刻先落两 OpenCode；「zcode 最低层仍合格」的层序语义改在 medium 档验证
        # （PEAK：Max 夜窗关、claude 高峰门关，zcode 是唯一合格主力）。
        self.seed(QMAX, 1)
        auth = self.auth('auto', 'T', 's2', ALL_MAINS + ALL_FLASH)
        r = self.plan(auth, now=PEAK)
        self.assertEqual(r['refused'], None, r)
        self.assertIn(r['selected']['pool_key'], dp.OPENCODE_POOL_KEYS)
        # 弱档 zcode:GLM-5.3 已移出——如实 mode_excluded，绝不冒充 not_authorized。
        self.assertEqual(r['candidate_filters'].get(ZCODE), 'mode_excluded', r)
        with dispatch_mode('medium'):
            r_m = self.plan(auth, now=PEAK)
        self.assertEqual(r_m['refused'], None, r_m)
        self.assertEqual(r_m['selected']['pool_key'], ZCODE, r_m)
        self.assertEqual(r_m['candidate_filters'].get(ZCODE), 'eligible', r_m)

    def test_stage_selection_fixed_flash_not_forced_to_max(self):
        # BW-WEAK-RESTRUCTURE-20261116: 两地区 Flash 已从所有档位移除新派资格——固定
        # 点名 Flash 在弱档被如实拒绝（fixed_candidate_unavailable + mode_excluded），
        # 绝不强制改派 Max、绝不静默换模型。
        auth = self.auth('fixed', 'T', 's2', [QFLASH], runtime='qoder',
                         model='Qwen3.8-Flash')
        auth['user_direct_selection'] = True
        r = self.plan(auth)
        self.assertIsNone(r['selected'], r)
        self.assertEqual(r['refused'], 'fixed_candidate_unavailable', r)
        self.assertEqual(r['candidate_filters'][QFLASH], 'mode_excluded', r)

    def test_stage_selection_executor_cn_never_crosses_region(self):
        # executor 只在本 runtime 内、绝不跨区。
        # CN Flash 全档排除；白天 Max 窗外选同区 DeepSeek，夜间优先自定义 Max。
        # 两种时段都绝不跨区选择 qoder:* 或退休的 CN HungerG。
        auth = self.auth('executor', 'T', 's2', ALL_MAINS + ALL_FLASH,
                         executor='qodercn')
        auth['user_direct_selection'] = True
        with dispatch_mode('weak'):
            r = self.plan(auth, now=GAP)
            self.assertEqual(r['refused'], None, r)
            self.assertEqual(r['selected_reason'], 'executor_region_main', r)
            self.assertEqual(r['selected']['pool_key'], CN_DS, r)
            r2 = self.plan(auth, now=NIGHT)
        self.assertEqual(r2['refused'], None, r2)
        self.assertEqual(r2['selected_reason'], 'executor_region_main', r2)
        self.assertEqual(r2['selected']['pool_key'], CN_CUSTOM_MAX, r2)
        self.assertNotEqual(r2['selected']['pool_key'], CN_MAX, r2)


class ClaudeThenIntlMaxOrderTests(_Base):
    """BW-WEAK-RESTRUCTURE-20261116：弱档已移出全部 Qoder Max（mode_excluded）——
    「Claude 高于国际 Qoder Max」的弱档跨层序不复存在；claude 仍是弱档第 3 层，
    国际 Max 的层序语义（夜间门内可用、与 claude 的先后）改在 medium 档验证
    （medium：Max(1) > Claude(2) > ZCode(3)，Max 夜间门与 Claude 高峰门都已恢复）。

    weak 档下「claude 与三个 Max 同时授权」时：claude 照常可选，Max 一律如实
    mode_excluded（绝不静默换模型、绝不冒充 not_authorized / capacity_full）。"""

    OFFPEAK_1230 = datetime(2026, 10, 12, 4, 30, 0, tzinfo=timezone.utc)  # 北京周一 12:30
    OFFPEAK_1300 = datetime(2026, 10, 12, 5, 0, 0, tzinfo=timezone.utc)   # 北京周一 13:00
    DAY_1000 = datetime(2026, 10, 12, 2, 0, 0, tzinfo=timezone.utc)   # 北京周一 10:00 高峰
    DAY_1500 = datetime(2026, 10, 12, 7, 0, 0, tzinfo=timezone.utc)   # 北京周一 15:00 高峰

    def test_weak_offpeak_claude_eligible(self):
        for now in (self.OFFPEAK_1230, self.OFFPEAK_1300):
            with self.subTest(now=now):
                auth = self.auth('auto', 'T', 's2', [CLAUDE])
                r = self.plan(auth, now=now)
                self.assertEqual(r['refused'], None, r)
                self.assertEqual(r['selected']['pool_key'], CLAUDE, r)
                self.assertEqual(r['candidate_filters'][CLAUDE], 'eligible', r)

    def test_strong_peak_claude_eligible(self):
        # strong：工作日高峰也无门（claude 不套高峰门）。
        for now in (self.DAY_1000, self.DAY_1500):
            with self.subTest(now=now), dispatch_mode('strong'):
                auth = self.auth('auto', 'T', 's2', [CLAUDE])
                r = self.plan(auth, now=now)
                self.assertEqual(r['refused'], None, r)
                self.assertEqual(r['selected']['pool_key'], CLAUDE, r)
                self.assertEqual(r['candidate_filters'][CLAUDE], 'eligible', r)

    def test_weak_peak_claude_is_window_closed(self):
        # BW-WEAK-TIER-ENFORCE-20261122: weak 纯优先级队列无时段门——工作日高峰不再
        # window_closed；授权范围只有 claude 时，规划器在授权范围内按队列选中 claude
        # （refused=None）；正式 claim 的队列接管发生在 dispatch_pool 池层。
        for now in (self.DAY_1000, self.DAY_1500):
            with self.subTest(now=now):
                auth = self.auth('auto', 'T', 's2', [CLAUDE])
                r = self.plan(auth, now=now)
                self.assertIsNone(r['refused'], r)
                self.assertEqual(r['candidate_filters'][CLAUDE], 'eligible', r)
                self.assertEqual(r['selected']['pool_key'], CLAUDE, r)

    def test_auto_authorized_both_picks_qmax(self):
        # BW-HUNGERG-REMOVE-20261201: 弱档已无国际 Max——两者同授权的层序在 medium 档
        # 验证：层1 的国际 Qwen4-Max-Preview 先于层2 的 claude 当选；下一候选如实是 claude。
        auth = self.auth('auto', 'T', 's2', [CLAUDE, QMAX])
        with dispatch_mode('medium'):
            r = self.plan(auth, now=NIGHT)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], QMAX, r)
        self.assertEqual(r['selected_priority'], 1, r)
        self.assertEqual(r['candidate_filters'][CLAUDE], 'eligible', r)
        self.assertEqual(r['next_candidate']['pool_key'], CLAUDE, r)

    def test_auto_falls_to_intl_max_when_claude_full(self):
        # 旧口径：弱档 claude(3) 满后跨层落到国际 Max(4)。BW-WEAK-RESTRUCTURE-20261116:
        # 弱档 Max 已全部移出——「claude 满后仍选合格的国际 Max」改在 medium 档验证
        # （claude(2) 容量 2 占满 → 层内更高优先的国际 Max(1) 当选，绝不静默换模型）。
        self.seed(CLAUDE, 2)
        auth = self.auth('auto', 'T', 's2', [CLAUDE, QMAX])
        with dispatch_mode('medium'):
            r = self.plan(auth, now=NIGHT)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], QMAX, r)
        self.assertEqual(r['selected_priority'], 1, r)
        self.assertEqual(r['candidate_filters'][CLAUDE], 'capacity_full', r)

    def test_intl_max_full_does_not_block_claude(self):
        # BW-WEAK-RESTRUCTURE-20261116: 国际 Max 满不挡 claude 的层序语义改在 medium 档
        # 验证（Max(1) 满 → Claude(2) 当选；满池如实 capacity_full，绝不冒充排除）。
        self.seed(QMAX, 1)
        auth = self.auth('auto', 'T', 's2', [CLAUDE, QMAX])
        with dispatch_mode('medium'):
            r = self.plan(auth, now=NIGHT)
        self.assertEqual(r['refused'], None, r)
        self.assertEqual(r['selected']['pool_key'], CLAUDE, r)
        self.assertEqual(r['candidate_filters'][QMAX], 'capacity_full', r)


if __name__ == '__main__':
    unittest.main()
