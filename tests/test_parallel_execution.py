"""四任务并行演练（真实适配器 + 临时可控 stub 原始信封，subprocess）。

覆盖需求 6：真实调用现有三个执行入口的 --dispatch-plan 路径，用可控制原始信封的
临时 stub 复现四类结果，并证明并行控制面行为（fixture 一律 newline='\n'，避免
Windows CRLF 让 Qoder/ZCode 的 read_text→encode 哈希与 read_bytes 计划绑定不符）：

- 一 CodeBuddy 结构化 429/6004（errors_info status=429, code=6004，含 reset 提示）；
- 一 ZCode 恢复后的合法成功腿（BW-ZCODE-RESTORE-1-20261022：zcode:GLM-5.3 容量 1，经
  预 reserve 的 claim 精确消费，rc=0、九节报告完整绑定、进 barrier、终态释放容量）；
- 两 Qoder 成功完整绑定报告（九节、阶段 token、路径一致、session 非空、回读哈希一致），
  三个成功任务各自独立 workspace；CodeBuddy 失败腿零代码产出；
- 文件 barrier 证明四并发子进程真实重叠而非串行（max(started) <= min(finished)）；
- 失败任务不阻塞其余：ZCode 与两 Qoder 任务照常完成并绑定；
- authorized fallback：CodeBuddy 429 先落失败 summary+hash，再以另一入口接管，证明接管
  发生时另两任务仍在途且其 prompt/request 哈希一字未改；
- BRAIN_WORKER_EXERCISE_EVIDENCE_DIR 存在时把完整 request/summary/失败证据复制过去；
- 计划拒绝：同 task_id 在途、同 workspace 写入冲突、依赖非 completed/passed（五状态，无
  verified）、缺 grant，一律 sent=False（直接 ec.preflight），并在真实入口 codebuddy 上
  验证 rc=2 零目录。

不访问网络、不读凭据、不调用真实模型；全部离线 stub 子进程。测试用 unittest，无
pytest 依赖。本文件不在本机执行过真实派工——由主脑运行验证。"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / 'tests'
SCRIPTS = REPO / 'scripts'
sys.path.insert(0, str(SCRIPTS))
if str(REPO / 'tests') not in sys.path:
    sys.path.insert(0, str(REPO / 'tests'))
import execution_control as ec  # noqa: E402
import qoder_direct as qd  # noqa: E402  复用九节头做绑定报告，不改其文件
import zcode_direct as zd
import dispatch_pool as dp  # noqa: E402  真实容量池：并发入口 Popen 前必须消费 claim
# BW-WEAK-RESTRUCTURE-20261116: qoder:Qwen3.8-Flash 与 zcode:GLM-5.3/两 HungerG 的旧弱档
# 并行场景改在 strong 档演练；不可新派的 Flash 腿改用 CN 内置 Max / zcode 接管腿。
from dispatch_mode_support import dispatch_mode  # noqa: E402

QODER_ENTRY = SCRIPTS / 'qoder_direct.py'
CODEBUDDY_ENTRY = SCRIPTS / 'codebuddy_direct.py'
ZCODE_ENTRY = SCRIPTS / 'zcode_direct.py'
# BW-HUNGERG-SWAP-20261128：内置 HungerG 只在主力时段（北京 22:00含–08:00不含）放行，
# 时段外 reserve/consume 一律如实拒绝（见 dispatch_pool._domestic_policy）。并行演练要占
# 用国际内置 Max 名额，必须让“预留（父进程）”与“消费（子进程入口）”同处时段内。真实入口
# 在子进程读墙钟，白天会拒绝；故时钟控制只在离线夹具里做：预留传 now=WINDOW_T0，子进程用
# 测试创建的临时 wrapper 先导入 dispatch_pool 把 utcnow 固定到同一时刻（北京 23:00）再原样
# 运行 qoder_direct.main()。生产入口绝不加 --now/环境开关/绕时段通道。
WINDOW_T0 = datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)  # 北京 23:00，时段内
# CodeBuddy/WorkBuddy 直连已退休为 human-relay only：生产 CODEBUDDY_ENTRY main() 硬停。
# 旧 CB 真实 stub 传输链（429/限流/冷却/解析）改由测试专用离线 harness 调用
# codebuddy_direct.dispatch_core 在隔离合成 stub 下回放，不参与生产直连派发。
HARNESS = REPO / 'tests' / 'offline_codebuddy_harness.py'

# 所有 stub 共享的 barrier：每个 stub 启动即写 started-<id>，等满 BARRIER_TOTAL 个
# 后才写 finished-<id>；只有四子进程真正同时在跑，max(started) 才会 <= min(finished)。
BARRIER_SNIPPET = '''
import os as _os, time as _time
from pathlib import Path as _P
def _barrier():
    _b = _P(_os.environ['BARRIER_DIR']); _t = int(_os.environ['BARRIER_TOTAL'])
    _tid = _os.environ['TASK_ID']
    (_b / ('started-' + _tid)).write_text(str(_time.time()))
    _dl = _time.time() + 40
    while _time.time() < _dl:
        if len(list(_b.glob('started-*'))) >= _t:
            break
        _time.sleep(0.03)
    (_b / ('finished-' + _tid)).write_text(str(_time.time()))
def _emit_output():
    _w = _os.environ['WORKSPACE']
    (_P(_w) / 'output.py').write_text('# task ' + _os.environ['TASK_ID'] + chr(10))
'''

DAEMON_STUB = REPO / 'tests' / 'stub_qoder_daemon.py'
QODER_STUB = (f'import runpy\nfrom pathlib import Path\n'
              f'runpy.run_path({str(DAEMON_STUB)!r}, run_name="__main__")\n')
CN_CLI_STUB_BODY = QODER_STUB

CODEBUDDY_STUB = '# OFFLINE-SYNTHETIC-CODEBUDDY-STUB v1\n' + BARRIER_SNIPPET + '''
import json, sys
sys.stdin.read()
_barrier()
MODEL = 'CB-PARR-429'
rate = '429 上游限流，将在 2026-10-06 14:00:00 UTC+8 重置。'
lines = [
    {'type': 'system', 'subtype': 'init', 'session_id': 'cb-1', 'model': MODEL,
     'tools': ['Read'], 'permissionMode': 'dontAsk', 'mcp_servers': []},
    {'type': 'system', 'subtype': 'status', 'session_id': 'cb-1', 'status': None},
    {'type': 'assistant', 'session_id': 'cb-1',
     'message': {'model': MODEL, 'usage': {'input_tokens': 1, 'output_tokens': 1},
                 'content': [{'type': 'text', 'text': rate}]}},
    {'type': 'result', 'subtype': 'error_during_execution', 'is_error': True,
     'session_id': 'cb-1', 'usage': {'input_tokens': 1, 'output_tokens': 1},
     'modelUsage': {MODEL: {'input_tokens': 1}}, 'errors': [rate],
     'errors_info': [{'status': 429, 'code': 6004, 'category': 'quota',
                      'details': rate}]},
]
out = sys.stdout.buffer
for l in lines:
    out.write(json.dumps(l, ensure_ascii=False).encode('utf-8') + b"\\n")
out.flush()
sys.exit(0)
'''

ZCODE_STUB = BARRIER_SNIPPET + '''
import hashlib, json, sys
from pathlib import Path
_req_path = sys.argv[sys.argv.index('--request') + 1]
req = json.loads(Path(_req_path).read_text(encoding='utf-8'))
out = Path(req['output_dir'])
_barrier()
# events.jsonl 用真实 ZCode 事件形状复现一条干净成功腿（BW-ZCODE-RESTORE-1-20261022 后
# zcode:GLM-5.3 为正常可派池）：只有 turn 生命周期事件，无权限拒绝、无错误帧，使
# diagnostics.failure_types 必须为空；正文里的历史 429 文案仍不得被分类器扫描。
events = [
    {'type': 'turn_started', 'payload': {'turnId': 't1'}},
    {'type': 'model_request', 'payload': {'messages': [
        {'role': 'user', 'content': '上次报 429，且 No permission client configured for Bash'}]}},
    {'type': 'turn_completed', 'payload': {'turnId': 't1'}},
]
out.joinpath('events.jsonl').write_text(
    "\\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\\n",
    encoding='utf-8')
resp = Path(_os.environ['STUB_REPORT_FILE']).read_bytes()
(out / 'response.md').write_bytes(resp)
env = {'carrier': 'zcode-sdk', 'stage': req['stage'], 'ok': True,
       'preflight_ok': True, 'submitted': True, 'session_id': 'sess-parallel-zcode',
       'turn_id': 't1', 'status': 'completed', 'errors': [],
       'usage': {'source': 'provider', 'input_tokens': 10, 'output_tokens': 5,
                 'total_tokens': 15, 'cache_read_included_in_input': True},
       'response_sha256': hashlib.sha256(resp).hexdigest(),
       'response_bytes': len(resp),
       'observed_tool_catalog': ['Read', 'Bash'], 'event_count': 3}
sys.stdout.write(json.dumps(env, ensure_ascii=False) + "\\n")
sys.stdout.flush()
sys.exit(0)
'''


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def build_bound_report(stage: str, workspace: str) -> str:
    lines = ['WORKER_REPORT_START',
             f'阶段编号与执行方式：{stage}；direct。',
             f'实际项目绝对路径：{workspace}',
             '']
    for head in qd.SECTION_HEADERS:
        lines += [head, '- 并行演练占位', '']
    lines += ['本阶段汇报结束；等待主脑验收。', 'WORKER_REPORT_END']
    return '\n'.join(lines) + '\n'


class ParallelRehearsalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self._live_procs = []
        self.barrier = self.base / 'barrier'
        self.barrier.mkdir()
        self.stub_dir = self.base / 'stubs'
        self.stub_dir.mkdir()
        # 每个测试方法一套全新容量池（connect 会自动建父目录），绝不碰真实默认库。
        self.dispatch_store = self.base / 'dispatch-pool.sqlite3'
        self._write_stubs()
        self._write_routes()
        # harness 回放前校验固定合成 CB stub 的内容哈希：声明值取自磁盘真实字节。
        self.cb_stub_sha = hashlib.sha256(
            (self.stub_dir / 'codebuddy_stub.py').read_bytes()).hexdigest()

    def tearDown(self):
        # 先可靠收尸本测试登记的所有子进程，再清理临时目录：Windows 下若子进程仍持有
        # ws-* 目录句柄，TemporaryDirectory.cleanup() 会抛 WinError 32 并掩盖真实断言
        # 失败。收尸后仍清理不掉时退化为 ignore_errors（绝不让清理噪声顶替测试结果）。
        for pr in getattr(self, '_live_procs', []):
            try:
                if pr.poll() is None:
                    pr.terminate()
                pr.communicate(timeout=30)
            except Exception:
                pass
        try:
            self._tmp.cleanup()
        except (PermissionError, OSError):
            shutil.rmtree(self._tmp.name, ignore_errors=True)

    def _write_stubs(self):
        (self.stub_dir / 'qoder_stub.py').write_text(QODER_STUB, encoding='utf-8')
        (self.stub_dir / 'codebuddy_stub.py').write_text(CODEBUDDY_STUB, encoding='utf-8')
        (self.stub_dir / 'zcode_stub.py').write_text(ZCODE_STUB, encoding='utf-8')

    def _write_routes(self):
        # CodeBuddy 与 ZCode 额度独立来自用户 2026-10-08 明确确认（user_confirmed）：
        # 两个不同 quota_group，让二者可在各自 workspace 并行接续而不互相串行阻塞。
        # 通道标识用运行时事实（CodeBuddy entry_cli、ZCode provider），config 别名不改变通道。
        routes = {'routes': [
            {'runtime': 'codebuddy',
             'match': {'entry_cli': str((self.stub_dir / 'codebuddy_stub.py').resolve())},
             'quota_group': 'cb-local', 'independence': 'user_confirmed'},
            {'runtime': 'zcode',
             'match': {'provider': zd.DEFAULT_PROVIDER},
             'quota_group': 'zc-local', 'independence': 'user_confirmed'},
        ]}
        self.routes_path = self.base / 'quota-routes-independent.json'
        self.routes_path.write_text(json.dumps(routes, ensure_ascii=False),
                                    encoding='utf-8', newline='\n')

    def _mk_workspace(self, tag: str) -> Path:
        ws = (self.base / ('ws-' + tag)).resolve()
        ws.mkdir()
        return ws

    def _qoder_runner(self) -> str:
        # BW-MAX-WINDOW-20261010-S2：并行演练占用国际内置 HungerG 主力名额，而入口
        # 在子进程读墙钟判时段——白天会如实拒绝。真实 fake-CLI/barrier/drift 断言不变，
        # 只把“运行原 qoder_direct 入口”换成经测试创建的离线 wrapper：先导入 dispatch_pool
        # 并把 utcnow 固定到时段内（同 WINDOW_T0/北京 23:00），再原样 sys.exit(main())。
        # 时钟控制仅此离线夹具；生产入口未加 --now/环境开关/猴子补丁。
        runner = self.base / 'qd_in_window_runner.py'
        runner.write_text(
            'import sys\n'
            f'sys.path.insert(0, {str(SCRIPTS)!r})\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from datetime import datetime, timezone\n'
            'import dispatch_pool as dp\n'
            f'dp.utcnow = lambda: datetime(2026, 10, 8, 15, 0, 0, tzinfo=timezone.utc)\n'
            'from dispatch_mode_support import dispatch_mode\n'
            'import qoder_direct, os, subprocess\n'
            'original_popen = subprocess.Popen\n'
            'def fixture_popen(argv, *args, **kwargs):\n'
            '    if os.name == "nt" and os.path.basename(argv[0]).startswith("qodercn_cli_stub_"):\n'
            '        argv = [sys.executable, *argv]\n'
            '    return original_popen(argv, *args, **kwargs)\n'
            'qoder_direct.subprocess.Popen = fixture_popen\n'
            'wrapper_mode = os.environ.get("BW_WRAPPER_MODE", "weak")\n'
            'with dispatch_mode(wrapper_mode):\n'
            '    sys.exit(qoder_direct.main())\n',
            encoding='utf-8', newline='\n')
        return str(runner)

    def _write(self, name: str, text: str) -> Path:
        p = self.base / name
        # newline='\n' 强制 LF：Windows 默认 write_text 会译成 CRLF，使入口 read_text→
        # encode 的哈希与 read_bytes 原字节哈希不一致，进而让 Qoder/ZCode 在预检里被误拒。
        p.write_text(text, encoding='utf-8', newline='\n')
        return p

    def _plan(self, task_id, stage, runtime, model, ws, prompt_path, visibility):
        p = self.base / f'plan-{task_id}.json'
        # 与真实入口 grants_from_rules 口径一致：qoder/codebuddy 把 --tools 逐名同时
        # 落进 bare 可见性与完整 allow 规则、以及 --tools visible_tools；zcode 只有整
        # 工具 --tools（visible_tools），绝不塞细规则。缺失即双向比对报“缺计划可见性”。
        if runtime == 'zcode':
            g = ec.grants_from_rules(list(visibility), [], zd.build_tool_disallowlist(visibility), list(visibility))
        else:
            g = ec.grants_from_rules(list(visibility), [], [], list(visibility))
        plan = {
            'task_id': task_id, 'stage': stage, 'runtime': runtime, 'model': model,
            'workspace': str(ws), 'cwd': str(ws),
            'prompt_sha256': hashlib.sha256(prompt_path.read_bytes()).hexdigest(),
            'grants': {'edits': g['edits'], 'bash': g['bash'],
                       'read_dirs': g['read_dirs']},
            'tool_visibility': g['tool_visibility'], 'visible_tools': g['visible_tools'],
            'allowed_tools': g['allowed_tools'], 'disallowed_tools': g['disallowed_tools'],
            'active_tasks': [], 'depends_on': [], 'shared_writes': [],
            'max_concurrency': 4, 'isolation': 'independent_workspace',
        }
        p.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8', newline='\n')
        return p

    def _base_env(self, task_id: str, ws: Path, report: Path = None,
                  barrier_total: int = 4, mode: str = 'weak') -> dict:
        env = os.environ.copy()
        for key in ('STUB_MODE', 'STUB_REPORT_FILE', 'CODEBUDDY_STUB_SPEC',
                    'CODEBUDDY_STUB_RECORD'):
            env.pop(key, None)
        env.update({'BARRIER_DIR': str(self.barrier), 'BARRIER_TOTAL': str(barrier_total),
                    'TASK_ID': task_id, 'WORKSPACE': str(ws),
                    'BW_WRAPPER_MODE': mode,
                    'PYTHONIOENCODING': 'utf-8',
                    'SYSTEMROOT': os.environ.get('SYSTEMROOT', ''),
                    # CB 退休：旧链仅在合成 stub 下离线回放，harness 需显式隔离标记。
                    'CB_OFFLINE_SYNTHETIC_STUB': '1',
                    'CB_OFFLINE_STUB_SHA256': self.cb_stub_sha,
                    # 额度门禁隔离：显式临时 store + user_confirmed 独立路由，绝不写真实
                    # 状态、不禁用门禁；cb/zc 落各自独立组，跨 workspace 可并行接续。
                    'BRAIN_WORKER_QUOTA_STORE': str(self.base / 'quota-store' / 'state.sqlite3'),
                    'BRAIN_WORKER_QUOTA_ROUTES': str(self.routes_path),
                    # 容量池：四并发入口共享同一临时 store，claim 精确消费，绝不用默认
                    # ~/.brain-worker 真实库。setUp 已重置（每测试方法独立 base）。
                    'BRAIN_WORKER_DISPATCH_STORE': str(self.dispatch_store)})
        if report is not None:
            env['STUB_REPORT_FILE'] = str(report)
        return env

    def _qoder_cmd(self, ws, prompt, out, stage, plan, model, claim):
        cfg = self.base / f'qoder-cfg-{ws.name}.json'
        cfg.write_text(json.dumps({'node': sys.executable,
                                    'qodercli': str(self.stub_dir / 'qoder_stub.py')}),
                       encoding='utf-8')
        # --model 必须与 plan.model 一致（preflight 双向比对）；--dispatch-claim 精确
        # 消费事先 reserve 的容量名额，--dispatch-store 指向本测试独立临时池。
        # 经离线 wrapper 运行原入口，使内置 Max 时段判定落在时段内（见 _qoder_runner）。
        return [sys.executable, self._qoder_runner(), '--workspace', str(ws),
                '--prompt-file', str(prompt), '--output-dir', str(out), '--stage', stage,
                '--model', model, '--tools', 'Read', '--config', str(cfg),
                '--dispatch-plan', str(plan), '--dispatch-store', str(self.dispatch_store),
                '--dispatch-claim', claim]

    def _cn_cli_stub(self, tag):
        # BW-WEAK-RESTRUCTURE-20261116: CN 原生 `cli` 被入口直接 exec（argv[0]），离线
        # 替身必须是带 shebang 的可执行文件；正文复用同一 Qoder stub（读 stdin、写
        # output.py、进 barrier、回成功信封），与国际腿行为完全一致。CN 入口经官方
        # worker_args 的 `--session-id <UUID>` 下发会话身份；daemon 替身从 open_session
        # 的 worker_args 回读该 UUID，并原样回填终态信封。
        cli = self.stub_dir / f'qodercn_cli_stub_{tag}.py'
        cli.write_text('#!' + sys.executable + '\n' + CN_CLI_STUB_BODY, encoding='utf-8')
        cli.chmod(0o755)
        return cli

    def _qodercn_cmd(self, ws, prompt, out, stage, plan, model, claim):
        # BW-WEAK-RESTRUCTURE-20261116: 旧弱档国际 Qwen3.8-Flash 兜底腿已全档不可新派，
        # 第二条 Qoder 家族并行腿改走 CN 原生 Qwen Max（weak-only、2 槽）；_reserve 会先
        # 按 weak 队列填满更高优先池，再由正式入口精确消费其 claim。
        cfg_dir = self.base / f'qodercn-cfgdir-{ws.name}'
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg = self.base / f'qodercn-cfg-{ws.name}.json'
        cfg.write_text(json.dumps({'cli': str(self._cn_cli_stub(ws.name)),
                                   'config_dir': str(cfg_dir),
                                   'model_ids': {'Qwen-3.8-Max':
                                                 'qwen-max-real-id'}}),
                       encoding='utf-8')
        # --runtime qodercn + --cn-config：经同一离线 wrapper 运行原入口（时钟冻结照旧）。
        return [sys.executable, self._qoder_runner(), '--workspace', str(ws),
                '--prompt-file', str(prompt), '--output-dir', str(out), '--stage', stage,
                '--runtime', qd.RUNTIME_CN, '--cn-config', str(cfg),
                '--model', model, '--tools', 'Read',
                '--dispatch-plan', str(plan), '--dispatch-store', str(self.dispatch_store),
                '--dispatch-claim', claim]

    def _reserve(self, task_id, runtime, model, ws, prompt_path, stage):
        # 并发演练为确切组合预留 claim。CN Qwen Max 是 weak-only 队列第 7 层，
        # 必须先把所有更高优先池真实填满；国际 HungerG 已预留时自动跳过其槽。
        target = dp.pool_key(runtime, model)
        mode_ctx = dispatch_mode('weak') if target == dp.CN_CUSTOM_MAX_POOL_KEY \
            else nullcontext()
        with mode_ctx:
            if target == dp.CN_CUSTOM_MAX_POOL_KEY:
                for pk in dp.WEAK_POOL_KEYS:
                    if pk == target:
                        break
                    while dp.status(self.dispatch_store, now=WINDOW_T0)['pools'][pk]['active'] \
                            < dp.capacity_for(pk):
                        rt, md = pk.split(':', 1)
                        active = dp.status(self.dispatch_store, now=WINDOW_T0)['pools'][pk]['active']
                        safe_pk = pk.replace(':', '-')
                        filler = f'{task_id}-above-{safe_pk}-{active}'
                        fws = self._mk_workspace(filler)
                        filled = dp.reserve(
                            self.dispatch_store, task_id=filler, runtime=rt, model=md,
                            workspace=str(fws), prompt_sha256='p' * 64, stage=filler,
                            executor=rt, now=WINDOW_T0)
                        self.assertTrue(filled['allowed'], filled)
            res = dp.reserve(self.dispatch_store, task_id=task_id, runtime=runtime,
                             model=model, workspace=str(ws),
                             prompt_sha256=hashlib.sha256(prompt_path.read_bytes()).hexdigest(),
                             stage=stage, executor=runtime, now=WINDOW_T0)
        self.assertTrue(res['allowed'], res)
        return res['token']

    def _codebuddy_cmd(self, ws, prompt, out, stage, plan):
        # CB 直连已退休，旧 429/限流链改走离线 harness（dispatch_core 合成 stub 回放），
        # 不带 --dispatch-plan（plan 路径在生产控制面已拒绝）。plan 形参保留以稳定调用点。
        cfg = self.base / f'cb-cfg-{ws.name}.json'
        cfg.write_text(json.dumps({'node': sys.executable,
                                   'cli': str(self.stub_dir / 'codebuddy_stub.py')}),
                       encoding='utf-8')
        return [sys.executable, str(HARNESS), '--workspace', str(ws),
                '--prompt-file', str(prompt), '--output-dir', str(out), '--stage', stage,
                '--model', 'CB-PARR-429', '--tools', 'Read', '--config', str(cfg)]

    def _zcode_cmd(self, ws, prompt, out, stage, plan, model, claim=None):
        fixture = {}
        for key, name in (('bootstrap', 'boot.js'), ('tsx_loader', 'loader.mjs'),
                          ('builtin_provider_config', 'builtin.json'),
                          ('personal_provider_config', 'personal.json')):
            f = self.base / f'zc-{ws.name}-{name}'
            f.write_text('offline fixture; never executed\n', encoding='utf-8')
            fixture[key] = str(f)
        cfg = self.base / f'zcode-cfg-{ws.name}.json'
        cfg.write_text(json.dumps({
            'node': sys.executable, 'runner': str(self.stub_dir / 'zcode_stub.py'),
            'node_args': [], 'environment': {}, **fixture}), encoding='utf-8')
        cmd = [sys.executable, str(ZCODE_ENTRY), '--workspace', str(ws),
               '--prompt-file', str(prompt), '--output-dir', str(out), '--stage', stage,
               '--model', model, '--tools', 'Read', '--config', str(cfg),
               '--dispatch-plan', str(plan), '--dispatch-store', str(self.dispatch_store)]
        # BW-ZCODE-RESTORE-1-20261022：zcode:GLM-5.3 已恢复为正常可派池，成功腿必须带
        # 预 reserve 的 claim token 精确消费；claim=None 仅保留给拒绝路径自证零派发。
        if claim is not None:
            cmd += ['--dispatch-claim', claim]
        return cmd

    def test_four_task_parallel_rehearsal(self):
        # zcode:GLM-5.3 在 strong/medium，国际 Qwen4-Max-Preview 与 Claude 在 medium，
        # 故本演练父进程用 medium，子进程 wrapper 固定 weak 后消费已预留 claim（不重新派发）。
        # 第二个 Qoder 家族并行腿使用 CN 自定义 Max（weak 专属夜间池），与国际 Qwen4 各自独立容量。
        with dispatch_mode('medium'):
            specs = []
            # 1) CodeBuddy 结构化 429/6004
            ws = self._mk_workspace('cb429')
            prompt = self._write('prompt-cb429.txt', 'CodeBuddy 并行演练任务，原样汇报。\n')
            plan = self._plan('T-CB', 'BW-PARR-CB429', 'codebuddy', 'CB-PARR-429', ws,
                              prompt, ['Read'])
            specs.append(('cb429', self._codebuddy_cmd(ws, prompt, ws / 'out',
                                                       'BW-PARR-CB429', plan),
                          self._base_env('cb429', ws, barrier_total=4), ws, 'BW-PARR-CB429'))
            # 2) ZCode 恢复后的合法成功腿（BW-ZCODE-RESTORE-1-20261022）：zcode:GLM-5.3 容量 1，
            #    先按确切组合 reserve 出 claim，入口再精确消费；必须 rc=0、报告绑定、进 barrier、
            #    终态释放容量。绝不再保留退役期“rc=2/不进 barrier”的旧断言。
            ws = self._mk_workspace('zcok')
            prompt = self._write('prompt-zcok.txt', 'ZCode 并行演练任务，原样汇报。\n')
            plan = self._plan('T-ZC', 'BW-PARR-ZCOK', 'zcode', 'GLM-5.3', ws,
                              prompt, ['Read'])
            claim = self._reserve('T-ZC', 'zcode', 'GLM-5.3', ws, prompt, 'BW-PARR-ZCOK')
            report = self._write('report-zcok.txt',
                                 build_bound_report('BW-PARR-ZCOK', str(ws)))
            specs.append(('zcok', self._zcode_cmd(ws, prompt, ws / 'out',
                                                  'BW-PARR-ZCOK', plan, 'GLM-5.3', claim),
                          self._base_env('zcok', ws, report, barrier_total=4), ws,
                          'BW-PARR-ZCOK'))
            # 3 & 4) 两个 Qoder 家族成功完整绑定报告（独立 workspace，同名 output.py）。
            #    国际 Qwen4-Max-Preview 只有 1 槽，第二个 qoder 家族并行任务走 CN 自定义
            #    Max（qodercn:Qwen-3.8-Max，weak 专属夜间池，独立 2 槽），二者共存。
            for tag, stage, runtime, qmodel, cmd_builder in (
                    ('qa', 'BW-PARR-QA', 'qoder', 'Qwen4-Max-Preview', self._qoder_cmd),
                    ('qb', 'BW-PARR-QB', 'qodercn', 'Qwen-3.8-Max',
                     self._qodercn_cmd)):
                ws = self._mk_workspace(tag)
                prompt = self._write(f'prompt-{tag}.txt', f'Qoder {tag} 并行演练任务。\n')
                plan = self._plan('T-' + tag.upper(), stage, runtime, qmodel, ws,
                                  prompt, ['Read'])
                claim = self._reserve('T-' + tag.upper(), runtime, qmodel, ws,
                                      prompt, stage)
                report = self._write(f'report-{tag}.txt',
                                     build_bound_report(stage, str(ws)))
                specs.append((tag, cmd_builder(ws, prompt, ws / 'out', stage, plan,
                                               qmodel, claim),
                              self._base_env(tag, ws, report, barrier_total=4,
                                             mode='medium' if runtime == 'qoder' else 'weak'),
                              ws, stage))

            # 并发启动四适配器子进程（真实重叠由 barrier 门控完成证明）。
            procs = {tag: subprocess.Popen(cmd, env=env, cwd=str(ws),
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for tag, cmd, env, ws, stage in specs}
            results = {}
            deadline = 180
            for tag, cmd, env, ws, stage in specs:
                proc = procs[tag]
                try:
                    out, err = proc.communicate(timeout=deadline)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, err = proc.communicate()
                    self.fail(f'timeout for task {tag} (stage {stage}) at {ws / "out"}; '
                              f'its stdout={out.decode("utf-8", "replace")[:400]!r} '
                              f'stderr={err.decode("utf-8", "replace")[:400]!r} '
                              f'summary_present={(ws / "out" / "summary.json").is_file()} '
                              f'barrier_started={len(list(self.barrier.glob("started-*")))} '
                              f'barrier_finished={len(list(self.barrier.glob("finished-*")))}')
                results[tag] = {'rc': proc.returncode, 'ws': ws, 'stage': stage,
                                'out': ws / 'out',
                                'stdout': out.decode('utf-8', 'replace'),
                                'stderr': err.decode('utf-8', 'replace')}

            # ---- barrier 证明重叠而非串行（四腿并发；ZCode 恢复后为合法腿，必须同样进 barrier） ----
            started = sorted(float(p.read_text()) for p in self.barrier.glob('started-*'))
            finished = sorted(float(p.read_text()) for p in self.barrier.glob('finished-*'))
            self.assertEqual(len(started), 4, f'started={started}')
            self.assertEqual(len(finished), 4, f'finished={finished}')
            self.assertLessEqual(max(started), min(finished),
                                 'tasks did not truly overlap (serial execution detected)')

            # ---- 路径隔离：三个成功任务各自独立 workspace；CodeBuddy 429 失败腿零代码产出 ----
            qoder_outputs = set()
            for tag in ('qa', 'qb'):
                f = results[tag]['ws'] / 'output.py'
                self.assertTrue(f.is_file(), f'missing isolated output for {tag}')
                qoder_outputs.add(f.read_text(encoding='utf-8'))
            self.assertEqual(len(qoder_outputs), 2,
                             f'two Qoder outputs must stay isolated: {qoder_outputs}')
            self.assertFalse((results['cb429']['ws'] / 'output.py').exists(),
                             'failed task cb429 must produce zero code output')

            # ---- 失败任务不阻塞其余：两 Qoder 成功完成并绑定 ----
            for tag in ('qa', 'qb'):
                r = results[tag]
                self.assertEqual(r['rc'], 0, r['stderr'])
                summary = json.loads((r['out'] / 'summary.json').read_text(encoding='utf-8'))
                self.assertTrue(summary['protocol_success'], summary)
                self.assertTrue(summary['report_bound'], summary)
                self.assertEqual(summary['diagnostics']['failure_types'], [],
                                 'a clean success must not be misreported as failure')

            # ---- CodeBuddy 结构化 429/6004（含 reset 提示，零产出、不绑定） ----
            rcb = results['cb429']
            self.assertEqual(rcb['rc'], 3, rcb['stderr'])
            sb = json.loads((rcb['out'] / 'summary.json').read_text(encoding='utf-8'))
            self.assertFalse(sb['protocol_success'])
            self.assertIn('quota_429', sb['diagnostics']['failure_types'])
            self.assertEqual(sb['errors_info'][0]['status'], 429)
            self.assertEqual(sb['errors_info'][0]['code'], 6004)
            self.assertIn('重置', sb['diagnostics']['reset_hint'] or '')
            self.assertFalse(sb['report_bound'])

            # ---- ZCode 恢复后的合法成功腿（BW-ZCODE-RESTORE-1-20261022）：入口 rc=0、
            #      九节报告完整绑定、无失败分类、真实进入 barrier，终态释放唯一容量槽 ----
            rzc = results['zcok']
            self.assertEqual(rzc['rc'], 0, rzc['stdout'] + rzc['stderr'])
            szc = json.loads((rzc['out'] / 'summary.json').read_text(encoding='utf-8'))
            self.assertTrue(szc['protocol_success'], szc)
            self.assertTrue(szc['report_bound'], szc)
            self.assertEqual(szc['diagnostics']['failure_types'], [],
                             'a clean ZCode success must not be misreported as failure')
            self.assertEqual(szc['model_requested'], 'GLM-5.3')
            self.assertTrue((self.barrier / 'started-zcok').exists(),
                            'restored zcode leg must reach the barrier')
            self.assertTrue((self.barrier / 'finished-zcok').exists(),
                            'restored zcode leg must finish the barrier')
            st = dp.status(self.dispatch_store, now=WINDOW_T0)
            self.assertEqual(st['pools']['zcode:GLM-5.3']['active'], 0, st)
            self.assertEqual(st['pools']['zcode:GLM-5.3']['free'], 1, st)

            # 若主脑给出 BRAIN_WORKER_EXERCISE_EVIDENCE_DIR，把全部 request/summary/process/
            # stdout/stderr/失败证据复制过去，便于真实回读；默认 temp 即可，不提交进业务仓。
            self._persist_evidence(results, rcb)

    def _persist_evidence(self, results, rcb):
        dest = os.environ.get('BRAIN_WORKER_EXERCISE_EVIDENCE_DIR')
        target = Path(dest).resolve() if dest else (self.base / 'exercise-evidence')
        target.mkdir(parents=True, exist_ok=True)
        for tag, r in results.items():
            task_dir = target / tag
            task_dir.mkdir(parents=True, exist_ok=True)
            for fname in ('request.json', 'summary.json', 'report-state.json'):
                src = r['out'] / fname
                if src.is_file():
                    (task_dir / fname).write_bytes(src.read_bytes())
        # 失败任务的原始 summary 先落盘并记录其哈希（供 fallback 前留证）。
        fail_src = rcb['out'] / 'summary.json'
        (target / 'T-CB.failure-summary.json').write_bytes(fail_src.read_bytes())
        (target / 'T-CB.failure-sha256.txt').write_text(
            _sha(fail_src.read_bytes()) + '\n', encoding='utf-8', newline='\n')


    def _fail_summary(self, ws, tag):
        # CodeBuddy 429 失败证据先落盘 + 记哈希，供 fallback 前留证。
        src = ws / 'out' / 'summary.json'
        dest = self.base / f'failure-evidence-{tag}'
        dest.mkdir(parents=True, exist_ok=True)
        (dest / 'summary.json').write_bytes(src.read_bytes())
        sha = _sha(src.read_bytes())
        (dest / 'summary-sha256.txt').write_text(sha + '\n', encoding='utf-8',
                                                 newline='\n')
        return sha

    def test_fallback_after_429_keeps_other_tasks_unchanged(self):
        # 在途两腿为国际 Qwen4-Max-Preview（ia）+ CN 自定义 Max（ib），父进程在 medium 预留；
        # 子进程消费已预留 claim。接管腿为 zcode:GLM-5.3——「另一入口接管」本意不变。
        with dispatch_mode('medium'):
            # 1) 先跑一个 CodeBuddy 429 任务并保存失败 summary + hash（fallback 前留证）。
            ws = self._mk_workspace('fb429')
            prompt = self._write('prompt-fb429.txt', 'CodeBuddy 失败演练任务。\n')
            plan = self._plan('T-FB429', 'BW-FB-CB429', 'codebuddy', 'CB-PARR-429', ws,
                              prompt, ['Read'])
            proc = subprocess.run(self._codebuddy_cmd(ws, prompt, ws / 'out',
                                                      'BW-FB-CB429', plan),
                                  env=self._base_env('fb429', ws, barrier_total=1),
                                  cwd=str(ws), capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 3)
            fail_sha = self._fail_summary(ws, 'fb429')
            self.assertEqual(len(fail_sha), 64)

            # Keep the failed task's barrier evidence, but give the fallback cohort its
            # own barrier. A completed failure is not one of its three live members.
            self.barrier = self.base / 'barrier-fallback'
            self.barrier.mkdir()

            # 2) 起两个 Qoder 家族成功任务（barrier_total=3），此刻它们仍卡在 barrier 内。
            #    国际 Qwen4-Max-Preview 与 CN 自定义 Max 各自独立容量，ia 走国际、ib 走 CN
            #    （弱档夜间池由 helper 在弱档预留）。各腿本就显式 claim，绝不突破任一池上限。
            inflight = {}
            for tag, stage, runtime, qmodel, cmd_builder in (
                    ('ia', 'BW-FB-IA', 'qoder', 'Qwen4-Max-Preview', self._qoder_cmd),
                    ('ib', 'BW-FB-IB', 'qodercn', 'Qwen-3.8-Max',
                     self._qodercn_cmd)):
                wsi = self._mk_workspace(tag)
                pi = self._write(f'prompt-{tag}.txt', f'Qoder {tag} 在途任务。\n')
                pl = self._plan('T-' + tag.upper(), stage, runtime, qmodel, wsi,
                                pi, ['Read'])
                claim = self._reserve('T-' + tag.upper(), runtime, qmodel, wsi,
                                      pi, stage)
                outi = wsi / 'out'
                pr = subprocess.Popen(cmd_builder(wsi, pi, outi, stage, pl,
                                                  qmodel, claim),
                                      env=self._base_env(tag, wsi,
                                                         self._write(f'report-{tag}.txt',
                                                                     build_bound_report(
                                                                         stage, str(wsi))),
                                                         barrier_total=3,
                                                         mode='medium' if runtime == 'qoder' else 'weak'),
                                      cwd=str(wsi), stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)
                self._live_procs.append(pr)
                inflight[tag] = (pr, outi)

            # Wait for the real child markers, not merely adapter request files: both
            # independent tasks must be held until the fallback itself starts.
            import time as _t
            for tag, (pr, outi) in inflight.items():
                req = outi / 'request.json'
                for _ in range(200):
                    if req.is_file() and (self.barrier / ('started-' + tag)).is_file():
                        break
                    _t.sleep(0.05)
                self.assertTrue(req.is_file(), f'{tag} request.json not written')
                self.assertTrue((self.barrier / ('started-' + tag)).is_file())
                self.assertIsNone(pr.poll(), f'{tag} finished before fallback dispatch')
                self.assertFalse((self.barrier / ('finished-' + tag)).exists())
            self.assertEqual(len(list(self.barrier.glob('started-*'))), 2)

            # 快照两个在途任务的 prompt_sha256 + request.json 原字节哈希（fallback 前）。
            before = {}
            for tag, (pr, outi) in inflight.items():
                raw = (outi / 'request.json').read_bytes()
                before[tag] = {'raw_sha': _sha(raw),
                               'prompt_sha256': json.loads(raw.decode('utf-8'))['prompt_sha256']}

            # 3) 客户已准许的 fallback：以另一入口接管失败任务，用新 task_id
            #    （不与失败的 T-FB429 同 id 重发），第三个 barrier 成员放行全部在途任务。
            #    BW-WEAK-RESTRUCTURE-20261116：接管腿从国际 Flash（已全档不可新派）改为
            #    zcode:GLM-5.3（strong 常态池；zcode 入口同样是与失败 CB 不同的另一入口）。
            wsfb = self._mk_workspace('fbtake')
            pfb = self._write('prompt-fbtake.txt', 'ZCode 接管 fallback 任务。\n')
            plfb = self._plan('T-FB-TAKE', 'BW-FB-TAKE', 'zcode', 'GLM-5.3', wsfb,
                              pfb, ['Read'])
            # 主力两槽已被 ia/ib 占满，接管任务显式预留 zcode:GLM-5.3 名额（另一入口）。
            fb_claim = self._reserve('T-FB-TAKE', 'zcode', 'GLM-5.3', wsfb, pfb,
                                     'BW-FB-TAKE')
            fb_report = self._write('report-fbtake.txt',
                                    build_bound_report('BW-FB-TAKE', str(wsfb)))
            fb_proc = subprocess.run(self._zcode_cmd(wsfb, pfb, wsfb / 'out',
                                                     'BW-FB-TAKE', plfb, 'GLM-5.3',
                                                     fb_claim),
                                     env=self._base_env('fbtake', wsfb, fb_report,
                                                        barrier_total=3),
                                     cwd=str(wsfb), capture_output=True, timeout=120)
            self.assertEqual(fb_proc.returncode, 0,
                             fb_proc.stderr.decode('utf-8', 'replace'))
            fb_summary = json.loads((wsfb / 'out' / 'summary.json').read_text(encoding='utf-8'))
            self.assertTrue(fb_summary['report_bound'])
            fallback_started = float((self.barrier / 'started-fbtake').read_text())

            # 4) join 两个在途任务；证明 fallback 期间它们的 prompt/request 哈希一字未改。
            for tag, (pr, outi) in inflight.items():
                out, err = pr.communicate(timeout=120)
                self.assertEqual(pr.returncode, 0, err.decode('utf-8', 'replace'))
                self.assertGreaterEqual(float((self.barrier / ('finished-' + tag)).read_text()), fallback_started)
                raw_after = (outi / 'request.json').read_bytes()
                self.assertEqual(_sha(raw_after), before[tag]['raw_sha'],
                                 f'{tag} request.json bytes changed during fallback')
                self.assertEqual(json.loads(raw_after.decode('utf-8'))['prompt_sha256'],
                                 before[tag]['prompt_sha256'],
                                 f'{tag} prompt hash changed during fallback')
            # 失败任务 summary 哈希仍在 fallback 之前保存，未被覆盖。
            saved = (self.base / 'failure-evidence-fb429' / 'summary-sha256.txt').read_text()
            self.assertEqual(saved.strip(), fail_sha)

    def test_plan_rejections_sent_false(self):
        # 同 task_id 在途：锁定 prompt 不得重发/改 prompt
        active = [{'task_id': 'T1', 'state': 'executing',
                   'workspace': str(self.base / 'a'), 'prompt_sha256': 'a' * 64,
                   'writes': False, 'shared_writes': []}]
        plan = self._make_plan('T1', 'qoder', self.base / 'a', 'a' * 64)
        r = ec.preflight(plan, self._make_actual('T1', 'qoder', self.base / 'a',
                                                 'a' * 64, ['Read']),
                         active_tasks=active, max_concurrency=4)
        self.assertFalse(r['ok'])
        self.assertFalse(r['sent'])
        self.assertTrue(any('already in flight' in x for x in r['reasons']))

        # 同 workspace 写入冲突
        active = [{'task_id': 'T0', 'state': 'executing',
                   'workspace': str(self.base / 'a'), 'prompt_sha256': 'b' * 64,
                   'writes': True, 'shared_writes': []}]
        plan = self._make_plan('T1', 'qoder', self.base / 'a', 'c' * 64,
                               rules=['Read', 'Edit(/output.py)'])
        r = ec.preflight(plan, self._make_actual('T1', 'qoder', self.base / 'a',
                                                 'c' * 64, ['Read', 'Edit(/output.py)']),
                         active_tasks=active, max_concurrency=4)
        self.assertFalse(r['ok'])
        self.assertTrue(any('workspace write conflict' in x for x in r['reasons']))

        # 依赖未完成 / 非 passed 都不放行（五状态无 verified）
        plan = self._make_plan('T1', 'qoder', self.base / 'a', 'd' * 64,
                               depends_on=['T0'])
        r = ec.preflight(plan, self._make_actual('T1', 'qoder', self.base / 'a',
                                                 'd' * 64, ['Read']),
                         active_tasks=[{'task_id': 'T0', 'state': 'executing',
                                        'workspace': str(self.base / 'z'),
                                        'prompt_sha256': 'e' * 64, 'writes': False,
                                        'shared_writes': []}], max_concurrency=4)
        self.assertFalse(r['ok'])
        self.assertTrue(any('not completed' in x for x in r['reasons']), r['reasons'])
        r2 = ec.preflight(plan, self._make_actual('T1', 'qoder', self.base / 'a',
                                                  'd' * 64, ['Read']),
                          active_tasks=[{'task_id': 'T0', 'state': 'completed',
                                         'acceptance_result': 'failed',
                                         'workspace': str(self.base / 'z'),
                                         'prompt_sha256': 'e' * 64, 'writes': False,
                                         'shared_writes': []}], max_concurrency=4)
        self.assertFalse(r2['ok'])
        self.assertTrue(any('acceptance_result' in x for x in r2['reasons']),
                        r2['reasons'])

        # 缺 grant：计划要求 Edit，实际未授予
        plan = self._make_plan('T1', 'qoder', self.base / 'a', 'f' * 64,
                               rules=['Read', 'Edit(/never.py)'])
        r = ec.preflight(plan, self._make_actual('T1', 'qoder', self.base / 'a',
                                                 'f' * 64, ['Read']))
        self.assertFalse(r['ok'])
        self.assertTrue(any('missing planned grant' in x for x in r['reasons']))

    def _make_plan(self, task_id, runtime, ws, prompt_sha, *, rules=None,
                   depends_on=None):
        rules = rules or ['Read']
        if runtime == 'zcode':
            g = ec.grants_from_rules([], [], [], ['Read'])
        else:
            g = ec.grants_from_rules(rules, [], [], ['Read'])
        return {'task_id': task_id, 'stage': 'S', 'runtime': runtime,
                'model': 'm', 'workspace': str(ws), 'cwd': str(ws),
                'prompt_sha256': prompt_sha,
                'grants': {'edits': g['edits'], 'bash': g['bash'],
                           'read_dirs': g['read_dirs']},
                'tool_visibility': g['tool_visibility'],
                'visible_tools': g['visible_tools'], 'allowed_tools': g['allowed_tools'],
                'disallowed_tools': g['disallowed_tools'], 'active_tasks': [],
                'depends_on': depends_on or [],
                'shared_writes': [], 'max_concurrency': 4}

    def _make_actual(self, task_id, runtime, ws, prompt_sha, rules):
        if runtime == 'zcode':
            g = ec.grants_from_rules([], [], [], ['Read'])
        else:
            g = ec.grants_from_rules(rules, [], [], ['Read'])
        return {'task_id': task_id, 'stage': 'S', 'runtime': runtime, 'model': 'm',
                'workspace': str(ws), 'cwd': str(ws), 'prompt_sha256': prompt_sha,
                'argv': ['node', 'cli', '-p'], 'shell': False, 'grants': g}

    def test_codebuddy_missing_grant_rejects_zero_spawn(self):
        ws = self._mk_workspace('reject')
        prompt = self._write('prompt-reject.txt', 'CodeBuddy 拒绝演练任务。\n')
        # 直连已退休：即便携带 --dispatch-plan 与任何 grant，生产 CODEBUDDY_ENTRY 也在
        # 读配置/建输出/quota gate/Popen 前固定拒绝，返回 manual_relay_only/sent=false，
        # 零输出目录、零子进程、零额度副作用。
        p = self.base / 'plan-reject.json'
        p.write_text(json.dumps({
            'task_id': 'T-RJ', 'stage': 'BW-PARR-REJECT', 'runtime': 'codebuddy',
            'model': 'CB-PARR-429', 'workspace': str(ws), 'cwd': str(ws),
            'prompt_sha256': hashlib.sha256(prompt.read_bytes()).hexdigest(),
            'grants': {'edits': ['Edit(/never/granted.py)'], 'bash': [], 'read_dirs': []},
            'tool_visibility': ['Read'], 'visible_tools': ['Read'],
            'allowed_tools': ['Read', 'Edit(/never/granted.py)'], 'disallowed_tools': [],
            'active_tasks': [], 'depends_on': [], 'shared_writes': [],
            'max_concurrency': 1}), encoding='utf-8', newline='\n')
        out = ws / 'out'
        cfg = self.base / 'cb-cfg-reject.json'
        cfg.write_text(json.dumps({'node': sys.executable,
                                   'cli': str(self.stub_dir / 'codebuddy_stub.py')}),
                       encoding='utf-8')
        cmd = [sys.executable, str(CODEBUDDY_ENTRY), '--workspace', str(ws),
               '--prompt-file', str(prompt), '--output-dir', str(out),
               '--stage', 'BW-PARR-REJECT', '--model', 'CB-PARR-429', '--tools', 'Read',
               '--config', str(cfg), '--dispatch-plan', str(p)]
        env = self._base_env('reject', ws)
        proc = subprocess.run(cmd, env=env, cwd=str(ws), capture_output=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(out.exists())
        payload = json.loads(proc.stdout.decode('utf-8', 'replace'))
        self.assertTrue(payload['manual_relay_only'])
        self.assertFalse(payload['sent'])
        self.assertFalse((self.base / 'quota-store' / 'state.sqlite3').exists())

    def test_qoder_entry_claim_chat_drift_zero_popen(self):
        # item-4：显式 claim 的原 scope 含 chat_id；入口用漂移的 --chat-id 消费必须在
        # Popen 前被容量门拒绝（claim_invalid），零输出目录、零子进程，原预留仍 reserved
        # （漂移拒绝绝不消费/释放名额，也绝不改派绕过）。这同时证明 --chat-id 确实被
        # 透传进 consume_for_entry 并参与精确绑定校验。
        # BW-HUNGERG-REMOVE-20261201：国际主力恢复 Qwen4-Max-Preview，在 medium 档验证
        # （子进程消费窗口内档位文件持续存在）。
        with dispatch_mode('medium'):
            ws = self._mk_workspace('chatdrift')
            prompt = self._write('prompt-chatdrift.txt', 'Qoder chat 漂移演练任务。\n')
            stage = 'BW-FB-CHATDRIFT'
            plan = self._plan('T-CHAT', stage, 'qoder', 'Qwen4-Max-Preview', ws, prompt,
                              ['Read'])
            res = dp.reserve(self.dispatch_store, task_id='T-CHAT', runtime='qoder',
                             model='Qwen4-Max-Preview', workspace=str(ws),
                             prompt_sha256=hashlib.sha256(prompt.read_bytes()).hexdigest(),
                             stage=stage, chat_id='C-ORIG', executor='qoder', now=WINDOW_T0)
            self.assertTrue(res['allowed'], res)
            out = ws / 'out'
            cmd = self._qoder_cmd(ws, prompt, out, stage, plan, 'Qwen4-Max-Preview',
                                  res['token'])
            cmd += ['--chat-id', 'C-WRONG']
            proc = subprocess.run(cmd, env=self._base_env('chatdrift', ws), cwd=str(ws),
                                  capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 2, proc.stderr.decode('utf-8', 'replace'))
            self.assertFalse(out.exists())  # 零 Popen：门禁在建输出目录之前拒绝
            payload = json.loads(proc.stdout.decode('utf-8', 'replace'))
            self.assertTrue(payload['capacity_gate_rejected'])
            self.assertFalse(payload['sent'])
            self.assertEqual(payload['reason'], 'claim_invalid')
            with closing(dp.connect(self.dispatch_store)) as conn:
                row = conn.execute('SELECT state FROM attempts WHERE token=?',
                                   (res['token'],)).fetchone()
            self.assertEqual(row['state'], 'reserved')
            self.assertEqual(
                dp.status(self.dispatch_store)['pools']['qoder:Qwen4-Max-Preview']['active'], 1)


if __name__ == '__main__':
    unittest.main()
