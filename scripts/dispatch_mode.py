"""dispatch_mode — 牛马派发的**手动三档**共享策略（strong | medium | weak，标准库）。

BW-MANUAL-THREE-MODE-20261023（用户明确指令，当前权威）：
- 档位是**共享调度策略**，不是某个会话的私有偏好：浮窗手动切换后原子持久化，所有新的
  reserve / select-and-claim / consume / claim-due / stage_selection / 浮窗都读同一份；
- 切换**只影响之后的新裁决**：在途 attempt（reserved/running/unknown）继续按原状态自然
  结束，本模块绝不追杀、绝不假释放、绝不改派；
- 缺文件 / 畸形 / 读失败一律**安全回落 weak**，并把真实来源与读取错误如实回报（
  `source` / `error`），绝不把错误冒充成用户选过的 strong/medium。

三档常态新派池数 strong/medium/weak=3/3/7，槽数=4/4/10；物理登记为 18。
BW-CURSOR-CLI-20261203（用户明确指令，当前权威）：弱档第二优先级新增 Cursor CLI
（`cursor:auto`，精确模型 `auto`），独立 1 槽、无时段门；原 CodeBuddy GLM 及之后各层
顺延一位。
BW-HUNGERG-REMOVE-20261201（用户明确指令，当前权威）：移除所有 HungerG 相关牛马档位——
强/中档国际槽恢复为国际 Qwen4-Max-Preview（qoder:Qwen4-Max-Preview，层1）；
OpenCode Go／HungerG Free 与 Qoder 国际 HungerG 全部退出档位，转为 0 容量历史键；
CN HungerG 原本已 retired。弱档不再含任何 HungerG 池。
BW-CN-WEAK-TAIL-20261129：Qoder CN 两池置于弱档尾部，顺序为
Qwen-3.8-Max（2 槽，仅上海时区 22:00–次日 08:00）> DeepSeek-Flash（2 槽）。

BW-QWEN4-SONUS-REMOVE-20261115（用户明确指令，**当前权威**）：
- Sonus（qoder:Sonus）从**所有档位**（含 strong）去除新派资格——`SONUS_TEMP_DISABLED
  = True`（本阶段口径下为持久事实）；遗留 reserved 的 Sonus 精确 claim 不再放行 consume
  （dispatch_pool 的 sonus_legacy_reserved 例外已删除，reserved 被安全释放为
  start_failed，真实释放、不泄漏容量）；已在途 running/unknown 不追杀、不假释放，按既有
  安全语义自然结束。
- 国际 Qoder 内置 Max 恢复为 **Qwen4-Max-Preview**（qoder:Qwen4-Max-Preview）；CN CLI
  不提供可验证的 HungerG 后端，qodercn:HungerG 与 qoder:HungerG、
  opencode-go:hungerg-free 均为 0 容量 legacy-retired，不参与任何档位/新派。
  更旧的 qoder:Qwen3.8-Max / qodercn:Qwen3.8-Max / qodercn:Qwen4-Max-Preview 同样
  legacy-retired：不再接任何新派，旧池在途 attempt 继续安全计数与结算，绝不丢失。
- 带短横线的 qodercn:Qwen-3.8-Max 为独立自定义池，与退休的 CN HungerG 互不映射。
  BW-CN-WEAK-TAIL-20261129 起改为 weak 专属，仅上海夜间可派。
medium：国际 Qwen4-Max-Preview(1) > Claude(2) > ZCode(3)，保留 Max 夜间门与 Claude 高峰门。
weak 按优先级队列推进，但 Qwen-3.8-Max 仍受上海夜间门约束，白天必须跳过该池。
codebuddy:deepseek-v4.1-flash 仍不在弱档（weak 一律 mode_excluded）。

BW-SONUS-REENABLE-20261029-R3（历史，已被 BW-QWEN4-SONUS-REMOVE-20261115 覆盖，
不再生效）：曾**恢复使用**
`qoder:Sonus` 的常态新派资格——`SONUS_TEMP_DISABLED = False`，覆盖
BW-SONUS-TEMP-DISABLE-20261028-R2 的全档临时禁用（R2、BW-SONUS-REENABLE-20261028
与 BW-SONUS-TEMP-DISABLE-20261026 全部保留为历史）。恢复后回到
BW-STRONG-SONUS-20261024 三档常态口径：Sonus 只参与 strong，新派优先级第一
（层=1）、独立 1 槽、无时段门；strong 为 5 池/6 槽（Sonus > ZCode > Claude >
两内置 Max），medium 仍 4 池/5 槽、weak 仍 10 池/13 槽；medium/weak 显式 Sonus
继续 mode_excluded（sent=false、零新占位、绝不静默换模型）。恢复只影响之后的
新派发：既有 reserved/running/unknown 不追杀、不改派、不假释放；R2 的
「全档临时禁用」专项例外实现保留但只在开关再次为 True 时生效。容量满时如实
capacity_full，绝不伪装成额度/认证/时段问题；Sonus 不属于 Qwen Max，不吃任何
Max 限额标记。物理总容量 16 与 Sonus 登记容量 1 不变。

BW-SONUS-TEMP-DISABLE-20261028-R2（历史，已被 BW-SONUS-REENABLE-20261029-R3 覆盖，
不再生效）：曾再次**暂时禁用** `qoder:Sonus` 的全部新派发——
`SONUS_TEMP_DISABLED = True`，覆盖同日早些时候的 BW-SONUS-REENABLE-20261028
恢复启用。禁用语义与 BW-SONUS-TEMP-DISABLE-20261026 完全一致：Sonus 从**所有
档位**（含 strong）的可新派集合排除——AUTO 不选它；显式 reserve /
select-and-claim / consume / claim-due / 正式 qoder 入口一律 mode_excluded
（sent=false、零新占位），文案明确「暂时禁用（用户指令）」，绝不伪装成额度、
认证、时段、容量或永久退役。strong 新派实际 4 池/5 槽（ZCode > Claude > 两内置
Max，全无时段门）；medium 仍 4 池/5 槽、weak 仍 10 池/13 槽；物理总容量 16 与
Sonus 登记容量 1 不变。禁用前合法且仍 reserved 的精确 Sonus claim 沿既有完整
校验（token/task/workspace/PID/容量/权限）启动；其它 mode_excluded 池不继承该
例外；已有 running/unknown 不追杀、不改派、不假释放。

BW-SONUS-REENABLE-20261028（历史，已被 BW-SONUS-TEMP-DISABLE-20261028-R2 覆盖，
不再生效）：曾**恢复启用** `qoder:Sonus` 的新派发——`SONUS_TEMP_DISABLED = False`，
回到 BW-STRONG-SONUS-20261024 三档常态口径（strong 专属、层=1 全档第一、独立
1 槽、无时段门；medium/weak 显式 Sonus 一律 mode_excluded）。

BW-SONUS-TEMP-DISABLE-20261026（历史，已被 BW-SONUS-REENABLE-20261028 恢复覆盖，不再
生效）：曾按用户明确指令**暂时禁用** `qoder:Sonus` 的新派发。`SONUS_TEMP_DISABLED = True`
期间，Sonus 从**所有档位**（含 strong）的可新派集合中排除：AUTO 不选它；显式 reserve /
select-and-claim / consume / claim-due / 正式 qoder 入口一律 mode_excluded（sent=false、
零新占位），拒绝文案明确写「用户要求的临时禁用」——绝不伪装成额度、认证、时段或永久
退役。禁用期间 Sonus 的容量登记、模型字面量、优先级表历史值、宿主递归排除、物理总容量
16 与历史 attempt 全部保留；把 `SONUS_TEMP_DISABLED` 改回 False 即恢复原三档口径（本
次恢复即如此操作）。禁用期间遗留的 reserved/running/unknown Sonus 不追杀、不假释放。

BW-STRONG-SONUS-20261024（常态口径，BW-SONUS-REENABLE-20261029-R3 起恢复生效）：
`qoder:Sonus` 是国际 Qoder CLI
`--list-models` 只读核验过的精确字面模型名（绝不改写/猜 ID），新增为 strong 专属的
独立 1 槽正常池——strong 新派 Sonus 全档第一；medium/weak 显式 Sonus 一律 mode_excluded
（sent=false、零新占位、绝不静默换模型）；Sonus 无时段门、不纳入任何 Max 限额/夜间门；
已知正常池（绝非 legacy/未知池），已存在的在途 Sonus 切档不追杀、不假释放。

本模块只做**策略事实**（档位、优先级表、可派集合、时段门）与状态文件读写：不起进程、
不联网、不读凭据、不写任何调度库。dispatch_pool 是唯一消费方，浮窗只读展示。
"""
import argparse
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODES = ('strong', 'medium', 'weak')
DEFAULT_MODE = 'weak'
MODE_ENV_VAR = 'BRAIN_WORKER_DISPATCH_MODE_FILE'
MODE_LABELS = {'strong': '强', 'medium': '中', 'weak': '弱'}
MODE_NOTES = {
    'strong': '强档 · Qoder 国际 Qwen4-Max-Preview／Claude／ZCode · 全部无时段门',
    'medium': '中档 · 仅 Qoder 国际 Qwen4-Max-Preview／Claude／ZCode · Max 夜间门 + Claude 高峰门',
    'weak': '弱档 · 7 个可新派池 · Cursor CLI 第二 · Qoder CN 尾部 · Qwen-3.8-Max 仅上海夜间',
}
# 每档可新派范围的纯文字描述（回执/浮窗文案用，绝不承载数字层号/容量，防漂移）。
MODE_SCOPE_TEXT = {
    'strong': 'Qoder 国际 Qwen4-Max-Preview／Claude／ZCode（3 池）',
    'medium': 'Qoder 国际 Qwen4-Max-Preview／Claude／ZCode（3 池）',
    'weak': 'OpenCode DeepSeek／Cursor CLI auto／CodeBuddy GLM／Claude／ZCode GLM-5.3-Flash／'
            'Qoder CN Qwen-3.8-Max／Qoder CN DeepSeek-Flash（7 池）',
}

# ------------------------------------------------------------------ 池名（权威字面量）
# 与 dispatch_pool 的 CAPACITY 键一一对应；本模块刻意不 import dispatch_pool，避免循环
# 依赖（dispatch_pool 反过来 import 本模块）。键名漂移由 dispatch_pool 的启动自检与测试
# `test_dispatch_mode.py` 共同兜住。
ZCODE_POOL_KEY = 'zcode:GLM-5.3'
# BW-WEAK-RESTRUCTURE-20261116：weak 档的 ZCode 只用 GLM-5.3-Flash（独立池键，与
# strong/medium 的 zcode:GLM-5.3 各自独立 1 槽、互不占位）。
ZCODE_FLASH_POOL_KEY = 'zcode:GLM-5.3-Flash'
CLAUDE_POOL_KEY = 'claude:deepseek-flash'
# BW-HUNGERG-REMOVE-20261201（用户明确指令）：移除所有 HungerG 档位；强/中档国际槽
# 恢复为国际 Qwen4-Max-Preview。HungerG 三键只保留为 0 容量历史键（见 dispatch_pool
# LEGACY_RETIRED_POOL_KEYS），不属于任何档位、候选、时段门或限额窗口。
# CN Qwen4 仍保持 retired（当前只启用国际 Qwen4）。
QMAX_INTL_POOL_KEY = 'qoder:Qwen4-Max-Preview'
QMAX_CN_POOL_KEY = 'qodercn:HungerG'
QMAX_INTL_RETIRED_POOL_KEY = 'qoder:HungerG'
QMAX_CN_RETIRED_POOL_KEY = 'qodercn:Qwen4-Max-Preview'
QMAX_INTL_LEGACY_POOL_KEY = 'qoder:Qwen3.8-Max'
QMAX_CN_LEGACY_POOL_KEY = 'qodercn:Qwen3.8-Max'
# 带短横线的 CN 自定义 Qwen-3.8-Max 是独立 weak-only 池。
QMAX_CN_CUSTOM_POOL_KEY = 'qodercn:Qwen-3.8-Max'
CN_DEEPSEEK_POOL_KEY = 'qodercn:DeepSeek-Flash'
USER_DISABLED_POOL_KEYS = frozenset()
CODEBUDDY_DEEPSEEK_POOL_KEY = 'codebuddy:deepseek-v4.1-flash'
CODEBUDDY_GLM_POOL_KEY = 'codebuddy:glm-5.3-flash'
OPENCODE_DEEPSEEK_POOL_KEY = 'opencode:deepseek-v4.1-flash-free'
# BW-CURSOR-CLI-20261203（用户明确指令）：Cursor CLI 正式直连池，精确模型 `auto`
# （Cursor CLI 字面名 `cursor-agent --model auto`），弱档第二优先级、独立 1 槽、无时段门。
CURSOR_RUNTIME = 'cursor'
CURSOR_MODEL = 'auto'
CURSOR_POOL_KEY = f'{CURSOR_RUNTIME}:{CURSOR_MODEL}'
# BW-HUNGERG-REMOVE-20261201：OpenCode Go／HungerG Free 已退出档位，仅保留历史键识别。
OPENCODE_GO_POOL_KEY = 'opencode-go:hungerg-free'
QFLASH_INTL_POOL_KEY = 'qoder:Qwen3.8-Flash'
QFLASH_CN_POOL_KEY = 'qodercn:Qwen3.8-Flash'
# BW-STRONG-SONUS-20261024：国际 Qoder / Sonus 的精确池字面量（runtime qoder + CLI
# --list-models 核验字面名 `Sonus`）。strong 专属独立 1 槽；绝不能归入 MAX_POOL_KEYS
# （不套任何夜间门）、不进 weak 全候选、也不是 legacy/未知池。
SONUS_POOL_KEY = 'qoder:Sonus'
# BW-QWEN4-SONUS-REMOVE-20261115 唯一权威开关（当前 True；历史：20261026 首次
# 禁用 True → 20261028 早上恢复 False → 20261028 R2 再禁用 True → 20261029 R3 恢复
# False → 20261115 用户指令从所有档位去除、恒为 True）：
# True = 所有档位的可新派集合剔除 Sonus（复用 mode_excluded 硬门）；本阶段口径下
# 这是持久事实（不是可逆临时禁用），遗留 reserved 的 Sonus claim 也不再放行 consume
# （dispatch_pool 的 sonus_legacy_reserved 例外已删除）。除本开关的读取外，Sonus 的一切
# 登记/字面量/层号历史/容量/宿主递归排除保持原样；已在途 running/unknown 按既有安全
# 语义自然结束（不追杀、不假释放）。
SONUS_TEMP_DISABLED = True

# 国际 Qwen4-Max-Preview 与 CN 自定义 Qwen-3.8-Max：strong 全不设门；
# medium 夜间门。Sonus 不在其中：它不是 Max，任何夜间门/限额标记都不得连坐到 Sonus。
MAX_POOL_KEYS = (QMAX_CN_CUSTOM_POOL_KEY, QMAX_INTL_POOL_KEY)
# strong/medium 当前共用三池；strong 额外拼接的 Sonus 由全档禁用开关硬过滤。
NARROW_POOL_KEYS = (ZCODE_POOL_KEY, CLAUDE_POOL_KEY,
                    QMAX_INTL_POOL_KEY)
# strong 的登记集合 = Sonus + 原三池；Sonus 当前由 SONUS_TEMP_DISABLED 硬过滤。
STRONG_POOL_KEYS = (SONUS_POOL_KEY,) + NARROW_POOL_KEYS
# strong 专属、medium/weak 排除的池（当前只有 Sonus）。供一致性自检与浮窗「本档不参与」
# 判定使用；这些池必须在 dispatch_pool.CAPACITY 里真实登记（tests/test_dispatch_mode.py
# 断言），否则就是键名漂移。
STRONG_ONLY_POOL_KEYS = (SONUS_POOL_KEY,)
# weak 的完整可派集合：Qoder CN 两池整体置尾，CN 内部 Qwen Max > DeepSeek。
# Qwen Max 另有上海夜间门；其它池仍只按层序与真实空位裁决。
# BW-HUNGERG-REMOVE-20261201：不再含任何 HungerG 池。
WEAK_POOL_KEYS = (OPENCODE_DEEPSEEK_POOL_KEY, CURSOR_POOL_KEY,
                  CODEBUDDY_GLM_POOL_KEY, CLAUDE_POOL_KEY,
                  ZCODE_FLASH_POOL_KEY, QMAX_CN_CUSTOM_POOL_KEY,
                  CN_DEEPSEEK_POOL_KEY)
# 全部档位策略池的并集（浮窗行登记与「本档不参与」遗留显示的判定来源）：weak 新集 +
# 曾属弱档、现被移出但仍在 strong/medium 或留有历史在途的池。集合成员必须都在
# dispatch_pool.CAPACITY 真实登记（tests/test_dispatch_mode.py 断言），否则就是键名漂移。
ALL_POOL_KEYS = tuple(dict.fromkeys(
    WEAK_POOL_KEYS
    + (QMAX_CN_CUSTOM_POOL_KEY, QMAX_INTL_POOL_KEY,
       CODEBUDDY_DEEPSEEK_POOL_KEY, QFLASH_INTL_POOL_KEY,
       QFLASH_CN_POOL_KEY, ZCODE_POOL_KEY)))
# 档位策略管辖的全部已知池（weak 全表 + strong 专属池）：浮窗据此判断一行是否属于
# 「本档不参与」语义；集合外的行（如已禁用的 Luna）不属于任何档位，绝不冒充排除标记。
KNOWN_POLICY_POOL_KEYS = ALL_POOL_KEYS + STRONG_ONLY_POOL_KEYS

# ------------------------------------------------------------------ 优先级表
# 数字越小优先级越高；层内规则（真实在途少者优先、CN Max 自定义子优先、平票 stable
# tie）仍由 dispatch_pool._select_main_force 统一实现，本模块只给层号。
STRONG_PRIORITY = {
    SONUS_POOL_KEY: 1,
    QMAX_INTL_POOL_KEY: 1,
    CLAUDE_POOL_KEY: 2,
    ZCODE_POOL_KEY: 3,
}
MEDIUM_PRIORITY = {
    QMAX_INTL_POOL_KEY: 1,
    CLAUDE_POOL_KEY: 2,
    ZCODE_POOL_KEY: 3,
}
# Qoder CN 两池固定为 weak 尾部；Qwen Max 白天由时段门跳过。
WEAK_PRIORITY = {
    OPENCODE_DEEPSEEK_POOL_KEY: 1,
    CURSOR_POOL_KEY: 2,
    CODEBUDDY_GLM_POOL_KEY: 3,
    CLAUDE_POOL_KEY: 4,
    ZCODE_FLASH_POOL_KEY: 5,
    QMAX_CN_CUSTOM_POOL_KEY: 6,
    CN_DEEPSEEK_POOL_KEY: 7,
}
PRIORITY_BY_MODE = {'strong': STRONG_PRIORITY, 'medium': MEDIUM_PRIORITY,
                    'weak': WEAK_PRIORITY}

# ------------------------------------------------------------------ 时段门（上海时区）
SHANGHAI_UTC_OFFSET = timedelta(hours=8)
BEIJING_UTC_OFFSET = SHANGHAI_UTC_OFFSET
NIGHT_WINDOW_START_HOUR = 22  # 22:00 含
NIGHT_WINDOW_END_HOUR = 8     # 08:00 不含


def beijing_hour(now) -> int:
    """注入的 now 先归一到 UTC，再按上海时区 UTC+8 折算小时（0..23）。
    naive 按 UTC 理解，绝不读取宿主本地时区。"""
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        base = now.replace(tzinfo=timezone.utc)
    else:
        base = now.astimezone(timezone.utc)
    return (base + SHANGHAI_UTC_OFFSET).hour


def night_window_open(now) -> bool:
    """上海时区 22:00（含）–次日 08:00（不含）→ True。"""
    h = beijing_hour(now)
    return h >= NIGHT_WINDOW_START_HOUR or h < NIGHT_WINDOW_END_HOUR


def _claude_peak_open(now) -> bool:
    """Claude 既有工作日高峰门（medium/weak 恢复；strong 不调用）：复用
    deepseek_offpeak 的纯时间判定（工作日 09:00–12:00 / 14:00–18:00 关闭，周末/法定
    假日/离峰放行）。依赖加载/运行异常一律 **fail-closed**（当作窗口关闭），
    绝不 fail-open 把故障伪装成可派时段（BW-MANUAL-THREE-MODE-CLOSEOUT-20261023）。"""
    try:
        import deepseek_offpeak as offpeak
    except ImportError:
        return False
    try:
        return bool(offpeak.can_dispatch(now))
    except Exception:  # noqa: BLE001 - 判定失败按窗口关闭处理（fail-closed）
        return False


def normalize_mode(mode) -> str:
    """把任意输入归一成合法档位；未知/空一律回落 DEFAULT_MODE（weak）。"""
    if isinstance(mode, str):
        value = mode.strip().lower()
        if value in MODES:
            return value
    return DEFAULT_MODE


# ------------------------------------------------------------------ 状态文件
def default_mode_path() -> Path:
    override = os.environ.get(MODE_ENV_VAR)
    if override:
        return Path(override)
    return Path.home() / '.brain-worker' / 'dispatch-mode.json'


def resolve_path(path=None) -> Path:
    return Path(path) if path else default_mode_path()


def load_mode(path=None) -> dict:
    """只读加载当前档位。永不抛异常、永不建文件。

    返回 {mode, source, path, error, raw_mode, default_mode}：
    - source='file'：读到合法档位；
    - source='default'：文件不存在 → 回落 weak；
    - source='error_fallback'：读失败/畸形/非法值 → 回落 weak，error 为固定短码
      （unreadable / malformed_json / not_an_object / invalid_mode），**绝不回显文件
      正文**，也绝不把错误冒充成 strong。"""
    p = resolve_path(path)
    record = {'mode': DEFAULT_MODE, 'source': 'default', 'path': str(p),
              'error': None, 'raw_mode': None, 'default_mode': DEFAULT_MODE}
    try:
        raw = p.read_text(encoding='utf-8')
    except FileNotFoundError:
        return record
    except OSError:
        record.update(source='error_fallback', error='unreadable')
        return record
    except UnicodeDecodeError:
        record.update(source='error_fallback', error='malformed_json')
        return record
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        record.update(source='error_fallback', error='malformed_json')
        return record
    if not isinstance(data, dict):
        record.update(source='error_fallback', error='not_an_object')
        return record
    raw_mode = data.get('mode')
    record['raw_mode'] = raw_mode if isinstance(raw_mode, str) else None
    if not isinstance(raw_mode, str) or raw_mode.strip().lower() not in MODES:
        record.update(source='error_fallback', error='invalid_mode')
        return record
    record.update(mode=raw_mode.strip().lower(), source='file')
    return record


def save_mode(mode, path=None) -> dict:
    """原子保存档位（同目录临时文件 + os.replace，绝不半写）。

    非法档位直接 ValueError（绝不静默写成 weak 冒充用户选择）。返回与 load_mode 同形的
    记录，source='file'。"""
    value = mode.strip().lower() if isinstance(mode, str) else mode
    if value not in MODES:
        raise ValueError(f'dispatch mode must be one of {MODES}, got {mode!r}')
    p = resolve_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {'mode': value,
               'updated_at_utc': datetime.now(timezone.utc).isoformat()}
    fd, tmp_name = tempfile.mkstemp(prefix='.dispatch-mode-', suffix='.tmp',
                                    dir=str(p.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False)
            fh.write('\n')
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, p)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return {'mode': value, 'source': 'file', 'path': str(p), 'error': None,
            'raw_mode': value, 'default_mode': DEFAULT_MODE}


def current_mode(path=None) -> str:
    """每次调用都重新读文件（多进程切换后下一次裁决立即可见，绝不在 import 时缓存）。"""
    return load_mode(path)['mode']


def policy_snapshot(path=None) -> dict:
    """返回一次只读档位裁决，供桌面入口构造当前轮候选，绝不凭历史上下文猜池。"""
    state = load_mode(path)
    mode = state['mode']
    return {
        'schema_version': 1,
        'dispatch_mode': mode,
        'dispatch_mode_label': MODE_LABELS[mode],
        'dispatch_mode_source': state['source'],
        'dispatch_mode_error': state['error'],
        'dispatch_mode_path': state['path'],
        'dispatch_mode_default': state['default_mode'],
        'allowed_pools': list(allowed_pools_for_mode(mode)),
        'priorities': priority_map_for_mode(mode),
        'window_gated_pools': list(window_gated_pools_for_mode(mode)),
        'pure_priority_queue': mode == 'weak' and not window_gated_pools_for_mode(mode),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Read the current shared brain-worker dispatch policy without side effects.')
    parser.add_argument('--json', action='store_true',
                        help='emit one machine-readable policy snapshot')
    args = parser.parse_args(argv)
    snapshot = policy_snapshot()
    if args.json:
        print(json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
        return 0
    print(f"dispatch_mode={snapshot['dispatch_mode']} "
          f"source={snapshot['dispatch_mode_source']}")
    print('allowed_pools=' + ','.join(snapshot['allowed_pools']))
    return 0


# ------------------------------------------------------------------ 策略查询
def allowed_pools_for_mode(mode=None) -> tuple:
    """允许新派的集合；用户禁用只过滤新派，不删除物理登记。"""
    m = normalize_mode(mode) if mode is not None else current_mode()
    if m == 'strong':
        pools = STRONG_POOL_KEYS
    elif m == 'medium':
        pools = NARROW_POOL_KEYS
    else:
        pools = WEAK_POOL_KEYS
    if SONUS_TEMP_DISABLED:
        pools = tuple(pk for pk in pools if pk != SONUS_POOL_KEY)
    return tuple(pk for pk in pools if pk not in USER_DISABLED_POOL_KEYS)


def priority_map_for_mode(mode=None) -> dict:
    """该档位的层号表（副本，调用方可安全持有）。"""
    m = normalize_mode(mode) if mode is not None else current_mode()
    return dict(PRIORITY_BY_MODE[m])


def priority_for_pool(pk, mode=None):
    return priority_map_for_mode(mode).get(pk)


def pool_allowed(pk, mode=None) -> bool:
    return pk in allowed_pools_for_mode(mode)


def window_gated_pools_for_mode(mode=None) -> tuple:
    """该档位受时段门约束的池：strong 为空；medium 为国际 Qwen4-Max-Preview + Claude；
    weak 仅 Qwen-3.8-Max 受上海夜间门。"""
    m = normalize_mode(mode) if mode is not None else current_mode()
    if m == 'strong':
        return ()
    if m == 'medium':
        return (QMAX_INTL_POOL_KEY, CLAUDE_POOL_KEY)
    return (QMAX_CN_CUSTOM_POOL_KEY,)


def window_blocks_for_mode(pk, now, mode=None) -> bool:
    """该池在该档位、该时刻是否被时段门挡下（只影响新派发）。"""
    m = normalize_mode(mode) if mode is not None else current_mode()
    if m == 'weak':
        return pk == QMAX_CN_CUSTOM_POOL_KEY and not night_window_open(now)
    if m == 'strong':
        return False
    if pk == QMAX_INTL_POOL_KEY:
        return not night_window_open(now)
    if pk == CLAUDE_POOL_KEY:
        return not _claude_peak_open(now)
    return False


def window_closed_reason(pk, now=None, mode=None) -> str:
    """人类可读的时段门原因（只用于回执/浮窗，不含任何秘密）。"""
    m = normalize_mode(mode) if mode is not None else current_mode()
    if pk == QMAX_CN_CUSTOM_POOL_KEY:
        return (f'{pk!r} is weak-mode only and is newly dispatched only during the '
                'Shanghai-time window 22:00 (inclusive) to 08:00 (exclusive); it is '
                'outside that window now, so a new dispatch is honestly refused and '
                'never silently swapped to another model')
    if pk == QMAX_INTL_POOL_KEY:
        return (f'{pk!r} is the international Qwen4-Max-Preview main force that the {m} '
                'dispatch mode only allows to be newly dispatched during the '
                'Shanghai-time window 22:00 (inclusive) to 08:00 (exclusive); it is '
                'outside that window now, so a new dispatch is honestly refused and '
                'never silently swapped to another model')
    if pk == CLAUDE_POOL_KEY:
        return (f'{pk!r} keeps its existing weekday peak gate in the {m} dispatch mode '
                '(Beijing time 09:00-12:00 and 14:00-18:00 on working days are closed; '
                'weekends, statutory holidays and off-peak hours stay open); a new '
                'dispatch is refused rather than silently swapped to another model')
    return f'{pk!r} is blocked by its dispatch time window in the {m} dispatch mode'


def mode_excluded_reason(pk, mode=None) -> str:
    m = normalize_mode(mode) if mode is not None else current_mode()
    if pk in USER_DISABLED_POOL_KEYS:
        return (f'{pk!r} 用户要求禁用：在所有档位禁止新派发（mode_excluded，'
                'sent=false、零新占位、不改派）；不是额度、认证、时段、容量问题'
                '或永久退役。容量登记和历史保留，遗留在途不追杀、不假释放；'
                '禁用前合法取得且仍 reserved 的精确 claim 可沿既有校验和生命周期启动、结束。')
    if pk == SONUS_POOL_KEY and SONUS_TEMP_DISABLED:
        # BW-QWEN4-SONUS-REMOVE-20261115：用户明确要求 Sonus 从所有档位去除新派——
        # 如实写明缘由，绝不伪装成额度、认证、时段问题；回执仍是 mode_excluded
        # （sent=false、零新占位、绝不静默换模型）。已在途 running/unknown 不追杀、
        # 不假释放；遗留 reserved 也不放行启动（由 dispatch_pool 安全释放为
        # start_failed，真实释放、不泄漏容量）。
        return (f'{pk!r} is removed from new dispatch in ALL modes by an explicit '
                'user instruction (not a quota/auth/time-window issue); the request '
                'is refused as mode_excluded with sent=false and zero new '
                'placeholders, never silently swapped to another model. Real '
                'in-flight attempts keep running to their natural end and keep '
                'their safe accounting; a leftover reserved claim of this pool is '
                'safely released to start_failed instead of starting')
    return (f'{pk!r} is not part of the {m} dispatch mode: this mode only allows new '
            f'dispatch to {MODE_SCOPE_TEXT[m]}, so the request is '
            'refused as mode_excluded with sent=false and zero new placeholders. In-flight '
            'attempts of this pool are untouched and keep running to their natural end')


if __name__ == '__main__':
    raise SystemExit(main())
