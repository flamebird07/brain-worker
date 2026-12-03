"""BW-CODEBUDDY-MAIN-S3 离线回归：独立 CodeBuddy CLI 精确模型 deepseek-v4.1-flash 恢复。

全部使用临时 SQLite + 进程内合成 stub（tests/stub_codebuddy_live.py），零真实网络/账号/模型/
子进程、零真实池。覆盖任务政策：
- 独立池 codebuddy:deepseek-v4.1-flash=1（BW-WORKER-WIDGET-20261018-S3 起与 GLM 各自
  独立 1 槽），AUTO 层=3（BW-CB-REORDER-20261020 用户明确指令：由旧层=0 下调，排三
  内置 Max（1）与 claude（2）之后、紧挨 opencode:deepseek-v4.1-flash-free（4）之前）；
  本轮真实失败（round 候选剔除）后落其余合格层；显式 executor/qodercn 不越权跨执行器改派；
- 仅 1 个 CodeBuddy GLM，第二个在弱档全满时拒绝，终态释放后可复用；总 17（含
  OpenCode DeepSeek 1 槽、国际 Qwen4-Max-Preview 1 槽及恢复的 CN DeepSeek 尾池）与
  迁移债务守卫、同 workspace/unknown 不绕过；
- codebuddy 无时段门（PEAK/GAP/DAY 仍可选，不套 Claude 离峰窗 / Max 夜间窗）；
- WorkBuddy 与 CodeBuddy 旧模型（含旧 GLM）仍退休：execution_control 只为精确模型解禁；
- 正式 codebuddy_live 传输用可移植 synthetic stub 验证成功读写回执/报告绑定、模型漂移拒绝、
  exit0 但错误/无工具不伪成功、启动/取消/异常释放或 unknown 保留、不误清既有占位；
- 工具证据只按原始 tool_use/tool_result 统计：合成 Read+Write 成功回执、零工具格式合格报告
  （无工程执行证据）、缺 tool_result 回执如实列缺失；business_verified 恒 false；
- 超时口径：缺省不加墙钟限制、显式正数才生效、<=0 零副作用拒绝；起止时间真实采集，
  注入时钟保持离线确定性；
- 正式 main 只为该精确 model 开放，其它 model 派发前零副作用 manual_relay_only 拒绝。
- BW-HUNGERG-REMOVE-20261201（当前权威）：弱档为 6 池 9 槽纯优先级队列（OpenCode
  DeepSeek > CodeBuddy GLM > Claude×2 > ZCode Flash >
  qodercn:Qwen-3.8-Max×2（仅上海夜间）> qodercn:DeepSeek-Flash×2）；
  HungerG 三键（qoder:HungerG / qodercn:HungerG / opencode-go:hungerg-free）都是 0 容量
  retired 历史键，不参与新派；codebuddy:deepseek-v4.1-flash 仍没有任何档位能新派它
  （weak 一律 mode_excluded、sent=false）；国内物理总容量 17、全策略池容量合计 16。
  纯机制用例换到仍处弱档的 codebuddy:glm-5.3-flash 等价复现，绝不删除测试、绝不弱化断言。
"""
import io
import json
import os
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

import dispatch_pool as dp  # noqa: E402
from dispatch_mode_support import dispatch_mode, user_disabled_pools  # noqa: E402
import dispatch_mode as dm  # noqa: E402
import execution_control as ec  # noqa: E402
import prompt_contract as pc  # noqa: E402
import codebuddy_direct as cb  # noqa: E402
import codebuddy_live as cl  # noqa: E402
import stub_codebuddy_live as stub  # noqa: E402

CB = 'codebuddy:deepseek-v4.1-flash'
CB_MODEL = 'deepseek-v4.1-flash'
# BW-WEAK-RESTRUCTURE-20261116: 弱档层2的 CodeBuddy GLM（weak 仍可真实 claim）——
# 纯机制用例的换池载体；deepseek 池键 CB 保留给负例断言。
CB_GLM = 'codebuddy:glm-5.3-flash'
CB_GLM_MODEL = 'glm-5.3-flash'
QMAX = dp.QMAX_POOL_KEY
CN_MAX = 'qodercn:Qwen-3.8-Max'
CN_CUSTOM_MAX = 'qodercn:Qwen-3.8-Max'
CLAUDE = 'claude:deepseek-flash'
ZCODE = 'zcode:GLM-5.3'
QFLASH = 'qoder:Qwen3.8-Flash'
CN_FLASH = 'qodercn:Qwen3.8-Flash'
MAXES = (QMAX, CN_MAX, CN_CUSTOM_MAX)
SHA = 'p' + '0' * 63

# 北京时间工作日高峰（两个 CN Max 窗外；claude 自 BW-CLAUDE-ALLDAY-QMAX-AFTER-20261023
# 起全天可派）/间隙/夜间，用于验证 codebuddy 无时段门。
PEAK = datetime(2026, 10, 12, 1, 0, 0, tzinfo=timezone.utc)    # 北京周一 09:00
GAP = datetime(2026, 10, 12, 4, 30, 0, tzinfo=timezone.utc)    # 北京周一 12:30
DAY = datetime(2026, 10, 8, 0, 0, 0, tzinfo=timezone.utc)      # 北京 08:00（窗外）
NIGHT = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)   # 北京 23:00


def _valid_report(stage, workspace) -> str:
    """构造通过 analyze_report 正文格式门的合成九节报告：独占首末标记、阶段 token、路径等值、
    九标题顺序、结语。仅作离线绑定回归的合成正文，不代表任何真实执行结果。"""
    body = [pc.REPORT_START,
            f'阶段编号与执行方式：{stage}；direct。',
            f'实际项目绝对路径：{workspace}',
            '汇报时间与执行环境：offline-synthetic']
    for header in pc.SECTION_HEADERS:
        body.append('')
        body.append(header)
        body.append('- 合成小节内容')
    body.append('')
    body.append(pc.CLOSING_LINE)
    body.append(pc.REPORT_END)
    return '\n'.join(body)


def _success_stream(report_text, *, model=CB_GLM_MODEL, session='S1', errors=None,
                    tools=('Read', 'Write')):
    """构造合法成功 stream-json。tools 非空时附带**真实形状**的 tool_use 与同 ID 成功
    tool_result（Read + Write），供适配器统计工具证据；tools=() 时为零工具纯文本流。
    这是**合成协议**，不执行真实文件 IO，也不证明任何业务结果。errors 非空会破坏成功
    信封（用于 exit0 但不伪成功）。
    BW-WEAK-RESTRUCTURE-20261116: 缺省 model 同步换到弱档层2载体 glm-5.3-flash，与
    TestLiveTransport._run 的缺省请求模型一致（否则 init.model 相对请求模型即漂移）。"""
    err = [] if errors is None else errors
    init = {'type': 'system', 'subtype': 'init', 'session_id': session,
            'model': model, 'tools': list(tools), 'mcp_servers': [],
            'permissionMode': 'dontAsk'}
    lines = [json.dumps(init, ensure_ascii=False)]
    if tools:
        calls = [{'type': 'tool_use', 'id': 'tu-read-1', 'name': 'Read',
                  'input': {'file_path': 'C:/ws/probe.txt'}},
                 {'type': 'tool_use', 'id': 'tu-write-1', 'name': 'Write',
                  'input': {'file_path': 'C:/ws/probe.txt', 'content': 'ok'}}]
        lines.append(json.dumps(
            {'type': 'assistant', 'session_id': session,
             'message': {'model': model,
                         'usage': {'input_tokens': 5, 'output_tokens': 7},
                         'content': calls}}, ensure_ascii=False))
        lines.append(json.dumps(
            {'type': 'user', 'session_id': session,
             'message': {'content': [
                 {'type': 'tool_result', 'tool_use_id': 'tu-read-1',
                  'is_error': False,
                  'content': [{'type': 'text', 'text': 'probe file body'}]},
                 {'type': 'tool_result', 'tool_use_id': 'tu-write-1',
                  'is_error': False,
                  'content': [{'type': 'text', 'text': 'file written'}]}]}},
            ensure_ascii=False))
    lines.append(json.dumps(
        {'type': 'assistant', 'session_id': session,
         'message': {'model': model, 'usage': {'input_tokens': 5, 'output_tokens': 7},
                     'content': [{'type': 'text', 'text': report_text}]}},
        ensure_ascii=False))
    result = {'type': 'result', 'subtype': 'success', 'is_error': False,
              'session_id': session, 'usage': {'input_tokens': 5, 'output_tokens': 7},
              'modelUsage': {}, 'result': report_text, 'errors': err}
    lines.append(json.dumps(result, ensure_ascii=False))
    return ('\n'.join(lines) + '\n').encode('utf-8')


class _PoolBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-cb-react-')
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self._n = 0
        patches = [
            mock.patch.object(dp, '_zcode_availability_blocked', lambda *a, **k: None),
            mock.patch.object(dp, 'process_identity',
                              return_value={'state': 'alive', 'created': 'c1'}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        with closing(dp.connect(self.store)) as conn:
            dp._rotation_row(conn)
            conn.execute('PRAGMA journal_mode=DELETE')

    def ws(self, tid):
        d = self.base / 'ws' / str(tid)
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    def occupy_layer1_weak_slots(self):
        # Claim every pool ahead of GLM in exact weak-priority order: OpenCode
        # DeepSeek (tier1) + Cursor auto (tier2) precede CodeBuddy GLM (tier3).
        combos = (dp.OPENCODE_DEEPSEEK_POOL_KEY, dp.CURSOR_POOL_KEY)
        with dispatch_mode('weak'):
            for i, pk in enumerate(combos):
                rt, m = pk.split(':', 1)
                r = dp.select_and_claim(
                    self.store, task_id=f'pre-weak-{i}', runtime=rt, model=m,
                    workspace=self.ws(f'pre-weak-{i}'),
                    prompt_sha256=SHA, stage='pre-weak', executor=rt,
                    _preclaim=False)
                assert r.get('allowed'), (pk, r)

    def seed(self, pk, n=1, state='reserved', task_prefix=None):
        runtime, model = pk.split(':', 1)
        with closing(dp.connect(self.store)) as conn:
            for _ in range(n):
                self._n += 1
                tok = f'cbseed-{self._n}'
                tid = (task_prefix or 'cbtask') + f'-{self._n}'
                conn.execute('INSERT INTO attempts(token, task_id, runtime, model, '
                             'pool_key, state, child_pid, reserved_at_utc, workspace) '
                             'VALUES(?,?,?,?,?,?,?,?,?)',
                             (tok, tid, runtime, model, pk, state, None,
                              dp._iso(NIGHT), str(self.base / (tid))))
            conn.execute('PRAGMA journal_mode=DELETE')

    def reserve(self, tid, runtime, model, executor='auto', now=NIGHT):
        return dp.reserve(self.store, task_id=tid, runtime=runtime, model=model,
                          workspace=self.ws(tid), prompt_sha256=SHA, stage='s',
                          now=now, executor=executor, _preclaim=False)


class TestCodebuddyPoolPriority(_PoolBase):
    def test_codebuddy_has_one_independent_slot(self):
        self.assertEqual(dp.capacity_for(CB), 1)
        self.assertIn(CB, dp.MAIN_FORCE_KEYS)
        # BW-CURSOR-CLI-20261203: domestic physical capacity 18; all-policy
        # pool capacity sums to 17; the weak queue has 7 pools and 10 slots.
        self.assertEqual(dp.DOMESTIC_TOTAL_CAPACITY, 18)
        self.assertEqual(sum(dp.capacity_for(k) for k in dm.ALL_POOL_KEYS), 17)
        self.assertEqual(sum(dp.capacity_for(k)
                             for k in dm.allowed_pools_for_mode('weak')), 10)
        self.assertEqual(len(dm.allowed_pools_for_mode('weak')), 7)

    def test_pool_priority_codebuddy_is_five(self):
        # Authoritative weak order (BW-CURSOR-CLI-20261203): OpenCode DeepSeek >
        # Cursor auto > CodeBuddy GLM > Claude > ZCode Flash > CN custom Max > CN DeepSeek.
        # The three HungerG keys are absent and have zero capacity.
        self.assertEqual(dp.POOL_PRIORITY, dict(dm.WEAK_PRIORITY))
        self.assertEqual(dp.POOL_PRIORITY[dp.OPENCODE_DEEPSEEK_POOL_KEY], 1)
        self.assertEqual(dp.POOL_PRIORITY[dp.CURSOR_POOL_KEY], 2)
        self.assertEqual(dp.POOL_PRIORITY[CB_GLM], 3)
        self.assertEqual(dp.POOL_PRIORITY[CLAUDE], 4)
        self.assertEqual(dp.POOL_PRIORITY[dp.ZCODE_FLASH_POOL_KEY], 5)
        self.assertEqual(dp.POOL_PRIORITY[CN_CUSTOM_MAX], 6)
        self.assertEqual(dp.POOL_PRIORITY[dp.CN_DEEPSEEK_POOL_KEY], 7)
        for retired in ('qoder:HungerG', 'qodercn:HungerG',
                        dp.OPENCODE_GO_POOL_KEY):
            self.assertNotIn(retired, dp.POOL_PRIORITY)
            self.assertEqual(dp.capacity_for(retired), 0)
        self.assertNotIn(dp.OPENCODE_GLM_POOL_KEY, dp.POOL_PRIORITY)
        self.assertLess(dp.POOL_PRIORITY[dp.OPENCODE_DEEPSEEK_POOL_KEY],
                        dp.POOL_PRIORITY[dp.CURSOR_POOL_KEY])
        self.assertLess(dp.POOL_PRIORITY[dp.CURSOR_POOL_KEY],
                        dp.POOL_PRIORITY[CB_GLM])
        self.assertLess(dp.POOL_PRIORITY[CB_GLM], dp.POOL_PRIORITY[CLAUDE])
        self.assertLess(dp.POOL_PRIORITY[CLAUDE],
                        dp.POOL_PRIORITY[dp.ZCODE_FLASH_POOL_KEY])
        self.assertLess(dp.POOL_PRIORITY[dp.ZCODE_FLASH_POOL_KEY],
                        dp.POOL_PRIORITY[CN_CUSTOM_MAX])
        self.assertLess(dp.POOL_PRIORITY[CN_CUSTOM_MAX],
                        dp.POOL_PRIORITY[dp.CN_DEEPSEEK_POOL_KEY])
        self.assertNotIn(CB, dp.POOL_PRIORITY)
        self.assertNotIn(dp.ZCODE_POOL_KEY, dp.POOL_PRIORITY)
        self.assertNotIn(dp.SONUS_POOL_KEY, dp.POOL_PRIORITY)
        self.assertNotIn(dp.QMAX_POOL_KEY, dp.POOL_PRIORITY)

    def test_auto_prefers_max_over_codebuddy_when_all_free(self):
        # BW-CB-REORDER-20261020：AUTO 绝不在 Max/claude 有空位时落 CodeBuddy。
        # BW-WEAK-RESTRUCTURE-20261116: codebuddy:deepseek 在任何档位都不可新派；
        # BW-HUNGERG-REMOVE-20261201: 国际槽恢复 Qwen4-Max-Preview，medium 夜间窗内可派，
        # 「Max 优先于 CodeBuddy」的层序对照在中档复现；弱档显式 deepseek 请求如实
        # mode_excluded。
        with dispatch_mode('medium'):
            out = self.reserve('t1', 'qoder', dp.QMAX_MODEL, 'auto')
            self.assertTrue(out.get('allowed'), out)
            chosen = ((out.get('selected') or {}).get('pool_key')
                      or out.get('pool_key'))
            self.assertIn(chosen, MAXES, out)
            self.assertNotEqual(chosen, CB, out)
        with dispatch_mode('weak'):
            excluded = self.reserve('t1-weak', 'codebuddy', CB_MODEL,
                                    'codebuddy')
            self.assertFalse(excluded.get('allowed'), excluded)
            self.assertEqual(excluded['reason'], 'mode_excluded', excluded)
            self.assertFalse(excluded.get('sent'), excluded)
            self.assertIsNone(excluded.get('token'), excluded)

    def test_auto_lands_codebuddy_after_deepseek_and_claude_full(self):
        # Walk the authoritative 10-slot weak queue (OpenCode DeepSeek > Cursor auto >
        # CodeBuddy GLM > Claude×2 > ZCode Flash > CN custom Max×2 > CN DeepSeek×2),
        # routing each non-head request to the current head and claiming the head.
        head = self.reserve('d0', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(head.get('allowed'), head)
        self.assertEqual(head['pool_key'], dp.OPENCODE_DEEPSEEK_POOL_KEY, head)
        out_cursor = self.reserve('t3', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out_cursor.get('routing_required'), out_cursor)
        self.assertEqual(out_cursor['selected']['pool_key'], dp.CURSOR_POOL_KEY,
                         out_cursor)
        cur = self.reserve('cur1', 'cursor', dp.CURSOR_MODEL, 'cursor')
        self.assertTrue(cur.get('allowed'), cur)
        out = self.reserve('t3b', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out.get('routing_required'), out)
        self.assertEqual(out['selected']['pool_key'], CB_GLM, out)
        self.reserve('cb1', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        out4 = self.reserve('t6', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out4.get('routing_required'), out4)
        self.assertEqual(out4['selected']['pool_key'], CLAUDE, out4)
        self.reserve('cl1', 'claude', 'deepseek-flash', 'claude')
        self.reserve('cl2', 'claude', 'deepseek-flash', 'claude')
        out5 = self.reserve('t7', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out5.get('routing_required'), out5)
        self.assertEqual(out5['selected']['pool_key'], dp.ZCODE_FLASH_POOL_KEY,
                         out5)
        self.reserve('zf1', 'zcode', 'GLM-5.3-Flash', 'zcode')
        out6 = self.reserve('t8', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out6.get('routing_required'), out6)
        self.assertEqual(out6['selected']['pool_key'], CN_CUSTOM_MAX, out6)
        self.reserve('ccm1', 'qodercn', 'Qwen-3.8-Max', 'qodercn')
        self.reserve('ccm2', 'qodercn', 'Qwen-3.8-Max', 'qodercn')
        out6b = self.reserve('t8b', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertTrue(out6b.get('routing_required'), out6b)
        self.assertEqual(out6b['selected']['pool_key'], dp.CN_DEEPSEEK_POOL_KEY,
                         out6b)
        self.reserve('cds1', 'qodercn', 'DeepSeek-Flash', 'qodercn')
        self.reserve('cds2', 'qodercn', 'DeepSeek-Flash', 'qodercn')
        out7 = self.reserve('t9', 'opencode', dp.OPENCODE_DEEPSEEK_MODEL, 'auto')
        self.assertFalse(out7.get('allowed'), out7)
        # Weak queue full -> capacity_full, with no dispatch or token.
        self.assertEqual(out7['reason'], 'capacity_full', out7)
        self.assertFalse(out7.get('sent'), out7)
        self.assertIsNone(out7.get('token'), out7)
        # BW-WEAK-RESTRUCTURE-20261116 负例：弱档显式 CodeBuddy deepseek 请求一律
        # mode_excluded（sent=false、零新占位、绝不静默换模型）。
        out8 = self.reserve('t10', 'codebuddy', CB_MODEL, 'codebuddy')
        self.assertFalse(out8.get('allowed'), out8)
        self.assertEqual(out8['reason'], 'mode_excluded', out8)
        self.assertFalse(out8.get('sent'), out8)
        self.assertIsNone(out8.get('token'), out8)

    def test_after_codebuddy_occupied_auto_lands_max(self):
        # CodeBuddy 名额被占 → AUTO 仍按层序选择，绝不落 CodeBuddy deepseek。
        # BW-WEAK-RESTRUCTURE-20261116: codebuddy:deepseek-v4.1-flash 已从弱档移除且本就
        # 不在 strong/medium——「CodeBuddy 在途」按真实形态 seed 为遗留占用（不追杀、
        # 不假释放）；「AUTO 落国际 Qwen4-Max-Preview」的层序对照在中档（北京 23:00 夜间
        # 窗内）复现；弱档显式 deepseek 请求如实 mode_excluded（sent=false）。
        self.seed(CB, 1, task_prefix='occ')
        with dispatch_mode('medium'):
            # BW-HUNGERG-REMOVE-20261201: 中档请求组合用可派的国际 Qwen4-Max-Preview。
            out = self.reserve('t2', 'qoder', dp.QMAX_MODEL, 'auto')
            self.assertTrue(out.get('allowed'), out)
            chosen = ((out.get('selected') or {}).get('pool_key')
                      or out.get('pool_key'))
            self.assertIn(chosen, MAXES, out)
            self.assertNotEqual(chosen, CB, out)
        with dispatch_mode('weak'):
            excluded = self.reserve('t2b', 'codebuddy', CB_MODEL, 'codebuddy')
            self.assertFalse(excluded.get('allowed'), excluded)
            self.assertEqual(excluded['reason'], 'mode_excluded', excluded)
            self.assertFalse(excluded.get('sent'), excluded)
            self.assertIsNone(excluded.get('token'), excluded)

    def test_round_failed_codebuddy_falls_to_next_qualified(self):
        # 本轮 CodeBuddy 真实失败 → 候选剔除后，_select_main_force 在剩余合格候选里仍按
        # 层序选择。BW-HUNGERG-REMOVE-20261201: GLM 剔除后落到更高合格层（OpenCode
        # DeepSeek 队首），绝不落到被移出的池。
        with closing(dp.connect(self.store)) as conn:
            elig = set(dp._eligible_main_forces(conn, False, NIGHT))
            self.assertNotIn(CB, elig)  # deepseek 已移出弱档，绝不在候选
            self.assertIn(CB_GLM, elig)  # CodeBuddy GLM 无时段门，默认可选
            elig.discard(CB_GLM)
            target, reason = dp._select_main_force(conn, CB_GLM, NIGHT,
                                                   eligible=elig)
        self.assertEqual(reason, 'main_force_selected')
        self.assertIn(target, dp.OPENCODE_POOL_KEYS)

    def test_only_one_codebuddy_second_rejected(self):
        # codebuddy:glm-5.3-flash（弱档层2、独立 1 槽）复现「唯一名额、第二个拒绝、文案
        # 含 capacity of 1」；deepseek 池仍无任何档位可新派。
        # BW-WEAK-TIER-ENFORCE-20261122: 弱档纯优先级队列——先占满层1（OpenCode DeepSeek）
        # 才能 claim GLM；要让第二个 GLM 请求如实 capacity_full（而非被队列改派到层3+
        # 空位），还需占满 claude×2、zcode GLM-5.3-Flash 与 CN 尾部，队列全满才拒绝。
        self.occupy_layer1_weak_slots()
        first = self.reserve('a', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        self.assertTrue(first.get('allowed'), first)
        self.reserve('cl1', 'claude', 'deepseek-flash', 'claude')
        self.reserve('cl2', 'claude', 'deepseek-flash', 'claude')
        self.reserve('zf1', 'zcode', 'GLM-5.3-Flash', 'zcode')
        # Lower-priority pools are not dispatchable while GLM is the queue head;
        # seed real-shaped inflight rows to make the queue genuinely full.
        self.seed(CN_CUSTOM_MAX, 2, task_prefix='pre-weak-ccm')
        self.seed(dp.CN_DEEPSEEK_POOL_KEY, 2, task_prefix='pre-weak-cds')
        second = self.reserve('b', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        self.assertFalse(second.get('allowed'), second)
        self.assertEqual(second['reason'], 'capacity_full')
        self.assertTrue(any('capacity of 1' in r for r in second['reasons']), second)

    def test_explicit_qoder_never_crosses_to_codebuddy(self):
        # BW-WEAK-RESTRUCTURE-20261116: 「显式 Qoder 不跨执行器」的既有语义在中档
        # （北京 23:00 Max 夜间窗内可派）复现。
        # BW-HUNGERG-REMOVE-20261201: 国际 Qwen4-Max-Preview 不在弱档——弱档显式 Qoder
        # 请求如实 mode_excluded（sent=false、零占位），绝不跨执行器落到 CodeBuddy。
        with dispatch_mode('medium'):
            out = self.reserve('q', 'qoder', dp.QMAX_MODEL, 'qoder')
            self.assertEqual(out['pool_key'], QMAX)
            self.assertFalse(out.get('routing_required'))
        with dispatch_mode('weak'):
            taken_over = self.reserve('q-weak', 'qoder', dp.QMAX_MODEL, 'qoder')
            self.assertFalse(taken_over.get('allowed'), taken_over)
            self.assertEqual(taken_over.get('reason'), 'mode_excluded', taken_over)
            self.assertFalse(taken_over.get('sent'), taken_over)
            self.assertNotEqual(taken_over.get('pool_key'), CB, taken_over)

    def test_codebuddy_no_time_window_gate_across_dayparts(self):
        # CodeBuddy GLM 自身无任何时段门（BW-WEAK-RESTRUCTURE-20261116: 换到弱档的
        # codebuddy:glm-5.3-flash 复现——deepseek 池已移出弱档，weak 各时刻都不在候选）。
        for now in (PEAK, GAP, DAY, NIGHT):
            with closing(dp.connect(self.store)) as conn:
                elig = dp._eligible_main_forces(conn, False, now)
            self.assertIn(CB_GLM, elig, f'codebuddy glm must be eligible at {now}')
            self.assertNotIn(CB, elig,
                             'deepseek must stay mode-excluded from weak candidates')
            self.assertFalse(dp._max_window_blocks(CB_GLM, now))
        # 对照（BW-WEAK-TIER-ENFORCE-20261122: 弱档纯优先级队列、无任何时段门）——PEAK
        # 的 claude 在弱档照常在候选（高峰门已从弱档删除、恒放行）；Claude 高峰门机制
        # 本身改在 medium 档验证（同一 PEAK 时刻 claude 不在 medium 候选）。
        # Weak removes the Claude peak gate; medium retains it.
        with closing(dp.connect(self.store)) as conn:
            self.assertIn(CLAUDE, dp._eligible_main_forces(conn, False, PEAK))
        with dispatch_mode('medium'), closing(dp.connect(self.store)) as conn:
            self.assertNotIn(CLAUDE, dp._eligible_main_forces(conn, False, PEAK))
        # CN custom Max is weak-only and follows Shanghai 22:00 inclusive to
        # 08:00 exclusive; the other weak pools have no such gate.
        with closing(dp.connect(self.store)) as conn:
            elig_day = dp._eligible_main_forces(conn, False, DAY)
            self.assertNotIn(CN_CUSTOM_MAX, elig_day)
            self.assertNotIn(dp.ZCODE_POOL_KEY, elig_day)
            for pk in (dp.OPENCODE_DEEPSEEK_POOL_KEY, dp.CN_DEEPSEEK_POOL_KEY):
                self.assertIn(pk, elig_day)
            elig_night = dp._eligible_main_forces(conn, False, NIGHT)
            self.assertIn(CN_CUSTOM_MAX, elig_night)
        # CN custom Max is never strong/medium eligible, even at night.
        with user_disabled_pools(frozenset()),                 dispatch_mode('strong'), closing(dp.connect(self.store)) as conn:
            elig_s = dp._eligible_main_forces(conn, False, NIGHT)
            self.assertNotIn(CB, elig_s)
            self.assertNotIn(CN_CUSTOM_MAX, elig_s)
            for pk in (QMAX, CLAUDE):
                self.assertIn(pk, elig_s)
        with dispatch_mode('medium'), closing(dp.connect(self.store)) as conn:
            self.assertNotIn(CN_CUSTOM_MAX,
                             dp._eligible_main_forces(conn, False, NIGHT))

    def test_total_guard_blocks_eighteenth(self):
        # Fill all 18 physical slots with real-shaped rows, including the retired
        # CodeBuddy DeepSeek row and the restored CN DeepSeek tail.
        self.seed(ZCODE, 1, task_prefix='full')
        self.seed(dp.ZCODE_FLASH_POOL_KEY, 1, task_prefix='full')
        self.seed(CB, 1, task_prefix='full')
        self.seed(CB_GLM, 1, task_prefix='full')
        self.seed(dp.CURSOR_POOL_KEY, 1, task_prefix='full')
        self.seed(QMAX, 1, task_prefix='full')
        self.seed(CN_CUSTOM_MAX, 2, task_prefix='full')
        self.seed(dp.CN_DEEPSEEK_POOL_KEY, 2, task_prefix='full')
        self.seed(CLAUDE, 2, task_prefix='full')
        self.seed(dp.OPENCODE_DEEPSEEK_POOL_KEY, 1, task_prefix='full')
        self.seed(QFLASH, 2, task_prefix='full')
        self.seed(CN_FLASH, 2, task_prefix='full')
        self.seed(dp.SONUS_POOL_KEY, 1, task_prefix='full')
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._domestic_active(conn), 18)
        # A full physical pool rejects even an otherwise dispatchable weak pool.
        out = self.reserve('over', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        self.assertFalse(out.get('allowed'), out)
        self.assertTrue(out.get('domestic_full') or out['reason'] == 'capacity_full', out)

    def test_workspace_conflict_and_unknown_not_bypassed_for_codebuddy(self):
        # BW-WEAK-RESTRUCTURE-20261116: 换到弱档的 codebuddy:glm-5.3-flash 复现同
        # workspace 单写守卫（deepseek 池已无任何档位可新派）。
        # BW-WEAK-TIER-ENFORCE-20261122 + BW-HUNGERG-WEAK-20261128: 弱档纯优先级队列
        # ——先占满层1-4，GLM 才是队首、首个请求才能真实 claim；单写守卫先于队列裁决。
        self.occupy_layer1_weak_slots()
        shared = self.ws('shared')
        r1 = dp.reserve(self.store, task_id='w1', runtime='codebuddy',
                        model=CB_GLM_MODEL,
                        workspace=shared, prompt_sha256=SHA, stage='s', now=NIGHT,
                        executor='codebuddy', _preclaim=False)
        self.assertTrue(r1.get('allowed'), r1)
        r2 = dp.reserve(self.store, task_id='w2', runtime='codebuddy',
                        model=CB_GLM_MODEL,
                        workspace=shared, prompt_sha256=SHA, stage='s', now=NIGHT,
                        executor='codebuddy', _preclaim=False)
        self.assertFalse(r2.get('allowed'), r2)
        self.assertEqual(r2['reason'], 'workspace_in_flight')

    def test_release_allows_reuse_of_codebuddy_slot(self):
        # BW-WEAK-RESTRUCTURE-20261116: 换到弱档的 codebuddy:glm-5.3-flash 复现
        # 「终态释放后同槽可复用」。
        # BW-WEAK-TIER-ENFORCE-20261122 + BW-HUNGERG-WEAK-20261128: 弱档纯优先级队列
        # ——先占满层1-4，GLM 才是队首可被 claim；释放后队首仍为 GLM，同槽可复用。
        self.occupy_layer1_weak_slots()
        first = self.reserve('r1', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        self.assertTrue(first.get('allowed'), first)
        # 终态释放本次 reserved 占位（无 child 的合法取消路径）。
        rel = dp.finish(self.store, first['token'], terminal='cancelled', now=NIGHT,
                        wrapper_pid=None)
        self.assertTrue(rel.get('released') or rel.get('settled'), rel)
        again = self.reserve('r2', 'codebuddy', CB_GLM_MODEL, 'codebuddy')
        self.assertTrue(again.get('allowed'), again)


class TestControlPlaneRetirement(unittest.TestCase):
    def _plan(self, runtime, model):
        return {'task_id': 'T', 'stage': 's', 'runtime': runtime, 'model': model,
                'workspace': '/tmp/x', 'cwd': '/tmp/x', 'prompt_sha256': SHA,
                'grants': {'edits': [], 'bash': [], 'read_dirs': []},
                'max_concurrency': 1, 'active_tasks': []}

    def _actual(self, runtime, model):
        return {'task_id': 'T', 'stage': 's', 'runtime': runtime, 'model': model,
                'workspace': '/tmp/x', 'cwd': '/tmp/x', 'prompt_sha256': SHA,
                'shell': False, 'argv': ['node', 'cli.js'],
                'grants': {'edits': [], 'bash': [], 'read_dirs': [],
                           'tool_visibility': [], 'allowed_tools': [],
                           'disallowed_tools': [], 'visible_tools': []}}

    def test_reactivated_model_not_retired(self):
        pf = ec.preflight(self._plan('codebuddy', CB_MODEL),
                          self._actual('codebuddy', CB_MODEL))
        self.assertFalse(pf.get('manual_relay_only'), pf)
        self.assertFalse(any('retired' in r for r in pf['reasons']), pf['reasons'])

    def test_old_codebuddy_model_still_retired(self):
        pf = ec.preflight(self._plan('codebuddy', 'glm-4'),
                          self._actual('codebuddy', 'glm-4'))
        self.assertTrue(pf.get('manual_relay_only'), pf)
        self.assertFalse(pf['ok'])
        self.assertTrue(any('retired' in r for r in pf['reasons']), pf['reasons'])

    def test_workbuddy_still_retired(self):
        pf = ec.preflight(self._plan('workbuddy', 'anything'),
                          self._actual('workbuddy', 'anything'))
        self.assertTrue(pf.get('manual_relay_only'), pf)
        self.assertFalse(pf['ok'])


class TestLiveTransport(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='bw-cb-live-')
        self.base = Path(self._tmp.name)
        self.store = str(self.base / 'dispatch.sqlite3')
        self.assertNotEqual(self.store, str(dp.default_store_path()))
        self.work = self.base / 'ws'
        self.work.mkdir(parents=True, exist_ok=True)
        self.stage = 'BW-CB-LIVE'
        self.report = _valid_report(self.stage, str(self.work))
        patches = [
            mock.patch.object(dp, '_zcode_availability_blocked', lambda *a, **k: None),
            mock.patch.object(dp, 'process_identity',
                              return_value={'state': 'alive', 'created': 'c1'}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        with closing(dp.connect(self.store)) as conn:
            dp._rotation_row(conn)
            conn.execute('PRAGMA journal_mode=DELETE')
        self.cfg = {'node': 'node', 'cli': 'cli.js'}
        # BW-WEAK-TIER-ENFORCE-20261122: 弱档纯优先级队列——层1 两 OpenCode 未满时，
        # glm-5.3-flash（层2）请求一律被队列接管（routing_required 到队首），正式传输
        # 无法真实 claim；先占满层1，层2 才是队首可被派发（回执/证据/超时/起止时间等
        # 纯机制用例的载体前提）。
        self._occupy_higher_weak_slots()

    def _occupy_higher_weak_slots(self, store=None):
        # BW-CURSOR-CLI-20261203：GLM 现为弱档层3，前方有 OpenCode DeepSeek（层1）
        # 与 Cursor auto（层2）两个独立槽，全部按真实形态占满后 GLM 才是队首。
        combos = (dp.OPENCODE_DEEPSEEK_POOL_KEY, dp.CURSOR_POOL_KEY)
        with dispatch_mode('weak'):
            for i, pk in enumerate(combos):
                rt, m = pk.split(':', 1)
                r = dp.select_and_claim(
                    store or self.store, task_id=f'pre-weak-{i}',
                    runtime=rt, model=m,
                    workspace=str(self.base / f'pre-weak-{i}'),
                    prompt_sha256='1' * 64, stage='pre-weak',
                    executor=rt, _preclaim=False)
                assert r.get('allowed'), (pk, r)

    def _prompt_file(self):
        pf = self.base / 'prompt.txt'
        pf.write_text('do a bounded read-only probe', encoding='utf-8')
        return pf

    def _run(self, *, stdout=b'', returncode=0, task='t', outname='out',
             raise_on_launch=False, raise_after_start=False, timeout=False,
             record=None, child_prober=None, tools_items=None,
             model=CB_GLM_MODEL,
             timeout_seconds=60, now=None):
        # BW-WEAK-RESTRUCTURE-20261116: 缺省模型换到 codebuddy:glm-5.3-flash（弱档层2、
        # 仍可真实 claim）——deepseek 已无任何档位可新派，weak 下正式传输的纯机制用例
        # （回执/证据/超时/起止时间/释放语义）统一用 GLM 载体，本意不变。
        pf = self._prompt_file()
        out = self.base / outname
        factory = stub.make_popen_factory(stdout=stdout, returncode=returncode,
                                          raise_on_launch=raise_on_launch,
                                          raise_after_start=raise_after_start,
                                          timeout=timeout, record=record)
        if child_prober is None:
            child_prober = lambda pid: {'state': 'dead', 'created': None}  # noqa: E731
        return cl.run(self.cfg, workspace=str(self.work), prompt_file=pf, out_dir=out,
                      stage=self.stage, task_id=task, model=model,
                      tools_items=tools_items if tools_items is not None
                      else ['Read', 'Write'],
                      prompt_sha256=cl._sha(pf.read_bytes()),
                      dispatch_store=self.store, popen_factory=factory,
                      child_prober=child_prober, timeout_seconds=timeout_seconds,
                      now=now)

    def _request_times(self, outname='out'):
        req = json.loads((self.base / outname / 'request.json').read_text(encoding='utf-8'))
        return (datetime.fromisoformat(req['started_at_utc']),
                datetime.fromisoformat(req['finished_at_utc']))

    def _assert_request_times(self, out, *, outname='out', expected=None):
        """可复用时间断言：started <= finished；注入时钟时两者都等于注入值；未注入时
        落在调用方给出的真实边界内，且终态释放的 ended_at 与真实 finish 同一时点。"""
        started, finished = self._request_times(outname)
        self.assertLessEqual(started, finished)
        if expected is not None:
            self.assertEqual(started, expected)
            self.assertEqual(finished, expected)
        with closing(dp.connect(self.store)) as conn:
            row = conn.execute('SELECT started_at_utc, ended_at_utc FROM attempts '
                               'WHERE token=?', (out['token'],)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(datetime.fromisoformat(row['ended_at_utc']), finished)
        return started, finished

    def test_model_hard_gate_rejects_other_model_before_side_effects(self):
        out = cl.run(self.cfg, workspace=str(self.work), prompt_file=self._prompt_file(),
                     out_dir=self.base / 'nope', stage=self.stage, task_id='m',
                     model='glm-4', tools_items=[], prompt_sha256=SHA,
                     dispatch_store=self.store)
        self.assertTrue(out.get('manual_relay_only'), out)
        self.assertFalse(out.get('dispatched'))
        self.assertEqual(out['reason'], 'cli_model_rejected')
        self.assertFalse((self.base / 'nope').exists())  # 零副作用：不建目录

    def test_success_read_write_receipt_and_report_binding(self):
        # 合成协议桩：真实形状的 Read/Write tool_use + 对应成功 tool_result（同 ID），
        # 白名单匹配；这不执行任何真实文件 IO，只验证回执统计与传输绑定口径。
        stream = _success_stream(self.report)
        rec = {}
        out = self._run(stdout=stream, returncode=0, task='ok', record=rec,
                        tools_items=['Read', 'Write'])
        self.assertTrue(out['dispatched'], out)
        self.assertTrue(out['passed'], out)
        self.assertTrue(out['protocol_success'], out)
        self.assertTrue(out['report_bound'], out)
        self.assertEqual(out['exit_code'], 0)
        evidence = out['execution_evidence']
        self.assertEqual(evidence['tool_call_count'], 2, evidence)
        self.assertEqual(evidence['tool_result_count'], 2, evidence)
        self.assertEqual(evidence['successful_tool_receipts'], ['tu-read-1', 'tu-write-1'],
                         evidence)
        self.assertEqual(evidence['missing_tool_receipts'], [], evidence)
        self.assertTrue(evidence['execution_evidence_ok'], evidence)
        # business/backend identity never claimed free or verified.
        self.assertFalse(out['business_verified'])
        # shell=False, stdin payload received, cwd isolated, autoupdater disabled.
        self.assertIs(rec['shell'], False, rec)
        self.assertEqual(rec['cwd'], str(self.work), rec)
        self.assertEqual(rec['env_disable_autoupdater'], '1', rec)
        self.assertGreater(rec['stdin_sha256_len'], 0)
        # raw evidence retained on disk.
        outdir = self.base / 'out'
        self.assertEqual((outdir / 'stdout.jsonl').read_bytes(), stream)
        payload = (outdir / 'sent-payload-stdin.bin').read_bytes()
        self.assertTrue(payload)
        text = payload.decode('utf-8')
        self.assertIn(f'runtime=codebuddy；请求模型={CB_GLM_MODEL}', text)
        self.assertIn('不覆盖本轮身份', text)
        req = json.loads((outdir / 'request.json').read_text(encoding='utf-8'))
        self.assertEqual(req['executor_identity']['runtime'], 'codebuddy')
        self.assertEqual(req['executor_identity']['request_model'], CB_GLM_MODEL)
        task_text = self._prompt_file().read_text(encoding='utf-8')
        self.assertTrue(text.endswith('\n\n' + task_text), text)
        sent_contract = text[:-len('\n\n' + task_text)]
        self.assertEqual(req['contract_sha256'],
                         pc.sha256_hex(sent_contract.encode('utf-8')))
        self.assertEqual((outdir / 'response.md').read_text(encoding='utf-8'),
                         self.report)
        self._assert_final_summary(out, 'out')
        # codebuddy slot released after confirmed exit.
        # BW-WEAK-RESTRUCTURE-20261116: 载体为弱档层2的 CodeBuddy GLM 独立 1 槽。
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 0)

    def _assert_final_summary(self, out, outname):
        summary = json.loads((self.base / outname / 'summary.json').read_text(
            encoding='utf-8'))
        for key in ('passed', 'engineering_success', 'protocol_success', 'report_bound',
                    'execution_evidence', 'execution_evidence_gate', 'failure_reasons',
                    'capacity_release', 'business_verified'):
            self.assertEqual(summary[key], out[key], key)
        self.assertFalse(summary['business_verified'])
        self.assertTrue(summary['execution_evidence_gate']['required'])
        return summary

    def test_zero_tool_formatted_report_has_no_engineering_execution_evidence(self):
        stream = _success_stream(self.report, tools=())
        out = self._run(stdout=stream, returncode=0, task='zero', outname='zero',
                        tools_items=[])
        self.assertTrue(out['dispatched'], out)
        self.assertTrue(out['protocol_success'], out)
        self.assertTrue(out['report_bound'], out)
        self.assertFalse(out['passed'], out)
        self.assertFalse(out['engineering_success'], out)
        self.assertEqual(out['failure_reasons'], ['no_tool_calls'])
        self._assert_final_summary(out, 'zero')
        evidence = out['execution_evidence']
        self.assertEqual(evidence['tool_call_count'], 0, evidence)
        self.assertEqual(evidence['tool_result_count'], 0, evidence)
        self.assertEqual(evidence['successful_tool_receipts'], [], evidence)
        self.assertEqual(evidence['missing_tool_receipts'], [], evidence)
        self.assertFalse(evidence['execution_evidence_ok'], evidence)
        self.assertFalse(out['business_verified'])

    def test_missing_tool_result_receipt_is_reported_not_engineering_evidence(self):
        # 只有 tool_use、没有同 ID tool_result：协议文本仍可合格、报告仍可绑定，但缺失
        # 回执必须如实列出，execution_evidence_ok=False；不得当作工程执行已证明。
        base = _success_stream(self.report).decode('utf-8').splitlines()
        kept = [line for line in base if '"tool_result"' not in line]
        stream = ('\n'.join(kept) + '\n').encode('utf-8')
        out = self._run(stdout=stream, returncode=0, task='miss', outname='miss',
                        tools_items=['Read', 'Write'])
        self.assertTrue(out['protocol_success'], out)
        self.assertTrue(out['report_bound'], out)
        self.assertFalse(out['passed'], out)
        self.assertFalse(out['engineering_success'], out)
        self.assertEqual(out['failure_reasons'], ['missing_tool_receipts'])
        self._assert_final_summary(out, 'miss')
        evidence = out['execution_evidence']
        self.assertEqual(evidence['tool_call_count'], 2, evidence)
        self.assertEqual(evidence['tool_result_count'], 0, evidence)
        self.assertEqual(evidence['missing_tool_receipts'], ['tu-read-1', 'tu-write-1'],
                         evidence)
        self.assertFalse(evidence['execution_evidence_ok'], evidence)
        self.assertFalse(out['business_verified'])

    def test_live_cli_engineering_evidence_gate_for_both_exact_models(self):
        for model in cl.MODELS:
            for case, reason in (('success', None), ('zero', 'no_tool_calls'),
                                 ('missing', 'missing_tool_receipts'),
                                 ('failed', 'failed_tool_receipts'),
                                 ('failed_text', 'failed_tool_receipts')):
                with self.subTest(model=model, case=case):
                    events = [json.loads(line) for line in _success_stream(
                        self.report, model=model, tools=() if case == 'zero'
                        else ('Read', 'Write')).decode('utf-8').splitlines()]
                    if case == 'missing':
                        events = [event for event in events if event['type'] != 'user']
                    elif case in ('failed', 'failed_text'):
                        receipt = events[2]['message']['content'][1]
                        receipt['is_error'] = case == 'failed'
                        receipt['content'] = '<tool_use_error>write failed</tool_use_error>'
                    stream = ('\n'.join(json.dumps(event, ensure_ascii=False)
                                        for event in events) + '\n').encode('utf-8')
                    outname = f'cli-{model}-{case}'
                    argv = ['--model', model, '--workspace', str(self.work),
                            '--prompt-file', str(self._prompt_file()),
                            '--output-dir', str(self.base / outname),
                            '--stage', self.stage, '--task-id', outname,
                            '--dispatch-store', self.store, '--tools', 'Read,Write']
                    real_run = cl.run
                    factory = stub.make_popen_factory(stdout=stream)

                    def offline_run(*args, **kwargs):
                        return real_run(*args, **kwargs, popen_factory=factory,
                                        child_prober=lambda pid: {'state': 'dead',
                                                                   'created': None})

                    buf = io.StringIO()
                    with mock.patch.object(cb, 'load_entry_config', return_value=self.cfg), \
                            mock.patch.object(cl, 'run', side_effect=offline_run), \
                            redirect_stdout(buf):
                        code = cl.main(argv)
                    out = json.loads(buf.getvalue())
                    if model == CB_MODEL:
                        # BW-WEAK-RESTRUCTURE-20261116 负例：codebuddy:deepseek-v4.1-flash
                        # 已从弱档移除且本就不在 strong/medium——正式 CLI 入口对它的每个
                        # 用例都在任何副作用之前如实 mode_excluded 拒绝（sent=false、
                        # 不派发、不产出证据文件）；证据门机制由 GLM 分支完整覆盖。
                        self.assertEqual(code, 2, out)
                        self.assertFalse(out['dispatched'], out)
                        self.assertFalse(out.get('sent'), out)
                        self.assertEqual(out['gate']['reason'], 'mode_excluded', out)
                        self.assertFalse(
                            (self.base / outname / 'request.json').exists(), out)
                        continue
                    self.assertEqual(code, 0 if case == 'success' else 3, out)
                    self.assertTrue(out['protocol_success'], out)
                    self.assertTrue(out['report_bound'], out)
                    self.assertEqual(out['passed'], case == 'success', out)
                    self.assertEqual(out['engineering_success'], case == 'success')
                    self.assertEqual(out['execution_evidence_gate']['passed'],
                                     case == 'success')
                    self.assertEqual(out['failure_reasons'], [reason] if reason else [])
                    self._assert_final_summary(out, outname)
                    with closing(dp.connect(self.store)) as conn:
                        row = conn.execute('SELECT success FROM attempts WHERE token=?',
                                           (out['token'],)).fetchone()
                    self.assertEqual(row['success'], int(case == 'success'))

    def test_summary_records_release_failure_not_provisional_success(self):
        with mock.patch.object(dp, 'finish', return_value={'released': False}):
            out = self._run(stdout=_success_stream(self.report), outname='unreleased')
        self.assertTrue(out['engineering_success'], out)
        self.assertFalse(out['passed'], out)
        self.assertEqual(out['failure_reasons'], ['capacity_not_released'])
        self._assert_final_summary(out, 'unreleased')

    def test_summary_records_evidence_write_failure_and_releases_slot(self):
        write_bytes = Path.write_bytes

        def fail_request(path, data):
            if path.name == 'request.json':
                raise OSError('synthetic request write failure')
            return write_bytes(path, data)

        with mock.patch.object(Path, 'write_bytes', fail_request):
            out = self._run(stdout=_success_stream(self.report), outname='write-failure')
        self.assertFalse(out['passed'], out)
        self.assertEqual(out['failure_reasons'], ['evidence_processing_failed'])
        self.assertTrue(out['capacity_release']['released'])
        self._assert_final_summary(out, 'write-failure')

    def test_summary_write_failure_never_returns_success(self):
        write_bytes = Path.write_bytes

        def fail_summary(path, data):
            if path.name == 'summary.json':
                raise OSError('synthetic summary write failure')
            return write_bytes(path, data)

        with mock.patch.object(Path, 'write_bytes', fail_summary):
            out = self._run(stdout=_success_stream(self.report), outname='summary-failure')
        self.assertFalse(out['passed'], out)
        self.assertEqual(out['failure_reasons'], ['summary_write_failed'])
        self.assertTrue(out['capacity_release']['released'])
        self.assertFalse((self.base / 'summary-failure' / 'summary.json').exists())

    def test_omitted_timeout_adds_no_wall_clock_limit(self):
        stream = _success_stream(self.report)
        rec = {}
        out = self._run(stdout=stream, task='nt', outname='nt', record=rec,
                        tools_items=['Read', 'Write'], timeout_seconds=None)
        self.assertTrue(out['passed'], out)
        self.assertIsNone(rec['communicate_timeout'], rec)

    def test_explicit_positive_timeout_is_honored(self):
        stream = _success_stream(self.report)
        rec = {}
        out = self._run(stdout=stream, task='pt', outname='pt', record=rec,
                        tools_items=['Read', 'Write'], timeout_seconds=60)
        self.assertTrue(out['passed'], out)
        self.assertEqual(rec['communicate_timeout'], 60, rec)

    def test_nonpositive_timeout_refused_before_any_side_effect(self):
        # BW-WEAK-RESTRUCTURE-20261116: 载体换到弱档层2的 CodeBuddy GLM（机制不变）。
        for bad in (0, -5):
            outname = f'tobad-{bad}'
            out = cl.run(self.cfg, workspace=str(self.work), prompt_file=self._prompt_file(),
                         out_dir=self.base / outname, stage=self.stage, task_id='to-bad',
                         model=CB_GLM_MODEL, tools_items=[], prompt_sha256=SHA,
                         dispatch_store=self.store, timeout_seconds=bad)
            self.assertTrue(out['dispatch_failed'], out)
            self.assertFalse(out['dispatched'], out)
            self.assertEqual(out['reason'], 'timeout_out_of_bounds', out)
            self.assertFalse((self.base / outname).exists())
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 0)

    def test_request_records_real_start_and_finish(self):
        stream = _success_stream(self.report)
        before = datetime.now(timezone.utc)
        out = self._run(stdout=stream, task='times', outname='times',
                        tools_items=['Read', 'Write'])
        after = datetime.now(timezone.utc)
        started, finished = self._assert_request_times(out, outname='times')
        self.assertGreaterEqual(started, before)
        self.assertLessEqual(finished, after)
        # 未注入时钟：finish 取真实结束点，不能把派工开始值直接当结束值。
        request = json.loads((self.base / 'times' / 'request.json').read_text(
            encoding='utf-8'))
        self.assertEqual(request['started_at_utc'], out['started_at_utc'])
        self.assertEqual(request['finished_at_utc'], out['finished_at_utc'])

    def test_injected_clock_keeps_offline_determinism(self):
        stream = _success_stream(self.report)
        out = self._run(stdout=stream, task='clock', outname='clock',
                        tools_items=['Read', 'Write'], now=NIGHT)
        started, finished = self._assert_request_times(out, outname='clock',
                                                       expected=NIGHT)
        self.assertEqual(started, finished)

    def test_model_drift_rejected(self):
        # init.model 漂移到旧 GLM：协议失败，不伪成功、不绑定。
        # BW-WEAK-RESTRUCTURE-20261116: 载体换到弱档层2的 CodeBuddy GLM（'glm-4' 相对
        # 'glm-5.3-flash' 仍是模型漂移）。
        stream = _success_stream(self.report, model='glm-4')
        out = self._run(stdout=stream, returncode=0, task='drift', outname='drift')
        self.assertTrue(out['dispatched'])
        self.assertFalse(out['protocol_success'], out)
        self.assertFalse(out['passed'], out)
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 0)  # 仍真实释放

    def test_exit0_with_errors_not_falsely_success(self):
        # CLI exit 0 但成功信封带非空 errors：不得绿灯。
        stream = _success_stream(self.report, errors=['some 429 upstream'])
        out = self._run(stdout=stream, returncode=0, task='err', outname='err')
        self.assertTrue(out['dispatched'])
        self.assertFalse(out['protocol_success'], out)
        self.assertFalse(out['passed'], out)

    def test_start_failure_releases_own_slot(self):
        # BW-WEAK-RESTRUCTURE-20261116: 载体为弱档层2的 CodeBuddy GLM 独立 1 槽。
        out = self._run(raise_on_launch=True, task='sf', outname='sf')
        self.assertFalse(out.get('started'), out)
        self.assertTrue(out['capacity_release'].get('released'), out)
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 0)

    def test_exception_after_start_keeps_unknown(self):
        # 绑定成功后 communicate 异常、终态无法确认 → mark_unknown 保留占位，绝不假释放。
        # BW-WEAK-RESTRUCTURE-20261116: 载体为弱档层2的 CodeBuddy GLM 独立 1 槽。
        out = self._run(raise_after_start=True, task='unk', outname='unk')
        self.assertTrue(out.get('launch_unknown'), out)
        self.assertTrue(out['started'])
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 1)
            row = conn.execute("SELECT state FROM attempts WHERE token=?",
                               (out['token'],)).fetchone()
            self.assertEqual(row['state'], 'unknown')  # 仅占位，未释放

    def test_timeout_never_healthy(self):
        # 有界墙钟超时：kill + 回收，按失败结算，绝不写 healthy、不伪成功。
        stream = _success_stream(self.report)
        out = self._run(stdout=stream, timeout=True, task='to', outname='to')
        self.assertTrue(out['dispatched'])
        self.assertTrue(out['timed_out'], out)
        self.assertFalse(out['passed'], out)

    def test_does_not_mis_clear_other_placeholder(self):
        # 预置另一 task 的在途占位；本次 codebuddy 传输的成功释放绝不触碰别人的锁。
        # 弱档队首占位由 OpenCode DeepSeek 承担，foreign 占位用 CN Flash 独立池表达
        # 「别人的锁」，语义不变。
        self.seed_foreign('qodercn', 'Qwen3.8-Flash', CN_FLASH, 'foreign-task')
        stream = _success_stream(self.report)
        out = self._run(stdout=stream, returncode=0, task='iso', outname='iso')
        self.assertTrue(out['passed'], out)
        with closing(dp.connect(self.store)) as conn:
            row = conn.execute('SELECT state FROM attempts WHERE task_id=?',
                               ('foreign-task',)).fetchone()
            self.assertEqual(row['state'], 'reserved')
            self.assertEqual(dp._count_active(conn, CN_FLASH), 1)

    def test_real_structured_429_records_codebuddy_limit_and_isolates_glm(self):
        """BW-WIDGET-QUOTA-20261019-S5：正式 CodeBuddy 入口真实结构化 429（result.errors 里
        独立 status=429）在终态原始字节落盘后、finish 释放前按精确 pool_key 落 main_force_limits；
        绑定真实 attempt/证据 sha256；两 CodeBuddy 池额度独立、互不连带；落标不影响本任务释放。
        BW-WIDGET-QUOTA-20261019-S6：CodeBuddy 展示池不影响路由——_main_force_limit_active
        对 CodeBuddy 恒 False，不阻止下一轮真实尝试。
        BW-WEAK-RESTRUCTURE-20261116: deepseek 池已无任何档位可新派——限额落标/隔离机制
        换到弱档层2的 codebuddy:glm-5.3-flash 载体（GLM 限额不连带 deepseek，隔离方向
        对称等价）。"""
        stream = _success_stream(self.report, errors=[{'status': 429,
                                                       'message': 'rate limited'}])
        out = self._run(stdout=stream, returncode=1, task='q429', outname='q429')
        self.assertFalse(out['protocol_success'], out)
        self.assertTrue(out['main_force_limit']['recorded'], out['main_force_limit'])
        self.assertEqual(out['main_force_limit']['pool_key'], CB_GLM)
        # 表行确实写入（widget 能读出）。
        with closing(dp.connect(self.store)) as conn:
            row = conn.execute('SELECT limited FROM main_force_limits WHERE pool_key=?',
                               (CB_GLM,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(int(row['limited']), 1)
        # 路由不受影响：_main_force_limit_active 对 CodeBuddy 恒 False。
        self.assertFalse(dp.main_force_limited(self.store, CB_GLM, now=NIGHT))
        # 额度独立：GLM 限额绝不连带 deepseek（对称于原「DeepSeek 不连带 GLM」）。
        self.assertFalse(dp.main_force_limited(self.store, CB, now=NIGHT))
        # 记录不阻塞释放：本任务 codebuddy 占位已真实释放。
        with closing(dp.connect(self.store)) as conn:
            self.assertEqual(dp._count_active(conn, CB_GLM), 0)

    def test_body_429_string_not_marked(self):
        """正文/错误串中间出现 '429' 字样（非开头独立码、非结构化 status/code）不误标。
        BW-WEAK-RESTRUCTURE-20261116: 载体换到弱档层2的 CodeBuddy GLM（机制不变）。"""
        stream = _success_stream(self.report, errors=['upstream hiccup 429 retry later'])
        out = self._run(stdout=stream, returncode=1, task='body', outname='body')
        self.assertFalse(out['protocol_success'], out)
        self.assertIsNone(out['main_force_limit'], out)
        self.assertFalse(dp.main_force_limited(self.store, CB_GLM, now=NIGHT))

    def test_auth_error_not_marked_as_quota(self):
        """认证失败错误载体不串型为限额：结构化 auth 文案不触发 429 落标。
        BW-WEAK-RESTRUCTURE-20261116: 载体换到弱档层2的 CodeBuddy GLM（机制不变）。"""
        stream = _success_stream(
            self.report,
            errors=[{'message': 'Custom model authentication failed. Please check '
                                'if your API Key is correctly configured and valid.'}])
        out = self._run(stdout=stream, returncode=1, task='auth', outname='auth')
        self.assertFalse(out['protocol_success'], out)
        self.assertIsNone(out['main_force_limit'], out)
        self.assertFalse(dp.main_force_limited(self.store, CB_GLM, now=NIGHT))

    def test_success_does_not_mark_limit(self):
        """成功终态绝不落限额标记（不假成功、不误标）。
        BW-WEAK-RESTRUCTURE-20261116: 载体换到弱档层2的 CodeBuddy GLM（机制不变）。"""
        stream = _success_stream(self.report)
        out = self._run(stdout=stream, returncode=0, task='ok2', outname='ok2')
        self.assertTrue(out['passed'], out)
        self.assertIsNone(out['main_force_limit'], out)
        self.assertFalse(dp.main_force_limited(self.store, CB_GLM, now=NIGHT))

    def test_dispatch_store_none_with_env_var_still_records(self):
        """BW-WIDGET-QUOTA-20261019-S6：dispatch_store=None + BRAIN_WORKER_DISPATCH_STORE 环境变量
        指向临时库时，限额标记仍正确落盘（CLI 省略 --dispatch-store 走默认路径场景）。"""
        import tempfile as _tf
        tmp = _tf.NamedTemporaryFile(suffix='.sqlite3', delete=False)
        env_store = tmp.name
        tmp.close()
        os.unlink(env_store)
        self.addCleanup(lambda: os.path.exists(env_store) and os.unlink(env_store))
        stream = _success_stream(self.report, errors=[{'status': 429,
                                                      'message': 'rate limited'}])
        pf = self._prompt_file()
        out_dir = self.base / 'envstore'
        # BW-WEAK-TIER-ENFORCE-20261122: 该用例的容量门走 env_store（≠ self.store），
        # 弱档纯优先级队列同样要求层1 两 OpenCode 先满，层2 GLM 才可被真实 claim。
        self._occupy_higher_weak_slots(store=env_store)
        factory = stub.make_popen_factory(stdout=stream, returncode=1)
        with mock.patch.dict(os.environ, {'BRAIN_WORKER_DISPATCH_STORE': env_store}):
            result = cl.run(self.cfg, workspace=str(self.work), prompt_file=pf,
                            out_dir=out_dir, stage=self.stage, task_id='envq',
                            model=CB_GLM_MODEL, tools_items=['Read', 'Write'],
                            prompt_sha256=cl._sha(pf.read_bytes()),
                            dispatch_store=None, popen_factory=factory,
                            child_prober=lambda pid: {'state': 'dead', 'created': None},
                            timeout_seconds=60)
        self.assertFalse(result['protocol_success'])
        self.assertIsNotNone(result.get('main_force_limit'))
        self.assertTrue(result['main_force_limit']['recorded'], result['main_force_limit'])
        with closing(dp.connect(env_store)) as conn:
            row = conn.execute('SELECT limited FROM main_force_limits WHERE pool_key=?',
                               (CB_GLM,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(int(row['limited']), 1)

    def seed_foreign(self, runtime, model, pk, task):
        with closing(dp.connect(self.store)) as conn:
            conn.execute('INSERT INTO attempts(token, task_id, runtime, model, pool_key, '
                         'state, child_pid, reserved_at_utc, workspace) '
                         'VALUES(?,?,?,?,?,?,?,?,?)',
                         ('foreign-tok', task, runtime, model, pk, 'reserved', None,
                          dp._iso(NIGHT), str(self.base / 'foreign-ws')))
            conn.execute('PRAGMA journal_mode=DELETE')


class TestFormalMainGate(unittest.TestCase):
    def test_formal_main_rejects_other_model_with_zero_side_effects(self):
        argv = ['codebuddy_direct', '--model', 'glm-4', '--workspace', '/tmp/x',
                '--prompt-file', '/tmp/p.txt', '--output-dir', '/tmp/o', '--stage', 's']
        buf = io.StringIO()
        with mock.patch.object(sys, 'argv', argv), redirect_stdout(buf):
            code = cb.main()
        self.assertEqual(code, 2)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload['manual_relay_only'])
        self.assertFalse(payload['sent'])

    def test_live_cli_rejects_other_model_before_any_io(self):
        argv = ['--model', 'glm-4', '--workspace', '/tmp/x',
                '--prompt-file', '/tmp/p.txt', '--output-dir', '/tmp/o', '--stage', 's',
                '--task-id', 't']
        buf = io.StringIO()
        with mock.patch.object(sys, 'argv', ['codebuddy_live'] + argv):
            with redirect_stdout(buf):
                code = cl.main(argv)
        self.assertEqual(code, 2)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload['manual_relay_only'])
        self.assertEqual(payload['reason'], 'cli_model_rejected')
        self.assertFalse(payload['dispatched'])

    def test_live_cli_rejects_nonpositive_timeout_before_config_read(self):
        argv = ['--workspace', '/tmp/x', '--prompt-file', '/tmp/missing.txt',
                '--output-dir', '/tmp/o', '--stage', 's', '--task-id', 't',
                '--config', '/tmp/no-such-config.json', '--timeout-seconds', '0']
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cl.main(argv)
        self.assertEqual(code, 2)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload['reason'], 'timeout_out_of_bounds')
        self.assertFalse(payload['dispatched'])


if __name__ == '__main__':
    unittest.main()
