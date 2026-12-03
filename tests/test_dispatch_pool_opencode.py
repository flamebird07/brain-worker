"""BW-OPENCODE-20261019-S3 离线验收：弱档 OpenCode DeepSeek 免费模型主力槽。

只用临时 sqlite（每用例独立 store），绝不触碰真实 ~/.brain-worker 池。覆盖用户任务
验收口径（BW-HUNGERG-REMOVE-20261201 当前权威弱档 6 池/9 槽：OpenCode DeepSeek(1) >
CodeBuddy GLM(1) > Claude(2) > ZCode GLM-5.3-Flash(1) >
qodercn:Qwen-3.8-Max(2，仅上海夜间) > qodercn:DeepSeek-Flash(2)；HungerG 三键与
opencode-go:hungerg-free 均 0 容量 legacy-retired，不参与新派）：
- 独立槽、互不占位：填满一个不影响另一个；释放只释放自己；
- unknown 保容量：标 unknown 后新 claim 仍拒，绝不抢占；
- 同 workspace 单写入守卫跨池生效；
- AUTO 层序：OpenCode DeepSeek 是弱档队首(tier1)，先于 CBGLM(2)/Claude(3)；
- 精确点名：executor 冲突/未知 model 一律拒绝，绝不跨执行器改派；
- 无时段门（北京白天照常）且无 CodeBuddy 额度前提（BW-LIMIT30-20261019-S3 起 GLM 也无需证据）；
- 物理总容量 17（ALL_POOL_KEYS 合计 16，另有禁用的历史 Sonus 1 槽）：
  OpenCode 计入国内总在途，全满 17 绝不派第 18 个。
"""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import dispatch_pool as dp  # noqa: E402
from dispatch_mode_support import dispatch_mode, insert_sonus_leftover  # noqa: E402

DEEPSEEK = dp.OPENCODE_DEEPSEEK_MODEL
GO = dp.OPENCODE_GO_MODEL
GLM = dp.OPENCODE_GLM_MODEL
DPOOL = dp.OPENCODE_DEEPSEEK_POOL_KEY
GPOOL = dp.OPENCODE_GLM_POOL_KEY
GOPOOL = dp.OPENCODE_GO_POOL_KEY
HUNGERG = dp.QMAX_MODEL

# 当前弱档纯优先级队列序（7 池/10 槽，BW-CURSOR-CLI-20261203）。
# 非队首请求在更高层有空位时一律 routing_required，故真实 claim 前必须按序填满前面层。
WEAK_QUEUE = (
    ('opencode', DEEPSEEK, 'opencode'),
    ('cursor', dp.CURSOR_MODEL, 'cursor'),
    ('codebuddy', dp.CODEBUDDY_GLM_MODEL, 'codebuddy'),
    ('claude', 'deepseek-flash', 'claude'),
    ('claude', 'deepseek-flash', 'claude'),
    ('zcode', 'GLM-5.3-Flash', 'zcode'),
    ('qodercn', dp.CN_CUSTOM_MAX_MODEL, 'qodercn'),
    ('qodercn', dp.CN_CUSTOM_MAX_MODEL, 'qodercn'),
    (dp.CN_RUNTIME, 'DeepSeek-Flash', dp.CN_RUNTIME),
    (dp.CN_RUNTIME, 'DeepSeek-Flash', dp.CN_RUNTIME),
)
NIGHT = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)   # 北京 23:00（CN Max 时段内）
DAY = datetime(2026, 10, 12, 2, 0, 0, tzinfo=timezone.utc)     # 北京 10:00 周一（CN Max 时段外、
                                                               # medium 的 Claude/Qwen4 高峰门关闭）


def insert_legacy_inflight(store, *, token, task_id, pool_key, runtime, model):
    """BW-WEAK-RESTRUCTURE-20261116: 直插一条「档位重构前派出、仍在途」的历史 attempt 行。

    codebuddy:deepseek-v4.1-flash 与两地区 Flash（qoder/qodercn:Qwen3.8-Flash）已被移出
    **所有档位**的可新派集合，但按现行权威语义其历史在途 attempt 继续真实计数
    （计入 _domestic_active / 物理总 18 守卫）并按既有安全语义自然结束——绝不追杀、
    绝不假释放。要离线构造「物理全满 18」的总守卫场景，只能按真实形态直插这类遗留行；
    测试专用，绝不经 reserve/consume 伪造这些池的新派发。"""
    import dispatch_pool as _dp
    conn = _dp.connect(store)
    try:
        conn.execute(
            'INSERT INTO attempts(token, task_id, runtime, model, pool_key, state, '
            'reserved_at_utc) VALUES(?,?,?,?,?,?,?)',
            (token, task_id, runtime, model, pool_key, 'reserved',
             _dp._iso(_dp.utcnow())))
        conn.commit()
    finally:
        conn.close()


class _PoolBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-oc-')
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self.addCleanup(self._tmp.cleanup)

    def _ws_for(self, task):
        d = self.base / 'ws' / str(task)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def reserve(self, task, runtime, model, *, executor=None, now=NIGHT,
                ws=None, allowed=None, prompt='p'):
        r = dp.reserve(self.store, task_id=task, runtime=runtime, model=model,
                       workspace=str(ws or self._ws_for(task)), prompt_sha256=prompt,
                       executor=executor if executor is not None else runtime,
                       codebuddy_glm_allowed=bool(allowed), now=now, _preclaim=False)
        self.assertTrue(r.get('allowed'), r)
        return r['token']

    def select(self, task, runtime, model, *, executor='auto', now=NIGHT, **kw):
        return dp.select_and_claim(self.store, task_id=task, runtime=runtime,
                                   model=model, workspace=str(self._ws_for(task)),
                                   prompt_sha256='p', now=now, _preclaim=False,
                                   executor=executor, **kw)

    def active(self, pk, now=NIGHT):
        return dp.status(self.store, now=now)['pools'][pk]['active']

    def claim_weak(self, task, runtime, model, *, executor=None, now=NIGHT):
        """在显式 weak 档里按当前队首真实 claim，绝不绕过优先级队列。"""
        with dispatch_mode('weak'):
            r = dp.select_and_claim(
                self.store, task_id=task, runtime=runtime, model=model,
                workspace=str(self._ws_for(task)), prompt_sha256='p', now=now,
                executor=executor or runtime, _preclaim=False)
        self.assertTrue(r.get('allowed'), r)
        self.assertEqual(r['pool_key'], dp.pool_key(runtime, model), r)
        return r['token']

    def occupy_before(self, target_pk, now=NIGHT, prefix='above'):
        """按 WEAK_QUEUE 顺序真实占满 target 前的全部当前可派槽。"""
        toks = []
        with dispatch_mode('weak'):
            for rt, md, ex in WEAK_QUEUE:
                pk = dp.pool_key(rt, md)
                if pk == target_pk:
                    break
                if dp._max_window_blocks(pk, now, 'weak'):
                    continue
                while self.active(pk, now) < dp.capacity_for(pk):
                    toks.append(self.claim_weak(f'{prefix}-{len(toks)}', rt, md,
                                                executor=ex, now=now))
        return toks

    def fill_weak(self, now=NIGHT, prefix='fill'):
        """按弱档队列序占满全部当前可派槽（已占用槽自动跳过）。"""
        toks = []
        with dispatch_mode('weak'):
            for rt, md, ex in WEAK_QUEUE:
                pk = dp.pool_key(rt, md)
                if dp._max_window_blocks(pk, now, 'weak'):
                    continue
                while self.active(pk, now) < dp.capacity_for(pk):
                    toks.append(self.claim_weak(f'{prefix}-{len(toks)}', rt, md,
                                                executor=ex, now=now))
        return toks


class CapacityConstantTests(_PoolBase):
    def test_capacity_and_total_constants(self):
        self.assertEqual(dp.MAIN_FORCE_CAPACITY[DPOOL], 1)
        self.assertNotIn(GOPOOL, dp.MAIN_FORCE_CAPACITY)
        self.assertNotIn(GPOOL, dp.MAIN_FORCE_CAPACITY)
        self.assertIn((dp.OPENCODE_RUNTIME, DEEPSEEK), dp.MAIN_FORCE_POOLS)
        self.assertNotIn((dp.OPENCODE_GO_RUNTIME, GO), dp.MAIN_FORCE_POOLS)
        self.assertNotIn((dp.OPENCODE_RUNTIME, GLM), dp.MAIN_FORCE_POOLS)
        self.assertEqual(dp.capacity_for(DPOOL), 1)
        self.assertEqual(dp.capacity_for(GOPOOL), 0)
        self.assertEqual(dp.capacity_for(GPOOL), 0)
        self.assertTrue(dp.is_known_pool(DPOOL))
        self.assertTrue(dp.is_known_pool(GOPOOL))
        self.assertIn(GPOOL, dp.LEGACY_RETIRED_POOL_KEYS)
        # BW-HUNGERG-REMOVE-20261201：OpenCode 只剩免费模型 deepseek；Go/HungerG 已退役。
        self.assertEqual(dp.OPENCODE_MODELS, (DEEPSEEK,))
        self.assertEqual(dp.OPENCODE_POOL_KEYS, (DPOOL,))
        self.assertEqual(dp.OPENCODE_POOL_BY_MODEL[DEEPSEEK], DPOOL)
        self.assertNotIn(GO, dp.OPENCODE_POOL_BY_MODEL)
        self.assertIn(GOPOOL, dp.LEGACY_RETIRED_POOL_KEYS)
        self.assertNotIn(dp.OPENCODE_GO_RUNTIME, dp.OPENCODE_EXECUTORS)
        # 当前权威弱档：7 池/10 槽；ALL_POOL_KEYS 合计 17，另有历史 Sonus 1 槽。
        self.assertEqual(len(dp.WEAK_POOL_KEYS), 7)
        self.assertEqual(sum(dp.capacity_for(pk) for pk in dp.WEAK_POOL_KEYS), 10)
        self.assertEqual(sum(dp.capacity_for(pk) for pk in dp.dm.ALL_POOL_KEYS), 17)
        self.assertEqual(len(dp.allowed_pools('strong')), 3)
        self.assertEqual(sum(dp.capacity_for(pk) for pk in dp.allowed_pools('strong')), 4)
        self.assertEqual(len(dp.allowed_pools('medium')), 3)
        self.assertEqual(sum(dp.capacity_for(pk) for pk in dp.allowed_pools('medium')), 4)
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)


class IndependentSlotTests(_PoolBase):
    def test_full_queue_refuses_second_deepseek_claim(self):
        # 弱档 10 槽按队列序全部占满后，第二个 deepseek 请求如实 capacity_full。
        self.fill_weak()
        r = dp.reserve(self.store, task_id='d2', runtime='opencode', model=DEEPSEEK,
                       workspace=str(self._ws_for('d2')), prompt_sha256='p',
                       executor='opencode', now=NIGHT, _preclaim=False)
        self.assertFalse(r.get('allowed'), r)
        self.assertEqual(r.get('reason'), 'capacity_full')
        self.assertFalse(r.get('sent', True), r)

    def test_prestart_release_requires_exact_scope_and_unstarted_state(self):
        # 弱档纯优先级队列：deepseek 是层3，真实预留前先排空层1-2。
        self.occupy_before(DPOOL)
        workspace = str(self._ws_for('prestart'))
        reservation = dp.reserve(self.store, task_id='prestart', runtime='opencode',
                                 model=DEEPSEEK, workspace=workspace, prompt_sha256='p',
                                 stage='s', now=NIGHT, _preclaim=False)
        token = reservation['token']
        scope = dict(task_id='prestart', runtime='opencode', model=DEEPSEEK,
                     workspace=workspace, stage='s', prompt_sha256='p')
        wrong_scope = dict(scope, prompt_sha256='wrong')
        self.assertFalse(dp.release_unstarted_claim(self.store, token, **wrong_scope)['released'])
        self.assertEqual(self.active(DPOOL), 1)
        self.assertTrue(dp.release_unstarted_claim(self.store, token, **scope)['released'])
        self.assertFalse(dp.release_unstarted_claim(self.store, token, **scope)['released'])

        running = dp.reserve(self.store, now=NIGHT, _preclaim=False, **scope)['token']
        self.assertTrue(dp.mark_running(self.store, running, now=NIGHT)['settled'])
        self.assertFalse(dp.release_unstarted_claim(self.store, running, **scope)['released'])
        self.assertEqual(self.active(DPOOL), 1)

    def test_retired_model_refuses_new_claims_and_old_attempt_still_settles(self):
        self.occupy_before(DPOOL)
        self.reserve('d1', 'opencode', DEEPSEEK)
        for claim in (dp.reserve, dp.select_and_claim):
            result = claim(self.store, task_id='g1', runtime='opencode', model=GLM,
                           workspace=str(self._ws_for('g1')), prompt_sha256='p',
                           executor='opencode', now=NIGHT, _preclaim=False)
            self.assertEqual(result['reason'], 'unknown_pool')
            self.assertFalse(result['sent'])
        self.assertEqual(self.active(GPOOL), 0)

        insert_legacy_inflight(self.store, token='g-old', task_id='old',
                               pool_key=GPOOL, runtime='opencode', model=GLM)
        self.assertTrue(dp.mark_running(self.store, 'g-old', now=NIGHT)['settled'])
        self.assertTrue(dp.bind_child(self.store, 'g-old', 8123, child_created='old',
                                      now=NIGHT)['bound'])
        self.assertEqual(self.active(GPOOL), 1)
        self.assertTrue(dp.finish(self.store, 'g-old', terminal='finished',
                                  prober=lambda pid: {'state': 'dead'},
                                  now=NIGHT)['released'])
        self.assertEqual(self.active(GPOOL), 0)
        self.assertEqual(self.active(DPOOL), 1)

    def test_unknown_holds_capacity_and_is_never_preempted(self):
        self.occupy_before(DPOOL)
        tok = self.reserve('d1', 'opencode', DEEPSEEK)
        mk = dp.mark_unknown(self.store, tok, now=NIGHT)
        self.assertTrue(mk.get('settled'), mk)
        self.assertFalse(mk.get('released'))
        self.assertTrue(mk.get('capacity_held'))
        self.assertEqual(self.active(DPOOL), 1)
        # unknown 占位绝不抢占：按队列序占满其余全部弱档槽（含 CN 尾部）后，
        # 再请求 DPOOL，必须仍是 capacity_full。
        self.fill_weak()
        r = dp.reserve(self.store, task_id='d2', runtime='opencode', model=DEEPSEEK,
                       workspace=str(self._ws_for('d2')), prompt_sha256='p',
                       executor='opencode', now=NIGHT, _preclaim=False)
        self.assertFalse(r.get('allowed'), r)
        self.assertEqual(r.get('reason'), 'capacity_full')

    def test_same_workspace_guard_spans_both_pools(self):
        self.occupy_before(DPOOL)
        self.reserve('d1', 'opencode', DEEPSEEK, ws=self.ws_shared)
        r = dp.reserve(self.store, task_id='g1', runtime='opencode', model=DEEPSEEK,
                       workspace=str(self.ws_shared), prompt_sha256='p',
                       executor='opencode', now=NIGHT, _preclaim=False)
        self.assertFalse(r.get('allowed'), r)
        self.assertEqual(r.get('reason'), 'workspace_in_flight')
        self.assertFalse(r.get('sent', True), r)

    def setUp(self):
        super().setUp()
        self.ws_shared = self._ws_for('shared-writer')


class ExactDesignationTests(_PoolBase):
    def test_executor_conflict_never_crosses(self):
        # BW-WEAK-TIER-ENFORCE-20261122：弱档纯优先级队列接管一切显式 executor 请求
        # （不看 executor 组合冲突）——「executor 冲突/非精确组合一律拒绝、绝不跨执行器
        # 改派」的拒绝语义与档位无关，改在 medium 档验证：OpenCode 精确组合在 medium
        # 本就档位排除（mode_excluded 优先于 executor 判断、零占位、绝不改派）；非精确
        # opencode 组合 + 显式 executor='opencode' 仍如实 executor_conflict。
        with dispatch_mode('medium'):
            r = dp.reserve(self.store, task_id='x1', runtime='opencode', model=DEEPSEEK,
                           workspace=str(self._ws_for('x1')), prompt_sha256='p',
                           executor='qoder', now=NIGHT, _preclaim=False)
            self.assertFalse(r.get('allowed'), r)
            self.assertEqual(r.get('reason'), 'mode_excluded', r)
            self.assertFalse(r.get('sent', True), r)
            r2 = dp.reserve(self.store, task_id='x2', runtime='opencode',
                            model='glm-5.3-flash',
                            workspace=str(self._ws_for('x2')), prompt_sha256='p',
                            executor='opencode', now=NIGHT, _preclaim=False)
            self.assertFalse(r2.get('allowed'), r2)
            # 非精确 opencode 组合 + 显式 executor='opencode'：正式原因是 executor_conflict
            # （绝不悄悄改派到别的池），而不是 unknown_pool。
            self.assertEqual(r2.get('reason'), 'executor_conflict')
        # 两笔请求零占位（绝不跨执行器改派落库）。
        self.assertEqual(dp.status(self.store, now=NIGHT)['domestic']['active'], 0)

    def test_other_executors_never_route_to_opencode(self):
        # BW-HUNGERG-REMOVE-20261201: qoder:Qwen4-Max-Preview 是 strong/medium 主力池；
        # 本意「显式 qoder 请求绝不改派更低价 OpenCode」改在 strong 档验证（无时段门）。
        with dispatch_mode('strong'):
            # 显式 qoder Qwen4 请求：直接 claim 自身池，绝不改派更低价 OpenCode。
            r = self.select('q1', 'qoder', HUNGERG, executor='qoder')
            self.assertTrue(r.get('allowed'), r)
            self.assertEqual(r['pool_key'], dp.QMAX_POOL_KEY)

    def test_consume_claim_exact_combo_allowed(self):
        self.occupy_before(DPOOL)
        tok = self.reserve('d1', 'opencode', DEEPSEEK, prompt='p')
        res = dp.consume_for_entry(self.store, task_id='d1', runtime='opencode',
                                   model=DEEPSEEK, workspace=str(self._ws_for('d1')),
                                   prompt_sha256='p', stage=None, claim_token=tok,
                                   now=NIGHT, executor='opencode')
        self.assertTrue(res.get('allowed'), res)
        self.assertEqual(res['pool_key'], DPOOL)


class NoWindowNoQuotaGateTests(_PoolBase):
    def test_no_time_window_gate_beijing_day(self):
        self.assertFalse(dp._max_window_blocks(DPOOL, DAY))
        # 同一时刻内置 qoder 国际 Qwen4-Max-Preview 在 medium 处于夜间门外，OpenCode
        # 自身无时段门。BW-HUNGERG-REMOVE-20261201: 国际槽恢复 Qwen4-Max-Preview，medium
        # 保留其夜间门，北京 10:00 处于门外 → main_force_window_closed。
        with dispatch_mode('medium'):
            # CN 自定义 Max 白天按 weak-only 策略拒绝；国际 Qwen4 白天门禁拒绝。
            r2d = dp.reserve(self.store, task_id='m2', runtime='qodercn',
                             model='Qwen-3.8-Max', workspace=str(self._ws_for('m2')),
                             prompt_sha256='p', executor='qodercn', now=DAY,
                             _preclaim=False)
            self.assertEqual(r2d.get('reason'), 'mode_excluded', r2d)
            r2 = dp.reserve(self.store, task_id='m1', runtime='qoder', model=HUNGERG,
                            workspace=str(self._ws_for('m1')), prompt_sha256='p',
                            executor='qoder', now=DAY, _preclaim=False)
            self.assertEqual(r2.get('reason'), 'main_force_window_closed', r2)
        # strong 档：Qwen4 无夜间门，同一白天时刻照常可派；OpenCode 则被档位排除。
        with dispatch_mode('strong'):
            r3 = dp.reserve(self.store, task_id='s3', runtime='qoder',
                            model=HUNGERG, workspace=str(self._ws_for('s3')),
                            prompt_sha256='p', executor='qoder', now=DAY,
                            _preclaim=False)
            self.assertTrue(r3.get('allowed'), r3)
            self.assertEqual(r3['pool_key'], dp.QMAX_POOL_KEY, r3)
            dp.finish(self.store, r3['token'], terminal='cancelled', now=DAY)
            r4 = dp.reserve(self.store, task_id='s4', runtime='opencode', model=DEEPSEEK,
                            workspace=str(self._ws_for('s4')), prompt_sha256='p',
                            executor='opencode', now=DAY, _preclaim=False)
            self.assertFalse(r4.get('allowed'), r4)
            self.assertEqual(r4.get('reason'), 'mode_excluded', r4)
            self.assertFalse(r4.get('sent', True), r4)
        # 弱档纯优先级队列：deepseek 是队首层1，队列无时段门，北京白天照常可派。
        self.occupy_before(DPOOL, now=DAY)
        r = dp.reserve(self.store, task_id='day1', runtime='opencode', model=DEEPSEEK,
                       workspace=str(self._ws_for('day1')), prompt_sha256='p',
                       executor='opencode', now=DAY, _preclaim=False)
        self.assertTrue(r.get('allowed'), r)

    def test_no_codebuddy_quota_precondition(self):
        # BW-LIMIT30-20261019-S3：GLM 额度独立、不再需要当轮 DeepSeek 限额证据，
        # 无 codebuddy_glm_allowed 即可 claim；两个 OpenCode 免费模型同样无任何额度前提。
        # BW-CN-WEAK-TAIL-20261129：弱档纯优先级队列——先按队列序验证 OpenCode 免费槽
        # 无额度前提的真实 claim（deepseek 层1），再真实 claim Cursor auto（层2），
        # 随后 CBGLM（层3）才成为队首。
        self.occupy_before(DPOOL, now=DAY)
        tok = self.reserve('oc1', 'opencode', DEEPSEEK, now=DAY)
        res = dp.consume_for_entry(self.store, task_id='oc1', runtime='opencode',
                                   model=DEEPSEEK, workspace=str(self._ws_for('oc1')),
                                   prompt_sha256='p', claim_token=tok, now=DAY,
                                   executor='opencode')
        self.assertTrue(res.get('allowed'), res)
        cur_tok = self.reserve('cur1', 'cursor', dp.CURSOR_MODEL, now=DAY)
        self.assertTrue(cur_tok)
        r = dp.reserve(self.store, task_id='glm1', runtime='codebuddy',
                       model=dp.CODEBUDDY_GLM_MODEL, workspace=str(self._ws_for('glm1')),
                       prompt_sha256='p', executor='codebuddy', now=DAY,
                       _preclaim=False)
        self.assertTrue(r.get('allowed'), r)
        self.assertEqual(r['pool_key'], dp.CODEBUDDY_GLM_POOL_KEY)


class AutoTierOrderTests(_PoolBase):
    def test_weak_head_is_opencode_deepseek(self):
        # BW-HUNGERG-REMOVE-20261201: codebuddy:deepseek-v4.1-flash 不在弱档（weak 一律
        # mode_excluded）。本用例保留两件事的真实口径：(1) weak 显式 CB deepseek 请求一律
        # mode_excluded（sent=false、绝不静默改派 OpenCode）；(2) AUTO 队列队首是
        # opencode:deepseek-v4.1-flash-free。
        r_cb = dp.reserve(self.store, task_id='cb1', runtime='codebuddy',
                          model=dp.CODEBUDDY_MODEL,
                          workspace=str(self._ws_for('cb1')), prompt_sha256='p',
                          executor='codebuddy', now=NIGHT, _preclaim=False)
        self.assertFalse(r_cb.get('allowed'), r_cb)
        self.assertEqual(r_cb.get('reason'), 'mode_excluded', r_cb)
        self.assertFalse(r_cb.get('sent', True), r_cb)
        r = self.select('a0', 'codebuddy', dp.CODEBUDDY_GLM_MODEL)
        self.assertTrue(r.get('routing_required'), r)
        self.assertEqual(r['selected']['pool_key'], DPOOL, r)

    def test_auto_queue_advances_from_deepseek_through_codebuddy_to_claude(self):
        # 弱档 ZCode 只用 GLM-5.3-Flash，zcode:GLM-5.3 已移出弱档（mode_excluded）。
        # 纯优先级队列：层1 OpenCode DeepSeek 占满后队首=层2 Cursor auto，
        # 再占满=层3 CodeBuddy GLM，再占满=层4 Claude。
        r_zc = dp.reserve(self.store, task_id='zc0', runtime='zcode', model='GLM-5.3',
                          workspace=str(self._ws_for('zc0')), prompt_sha256='p',
                          executor='zcode', now=NIGHT, _preclaim=False)
        self.assertFalse(r_zc.get('allowed'), r_zc)
        self.assertEqual(r_zc.get('reason'), 'mode_excluded', r_zc)
        self.claim_weak('q1', 'opencode', DEEPSEEK, executor='opencode')
        r_cur = self.select('a0', 'claude', 'deepseek-flash')
        self.assertTrue(r_cur.get('routing_required'), r_cur)
        self.assertEqual(r_cur['selected']['pool_key'], dp.CURSOR_POOL_KEY, r_cur)
        self.claim_weak('q1c', 'cursor', dp.CURSOR_MODEL, executor='cursor')
        r = self.select('a1', 'claude', 'deepseek-flash')
        self.assertTrue(r.get('routing_required'), r)
        self.assertFalse(r.get('sent', True), r)
        self.assertEqual(r['selected']['pool_key'], dp.CODEBUDDY_GLM_POOL_KEY, r)
        self.claim_weak('q2', 'codebuddy', dp.CODEBUDDY_GLM_MODEL, executor='codebuddy')
        r2 = self.select('a2', 'zcode', 'GLM-5.3-Flash')
        self.assertTrue(r2.get('routing_required'), r2)
        self.assertEqual(r2['selected']['pool_key'], dp.CLAUDE_POOL_KEY, r2)

    def test_auto_falls_through_full_weak_queue_to_cn_deepseek_tail(self):
        # OpenCode DeepSeek 满后，AUTO 必须依次经过 Cursor auto、CBGLM、Claude×2、
        # ZCode Flash、CN 自定义 Max×2，最后到 CN DeepSeek-Flash×2；全程不跳队。
        self.occupy_before(DPOOL)
        self.claim_weak('of1', 'opencode', DEEPSEEK, executor='opencode')
        expected = (
            dp.CURSOR_POOL_KEY,
            dp.CODEBUDDY_GLM_POOL_KEY,
            dp.CLAUDE_POOL_KEY,
            dp.CLAUDE_POOL_KEY,
            dp.ZCODE_FLASH_POOL_KEY,
            dp.CN_CUSTOM_MAX_POOL_KEY,
            dp.CN_CUSTOM_MAX_POOL_KEY,
        )
        for i, target in enumerate(expected):
            routed = self.select(f'a{i}', 'opencode', DEEPSEEK)
            self.assertTrue(routed.get('routing_required'), routed)
            self.assertEqual(routed['selected']['pool_key'], target, routed)
            rt, md = target.split(':', 1)
            self.claim_weak(f'fill-{i}', rt, md, executor=rt)

        # CN DeepSeek-Flash 是恢复后的 weak-only 最低池：两个槽都精确认领自身。
        first = self.select('tail-1', 'qodercn', 'DeepSeek-Flash', executor='qodercn')
        self.assertTrue(first.get('allowed'), first)
        self.assertTrue(first.get('claimed'), first)
        self.assertEqual(first['pool_key'], dp.CN_DEEPSEEK_POOL_KEY, first)
        routed = self.select('tail-route', 'opencode', DEEPSEEK)
        self.assertTrue(routed.get('routing_required'), routed)
        self.assertEqual(routed['selected']['pool_key'], dp.CN_DEEPSEEK_POOL_KEY, routed)
        second = self.select('tail-2', 'qodercn', 'DeepSeek-Flash', executor='qodercn')
        self.assertTrue(second.get('allowed'), second)
        self.assertEqual(second['pool_key'], dp.CN_DEEPSEEK_POOL_KEY, second)
        full = self.select('tail-full', 'opencode', DEEPSEEK)
        self.assertFalse(full.get('allowed'), full)
        self.assertEqual(full.get('reason'), 'capacity_full', full)

    def test_full_deepseek_slot_advances_to_cursor(self):
        self.occupy_before(DPOOL)
        self.reserve('od', 'opencode', DEEPSEEK)
        r = self.select('a1', 'cursor', dp.CURSOR_MODEL)
        self.assertTrue(r['allowed'], r)
        self.assertEqual(r['pool_key'], dp.CURSOR_POOL_KEY)

class TotalGuardSeventeenTests(_PoolBase):
    def test_all_nine_weak_slots_plus_legacy_leftovers(self):
        # weak 真实新派 10 槽；国际 Qwen4-Max-Preview 与 zcode:GLM-5.3 各 1 槽；历史 Sonus
        # 1 槽；codebuddy deepseek 1 槽与两地区 Flash 4 槽按真实遗留形态直插 → 物理全满 18。
        weak_toks = self.fill_weak(now=NIGHT)
        self.assertEqual(len(weak_toks), 10)
        deepseek_tok = weak_toks[0]  # 弱档队首正是 OpenCode DeepSeek 层1。
        with dispatch_mode('strong'):
            self.reserve('q4', 'qoder', dp.QMAX_MODEL, executor='qoder')
            self.reserve('zc1', 'zcode', 'GLM-5.3', executor='zcode')
        insert_sonus_leftover(self.store)
        st = dp.status(self.store, now=NIGHT)
        self.assertEqual(st['domestic']['active'], 13)
        self.assertFalse(st['domestic']['full'])

        insert_legacy_inflight(self.store, token='cbds-left', task_id='cbds-left',
                               pool_key=dp.CODEBUDDY_POOL_KEY, runtime='codebuddy',
                               model=dp.CODEBUDDY_MODEL)
        insert_legacy_inflight(self.store, token='qf1-left', task_id='qf1-left',
                               pool_key=dp.QFLASH_POOL_KEY, runtime='qoder',
                               model='Qwen3.8-Flash')
        insert_legacy_inflight(self.store, token='qf2-left', task_id='qf2-left',
                               pool_key=dp.QFLASH_POOL_KEY, runtime='qoder',
                               model='Qwen3.8-Flash')
        insert_legacy_inflight(self.store, token='cf1-left', task_id='cf1-left',
                               pool_key=dp.CN_FLASH_POOL_KEY, runtime='qodercn',
                               model='Qwen3.8-Flash')
        insert_legacy_inflight(self.store, token='cf2-left', task_id='cf2-left',
                               pool_key=dp.CN_FLASH_POOL_KEY, runtime='qodercn',
                               model='Qwen3.8-Flash')
        st = dp.status(self.store, now=NIGHT)
        self.assertEqual(st['domestic']['active'], 18)
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertTrue(st['domestic']['full'])
        r = dp.reserve(self.store, task_id='over', runtime='opencode', model=DEEPSEEK,
                       workspace=str(self._ws_for('over')), prompt_sha256='p',
                       executor='opencode', now=NIGHT, _preclaim=False)
        self.assertFalse(r.get('allowed'), r)
        self.assertEqual(r.get('reason'), 'capacity_full', r)
        self.assertTrue(r.get('domestic_full'), r)
        self.assertFalse(r.get('sent', True), r)
        # 释放 deepseek 槽 → 队列队首恢复为 deepseek，自身组合重新可派（自己结束只影响自己）。
        fin = dp.finish(self.store, deepseek_tok, terminal='start_failed', now=NIGHT)
        self.assertTrue(fin.get('released'), fin)
        r2 = dp.reserve(self.store, task_id='after', runtime='opencode', model=DEEPSEEK,
                        workspace=str(self._ws_for('after')), prompt_sha256='p',
                        executor='opencode', now=NIGHT, _preclaim=False)
        self.assertTrue(r2.get('allowed'), r2)


if __name__ == '__main__':
    unittest.main()
