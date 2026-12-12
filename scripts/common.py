"""longbridge-derivatives-pro 公共模块

提供:
  - find_longbridge_cli(): 探测 longbridge.exe 全路径
  - run_cli(): 调用 CLI 并解析 JSON,内置速率限制 + token 失效检测
  - check_env(): 环境预检(CLI + token),带 1 小时缓存
  - 数值字符串自动转换、表格输出、空数据判断等工具

设计对齐 futuapi skill 的 common.py,降低学习成本。
"""
from __future__ import annotations

import copy
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from typing import Any

try:
    from datetime import UTC
except ImportError:  # Python 3.8–3.10
    UTC = timezone(timedelta(0))

# ---------------------------------------------------------------------------
# 输出编码防护(Windows)
# ---------------------------------------------------------------------------

# Windows 下 stdout/stderr 被重定向或管道捕获(agent 调用、`> file` 等)时,
# 编码会退回本地代码页(CP936),print emoji(🟢🔴⚠️ 等)直接抛 UnicodeEncodeError。
# 所有脚本都 import 本模块,故在此统一重设为 UTF-8;交互式控制台走
# WriteConsoleW,不受影响。
for _stream in (sys.stdout, sys.stderr):
    try:
        reconfigure = getattr(_stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass  # 流已被替换/关闭等非常规场景,静默跳过

# ---------------------------------------------------------------------------
# CLI 探测
# ---------------------------------------------------------------------------

# 常见安装位置(Windows 优先,也兼容 macOS/Linux)
_CANDIDATE_PATHS = [
    # Windows 单用户安装
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\longbridge\longbridge.exe"),
    # Windows 系统 Program Files
    r"C:\Program Files\longbridge\longbridge.exe",
    r"C:\Program Files (x86)\longbridge\longbridge.exe",
]

_CACHED_EXE: str | None = None


def find_longbridge_cli() -> str:
    """返回 longbridge 可执行文件全路径。找不到时抛 FileNotFoundError。"""
    global _CACHED_EXE
    if _CACHED_EXE:
        return _CACHED_EXE

    # 1. PATH 里找(跨平台)
    found = shutil.which("longbridge") or shutil.which("longbridge.exe")
    if found:
        _CACHED_EXE = found
        return found

    # 2. 候选路径
    for p in _CANDIDATE_PATHS:
        if p and os.path.isfile(p):
            _CACHED_EXE = p
            return p

    # 3. macOS .app
    if platform.system() == "Darwin":
        app_cli = "/Applications/Longbridge.app/Contents/MacOS/longbridge"
        if os.path.isfile(app_cli):
            _CACHED_EXE = app_cli
            return app_cli

    raise FileNotFoundError(
        "找不到 longbridge CLI。请安装 longbridge-terminal:\n"
        "  macOS/Linux: brew tap longbridge/tap && brew install longbridge/tap/longbridge-terminal\n"
        "  Windows: 从 https://longbridge.com/download 下载安装\n"
        "安装后若不在 PATH,本模块会自动探测常见安装目录。"
    )


# ---------------------------------------------------------------------------
# 速率限制(Longbridge: 1 秒最多 10 次,并发不超过 5)
# ---------------------------------------------------------------------------

_MIN_INTERVAL = 0.11  # ≈ 9 次/秒,留余量
_last_call_ts = 0.0
_THROTTLE_LOCK = threading.Lock()


def _throttle() -> None:
    global _last_call_ts
    with _THROTTLE_LOCK:
        now = time.monotonic()
        target = max(now, _last_call_ts + _MIN_INTERVAL)
        _last_call_ts = target
        wait = target - now
    if wait > 0:
        time.sleep(wait)


# ---------------------------------------------------------------------------
# 进程内只读 CLI TTL 缓存(LBR_CACHE_TTL 控制,默认 15s,设 0 可禁用)
# ---------------------------------------------------------------------------

DEFAULT_CACHE_TTL = 15.0
_CACHE_LOCK = threading.Lock()
_CLI_CACHE: dict[tuple, tuple[float, Any]] = {}
_KLINE_CACHE: dict[tuple, tuple[float, int, list]] = {}
_CACHEABLE_CMDS = frozenset({
    "quote", "kline", "option", "calc-index", "static", "valuation", "institution-rating",
    "forecast-eps", "financial-report", "dividend", "finance-calendar",
    "market-temp", "rank", "industry-rank", "industry-peers",
    "industry-valuation", "short-trades", "short-positions", "capital",
    "news", "watchlist", "positions", "assets",
})


def get_cache_ttl() -> float:
    """读取进程内只读缓存有效期(秒);LBR_CACHE_TTL=0 可关闭。"""
    raw = os.environ.get("LBR_CACHE_TTL")
    if raw is None or not str(raw).strip():
        return DEFAULT_CACHE_TTL
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_CACHE_TTL
    if not math.isfinite(val) or val <= 0:
        return 0.0
    return val


def clear_cli_cache() -> None:
    """清空进程内 CLI 缓存(供测试或需要强制刷新时调用)。"""
    with _CACHE_LOCK:
        _CLI_CACHE.clear()
        _KLINE_CACHE.clear()


def _is_cacheable_cli_call(args: tuple[str, ...], fmt: str) -> bool:
    if fmt != "json" or not args:
        return False
    cmd = str(args[0])
    if cmd == "watchlist":
        return len(args) == 1 or (len(args) >= 2 and args[1] == "show")
    return cmd in _CACHEABLE_CMDS


def _parse_kline_cache_args(args: tuple[str, ...]) -> tuple[tuple, int] | None:
    if len(args) < 2 or args[0] != "kline" or "history" in args:
        return None
    sym = str(args[1]).upper()
    period, adjust, session, count = "day", "none", "intraday", 100
    i = 2
    while i < len(args):
        tok = args[i]
        if tok == "--period" and i + 1 < len(args):
            period = str(args[i + 1])
            i += 2
        elif tok == "--adjust" and i + 1 < len(args):
            adjust = str(args[i + 1])
            i += 2
        elif tok == "--session" and i + 1 < len(args):
            session = str(args[i + 1])
            i += 2
        elif tok == "--count" and i + 1 < len(args):
            try:
                count = int(args[i + 1])
            except (TypeError, ValueError):
                return None
            i += 2
        else:
            return None
    if count <= 0:
        return None
    return (id(subprocess.run), sym, period, adjust, session), count


# ---------------------------------------------------------------------------
# CLI 调用核心
# ---------------------------------------------------------------------------


class LongbridgeCliError(RuntimeError):
    """CLI 调用失败(非零退出、JSON 解析失败、token 失效等)。"""


def run_cli(
    *args: str,
    fmt: str = "json",
    check_auth: bool = True,
    retries: int = 2,
    allow_partial: bool = False,
    use_cache: bool = True,
) -> Any:
    """调用 longbridge CLI,返回解析后的 Python 对象。

    Args:
        *args: CLI 子命令及参数,如 ("option", "chain", "AAPL.US", "--date", "2026-08-14")
        fmt: 输出格式,"json"(默认,返回解析后的对象)或 "raw"(返回原始 stdout 字符串)
        check_auth: 是否在 token 失效时提示重新登录
        retries: 遇到瞬时错误时的重试次数
        allow_partial: CLI >= 0.31.1 批量查询(quote / calc-index)混入未知代码时
            会以非 0 退出码退出,同时在 stdout 输出其余有效标的的非空 JSON 数组;
            设为 True 时保留这部分有效结果而不是整体抛错。
        use_cache: 是否启用短生命周期进程内只读缓存(默认 True;受 LBR_CACHE_TTL 控制)。

    Returns:
        json 模式返回 dict/list/None;raw 模式返回字符串

    Raises:
        LongbridgeCliError: 调用失败
    """
    ttl = get_cache_ttl() if use_cache else 0.0
    cacheable = ttl > 0 and _is_cacheable_cli_call(args, fmt)
    run_id = id(subprocess.run)
    cache_key = (run_id, fmt, tuple(args))
    kline_meta = _parse_kline_cache_args(args) if cacheable else None
    if cacheable:
        now_m = time.monotonic()
        with _CACHE_LOCK:
            hit = _CLI_CACHE.get(cache_key)
            if hit and now_m < hit[0]:
                return copy.deepcopy(hit[1])
            if kline_meta is not None:
                kk, req_n = kline_meta
                khit = _KLINE_CACHE.get(kk)
                if khit and now_m < khit[0] and khit[1] >= req_n and len(khit[2]) >= req_n:
                    return copy.deepcopy(khit[2][-req_n:])

    exe = find_longbridge_cli()
    full_args = [exe, *args]
    if fmt == "json" and "--format" not in args and "-o" not in args:
        full_args += ["--format", "json"]

    def _store_cache(parsed_val: Any) -> Any:
        if cacheable and parsed_val is not None:
            exp = time.monotonic() + ttl
            snap = copy.deepcopy(parsed_val)
            with _CACHE_LOCK:
                _CLI_CACHE[cache_key] = (exp, snap)
                if kline_meta is not None and isinstance(parsed_val, list):
                    kk, req_n = kline_meta
                    prev = _KLINE_CACHE.get(kk)
                    if not prev or time.monotonic() >= prev[0] or req_n >= prev[1]:
                        _KLINE_CACHE[kk] = (exp, req_n, snap)
        return parsed_val

    last_err: str | None = None
    for attempt in range(retries + 1):
        _throttle()
        try:
            proc = subprocess.run(
                full_args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",  # CLI 输出偶含非 UTF-8 字节时降级替换,而非抛 UnicodeDecodeError
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            last_err = "CLI 超时(60s)"
            time.sleep(0.5 * (attempt + 1))
            continue

        stdout = proc.stdout or ""
        stderr = proc.stderr or ""

        if proc.returncode != 0:
            # token 失效检测(仅在 CLI 报错时触发,避免成功返回的数据内容里
            # 出现 "access denied" 等字面量被误判为 token 失效)
            if check_auth and _looks_like_auth_error(stdout + stderr):
                raise LongbridgeCliError(
                    "Longbridge token 失效或未登录。请运行:\n"
                    "  longbridge auth login"
                )
            last_err = f"CLI 退出码 {proc.returncode}: {stderr.strip() or stdout.strip()}"
            # 限频提示只看错误文本和明确的状态码，避免报价字段 change_rate 或数值 429 触发重试。
            error_text = stderr.strip() or ('' if stdout.lstrip().startswith('[') else stdout)
            if re.search(r'\brate[ _-]?limit(?:ed|ing)?\b|too many requests|\b429\b|限频', error_text, re.I):
                if attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise LongbridgeCliError(last_err)
            if allow_partial and fmt == "json" and stdout.strip():
                cand = stdout.strip()
                for idx, ch in enumerate(cand):
                    if ch == "[":
                        try:
                            parsed = json.loads(cand[idx:])
                        except json.JSONDecodeError:
                            break
                        if isinstance(parsed, list) and len(parsed) > 0:
                            return parsed
                        break
            raise LongbridgeCliError(last_err)

        if fmt == "raw":
            return stdout

        # JSON 解析
        stripped = stdout.strip()
        if not stripped:
            return None
        try:
            return _store_cache(json.loads(stripped))
        except json.JSONDecodeError as exc:
            # 有时 CLI 会把非 JSON 内容(进度条/警告)混在前面,尝试提取首个 JSON 结构
            for i, ch in enumerate(stripped):
                if ch in "[{":
                    try:
                        return _store_cache(json.loads(stripped[i:]))
                    except json.JSONDecodeError:
                        break
            # 整体不是 JSON:可能 token 失效时 CLI 以退出码 0 输出错误文本
            if check_auth and _looks_like_auth_error(stripped):
                raise LongbridgeCliError(
                    "Longbridge token 失效或未登录。请运行:\n"
                    "  longbridge auth login"
                ) from None
            raise LongbridgeCliError(f"JSON 解析失败。stdout 前 200 字: {stripped[:200]!r}") from exc

    raise LongbridgeCliError(f"重试 {retries} 次后仍失败: {last_err}")


def _looks_like_auth_error(text: str) -> bool:
    """检测 CLI 输出是否像 token 失效。

    ⚠️ 不能用纯子串匹配:数据值里可能含 "401"(如 balance="30617440165")、
       "auth"(如 author 字段)等。改用带边界的短语匹配 + 仅在 CLI 报错(非 JSON 数据)时触发。
    """
    lower = text.lower()
    # 这些短语在真实错误信息里作为独立词出现,不会误命中数值/字段名
    strong_signals = (
        "not logged in", "unauthorized", "access denied",
        "login required", "please login", "please log in",
        "authentication failed", "authenticat",  # authenticate/authentication
        "invalid token", "token expired", "token is invalid", "no token",
    )
    for sig in strong_signals:
        if sig in lower:
            return True
    # "401"/"token" 单独出现不可靠,必须伴随明确的 HTTP 错误上下文。
    # ⚠️ "status" 不能作为上下文 —— quote 返回里有合法的 "status":"Normal" 字段。
    if "401" in lower and any(w in lower for w in ("unauthorized", "forbidden", "http error")):
        return True
    # "Token Status: ..." 行:注意 "invalid" 含子串 "valid",必须先判 invalid
    if "token status" in lower:
        return "invalid" in lower
    return False


# ---------------------------------------------------------------------------
# 环境预检(带缓存)
# ---------------------------------------------------------------------------

# 环境自检缓存放在用户主目录(固定文件名,不含任何动态拼接)
_ENV_CACHE = os.path.join(os.path.expanduser("~"), ".lbr_deriv_pro_env_ok")
_ENV_TTL = 3600  # 1 小时


def check_env(force: bool = False) -> dict[str, Any]:
    """检查 CLI 可用性 + token 状态。通过则写缓存文件,1 小时内跳过。

    Returns:
        {"cli": "...", "version": "...", "auth": "valid"/"invalid", "ok": bool}
    """
    if not force and os.path.isfile(_ENV_CACHE) and time.time() - os.path.getmtime(_ENV_CACHE) < _ENV_TTL:
        return {"cached": True, "ok": True}

    result: dict[str, Any] = {"ok": False}
    try:
        exe = find_longbridge_cli()
        result["cli"] = exe
    except FileNotFoundError as e:
        result["error"] = str(e)
        return result

    try:
        version_out = run_cli("--version", fmt="raw", check_auth=False, retries=0)
        result["version"] = version_out.strip()
    except LongbridgeCliError as e:
        result["error"] = f"无法执行 CLI: {e}"
        return result

    try:
        auth_out = run_cli("auth", "status", fmt="raw", check_auth=False, retries=0)
        lower = auth_out.lower()
        # ⚠️ "invalid" 包含子串 "valid",必须先判失效信号,否则失效 token 会被误判为有效
        if any(sig in lower for sig in ("invalid", "expired", "not logged in", "unauthorized")):
            result["auth"] = "invalid"
        elif "valid" in lower:
            result["auth"] = "valid"
        else:
            result["auth"] = "invalid"
        result["auth_detail"] = auth_out.strip()
    except LongbridgeCliError:
        result["auth"] = "unknown"

    result["ok"] = result.get("auth") == "valid"
    if result["ok"]:
        try:
            # pathlib 写汇 + 固定文件名(主目录常量,不含动态拼接)
            import pathlib as _pl
            _pl.Path(_ENV_CACHE).write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass
    return result


# ---------------------------------------------------------------------------
# 数据类型转换工具(CLI 数值字段都是字符串)
# ---------------------------------------------------------------------------


def to_float(v: Any, default: float | None = None) -> float | None:
    """Only finite business numbers are accepted; booleans are not amounts."""
    if v is None or v == "" or isinstance(v, bool):
        return default
    try:
        value = float(v)
        return value if math.isfinite(value) else default
    except (ValueError, TypeError, OverflowError):
        return default


def to_int(v: Any, default: int | None = None) -> int | None:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError:
            pass
    f = to_float(v, None)
    if f is None:
        return default
    return int(f)


_NUMERIC_FIELDS = {
    'actual', 'actual_value', 'added', 'ahpremium_rate', 'amount', 'apreclose', 'aprice', 'assets', 'aum_usd',
    'avgprice', 'balance', 'bps', 'buy', 'buy_amount', 'capital_ratio', 'chg', 'count', 'currency_rate',
    'current_amount', 'current_index', 'delta_pct', 'delta_usd', 'div_yld', 'employees', 'eps', 'estimate',
    'fall_num', 'finance_fee_rate', 'flat_num', 'forecast_value', 'high', 'hpreclose', 'hprice', 'implied_vol',
    'importance', 'inflow', 'ipo_max_purchase', 'issue_price', 'last', 'last_done', 'leading_chg',
    'leading_last_done', 'level', 'leverage_ratio', 'limit', 'low', 'market_value', 'marketcap', 'median',
    'net_margin', 'neutral', 'neutral_amount', 'pb', 'pbmrq', 'pe', 'percent', 'percent_of_shares', 'pettm',
    'position', 'position_ratio', 'preclose', 'prev_close', 'prev_shares', 'prev_value_usd', 'prevchg',
    'prevclose', 'previous_value', 'price', 'price_close', 'ps', 'rank', 'rank_index', 'rank_total', 'ranking',
    'rise_num', 'roa', 'roe', 'salesgrowthyoy', 'sell', 'sell_amount', 'shares', 'shares_after', 'shares_changed',
    'stock_num', 'subscribe_value', 'total_amount', 'trades_count', 'value', 'value_usd', 'volume',
    'weight_pct', 'yoy', 'open', 'close', 'turnover', 'large', 'medium', 'small', 'rate', 'total', 'net',
    'strike', 'call_iv', 'put_iv', 'call_last', 'put_last', 'call_vol', 'put_vol', 'call_oi', 'put_oi', 'oi', 'iv',
    'delta', 'gamma', 'theta', 'vega', 'rho', 'call_gamma', 'put_gamma', 'call_delta', 'put_delta',
    'total_call_volume', 'total_put_volume', 'total_volume', 'total_call_open_interest',
    'total_put_open_interest', 'total_open_interest', 'put_call_volume_ratio',
    'put_call_open_interest_ratio', 'nus_amount', 'ny_amount', 'current_shares_short', 'days_to_cover',
    'change_percentage', 'change', 'emotion', 'strong', 'over', 'under', 'hold', 'no_opinion', 'total_shares',
    'circulating_shares', 'order_num', 'volume_rate', 'five_day_chg', 'highest_price', 'lowest_price',
    'forecast_eps_mean', 'forecast_eps_highest', 'forecast_eps_lowest', 'forecast_eps_median',
    'institution_up', 'institution_down', 'institution_total', 'sales', 'sales_ps', 'net_income',
    'liabilities', 'leverage', 'liabilities_assets', 'dps', 'div_payout_ratio', 'five_y_avg_dps',
    'ratio', 'chg_1', 'chg_5', 'chg_20', 'chg_60', 'one_lot_success', 'win_qty',
}


def normalize_records(data: Any) -> list[dict]:
    """Convert known numerical fields; preserve identifiers and unknown strings."""
    if not data:
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for row in data:
        if not isinstance(row, dict):
            continue
        new_row = {}
        for k, v in row.items():
            new_row[k] = _coerce(v, k)
        out.append(new_row)
    return out


def _coerce(v: Any, field: str = "") -> Any:
    if isinstance(v, dict):
        return {k: _coerce(val, k) for k, val in v.items()}
    if isinstance(v, list):
        return [_coerce(x, field) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, str) and field in _NUMERIC_FIELDS:
        # Percentage strings are interpreted by the endpoint-specific adapter.
        if v.endswith("%"):
            return v
        f = to_float(v)
        if f is None:
            return None
        try:
            return int(v)
        except ValueError:
            return f
    return v


# ---------------------------------------------------------------------------
# 空数据判断(对齐 futu common.is_empty)
# ---------------------------------------------------------------------------


def is_empty(data: Any) -> bool:
    if data is None:
        return True
    if isinstance(data, (list, dict, str)):
        return len(data) == 0
    return False


# ---------------------------------------------------------------------------
# 输出工具
# ---------------------------------------------------------------------------


def print_json(obj: Any) -> None:
    def finite(value):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(value, dict):
            return {k: finite(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [finite(v) for v in value]
        return value
    print(json.dumps(finite(obj), ensure_ascii=False, default=str, indent=2, allow_nan=False))


def print_error(action: str, error: str, hint: str = "") -> None:
    """统一错误输出格式(对齐 futu 的 check_ret 错误格式)。"""
    out = {"action": action, "error": error}
    if hint:
        out["hint"] = hint
    print_json(out)


def print_display_table(rows: list[dict], columns: list[str] | None = None) -> None:
    """简易表格输出(终端友好)。rows 为空时打印提示。"""
    if not rows:
        print("无数据")
        return
    if columns is None:
        columns = list(rows[0].keys())
    # 计算列宽(兼容中文)
    def display_width(s: str) -> int:
        return sum(2 if ord(c) > 127 else 1 for c in str(s))

    widths = []
    for col in columns:
        w = display_width(col)
        for row in rows:
            w = max(w, display_width(str(row.get(col, ""))))
        widths.append(w)

    def pad(s: str, w: int) -> str:
        s = str(s)
        return s + " " * (w - display_width(s))

    # 表头
    header = " | ".join(pad(col, widths[i]) for i, col in enumerate(columns))
    sep = "-+-".join("-" * widths[i] for i in range(len(columns)))
    print(header)
    print(sep)
    for row in rows:
        print(" | ".join(pad(row.get(col, ""), widths[i]) for i, col in enumerate(columns)))


# ---------------------------------------------------------------------------
# 高频封装:B 档脚本共用
# ---------------------------------------------------------------------------


def get_kline(symbol: str, count: int = 60, period: str = "day") -> list[dict]:
    """拉取 K 线,返回 normalize 后的 list[{open,close,high,low,volume,time}]。"""
    data = run_cli("kline", symbol, "--period", period, "--count", str(count))
    return normalize_records(data)


def get_option_expirations(underlying: str) -> list[str]:
    """返回存续标准美股到期日列表，默认按纽约16:00剔除当天已结束合约。

    实测 chain 返回的列表头部会带最近已到期的合约(如今天 08-20 仍返回 08-14/17/19),
    默认取 expirations[0] 的脚本会因此用过期数据,必须过滤。
    """
    data = run_cli("option", "chain", underlying)
    if is_empty(data):
        return []
    observed = market_now(underlying)
    today = observed.date().isoformat()
    valid = set()
    for row in data:
        expiry = row.get("expiry_date") if isinstance(row, dict) else None
        if not isinstance(expiry, str) or expiry < today:
            continue
        try:
            if days_to_years(expiry, now=observed) > 0:
                valid.add(expiry)
        except ValueError:
            continue
    return sorted(valid)


def _chain_side(row: dict, side: str) -> tuple[float | None, float | None, float | None]:
    """chain 单行 call/put 一侧的 (最新价, IV, 成交量)。"""
    return (to_float(row.get(f"{side}_last")), to_float(row.get(f"{side}_iv")),
            to_float(row.get(f"{side}_vol")))


def _chain_ref_iv(rows: list[list[dict]], index: int, side: str) -> float | None:
    """邻近行权价(前后各 3 档,不含自身)同侧有效 IV 的中位数。

    只用来判断"同一个行权价的两行里,哪个 IV 离谱"——不改动任何数值。
    """
    def valid(groups):
        return [iv for group in groups for r in group
                for iv in [_chain_side(r, side)[1]] if iv and iv > 0]
    values = sorted(valid(rows[max(0, index - 3):index] + rows[index + 1:index + 4])
                    or valid(rows))
    return values[len(values) // 2] if values else None


def _merge_chain_duplicates(rows: list[dict]) -> list[dict]:
    """把同一行权价的重复行合并成一行,每个行权价只返回一行。

    ⚠️ 实测(2026-11-24,CLI 0.27.1):chain 对部分行权价返回两行——一行真实数据,
    另一行全零,或带陈旧垃圾值(TSLA 11-27 的 400 Call:垃圾行 last 0.23/IV 0.136,
    真实行 2.75/0.465),而且两行的先后顺序每次调用都会变。任何"取首个匹配行"的
    消费方都会随机拿到垃圾值,所以在入口统一合并:
      - call/put 两侧分别选: 只看 IV>0 的候选,取 IV 最贴近邻近行权价的一行
        (并列时优先可用侧更多、Call/Put IV 更一致的一行);
      - 价格、IV 和合约代码取自同一侧的候选行，成交量仅在同一代码内取最大值。
    没有重复行权价时原样返回,不触碰任何数值。
    """
    groups: dict[float, list[dict]] = {}
    order: list[float] = []
    for r in rows:
        s = to_float(r.get("strike"))
        if s is None:
            continue
        if s not in groups:
            groups[s] = []
            order.append(s)
        groups[s].append(r)
    if all(len(g) == 1 for g in groups.values()):
        return rows

    ordered = [groups[s] for s in order]
    ref = {(s, side): _chain_ref_iv(ordered, i, side)
           for i, s in enumerate(order) for side in ("call", "put")}

    def usable(row: dict, side: str) -> bool:
        iv = _chain_side(row, side)[1]
        return iv is not None and iv > 0

    def pick(strike: float, side: str) -> dict | None:
        candidates = []
        for i, row in enumerate(groups[strike]):
            iv = _chain_side(row, side)[1]
            if iv is None or iv <= 0:
                continue
            reference = ref[(strike, side)]
            drift = abs(math.log(iv / reference)) if reference else 0.0
            sides = sum(usable(row, d) for d in ("call", "put"))
            call_iv, put_iv = _chain_side(row, "call")[1], _chain_side(row, "put")[1]
            comparable = (call_iv is not None and call_iv > 0 and put_iv is not None and put_iv > 0
                          and abs(call_iv - put_iv) <= 0.05)
            parity = 0 if comparable else 1
            candidates.append((drift, -sides, parity, i))
        return groups[strike][min(candidates)[-1]] if candidates else None

    merged_rows: list[dict] = []
    emitted: set[float] = set()
    for r in rows:
        s = to_float(r.get("strike"))
        if s is None:
            merged_rows.append(r)
            continue
        if s in emitted:
            continue
        emitted.add(s)
        group = groups[s]
        merged = dict(group[0])
        if len(group) > 1:
            for side in ("call", "put"):
                _merge_chain_leg(merged, group, side, pick(s, side))
        merged_rows.append(merged)
    return merged_rows


def _listed_code(row: dict, side: str) -> str | None:
    code = str(row.get(f'{side}_symbol') or '').strip().upper()
    return code if re.fullmatch(r'[A-Z0-9][A-Z0-9._-]*', code) else None


def _valid_quote_field(row: dict, side: str, field: str) -> bool:
    value = row.get(f'{side}_{field}')
    return nonnegative_count(value) is not None if field == 'vol' else (to_float(value) or 0) > 0


def _merge_chain_leg(merged: dict, group: list[dict], side: str, chosen: dict | None) -> None:
    """合并一个方向的行情，避免把不同挂牌代码的报价和成交量拼在一起。"""
    codes = {code for row in group if (code := _listed_code(row, side))}
    code = _listed_code(chosen, side) if chosen else None
    if len(codes) > 1:
        if not code or any(_listed_code(row, side) != code and _valid_quote_field(row, side, 'iv') for row in group):
            raise ValueError(f"行权价 {merged['strike']} 的 {side} 合约代码冲突，无法确认报价归属")
        group = [row for row in group if _listed_code(row, side) == code]
        merged.pop(f'{side}_vol', None)
    if codes:
        merged[f'{side}_symbol'] = code or next(iter(codes))
    if chosen is not None:
        merged[f'{side}_last'], merged[f'{side}_iv'], _ = _chain_side(chosen, side)
        if chosen.get('timestamp') != merged.get('timestamp'):
            merged[f'{side}_iv_time'] = chosen.get('timestamp')
    elif codes:
        lasts = [r.get(f'{side}_last') for r in group if _valid_quote_field(r, side, 'last')]
        if lasts:
            merged[f'{side}_last'] = lasts[0]
    volumes = [v for row in group if (v := nonnegative_count(row.get(f'{side}_vol'))) is not None]
    if volumes:
        merged[f'{side}_vol'] = max(volumes)


def _merge_chain_quote(row: dict, side: str, quote: dict) -> None:
    raw_iv = str(quote.get('implied_volatility') or '').strip()
    iv = to_float(raw_iv[:-1] if raw_iv.endswith('%') else raw_iv)
    if iv is not None and raw_iv.endswith('%'):
        iv /= 100
    filled = []
    for field, value in [('last', to_float(quote.get('last'))), ('iv', iv),
                         ('vol', nonnegative_count(quote.get('volume')))]:
        if value is None or value < 0 or (field == 'iv' and not value):
            continue
        if not _valid_quote_field(row, side, field):
            row[f'{side}_{field}'] = value
            filled.append(field)
    if filled:
        row[f'{side}_quote_fields'] = filled
        row[f'{side}_quote_time'] = quote.get('timestamp')


def _fill_chain_quotes(rows: list[dict], underlying: str, expiry: str) -> None:
    """只补链上有合约代码的缺项。按代码关联，避免批量返回乱序、缺行导致串腿。"""
    pending = {}
    for row in rows:
        for side in ('call', 'put'):
            code = _listed_code(row, side)
            if code and not all(_valid_quote_field(row, side, key) for key in ('last', 'vol', 'iv')):
                pending[code] = (row, side)
    codes = list(pending)
    for start in range(0, len(codes), 50):
        batch = codes[start:start + 50]
        try:
            data = run_cli('option', 'quote', *batch, allow_partial=True)
        except LongbridgeCliError as exc:
            if _looks_like_auth_error(str(exc)):
                raise
            # 补充请求失败时保留原链，避免继续请求已限频的服务。
            break
        for quote in normalize_records(data if isinstance(data, list) else []):
            code = str(quote.get('symbol') or '').upper()
            if code not in batch:
                continue
            row, side = pending[code]
            if (str(quote.get('underlying_symbol') or underlying).upper() != underlying.upper()
                    or (quote.get('expiry_date') or expiry) != expiry
                    or str(quote.get('direction') or side).lower() not in (side, side[0])
                    or ('strike_price' in quote and to_float(quote['strike_price']) != to_float(row.get('strike')))):
                continue
            _merge_chain_quote(row, side, quote)


def get_option_chain_rows(underlying: str, expiry: str) -> list[dict]:
    """返回某到期日的期权链(normalize 后,含 strike/call_iv/put_iv 等)。

    注意:不同到期日返回字段可能不同。部分链只提供行权价和合约代码，
    价格、IV、成交量需检查实际返回值。
    同一行权价若返回多行(实测存在,且行序不稳定),已在此合并为一行,
    见 _merge_chain_duplicates;调用方按行权价取值即可,无需自行去重。
    """
    data = run_cli("option", "chain", underlying, "--date", expiry)
    # All derived option calculations use the standard 100-share deliverable.
    # An adjusted contract needs its own root/deliverable; never synthesize it.
    rows = [r for r in normalize_records(data)
            if str(r.get("standard", True)).strip().lower() not in {"false", "0", "no"}]
    rows = _merge_chain_duplicates(rows)
    seen = set()
    for row in rows:
        for side in ('call', 'put'):
            code = _listed_code(row, side)
            if code in seen:
                raise ValueError(f'同一期权代码 {code} 对应多个行权价或方向')
            if code:
                seen.add(code)
    return rows


def get_option_chain(underlying: str, expiry: str, *, enrich: bool = True) -> list[dict]:
    """默认补齐带代码的标准合约。只需要档位和代码时可跳过补价。"""
    rows = get_option_chain_rows(underlying, expiry)
    if enrich:
        _fill_chain_quotes(rows, underlying, expiry)
    return rows


def get_option_volume_daily(underlying: str, count: int = 20) -> list[dict]:
    """返回每日 P/C 比率 + 成交量/持仓量时间序列(仅美股)。"""
    data = run_cli("option", "volume", "daily", underlying, "--count", str(count))
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("stats", []))


def nonnegative_count(value: Any) -> int | None:
    """张数或股数。保留真实零值，拒绝缺失、负数及非整数。"""
    number = to_float(value)
    return int(number) if number is not None and number >= 0 and number.is_integer() else None


def option_volume_weights(chain: list[dict]) -> list[tuple[float, int, int]]:
    """成交量代理要求每档标准合约两侧张数完整，零成交档仍是候选结算价。"""
    weights = []
    for row in chain:
        if row.get('standard') is False:
            continue
        strike = to_float(row.get('strike'))
        if strike is None or strike <= 0:
            continue
        calls = nonnegative_count(row.get('call_vol'))
        puts = nonnegative_count(row.get('put_vol'))
        if calls is None or puts is None:
            raise ValueError(f'行权价 {strike:g} 的 Call/Put 成交量不完整，无法按成交量加权')
        weights.append((strike, calls, puts))
    if not any(calls or puts for _, calls, puts in weights):
        raise ValueError('标准合约无有效成交量，无法按成交量加权')
    return weights


def get_option_volume_realtime(underlying: str) -> dict:
    """返回实时 Call/Put 成交量快照 {call_volume, put_volume, pc_ratio}。"""
    data = run_cli("option", "volume", underlying)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    c = nonnegative_count(data.get("c"))
    p = nonnegative_count(data.get("p"))
    pc = p / c if c and p is not None else None
    return {"call_volume": c, "put_volume": p, "pc_ratio": pc}


# ---------------------------------------------------------------------------
# OCC 期权代码构造(chain 不返回 symbol 时的 fallback)
# ---------------------------------------------------------------------------


def build_occ_code(
    ticker: str,
    expiry: str,
    strike: float,
    option_type: str,
) -> str:
    """构造 OCC 期权代码。

    格式: <TICKER><YYMMDD><C|P><STRIKE×1000, 8位整数,不足前补0>
    例: AAPL 2026-09-18 strike 200.0 Call → AAPL260918C00200000

    Args:
        ticker: 正股代码(不含市场后缀),如 AAPL / TSLA
        expiry: YYYY-MM-DD
        strike: 行权价
        option_type: 'CALL'/'PUT'/'C'/'P'
    """
    ot = option_type.strip().upper()
    if ot in ("CALL", "C"):
        cp = "C"
    elif ot in ("PUT", "P"):
        cp = "P"
    else:
        raise ValueError(f"option_type 必须是 CALL/PUT/C/P,收到 {option_type!r}")

    yy = expiry[2:4]
    mm = expiry[5:7]
    dd = expiry[8:10]
    strike_int = int(round(strike * 1000))
    return f"{ticker.upper()}{yy}{mm}{dd}{cp}{strike_int:08d}"


def parse_underlying(symbol: str) -> tuple[str, str]:
    """'AAPL.US' → ('AAPL', 'US')。无后缀时尝试推断。"""
    if "." in symbol:
        ticker, market = symbol.rsplit(".", 1)
        return ticker.upper(), market.upper()
    return symbol.upper(), "US"


# ---------------------------------------------------------------------------
# B 档计算工具(Black-Scholes / HV / ATM 定位)
# ---------------------------------------------------------------------------
# Longbridge 的 IV 字段是小数形式(0.214 = 21.4%),与 Futu 的百分比形式不同。
# 本模块统一用小数形式,输出时再转百分比。


def calc_hv(closes: list[float], annualize: int = 252) -> float | None:
    """计算历史波动率(年化)。

    HV = std(ln(close_i / close_{i-1})) × √annualize

    Args:
        closes: 收盘价序列(按时间正序,旧→新)
        annualize: 年化因子,美股 252

    Returns:
        年化 HV(小数形式,如 0.23 = 23%),数据不足返回 None
    """
    if len(closes) < 2:
        return None
    log_rets = []
    for i in range(1, len(closes)):
        prev, cur = closes[i - 1], closes[i]
        if prev and cur and prev > 0 and cur > 0:  # None/非正收盘价跳过(脏数据防线)
            log_rets.append(math.log(cur / prev))
    if len(log_rets) < 2:
        return None
    mean = sum(log_rets) / len(log_rets)
    var = sum((r - mean) ** 2 for r in log_rets) / (len(log_rets) - 1)
    return math.sqrt(var) * math.sqrt(annualize)


def find_atm_strike(chain: list[dict], underlying_price: float) -> float | None:
    """从 chain 中找最接近现价的行权价(ATM)。"""
    best = None
    best_diff = float("inf")
    for row in chain:
        s = to_float(row.get("strike"))
        if s is None:
            continue
        diff = abs(s - underlying_price)
        if diff < best_diff:
            best_diff = diff
            best = s
    return best


def _parse_utc(value: Any) -> datetime | None:
    """ISO 时间戳(如 2026-11-24T14:16:31Z)→ aware UTC;解析不了返回 None。"""
    try:
        moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError, AttributeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


# quote 里延长时段的三个块:盘前(04:00-09:30 ET)、盘后(16:00-20:00 ET)、夜盘(20:00-04:00 ET)
_EXTENDED_SESSIONS = (("pre_market", "盘前"), ("post_market", "盘后"), ("overnight", "夜盘"))
_ET_OPEN, _ET_CLOSE, _ET_HALF_DAY_CLOSE = dt_time(9, 30), dt_time(16, 0), dt_time(13, 0)
# 本机与行情端的时钟可能差几十秒: 略晚于"此刻"的延长时段报价照常接受
_CLOCK_SKEW = timedelta(minutes=5)


def _parse_quote_record(quote: dict, fallback_symbol: str = "") -> dict | None:
    """将单条 CLI quote 对象规范化为摘要结构。"""
    if not isinstance(quote, dict) or not quote:
        return None
    sym = str(fallback_symbol or quote.get("symbol") or "").strip()
    if not sym:
        return None
    extended = []
    for key, label in _EXTENDED_SESSIONS:
        block = quote.get(key)
        if not isinstance(block, dict):
            continue
        price = to_float(block.get("last"))
        moment = _parse_utc(block.get("timestamp"))
        if price is not None and price > 0 and moment is not None:
            extended.append({"source": key, "source_label": label, "price": price, "time": moment,
                             "prev_close": to_float(block.get("prev_close")),
                             "volume": to_float(block.get("volume"))})
    extended.sort(key=lambda item: item["time"])
    return {
        "symbol": sym,
        "market": sym.upper().rsplit(".", 1)[-1] if "." in sym else "US",
        "regular_price": to_float(quote.get("last")),
        "regular_prev_close": to_float(quote.get("prev_close")),
        "change_percentage": to_float(quote.get("change_percentage")),
        "volume": to_float(quote.get("volume")),
        "extended": extended,
    }


def get_underlying_quote(symbol: str) -> dict | None:
    """正股报价摘要(一次 quote 调用)。

    ⚠️ 实测(2026-11-24):常规时段之外 `last` 是上一个常规时段的收盘价,盘前/盘后/
    夜盘的最新价在 pre_market / post_market / overnight 三个块里(各带 UTC 时间戳)。
    只读 `last` 会把昨收当成"现价"。

    Returns:
        {symbol, market, regular_price, regular_prev_close,
         extended: [{source, source_label, price, time}]}   # extended 按时间升序,
        只含价格为正且时间戳可解析的时段;无数据返回 None
    """
    data = run_cli("quote", symbol)
    if is_empty(data) or not isinstance(data, list) or not data:
        return None
    quote = data[0] if isinstance(data[0], dict) else {}
    return _parse_quote_record(quote, fallback_symbol=symbol)


def get_batch_quotes(symbols: list[str], batch_size: int = 20) -> dict[str, dict]:
    """批量查询多只标的报价(单次 CLI 可传多个标的,对混入无效代码具备容错能力)。

    Returns:
        {SYMBOL_UPPER: quote_dict}
    """
    unique: list[str] = []
    seen: set[str] = set()
    for raw in symbols or []:
        s = str(raw or "").strip()
        if not s:
            continue
        key = s.upper()
        if key not in seen:
            seen.add(key)
            unique.append(s)
    if not unique:
        return {}
    ttl = get_cache_ttl()
    run_id = id(subprocess.run)
    req_by_upper = {s.upper(): s for s in unique}
    out: dict[str, dict] = {}
    for i in range(0, len(unique), batch_size):
        chunk = unique[i:i + batch_size]
        try:
            data = run_cli("quote", *chunk, allow_partial=len(chunk) > 1)
        except LongbridgeCliError as e:
            if "auth login" in str(e):
                raise
            # 整批均不可用时仅在单批外兜底跳过;单标的或首批即因鉴权外失败则返回已收集结果
            continue
        if is_empty(data) or not isinstance(data, list):
            continue
        exp = time.monotonic() + ttl if ttl > 0 else 0.0
        for row in data:
            rec = _parse_quote_record(row)
            if rec:
                up = rec["symbol"].upper()
                out[up] = rec
                if ttl > 0 and isinstance(row, dict):
                    req_sym = req_by_upper.get(up, rec["symbol"])
                    with _CACHE_LOCK:
                        for sym_k in {rec["symbol"], up, req_sym}:
                            _CLI_CACHE[(run_id, "json", ("quote", sym_k))] = (exp, [copy.deepcopy(row)])
    return out


def _us_close_time(d: date) -> dt_time:
    return _ET_HALF_DAY_CLOSE if us_early_close(d) else _ET_CLOSE


def _regular_session_state(market: str, now: datetime, extended: list[dict]) -> tuple[bool, datetime | None]:
    """→ (常规时段是否进行中, 最近一次常规收盘的时刻)。now 自动换算为市场当地时间。

    只有美股的 quote 带延长时段块,其他市场按常规时段处理(返回 (False, None))。
    排除规则节假日与半日市提前收盘,避免节假日误判盘中或把 last_close 推进到休市日。
    """
    if market != "US":
        return False, None
    now = market_now(market, now=now)
    today = now.date()
    today_close = _us_close_time(today)
    in_session = (now.weekday() < 5 and not us_market_holiday(today)
                  and _ET_OPEN <= now.time() < today_close)
    now_utc = now.astimezone(UTC)
    for item in extended:
        stamp = item["time"].astimezone(now.tzinfo)
        # 半日市 13:00 收盘后当天就会出现盘后报价 → 常规时段已结束
        if (item["source"] == "post_market" and stamp.date() == today
                and stamp.time() >= _ET_HALF_DAY_CLOSE and item["time"] <= now_utc + _CLOCK_SKEW):
            in_session = False
    d = today
    while True:
        close_t = _us_close_time(d)
        probe = datetime(d.year, d.month, d.day, 20, tzinfo=UTC)
        close = datetime(d.year, d.month, d.day, close_t.hour, close_t.minute,
                         tzinfo=_market_tz("US", probe))
        if close <= now and d.weekday() < 5 and not us_market_holiday(d):
            break
        d -= timedelta(days=1)
    return in_session, close


def latest_underlying_price(quote: dict | None, now: datetime | None = None) -> tuple[float | None, dict | None]:
    """从报价摘要取最新价 → (价格, 来源信息)。

    常规时段内就是 last;常规时段之外(盘后、夜盘、次日盘前),延长时段里确实晚于
    最近一次常规收盘的报价比 last 新,取其中时间最新的一笔。期权链的 IV 仍是上一
    常规时段的,但价内外、ATM、GEX@现价这些以现价为基准的量应当用最新价。
    """
    if not quote:
        return None, None
    regular = quote.get("regular_price")
    market = quote.get("market") or "US"
    current = market_now(market, now=now) if market in {"US", "HK", "CN", "SH", "SZ", "SG"} else (now or market_now("US"))
    extended = quote.get("extended") or []
    in_session, last_close = _regular_session_state(market, current, extended)
    chosen = None
    if not in_session and last_close is not None:
        now_utc = current.astimezone(UTC)
        for item in extended:
            if last_close < item["time"] <= now_utc + _CLOCK_SKEW:
                chosen = item
    if chosen is not None:
        return chosen["price"], {
            "price": chosen["price"], "source": chosen["source"],
            "source_label": chosen["source_label"], "time": chosen["time"],
            "regular_price": regular,
            "prev_close": chosen.get("prev_close"),
            "volume": chosen.get("volume"),
        }
    if regular is None:
        return None, None
    return regular, {"price": regular, "source": "regular", "source_label": "常规时段",
                     "time": None, "regular_price": regular}


_LAST_PRICE_INFO: dict[str, dict] = {}


def get_underlying_price(symbol: str, *, session: str = "latest") -> float | None:
    """获取正股价格。

    session="latest"(默认): 常规时段内为 last;盘后/夜盘/盘前若延长时段有更新的
      报价则用它(实测 2026-11-24 盘前: last=349.08 是昨收,pre_market.last=347.80)。
    session="regular": 只取常规时段的 last —— 需要让价格与期权链 IV、日 K 处在同一
      时点时用(IV 历史采样、按日 K 判定的入场规则),避免拿盘前价去配昨天的 IV。

    每次调用都会请求 CLI(不缓存价格)。价格来源用 get_underlying_price_info /
    price_source_note 取,它们只读不请求。
    """
    quote = get_underlying_quote(symbol)
    if quote is None:
        return None
    if session == "regular":
        price = quote.get("regular_price")
        info = ({"price": price, "source": "regular", "source_label": "常规时段",
                 "time": None, "regular_price": price} if price is not None else None)
    elif session == "latest":
        price, info = latest_underlying_price(quote)
    else:
        raise ValueError("session 必须为 latest 或 regular")
    if info is not None:
        _LAST_PRICE_INFO[symbol] = info
    return price


def get_underlying_price_info(symbol: str) -> dict | None:
    """最近一次 get_underlying_price 取到的价格来源(只读,不调用 CLI)。

    {price, source: regular/pre_market/post_market/overnight, source_label, time,
     regular_price};该标的还没取过价时返回 None。
    """
    info = _LAST_PRICE_INFO.get(symbol)
    return dict(info) if info else None


def regular_session_price(symbol: str, latest: float | None = None) -> float | None:
    """把 get_underlying_price 取到的价格换成常规时段的 last。

    用在价格必须与期权链 IV、日 K 处在同一时点的场合(IV 历史采样选 ATM、按日 K
    判定的入场规则):盘前/盘后/夜盘运行时 get_underlying_price 返回的是延长时段
    最新价,拿它去配上一个常规时段的 IV 或日 K 会错位。
    latest 传 get_underlying_price(symbol) 的返回值。常规时段内两者相同,不产生
    额外调用;延长时段时优先复用 _LAST_PRICE_INFO 已缓存的 regular_price,缺失时才再取一次。
    """
    info = _LAST_PRICE_INFO.get(symbol)
    if not info or info.get("source") == "regular":
        return latest
    reg = to_float(info.get("regular_price"))
    if reg is not None and reg > 0:
        return reg
    quote = get_underlying_quote(symbol)
    regular = quote.get("regular_price") if quote else None
    return regular if regular is not None else latest


def price_source_note(symbol: str, info: dict | None = None) -> str:
    """价格来源的可读后缀,直接拼在"现价"后面。

    延长时段的价: "(盘前价 美东 09:16,常规时段收盘 349.08)";
    常规时段的价: ""。
    """
    info = info if info is not None else get_underlying_price_info(symbol)
    if not info or info.get("source") == "regular":
        return ""
    moment = info.get("time")
    clock = ""
    if moment is not None:
        clock = " 美东 " + moment.astimezone(_market_tz("US", moment)).strftime("%H:%M")
    regular = info.get("regular_price")
    tail = f",常规时段收盘 {regular:g}" if regular else ""
    return f"({info.get('source_label') or info.get('source')}价{clock}{tail})"


def get_atm_iv(chain: list[dict], underlying_price: float, option_type: str = "CALL") -> float | None:
    """从 chain 提取 ATM 合约的 IV。

    option_type: 'CALL' 或 'PUT'。ATM 附近 call/put IV 应接近(put-call parity),
    默认用 CALL。
    """
    atm = find_atm_strike(chain, underlying_price)
    if atm is None:
        return None
    key = "call_iv" if option_type.upper() in ("CALL", "C") else "put_iv"
    for row in chain:
        s = to_float(row.get("strike"))
        if s is not None and abs(s - atm) < 0.001:
            return to_float(row.get(key))
    return None


# ---- Black-Scholes(当 option quote 拿不到 Greeks 时的 fallback) ----
# 标准正态分布的 PDF 与 CDF(不依赖 scipy)


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _norm_cdf(x: float) -> float:
    """标准正态 CDF,用 math.erf 精确实现(误差 0,非近似)。"""
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(S: float, K: float, T: float, r: float, sigma: float, cp: str = "C") -> float:
    """Black-Scholes 期权理论价。

    Args:
        S: 标的现价
        K: 行权价
        T: 剩余时间(年),到期日按 365 日折算
        r: 无风险利率(小数,如 0.045)
        sigma: 波动率(小数,如 0.23)
        cp: 'C' Call / 'P' Put
    """
    _validate_bs(S, K, T, r, sigma, cp)
    if T <= 0:
        return max(S - K, 0) if cp == "C" else max(K - S, 0)
    discounted_k = K * math.exp(-r * T)
    if sigma == 0 or S == 0 or K == 0:
        return max(S - discounted_k, 0) if cp == "C" else max(discounted_k - S, 0)
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if cp == "C":
        return S * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    return K * math.exp(-r * T) * _norm_cdf(-d2) - S * _norm_cdf(-d1)


def _validate_bs(S, K, T, r, sigma, cp):
    if any(to_float(v) is None for v in (S, K, T, r, sigma)):
        raise ValueError("BS parameters must be finite numbers")
    if S < 0 or K < 0 or sigma < 0 or cp not in ("C", "P"):
        raise ValueError("BS requires S/K/sigma >= 0 and cp=C/P")


def bs_greeks(S: float, K: float, T: float, r: float, sigma: float, cp: str = "C") -> dict:
    """计算 BS 全套 Greeks。

    Returns:
        {delta, gamma, theta, vega, rho}(theta/vega 已换算为常用单位:
        theta 为每日,vega 为每 1% 波动率变化)
    """
    _validate_bs(S, K, T, r, sigma, cp)
    if T <= 0:
        if S == K:
            raise ValueError("Greeks are undefined at the expiry payoff kink")
        call_delta = 1.0 if S > K else 0.0
        delta = call_delta if cp == "C" else call_delta - 1
        return {"delta": delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0, "rho": 0.0}
    if sigma == 0 or S == 0 or K == 0:
        discounted_k = K * math.exp(-r * T)
        if discounted_k == S:
            raise ValueError("Greeks are undefined at the deterministic payoff kink")
        call_delta = 1.0 if discounted_k < S else 0.0
        delta = call_delta if cp == "C" else call_delta - 1.0
        # Away from the deterministic kink gamma and vega tend to zero.
        return {"delta": delta, "gamma": 0.0, "vega": 0.0,
                "theta": -delta * r * discounted_k / 365,
                "rho": delta * T * discounted_k / 100}

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    pdf_d1 = _norm_pdf(d1)

    gamma = pdf_d1 / (S * sigma * math.sqrt(T))
    vega = S * pdf_d1 * math.sqrt(T) / 100  # 每 1% IV 变化

    if cp == "C":
        delta = _norm_cdf(d1)
        theta = (-(S * pdf_d1 * sigma) / (2 * math.sqrt(T))
                 - r * K * math.exp(-r * T) * _norm_cdf(d2)) / 365
        rho = K * T * math.exp(-r * T) * _norm_cdf(d2) / 100
    else:
        delta = _norm_cdf(d1) - 1
        theta = (-(S * pdf_d1 * sigma) / (2 * math.sqrt(T))
                 + r * K * math.exp(-r * T) * _norm_cdf(-d2)) / 365
        rho = -K * T * math.exp(-r * T) * _norm_cdf(-d2) / 100

    # rho 原始值表示"利率每变化 1.0(100%) 的价格变化",业界习惯转成"每 1%(0.01)"。
    # 上面公式已除以 100,得到的是每 1% 利率变化的价格变动(标准约定)。

    return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega, "rho": rho}


def _market_tz(symbol_or_market: str, instant: datetime):
    market = symbol_or_market.upper().rsplit(".", 1)[-1]
    if market in {"HK", "CN", "SH", "SZ", "SG"}:
        return timezone(timedelta(hours=8))
    if market != "US":
        raise ValueError(f"Unsupported market timezone: {market}")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")
    except (ImportError, KeyError):
        # US DST rules since 2007; transition instants are in UTC, not local.
        year = instant.year
        if year < 2007:
            raise ValueError("Historical US timezone requires an IANA timezone database") from None
        march = 1 + (6 - datetime(year, 3, 1).weekday()) % 7 + 7
        november = 1 + (6 - datetime(year, 11, 1).weekday()) % 7
        start = datetime(year, 3, march, 7, tzinfo=UTC)
        end = datetime(year, 11, november, 6, tzinfo=UTC)
        return timezone(timedelta(hours=-4 if start <= instant < end else -5))


def market_now(symbol_or_market: str = "US", now: datetime | None = None) -> datetime:
    """Market-local aware time; supplied naive datetimes mean market wall time."""
    if now is not None and now.tzinfo is None:
        probe = now.replace(tzinfo=UTC)
        return now.replace(tzinfo=_market_tz(symbol_or_market, probe))
    instant = (now or datetime.now(UTC)).astimezone(UTC)
    return instant.astimezone(_market_tz(symbol_or_market, instant))


def market_date(symbol_or_market: str = "US", now: datetime | None = None):
    return market_now(symbol_or_market, now=now).date()


def _us_easter(year: int) -> date:
    """Anonymous Gregorian algorithm for Easter Sunday."""
    a = year % 19
    b, c = divmod(year, 100)
    d_, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d_ - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month, day = divmod(h + weekday_offset - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _us_observed(year: int, month: int, day: int) -> date:
    d = date(year, month, day)
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def us_market_holiday(d: date) -> bool:
    """按 NYSE/Nasdaq 常规日历规则判定是否为美股全日休市日。

    覆盖: 元旦(含顺延周一;周六元旦不向前补休)、马丁路德金日(1998+)、总统日、
    耶稣受难日(Good Friday)、阵亡将士纪念日、六月节(2022+)、独立日、劳动节、
    感恩节、圣诞节。交易所临时哀悼/紧急休市仍以日历为准。
    """
    # NYSE 和 Nasdaq 确认 2025-01-09 为全国哀悼日，全日休市。
    if d == date(2025, 1, 9):
        return True
    y = d.year
    holidays: set[date] = set()
    # 元旦: 周六不往前挪到上年 12-31 (NYSE Rule 7.2)
    nyd = date(y, 1, 1)
    if nyd.weekday() == 6:
        holidays.add(date(y, 1, 2))
    elif nyd.weekday() < 5:
        holidays.add(nyd)
    if y >= 1998:
        jan1 = date(y, 1, 1)
        holidays.add(date(y, 1, 1 + (0 - jan1.weekday()) % 7 + 14))  # 1 月第 3 个周一 MLK
    feb1 = date(y, 2, 1)
    holidays.add(date(y, 2, 1 + (0 - feb1.weekday()) % 7 + 14))      # 2 月第 3 个周一 Presidents'
    holidays.add(_us_easter(y) - timedelta(days=2))                  # Good Friday
    may31 = date(y, 5, 31)
    holidays.add(may31 - timedelta(days=(may31.weekday() - 0) % 7))  # 5 月最后一个周一 Memorial
    if y >= 2022:
        holidays.add(_us_observed(y, 6, 19))                         # Juneteenth
    holidays.add(_us_observed(y, 7, 4))                              # Independence Day
    sep1 = date(y, 9, 1)
    holidays.add(date(y, 9, 1 + (0 - sep1.weekday()) % 7))           # 9 月第 1 个周一 Labor
    nov1 = date(y, 11, 1)
    holidays.add(date(y, 11, 22 + (3 - nov1.weekday()) % 7))         # 11 月第 4 个周四 Thanksgiving
    holidays.add(_us_observed(y, 12, 25))                            # Christmas
    return d in holidays


def us_trading_day(day: date) -> bool:
    return day.weekday() < 5 and not us_market_holiday(day)


def previous_us_session(day: date) -> date:
    day -= timedelta(days=1)
    while not us_trading_day(day):
        day -= timedelta(days=1)
    return day


def hv_close_run(bars: list[dict], symbol: str) -> tuple[list[float], date | None]:
    """从最近已收盘日向前取连续有效收盘价，不跨缺值、重复日或交易日断档。"""
    if not bars or not isinstance(bars[-1], dict):
        return [], None
    if kline_last_bar_in_progress(bars, symbol):
        bars = bars[:-1]
    closes: list[float] = []
    as_of = newer = None
    dated = any(isinstance(b, dict) and any(k in b for k in ('time', 'timestamp', 'date')) for b in bars)
    us = symbol.upper().split('.')[-1] == 'US'
    for bar in reversed(bars):
        if not isinstance(bar, dict):
            break
        price = to_float(bar.get('close'))
        if price is None or price <= 0:
            break
        if dated:
            day = bar_market_date(bar.get('time') or bar.get('timestamp') or bar.get('date'), symbol)
            if day is None or (us and not us_trading_day(day)):
                break
            if newer and (day >= newer or (us and day != previous_us_session(newer))):
                break
            as_of = as_of or day
            newer = day
        closes.append(price)
    return closes[::-1], as_of


def hv_window(bars: list[dict], symbol: str, window: int) -> dict:
    closes, day = hv_close_run(bars, symbol)
    n = min(window, max(0, len(closes) - 1))
    hv = calc_hv(closes[-window - 1:]) if n == window else None
    return {'historical_volatility': hv, 'hv_returns': n, 'hv_complete': hv is not None,
            'hv_as_of': day.isoformat() if day else None, 'hv_dates_verified': day is not None}


def us_early_close(d: date) -> bool:
    """按 NYSE/Cboe 规则推算美股是否 13:00 ET 提前收盘(半日市)。

    规则覆盖:感恩节次日(11 月第 4 个周四次日)、平安夜(12-24 周一至周四)、
    独立日前夕(07-03 周一至周四)。属于规则推算,交易所临时调整或例外以日历为准。
    """
    nov1 = date(d.year, 11, 1)
    thanksgiving = date(d.year, 11, 22 + (3 - nov1.weekday()) % 7)
    if d == thanksgiving + timedelta(days=1):
        return True
    if d.month == 12 and d.day == 24 and d.weekday() < 4:
        return True
    return d.month == 7 and d.day == 3 and d.weekday() < 4


def days_to_years(expiry: str, today: str | None = None, *, now: datetime | None = None) -> float:
    """ACT/365 to US equity-option close (16:00 ET, or 13:00 ET on rule-based early-close days).

    Explicit today retains date-only calculations. Rule-based early closes cover
    day-after-Thanksgiving and Mon-Thu Jul 3 / Dec 24; calendar exceptions and
    special settlement times require contract/session data and are not inferred here.
    """
    e = datetime.strptime(expiry, "%Y-%m-%d")
    if today is not None:
        return max((e - datetime.strptime(today, "%Y-%m-%d")).days, 0) / 365.0
    probe = e.replace(hour=20, tzinfo=UTC)
    close_hour = 13 if us_early_close(e.date()) else 16
    close = e.replace(hour=close_hour, tzinfo=_market_tz("US", probe))
    current = now if now is not None else market_now("US")
    if current.tzinfo is None:
        current = market_now("US", now=current)
    remaining = (close.astimezone(UTC) - current.astimezone(UTC)).total_seconds()
    return max(remaining, 0) / (365 * 86400)


def rank_tenor_expiries(expirations: list[str], calendar_days: float) -> list[str]:
    """按剩余自然日距 calendar_days 由近到远排列到期日(无法解析的排到最后)。"""
    candidates = [e for e in (expirations or []) if isinstance(e, str)]
    if not candidates:
        return []
    ranked: list[tuple[float, int, str]] = []
    bad: list[str] = []
    for idx, expiry in enumerate(candidates):
        try:
            ranked.append((abs(days_to_years(expiry) * 365 - calendar_days), idx, expiry))
        except ValueError:
            bad.append(expiry)
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in ranked] + bad


def nearest_tenor_expiry(expirations: list[str], calendar_days: float) -> str | None:
    """返回剩余自然日最接近 calendar_days 的到期日(期限对齐用)。

    IV 与 HV 只有在覆盖相近时间窗口时才可比:最近到期日可能只剩 1~2 天,
    拿它的 IV 去比 30 日 HV 会系统性误判贵贱。全部到期日都已到期时取第一个。
    """
    ranked = rank_tenor_expiries(expirations, calendar_days)
    return ranked[0] if ranked else None


# ===========================================================================
# 多维度增强模块公共封装(异动 / 资金流 / 日历 / 情绪)
# ===========================================================================
# 以下函数对应 Longbridge CLI 的扁平命令(非文档的 REST 路径)。
# 已实测返回结构,字段名以真实输出为准(详见 references/new-modules-map.md)。


# ---- 工具:counter_id → 标准 symbol ----

# Longbridge 的异动/排行用 counter_id 标的,如 "ST/US/DASH"、"ETF/US/SPCH"。
# 各市场后缀不同,这里统一转成 "CODE.MARKET" 形式。
_COUNTER_MARKET_MAP = {
    "US": "US", "HK": "HK", "SH": "SH", "SZ": "SZ",
    "SG": "SG", "CN": "CN", "JP": "JP", "UK": "UK",
    "DE": "DE", "AU": "AU",
}


def counter_id_to_symbol(counter_id: str) -> str | None:
    """'ST/US/DASH' → 'DASH.US'。无法识别返回 None。

    支持格式: <类型>/<市场>/<代码>,如 ST/US/AAPL、ETF/HK/02800、WARRANT/HK/12345。
    """
    if not counter_id or not isinstance(counter_id, str):
        return None
    parts = counter_id.split("/")
    if len(parts) < 3:
        return None
    market = parts[-2].upper()
    code = parts[-1]
    suffix = _COUNTER_MARKET_MAP.get(market)
    if not suffix:
        return None
    return f"{code}.{suffix}"


# ---- 模块①异动追踪 ----

def get_anomaly(market: str = "HK", symbol: str | None = None, count: int = 50) -> dict:
    """获取异动信号(大单买卖/封板/放量等)。

    Args:
        market: HK | US | CN | SG
        symbol: 过滤特定标的(可选,需完整 symbol 如 AAPL.US)
        count: 返回条数(≤100)

    Returns:
        {all_off: bool, changes: [{alert_name, alert_type, emotion, counter_id,
                                   name, change_values, alert_time, ...}]}
        emotion: 1=利多, 2=利空
    """
    args = ["anomaly", "--market", market, "--count", str(count)]
    if symbol:
        args += ["--symbol", symbol]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return {"all_off": True, "changes": []}
    return {
        "all_off": bool(data.get("all_off", False)),
        "changes": normalize_records(data.get("changes", [])),
    }


def get_top_movers(market: str | None = None, sort: str = "hot", count: int = 20) -> dict:
    """获取涨跌异动榜(含关联新闻)。

    Args:
        market: HK | US | CN | SG(传 None 表示全部市场)
        sort: hot | time | change
        count: 返回条数

    Returns:
        {events: [{alert_reason, alert_type, counter_id, post:{新闻对象}, ...}],
         next_params: dict/None, updated_at: str}
    """
    args = ["top-movers", "--sort", sort, "--count", str(count)]
    if market:
        args += ["--market", market]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return {"events": [], "next_params": None, "updated_at": None}
    return {
        "events": normalize_records(data.get("events", [])),
        "next_params": data.get("next_params"),
        "updated_at": data.get("updated_at"),
    }


# ---- 模块③主力资金流 ----

def _capital_settings() -> tuple[float, bool, str]:
    """No undocumented scale or cumulative convention is inferred."""
    raw_scale = os.getenv("LBR_CAPITAL_SCALE")
    scale = to_float(raw_scale) if raw_scale is not None else 1.0
    if scale is None or scale <= 0:
        raise ValueError("LBR_CAPITAL_SCALE must be a finite positive multiplier")
    mode = os.getenv("LBR_CAPITAL_FLOW_MODE", "unknown").lower()
    if mode not in {"unknown", "cumulative", "incremental"}:
        raise ValueError("LBR_CAPITAL_FLOW_MODE must be cumulative/incremental/unknown")
    return scale, raw_scale is not None, mode


def get_capital_flow_snapshot(symbol: str) -> dict:
    """获取日内大/中/小单资金分布快照。

    Unit convention is unverified across CLI versions. Values remain in source
    units unless LBR_CAPITAL_SCALE explicitly configures local-currency scaling.

    Returns:
        {symbol, timestamp, capital_in:{large,medium,small},
         capital_out:{large,medium,small},
         net:{large,medium,small,total}, unit_note}(净额=流入-流出)
    """
    data = run_cli("capital", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    cap_in = data.get("capital_in", {}) or {}
    cap_out = data.get("capital_out", {}) or {}
    scale, configured, _ = _capital_settings()
    def _conv(d: dict) -> dict:
        return {k: value * scale if (value := to_float(d.get(k))) is not None else None
                for k in ("large", "medium", "small")}
    cap_in_c, cap_out_c = _conv(cap_in), _conv(cap_out)
    net = {k: cap_in_c[k] - cap_out_c[k]
           if cap_in_c[k] is not None and cap_out_c[k] is not None else None
           for k in ("large", "medium", "small")}
    amounts = [v for v in net.values() if v is not None]
    net["total"] = sum(amounts) if len(amounts) == len(net) else None
    return {
        "symbol": data.get("symbol", symbol),
        "timestamp": data.get("timestamp"),
        "capital_in": cap_in_c,
        "capital_out": cap_out_c,
        "net": net,
        "amount_unit": "local_currency" if configured else "source_unit",
        "unit_verified": configured,
        "unit_source": "operator_config" if configured else "unverified",
        "scale": scale,
        "unit_note": (f"按用户配置 ×{scale:g} 换算当地货币;请自行核实CLI口径"
                      if configured else "原始数据单位未核实;保留来源数值,不宣称当地货币金额"),
    }


def _capital_observation_time(row: dict) -> tuple[str, float] | None:
    """Comparable time coordinates; never mix date-less clocks with timestamps."""
    raw = row.get("time") or row.get("timestamp")
    if raw is None:
        return None
    value = to_float(raw)
    if value is not None:
        return ("instant", value / 1000 if abs(value) >= 1e11 else value)
    value = str(raw).strip()
    try:
        if len(value) in (5, 8) and value[2:3] == ":":
            moment = datetime.strptime(value, "%H:%M" if len(value) == 5 else "%H:%M:%S")
            return ("clock", moment.hour * 3600 + moment.minute * 60 + moment.second)
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is not None:
            return ("instant", moment.timestamp())
        return ("local", moment.replace(tzinfo=UTC).timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def get_capital_flow_series(symbol: str) -> list[dict]:
    """获取日内分钟级资金净流入时序。

    Cumulative vs incremental semantics conflict across documented/observed
    versions. Derivatives require explicit LBR_CAPITAL_FLOW_MODE. Unit scaling
    requires LBR_CAPITAL_SCALE; unknown conventions remain marked unknown.

    Returns:
        inflow preserves the configured source semantics. Cumulative differences
        are minute_delta only for consecutive observations exactly 60 seconds
        apart; longer valid intervals are exposed separately as interval_delta.
    """
    data = run_cli("capital", symbol, "--flow")
    if is_empty(data) or not isinstance(data, list):
        return []
    rows = normalize_records(data)
    scale, configured, mode = _capital_settings()
    rows.sort(key=lambda r: _capital_observation_time(r) or ("unknown", 0))
    prev = None
    prev_time = None
    observed_sum = 0.0
    complete = True
    for r in rows:
        v = to_float(r.get("inflow"))
        cur = v * scale if v is not None else None
        r["inflow"] = cur
        r["flow_mode"] = mode
        r["amount_unit"] = "local_currency" if configured else "source_unit"
        r["unit_verified"] = configured
        cur_time = _capital_observation_time(r)
        seconds = (cur_time[1] - prev_time[1]
                   if cur_time is not None and prev_time is not None
                   and cur_time[0] == prev_time[0] else None)
        interval = (cur - prev if mode == "cumulative"
                    and cur is not None and prev is not None
                    and seconds is not None and seconds > 0 else None)
        r["interval_seconds"] = seconds if interval is not None else None
        r["interval_delta"] = interval
        r["minute_delta"] = (interval if mode == "cumulative" and seconds == 60
                             else cur if mode == "incremental" else None)
        r["cumulative_inflow"] = cur if mode == "cumulative" else None
        r["unit_note"] = "用户配置换算" if configured else "来源单位未核实"
        if cur is None:
            complete = False
        elif complete:
            observed_sum += cur
        r["observed_sum"] = observed_sum if mode == "incremental" and complete else None
        prev = cur
        prev_time = cur_time
    return rows


def get_broker_holding_top(symbol: str, period: str = "rct_1") -> dict:
    """港股经纪商 top10 买/卖(⚠️仅港股)。

    Args:
        symbol: 如 700.HK
        period: rct_1 | rct_5 | rct_20 | rct_60(近1/5/20/60日)

    Returns:
        {buy:[{name, parti_number, chg, strong}], sell:[...], updated_at}
    """
    data = run_cli("broker-holding", symbol, "--period", period)
    if is_empty(data) or not isinstance(data, dict):
        return {"buy": [], "sell": [], "updated_at": None}
    return {
        "buy": normalize_records(data.get("buy", [])),
        "sell": normalize_records(data.get("sell", [])),
        "updated_at": data.get("updated_at"),
    }


def get_broker_holding_detail(symbol: str) -> dict:
    """港股经纪商全量持仓明细(含 1/5/20/60 日变动)。

    Returns:
        {list:[{name, parti_number, strong, ratio:{value,chg_1,...}, shares:{...}}],
         updated_at}
    """
    data = run_cli("broker-holding", "detail", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {"list": [], "updated_at": None}
    return {
        "list": normalize_records(data.get("list", [])),
        "updated_at": data.get("updated_at"),
    }


def get_short_trades(symbol: str, count: int = 20) -> dict:
    """每日沽空成交量比率时序。

    美股字段: nus_amount/ny_amount/total_amount/rate/close
    港股字段: amount/balance/total_amount/rate/close

    Returns:
        {symbol, sources, data:[{...}], market: 'US'|'HK'(自动推断)}
    """
    data = run_cli("short-trades", symbol, "--count", str(count))
    if is_empty(data) or not isinstance(data, dict):
        return {"symbol": symbol, "data": [], "sources": None, "market": None}
    rows = normalize_records(data.get("data", []))
    market = "US" if rows and "nus_amount" in rows[0] else ("HK" if rows else None)
    return {"symbol": data.get("symbol", symbol), "sources": data.get("sources"),
            "data": rows, "market": market}


def get_short_positions(symbol: str, count: int = 20) -> dict:
    """沽空持仓(未平仓量)时序。

    美股字段(双周FINRA): current_shares_short/rate/days_to_cover/close
        ⚠️文档说 short_interest,实际字段名是 current_shares_short
    港股字段(日频HKEX): amount/balance/cost/rate/close

    Returns:
        {symbol, sources, data:[{...}], market, update_timestamp}
    """
    data = run_cli("short-positions", symbol, "--count", str(count))
    if is_empty(data) or not isinstance(data, dict):
        return {"symbol": symbol, "data": [], "sources": None,
                "market": None, "update_timestamp": None}
    rows = normalize_records(data.get("data", []))
    market = "US" if rows and "current_shares_short" in rows[0] else ("HK" if rows else None)
    return {"symbol": data.get("symbol", symbol), "sources": data.get("sources"),
            "data": rows, "market": market,
            "update_timestamp": data.get("update_timestamp")}


# ---- 模块④事件日历 ----

def get_finance_calendar(
    category: str = "report",
    market: str | None = None,
    symbol: str | list[str] | None = None,
    filter: str | None = None,
    start: str | None = None,
    end: str | None = None,
    count: int = 100,
    star: int | list[int] | None = None,
) -> list[dict]:
    """获取事件日历(财报/分红/分拆/IPO/宏观)。

    Args:
        category: report | dividend | split | ipo | macrodata | closed
        market: HK|US|CN|SG|JP|UK|DE|AU(传 None 表示全部)
        symbol: 单个或列表(最多 10 个,传 symbol 会过滤到这些标的)
        filter: 'watchlist' 或 'positions'(与 symbol 互斥,过滤到自选/持仓)
        start/end: YYYY-MM-DD
        count: 返回条数
        star: 宏观日历重要性过滤(1/2/3 或列表,传 None 不过滤)

    Returns:
        [{date, count, infos:[{counter_id, counter_name, date, date_type,
           content, data_kv:[{type,value,value_raw}], ext:{...}}]}]
    """
    args = ["finance-calendar", category]
    if market:
        args += ["--market", market]
    if isinstance(symbol, str):
        args += ["--symbol", symbol]
    elif isinstance(symbol, list):
        for s in symbol[:10]:
            args += ["--symbol", s]
    if filter:
        args += ["--filter", filter]
    if start:
        args += ["--start", start]
    if end:
        args += ["--end", end]
    if isinstance(star, int) and not isinstance(star, bool):
        args += ["--star", str(star)]
    elif isinstance(star, (list, tuple, set)):
        for s in star:
            args += ["--star", str(s)]
    args += ["--count", str(count)]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return []
    buckets = data.get("list", []) or []
    out = []
    for b in buckets:
        if not isinstance(b, dict):
            continue
        out.append({
            "date": b.get("date"),
            "count": b.get("count", 0),
            "infos": normalize_records(b.get("infos", [])),
        })
    return out


# ---- 模块⑤市场情绪 ----

def market_temp_label(temp: Any) -> str:
    """统一市场温度档位标签(0-100): >=70 偏热, >=50 偏暖, >=30 偏凉, <30 偏冷;无效返回空串。"""
    t = to_float(temp)
    if t is None:
        return ""
    if t >= 70:
        return "🔥 偏热(贪婪)"
    if t >= 50:
        return "🌡️ 偏暖"
    if t >= 30:
        return "❄️ 偏凉"
    return "🥶 偏冷(恐惧)"


def get_market_temp(market: str = "HK", history: bool = False,
                    start: str | None = None, end: str | None = None) -> dict | list[dict]:
    """市场温度指数(0-100,越高越乐观)。

    Args:
        market: HK | US | CN | SG
        history: True 返回时序(需配合 start/end),False 返回当前快照
        start/end: YYYY-MM-DD(仅 history 模式)

    Returns:
        快照模式: {market, temperature, description, valuation, sentiment}
        时序模式: [{date, temperature, valuation, sentiment, description}, ...]
    """
    args = ["market-temp", market]
    if history:
        args += ["--history"]
        if start:
            args += ["--start", start]
        if end:
            args += ["--end", end]
    data = run_cli(*args)
    if is_empty(data):
        return {} if not history else []

    # CLI 返回 [{field, value}, ...] 键值对形式,展平成 dict
    def _flatten(rows):
        out = {}
        for r in rows:
            if isinstance(r, dict) and "field" in r:
                out[str(r["field"]).lower()] = r.get("value")
        return out

    if history and isinstance(data, list):
        # 时序:每条记录是一组 field/value,带 date
        result = []
        for row in data:
            flat = _flatten(row) if isinstance(row, list) else (
                row if isinstance(row, dict) else {})
            result.append(flat)
        return result
    # 快照
    if isinstance(data, list):
        flat = _flatten(data)
        return {
            "market": flat.get("market", market),
            "temperature": to_float(flat.get("temperature")),
            "description": flat.get("description"),
            "valuation": to_float(flat.get("valuation")),
            "sentiment": to_float(flat.get("sentiment")),
        }
    return data


def get_heat_rank_keys(market: str = "US") -> list[dict]:
    """列出所有可用的热度榜 tab(先列 key 再拉具体榜)。

    Returns:
        [{key, market, name}, ...] 如 {key:'hot_all-us', market:'US', name:'总热度'}
    """
    data = run_cli("rank", "--market", market)
    if is_empty(data) or not isinstance(data, list):
        return []
    return normalize_records(data)


def get_heat_rank(key: str, count: int = 20) -> dict:
    """拉具体热度榜。

    Args:
        key: 来自 get_heat_rank_keys 的 key,如 'hot_all-us'
        count: 返回条数

    Returns:
        {bmp, updated_at, lists:[{symbol, name, last_done, chg, inflow, balance,
           volume_rate, five_day_chg, ...}]}(lists 是完整 quote+heat 对象)
    """
    data = run_cli("rank", "--key", key, "--count", str(count))
    if is_empty(data) or not isinstance(data, dict):
        return {"bmp": None, "updated_at": None, "lists": []}
    return {
        "bmp": data.get("bmp"),
        "updated_at": data.get("updated_at"),
        "lists": normalize_records(data.get("lists", [])),
    }


# ===========================================================================
# 增强模块公共封装(技术面 / 基本面 / 日内微观 / 期权补充)
# ===========================================================================
# 以下对应 Longbridge CLI 的扁平命令,字段结构均实测验证(2026-08,CLI 0.26.0)。


# ---- 日内微观(intraday / depth / trades) ----

def get_intraday(symbol: str, date: str | None = None, session: str = "intraday") -> list[dict]:
    """分钟线(自带 VWAP)。

    Returns:
        [{time, price, avg_price(即 VWAP), volume, turnover}, ...](按时间升序)
    """
    args = ["intraday", symbol, "--session", session]
    if date:
        args += ["--date", date]  # YYYYMMDD
    data = run_cli(*args)
    if isinstance(data, dict):
        data = data.get('timeshares')
    return normalize_records(data) if isinstance(data, list) else []


def get_history_bars(symbol: str, day: date, period: str, session: str = 'intraday') -> list[dict]:
    """仅接受请求交易日对应的未复权 K 线。"""
    target = day.isoformat()
    data = run_cli('kline', 'history', symbol, '--period', period, '--start', target,
                   '--end', target, '--session', session, '--adjust', 'none')
    return [bar for bar in normalize_records(data) if bar_market_date(
        bar.get('time') or bar.get('timestamp') or bar.get('date'), symbol) == day]


def get_depth(symbol: str) -> dict:
    """L2 盘口买卖梯子。asks 按价格降序(卖一在前),bids 按价格降序(买一在前)。"""
    data = run_cli("depth", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {"asks": [], "bids": []}
    return {
        "asks": normalize_records(data.get("asks", [])),
        "bids": normalize_records(data.get("bids", [])),
    }


def get_trades(symbol: str, count: int = 200) -> list[dict]:
    """最近逐笔成交(按时间倒序,最新在前)。

    direction: 'Up'/'Down' 是相对前笔成交价的方向，不能证明真实成交发起方。
    """
    data = run_cli("trades", symbol, "--count", str(min(count, 1000)))
    if is_empty(data) or not isinstance(data, list):
        return []
    return normalize_records(data)


# ---- 基本面(valuation / rating / forecast / financial-report / dividend) ----

def get_valuation(symbol: str) -> dict:
    """估值分析:当前估值 + 5 年历史序列 + 行业同行对比。

    Returns:
        {overview: {metrics: {pe: {desc, circle...}, ...}},
         history: {metrics: {pe: {list: [{timestamp, value}], median, high, low}}},
         peers: {pe: {industry_median, list: [{counter_id, name, value}]}}}
        实测美股常见只有 pe;部分标的有 pb/ps 等,按实际返回的 metric 处理。
    """
    data = run_cli("valuation", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return data


def get_institution_rating(symbol: str) -> dict:
    """机构/分析师评级。

    Returns:
        {analyst: {evaluate: {buy, over, hold, under, sell, no_opinion, total},
                   target: {highest_price, lowest_price, prev_close},
                   industry_name, industry_rank, industry_total},
         instratings: {...评级变动}}
    """
    data = run_cli("institution-rating", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return data


def get_forecast_eps(symbol: str) -> list[dict]:
    """EPS 预测(分析师共识,按报告期)。

    Returns:
        [{forecast_eps_mean, forecast_eps_highest, forecast_eps_lowest,
          forecast_eps_median, forecast_start_date, forecast_end_date,
          institution_up, institution_down, institution_total}]
    """
    data = run_cli("forecast-eps", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("items", []))


def get_financial_report(symbol: str) -> dict:
    """三大报表关键指标(利润 IS / 资产负债 BS / 现金流 CF),含行业排名。

    Returns:
        {list: {IS: {indicators: [{accounts: [{name, ranking_code, ratio,
           values: [{period, year, value, yoy}]}]}]}, BS: ..., CF: ...}}
    """
    data = run_cli("financial-report", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return data


def get_dividend_history(symbol: str) -> list[dict]:
    """分红历史(按除息日倒序)。

    Returns:
        [{symbol, ex_date('2026.08.10'), record_date, payment_date,
          desc('每股派息 0.27 USD'), amount, currency}](amount/currency 由 desc 解析)
    """
    data = run_cli("dividend", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    rows = normalize_records(data.get("list", []))
    import re as _re
    for r in rows:
        if to_float(r.get("amount")) is not None and r.get("currency"):
            continue
        desc = str(r.get("desc", ""))
        number = r"(\d+(?:,\d{3})*(?:\.\d+)?)"
        currency = r"(USD|HKD|CNY|RMB|SGD|JPY|EUR|GBP|AUD|CAD)"
        m = _re.search(number + r"\s*" + currency + r"\b", desc, _re.I)
        if m:
            r["amount"], r["currency"] = to_float(m.group(1).replace(",", "")), m.group(2).upper()
        else:
            m = _re.search(r"\b" + currency + r"\s*" + number, desc, _re.I)
            if m:
                r["amount"], r["currency"] = to_float(m.group(2).replace(",", "")), m.group(1).upper()
    return rows


# ---- K 线辅助 ----

def get_kline_adjusted(symbol: str, count: int = 260, period: str = "day") -> list[dict]:
    """前复权 K 线(--adjust forward),技术指标计算专用,避免除权跳空污染均线。"""
    data = run_cli("kline", symbol, "--period", period, "--count", str(count),
                   "--adjust", "forward")
    return normalize_records(data)


def bar_market_date(value: Any, symbol: str = "US") -> date | None:
    """K 线时间戳 → 该市场当地的交易日期;解析不了返回 None。

    支持 YYYYMMDD、ISO 字符串(如 2026-11-24T05:00:00Z,按市场时区取日期)、
    Unix 秒或毫秒。
    """
    raw = str(value).strip()
    if re.fullmatch(r"\d{8}", raw):
        try:
            return datetime.strptime(raw, "%Y%m%d").date()
        except ValueError:
            return None
    if re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}(?:$|[T ])", raw):
        try:
            moment = datetime.fromisoformat(raw.replace("/", "-").replace("Z", "+00:00"))
            return market_date(symbol, moment) if moment.tzinfo else moment.date()
        except ValueError:
            return None
    try:
        ts = float(raw)
        if not math.isfinite(ts):
            return None
        if abs(ts) >= 1e11:
            ts /= 1000
        if abs(ts) < 1e8:
            return None
        return market_date(symbol, datetime.fromtimestamp(ts, UTC))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# 各市场常规时段的收盘时刻(当地时间)。未列出的市场不做「未收盘」判断。
_SESSION_CLOSE = {"US": dt_time(16, 0), "HK": dt_time(16, 0), "SH": dt_time(15, 0),
                  "SZ": dt_time(15, 0), "CN": dt_time(15, 0), "SG": dt_time(17, 0)}


def is_bar_in_progress(value: Any, symbol: str = "US", now: datetime | None = None) -> bool:
    """这根日 K 是否为当日尚未收盘的 bar。

    ⚠️ 实测(2026-11-24):美股常规时段内 `kline --period day` 会带上当日未完成的 bar
    (09:31 ET 时成交量 214 万,约为全天的 4.5%)。它的价格是盘中实时值,成交量却
    只是半天——拿去算量比会一律判成「缩量」。收盘后(含盘后、夜盘、次日盘前)
    该 bar 已完整或不出现,本函数返回 False。
    美股按规则推算的半日市(us_early_close)以 13:00 ET 判定收盘。
    """
    day = bar_market_date(value, symbol)
    if day is None:
        return False
    market = symbol.upper().rsplit(".", 1)[-1] if "." in symbol else symbol.upper()
    close_at = _SESSION_CLOSE.get(market)
    if close_at is None:
        return False
    if market == "US" and us_early_close(day):
        close_at = dt_time(13, 0)
    current = now if now is not None else market_now(market)
    if current.tzinfo is None:
        current = market_now(market, now=current)
    if current.date() != day:
        return False
    return current < current.replace(hour=close_at.hour, minute=close_at.minute,
                                     second=0, microsecond=0)


def kline_last_bar_in_progress(bars: list[dict] | None, symbol: str = "US",
                               now: datetime | None = None) -> bool:
    """K 线序列的最后一根是否为当日未收盘的 bar(空序列返回 False)。"""
    if not bars:
        return False
    last = bars[-1]
    stamp = last.get("time") or last.get("timestamp") or last.get("date")
    return is_bar_in_progress(stamp, symbol, now)


# ---- 期权合约级指标(calc-index:真实 OI + 服务端原生 Greeks) ----
# 实测(2026-08,CLI 0.26.0):calc-index 支持按单个期权合约查询 oi/iv/delta/gamma/
# theta/vega/rho/strike/exp/last_done,支持一次传多个合约(不存在的静默跳过)。
# 这是 chain 之外唯一的按行权价 OI 数据源,Wall/GEX/MaxPain/P-C OI 比率据此升级为真 OI 口径。
# 旧版 CLI 曾返回接近零的固定 theta。保留原始值，由 get_option_quote 判别并标记来源。


def build_lbr_option_symbol(ticker: str, expiry: str, strike: float, option_type: str,
                            *, row: dict | None = None) -> str:
    """优先取链上的代码，缺失时构造 Longbridge calc-index 使用的期权代码。

    ⚠️ 与 OCC 标准不同:行权价×1000 后不补零。
    例: MSFT 2026-08-21 485.0 Call → MSFT260821C485000.US(OCC 则是 MSFT260821C00485000)
    """
    ot = option_type.strip().upper()
    cp = "C" if ot in ("CALL", "C") else ("P" if ot in ("PUT", "P") else None)
    if cp is None:
        raise ValueError(f"option_type 必须是 CALL/PUT/C/P,收到 {option_type!r}")
    if row:
        code = _listed_code(row, 'call' if cp == 'C' else 'put')
        if code:
            return code
    return f"{ticker.upper()}{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}{cp}{int(round(strike * 1000))}.US"


def get_option_contract_metrics(
    contracts: list[str],
    fields: str = "oi,iv,delta,gamma,theta,vega,rho,strike,exp,last_done",
    batch_size: int = 10,
    use_cache: bool = True,
) -> dict[str, dict]:
    """批量查询期权合约的 OI / 原生 Greeks / IV。

    Args:
        contracts: build_lbr_option_symbol 构造的合约代码列表
        batch_size: 每次 calc-index 调用携带的合约数(实测多合约单调用可行)
        use_cache: 复用相同合约批次、相同字段的 CLI 缓存，受 LBR_CACHE_TTL 控制。

    Returns:
        {合约代码: {oi:int, iv:小数, delta, gamma, theta, vega, rho, strike, exp, last_done}}
        无数据的合约不在返回 dict 中。iv 已从 "22.40%" 归一化为 0.224。
        theta 按服务端原值透传，补算逻辑见 get_option_quote。
    """
    out: dict[str, dict] = {}
    todo = list(dict.fromkeys(contracts))
    for i in range(0, len(todo), batch_size):
        chunk = todo[i:i + batch_size]
        data = run_cli("calc-index", *chunk, "--fields", fields,
                       allow_partial=len(chunk) > 1, use_cache=use_cache)
        rows = data if isinstance(data, list) else []
        for r in normalize_records(rows):
            sym = r.get("symbol")
            if not sym:
                continue
            iv = r.get("iv")
            if isinstance(iv, str):
                is_pct = iv.endswith("%")
                f = to_float(iv[:-1] if is_pct else iv)
                if f is not None:
                    r["iv"] = f / 100 if is_pct else f
            out[sym] = r
    return out


def get_chain_oi(underlying: str, expiry: str, near_atm_pct: float | None = None,
                 max_strikes: int | None = None) -> dict:
    """默认覆盖全部标准合约。局部分析可显式限制范围及档数。

    仅在所选合约全部返回有效 OI 且有持仓时启用 OI 加权。
    缺失的单侧值和该侧合计保留为空，避免给出不完整的持仓比。
    """
    if near_atm_pct is not None and (not math.isfinite(near_atm_pct) or near_atm_pct <= 0):
        raise ValueError("range 必须为有限正数")
    if max_strikes is not None and max_strikes <= 0:
        raise ValueError("max-strikes 必须为正整数")
    chain = get_option_chain(underlying, expiry, enrich=False)
    ticker, _ = parse_underlying(underlying)
    strikes = sorted({s for r in chain if r.get("standard") is not False
                      and (s := to_float(r.get("strike"))) is not None and s > 0})
    total_strikes = len(strikes)
    price = None
    if near_atm_pct is not None or max_strikes is not None:
        price = get_underlying_price(underlying)
        if not price or price <= 0:
            raise ValueError("局部 OI 分析需要有效现价")
        if near_atm_pct is not None:
            strikes = [s for s in strikes if abs(s - price) / price <= near_atm_pct]
    in_range_strikes = len(strikes)
    if max_strikes is not None and price and len(strikes) > max_strikes:
        strikes = sorted(sorted(strikes, key=lambda s: abs(s - price))[:max_strikes])

    by_strike = {to_float(row.get('strike')): row for row in chain}
    codes = {(s, side): build_lbr_option_symbol(ticker, expiry, s, side, row=by_strike.get(s))
             for s in strikes for side in ('CALL', 'PUT')}
    metrics = get_option_contract_metrics(list(codes.values()), fields='oi,iv,delta,gamma')

    strike_map: dict[float, dict] = {}
    calls, puts = [], []
    for s in strikes:
        cm = metrics.get(codes[s, 'CALL'], {})
        pm = metrics.get(codes[s, 'PUT'], {})
        c_oi = nonnegative_count(cm.get("oi"))
        p_oi = nonnegative_count(pm.get("oi"))
        strike_map[s] = {
            "call_oi": c_oi, "put_oi": p_oi,
            "call_iv": to_float(cm.get("iv")), "put_iv": to_float(pm.get("iv")),
            "call_gamma": to_float(cm.get("gamma")), "put_gamma": to_float(pm.get("gamma")),
            "call_delta": to_float(cm.get("delta")), "put_delta": to_float(pm.get("delta")),
        }
        if c_oi is not None:
            calls.append(c_oi)
        if p_oi is not None:
            puts.append(p_oi)
    valid = len(calls) + len(puts)
    total_c = sum(calls) if calls and len(calls) == len(strikes) else None
    total_p = sum(puts) if puts and len(puts) == len(strikes) else None
    return {
        "oi_mode": total_c is not None and total_p is not None and total_c + total_p > 0,
        "strikes": strike_map,
        "total_call_oi": total_c,
        "total_put_oi": total_p,
        "pc_oi_ratio": round(total_p / total_c, 3) if total_c and total_p is not None else None,
        "strikes_queried": len(strikes),
        "strikes_in_range": in_range_strikes,
        "strikes_total": total_strikes,
        "truncated": total_strikes > len(strikes),
        "strike_range": [strikes[0], strikes[-1]] if strikes else None,
        "oi_contracts_valid": valid,
        "oi_contracts_missing": len(codes) - valid,
        "oi_coverage_pct": round(50 * valid / total_strikes, 2) if total_strikes else None,
    }


# ===========================================================================
# v0.4.0 新增封装(warrant / screener / brokers / ipo / macrodata / quant /
# compare / 行业 / 公司 / 内部人与机构 / 成分股 / trade-stats / ah-premium)
# ===========================================================================
# 字段结构均实测验证(2026-08-21,CLI 0.26.0),详见 references/new-modules-map.md。


# ---- 模块①补充:港股涡轮(warrant,仅 HK) ----

def get_warrant_list(underlying: str) -> list[dict]:
    """列出正股的全部涡轮/权证(⚠️仅港股)。

    Returns:
        [{symbol('61304.HK'), name('UB#TENCTRP2808D'), type, expiry('2028-08-02'),
          last, leverage_ratio}]
        ⚠️ 实测坑:list 的 type 字段不可信(700.HK 返回 712 条里 61304 标 Call,
        quote 却返回 Bear)。真实方向以 warrant quote 的 type 为准。
    """
    data = run_cli("warrant", underlying)
    return normalize_records(data) if isinstance(data, list) else []


def get_warrant_quote(symbols: str | list[str]) -> list[dict]:
    """涡轮合约实时报价(支持一次多个)。

    Returns:
        [{symbol, type, expiry, last, prev_close, implied_vol(小数,实测常见 0.000=无数据)}]
        ⚠️ type 词汇混用:'Call'/'Bull'=认购,'Bear'/'Put'=认沽(同一命令两种都见过)。
    """
    if isinstance(symbols, str):
        symbols = [symbols]
    data = run_cli("warrant", "quote", *symbols)
    return normalize_records(data) if isinstance(data, list) else []


def get_warrant_issuers() -> list[dict]:
    """涡轮发行商列表(HK)。[{id('8'), name_cn('法兴'), name_en('SG')}]"""
    data = run_cli("warrant", "issuers")
    return normalize_records(data) if isinstance(data, list) else []


# ---- 模块⑩选股器(screener) ----

def get_screener_strategies() -> list[dict]:
    """预设选股策略列表。[{id, name('低估值'), type('platform')}]"""
    data = run_cli("screener", "strategies")
    return normalize_records(data) if isinstance(data, list) else []


def run_screener_strategy(strategy_id: int) -> list[dict]:
    """按 ID 执行预设策略(ID 来自 get_screener_strategies)。

    Returns:
        [{symbol, name, industry, marketcap, pettm, pbmrq, prevchg,
          prevclose, salesgrowthyoy}](空值为空字符串)
    """
    data = run_cli("screener", "run", str(strategy_id))
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("items", []))


def screener_filter(conditions: list[str], market: str = "HK", count: int | None = None) -> list[dict]:
    """自定义指标条件选股。

    Args:
        conditions: ['pettm:10:50', 'roe:5:'](KEY:MIN:MAX,MIN/MAX 可省略一侧)
        market: HK | US | CN | SG
        count: 返回条数上限(可选)

    可用 key 见 get_screener_indicators()(marketcap/pettm/pbmrq/roe/roa/
    netmargin/salesgrowthyoy/divyld/epsttm/leverage 等)。
    """
    args = ["screener", "filter", *conditions, "--market", market]
    if count is not None:
        args += ["--count", str(count)]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("items", []))


def get_screener_indicators() -> list[dict]:
    """全部可用筛选指标(key/名称/取值范围)。[{id, key, name, unit, min, max}]"""
    data = run_cli("screener", "indicators")
    return normalize_records(data) if isinstance(data, list) else []


# ---- 模块③补充:港股经纪商队列(brokers / participants,仅 HK) ----

def get_broker_queue(symbol: str) -> dict:
    """港股每档价位的经纪商队列(⚠️仅港股,与 depth 快照同源)。

    Returns:
        {asks: [{position, broker_ids:[int]}], bids: [...]}
        ⚠️ 无价格字段,价格需自行用 depth/quote 对齐(position=1 即卖一/买一档)。
    """
    data = run_cli("brokers", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {"asks": [], "bids": []}
    return {
        "asks": normalize_records(data.get("asks", [])),
        "bids": normalize_records(data.get("bids", [])),
    }


def get_participants() -> list[dict]:
    """港股经纪商 ID → 名称映射表。

    Returns:
        [{broker_id('6596'), name_cn('维恩证券'), name_en('WE')}]
        ⚠️ broker_id 是字符串,且存在多值条目(如 '7707, 7708, 7709'),
        做 id→name 映射时需把多值条目拆开分别登记。
    """
    data = run_cli("participants")
    rows = normalize_records(data) if isinstance(data, list) else []
    out = []
    for r in rows:
        ids = str(r.get("broker_id", ""))
        for bid in [x.strip() for x in ids.split(",") if x.strip()]:
            out.append({"broker_id": bid, "name_cn": r.get("name_cn"),
                        "name_en": r.get("name_en")})
    return out


# ---- 模块④补充:IPO ----

def get_ipo_listings(stage: str = "wait-listing") -> dict:
    """按阶段列出 IPO(待上市暗盘/认购中/已上市,分 HK 与 US)。

    Args:
        stage: subscriptions | wait-listing | listed | us-subscriptions |
               us-wait-listing | us-listed

    Returns:
        双市场 stage(subscriptions/wait-listing/listed): {hk: [...], us: [...]}
        US 专属 stage: {us: [...]},HK 专属同理
        条目: {symbol, name, description, ipo_date(Unix秒), issue_price, currency,
               market, mart_begin/mart_end(暗盘时段), result_date, sub_state,
               tags, win_qty, one_lot_success, ...}
    """
    data = run_cli("ipo", stage)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return {k: normalize_records(v) for k, v in data.items() if isinstance(v, list)}


def get_ipo_detail(symbol: str) -> dict:
    """IPO 详情(公司档案 + 基石投资者 + 时间线 + 个人申购额度)。

    Returns:
        {profile: {hk: {industry, investors:[{name, capital_ratio, subscribe_value}],
                        list_date, issue_price, ...}, us: {...}},
         holdings: {ipo_max_purchase, total_amount, finance_fee_rate, ...},
         eligibility: {can_subscribe}, timeline: [...]}
    """
    data = run_cli("ipo", "detail", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return data


# ---- 模块⑤补充:宏观指标(macrodata) ----

def get_macro_indicators(keyword: str | None = None, country: str | None = None,
                         page: int = 1, limit: int = 20) -> dict:
    """列出宏观指标(分页)。

    Args:
        keyword: 按指标名搜索,如 'CPI'
        country: HK | CN | US | EU | JP | SG
        page/limit: 分页(默认每页 20)

    Returns:
        {count, has_more, limit, list: [{indicator_code, name, country,
         importance('1'-'3'), periodicity('month'等), describe(长文)}]}
        ⚠️ 历史查询用 indicator_code(不是文档示例的 'US00175' 格式)。
    """
    args = ["macrodata"]
    if country:
        args += ["--country", country]
    if keyword:
        args += ["--keyword", keyword]
    args += ["--page", str(page), "--limit", str(limit)]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return {"count": 0, "has_more": False, "list": []}
    data["list"] = normalize_records(data.get("list", []))
    return data


def get_macro_history(code: str, start: str | None = None, end: str | None = None,
                      limit: int = 20) -> list[dict]:
    """某宏观指标的历史发布数据(actual/forecast/previous)。

    Args:
        code: indicator_code,来自 get_macro_indicators 列表(如 '30771434')
        start/end: YYYY-MM-DD

    Returns:
        [{period('2026-07-01'), actual_value, forecast_value, previous_value,
          release_at(Unix秒), unit('Percent'等)}](按时间倒序)
    """
    args = ["macrodata", code, "--limit", str(limit)]
    if start:
        args += ["--start", start]
    if end:
        args += ["--end", end]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("data", []))


# ---- 模块⑥补充:服务端指标脚本(quant run,Navi 语言) ----

def run_quant_script(
    symbol: str,
    start: str,
    end: str,
    period: str = "day",
    script: str | None = None,
    script_file: str | None = None,
    language: str | None = None,
    script_input: str | None = None,
    raw: bool = False,
) -> Any:
    """在服务端跑指标/回测脚本(pine 可用;navi 服务端故障)。

    Args:
        symbol: 如 AAPL.US / 700.HK
        start/end: YYYY-MM-DD(分钟级可带 HH:MM)
        period: 1m|5m|15m|30m|1h|day|week|month|year
        script: 内联脚本(indicator()/strategy() 开头)
        script_file: 脚本文件路径(与 script 二选一,内容经 --script 传入)
        language: pine(推荐,实测可用)| navi(实测 2026-08-21 服务端 500)
        script_input: 覆盖 input.*() 默认值的 JSON 数组,如 '[14, 2.0]'
        raw: True 返回 pretty stdout(指标序列值只在 pretty 表里,
             JSON 模式的 events_json 不含 plot 值 —— CLI 0.27.1 缺口)

    响应结构(pine,json 模式): {report_json(回测报告,indicator 时 'null'),
    events_json(K线 barStart/barEnd 流), chart_json}。
    脚本错误只返回不透明错误码。
    """
    args = ["quant", "run", symbol, "--start", start, "--end", end,
            "--period", period]
    if language:
        args += ["--language", language]
    if script_input:
        args += ["--input", script_input]
    if script is not None:
        args += ["--script", script]
        return run_cli(*args, fmt="raw" if raw else "json")
    if script_file:
        try:
            with open(script_file, encoding="utf-8") as f:
                content = f.read()
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"无法读取指标脚本 {script_file}，{exc}") from exc
        args += ["--script", content]
        return run_cli(*args, fmt="raw" if raw else "json")
    raise ValueError("必须提供 script 或 script_file")


# ---- 模块⑦补充:估值对比 / 业务分部 / 行业 / 共识 / 公司行动 / 经营数据 / 公司档案 ----

def compare_stocks(symbols: list[str], currency: str = "USD") -> list[dict]:
    """多股估值横向对比(≤5 只;单只时自动对比行业同行)。

    Args:
        symbols: ['AAPL.US', 'MSFT.US', ...](第一只为基准)
        currency: USD | HKD | CNY

    Returns:
        [{counter_id, name, market, currency, price_close, market_value, pe, pb,
          ps, roe, roa, net_margin, eps, bps, sales, sales_ps, net_income,
          assets, liabilities, leverage, liabilities_assets, turnover, volume,
          dps, div_yld, div_payout_ratio, five_y_avg_dps,
          history: [{date(Unix秒), pe, pb, ps}]}]
    """
    data = run_cli("compare", *symbols, "--currency", currency)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("list", []))


def get_business_segments(symbol: str) -> list[dict]:
    """业务分部营收拆分(地区/产品维度)。

    Returns:
        [{id, name('美洲'), percent(41.84), value(营收,当地货币), yoy(%)}]
    """
    data = run_cli("business-segments", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("business", []))


def get_industry_rank(market: str = "US", count: int | None = 200) -> list[dict]:
    """行业板块排行(按涨幅),每个分类下是行业列表。

    Args:
        market: US | HK | CN | SG
        count: 返回行业数上限(默认 200,避免 CLI 默认仅返回 20 条漏掉主流细分行业)

    Returns:
        [{name(分类名), chg, lists: [{counter_id('BK/US/IN00362'), name(行业名),
          chg, leading_ticker, leading_name, leading_chg, leading_last_done,
          prev_close, value_name, value_data, minutes, minutes_count}]}]
        ⚠️ 行业 BK counter_id 在 lists[].counter_id,不在顶层。
    """
    args = ["industry-rank", "--market", market]
    if count is not None:
        args += ["--count", str(count)]
    data = run_cli(*args)
    if is_empty(data) or not isinstance(data, dict):
        return []
    rows = normalize_records(data.get("items", []))
    for r in rows:
        r["lists"] = normalize_records(r.get("lists", []))
    return rows


def get_symbol_news(symbol: str, count: int = 5) -> list[dict]:
    """获取个股最新新闻列表(只读)。[{id, title, url, published_at, ...}]"""
    data = run_cli("news", symbol, "--count", str(count))
    if is_empty(data) or not isinstance(data, list):
        return []
    return normalize_records(data)


def get_industry_peers(counter_id: str) -> dict:
    """行业层级树(BK counter_id 来自 industry-rank 的 lists[].counter_id)。

    Returns:
        {chain: {counter_id, name, level, parent_code, stock_num, industry_id,
                 next: [子行业...], market}, top: {industry_id, name(一级行业)}}
    """
    data = run_cli("industry-peers", counter_id)
    if is_empty(data) or not isinstance(data, dict):
        return {"chain": None, "top": None}
    return data


def get_industry_valuation_dist(symbol: str) -> dict:
    """行业估值分布(当前值 vs 行业内排名,industry-valuation dist)。

    Returns:
        {pe: {value, median, high, low, rank_index, rank_total, ranking(0-1)},
         pb: {...}, ps: {...}}(部分标的只有 pe)
        ranking > 0.7 = 行业内偏贵,< 0.3 = 行业内便宜。
    """
    data = run_cli("industry-valuation", "dist", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return {k: normalize_records([v])[0]
            for k, v in data.items() if isinstance(v, dict)}


def get_consensus(symbol: str) -> dict:
    """财务共识明细(按报告期,营收/EPS 等科目的预测 vs 实际)。

    Returns:
        {currency, current_index, current_period('qf'等),
         list: [{period, details: [{key('revenue'), name('营业收入'),
           estimate, actual, is_released, description}]}]}
    """
    data = run_cli("consensus", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    rows = normalize_records(data.get("list", []))
    for r in rows:
        r["details"] = normalize_records(r.get("details", []))
    data["list"] = rows
    return data


def get_corp_actions(symbol: str) -> list[dict]:
    """公司行动(分红/拆合股/配股等事件流)。

    Returns:
        [{id, action('DividendExDate'等), act_type('分配方案'), act_desc,
          date('20260813'), date_str, date_type('派息日'), date_zone, is_delay}]
    """
    data = run_cli("corp-action", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("items", []))


def get_operating(symbol: str) -> list[dict]:
    """经营回顾与财务指标(⚠️仅港股,按报告期)。

    Returns:
        [{financial: {currency, indicators: [{field_name, indicator_name,
           indicator_value('4589 亿'), yoy}]}, ...其他经营维度}]
    """
    data = run_cli("operating", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    rows = normalize_records(data.get("list", []))
    for r in rows:
        fin = r.get("financial")
        if isinstance(fin, dict):
            fin["indicators"] = normalize_records(fin.get("indicators", []))
    return rows


def get_company_profile(symbol: str) -> dict:
    """公司概况(成立年份/员工数/地址/管理层/上市信息等,扁平 dict)。"""
    data = run_cli("company", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    return normalize_records([data])[0]


def get_executives(symbol: str) -> list[dict]:
    """高管与核心人员。

    Returns:
        [{counter_id, professionals: [{name, title, biography(长文), ...}]}]
    """
    data = run_cli("executive", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    rows = normalize_records(data.get("professional_list", []))
    for r in rows:
        r["professionals"] = normalize_records(r.get("professionals", []))
    return rows


# ---- 模块⑦补充:内部人交易 / 机构持仓信号源 ----

def get_insider_trades(symbol: str, count: int = 20) -> list[dict]:
    """SEC Form 4 内部人交易(⚠️仅美股)。

    Returns:
        [{owner, title('SVP'), date, filing_date, type('EXERCISE'/'BUY'/'SELL'等),
          code('M'=授予/'S'=卖出/'A'=买入等 Form4 code), shares, price, value,
          shares_after}]
    """
    data = run_cli("insider-trades", symbol, "--count", str(count))
    return normalize_records(data) if isinstance(data, list) else []


def get_investor_rankings() -> list[dict]:
    """13F 机构 AUM 排名(顶层入口)。

    Returns:
        [{cik('0001422848'), name, aum_usd, rank, period('31-MAR-2026')}]
        ⚠️ cik 保留原始字符串(前导零有意义,不能被数值化)。
    """
    data = run_cli("investors")
    if not isinstance(data, list):
        return []
    rows = normalize_records(data)
    for row in rows:
        if row.get('cik') is not None:
            row['cik'] = str(row['cik'])
    return rows


def get_investor_holdings(cik: str) -> dict:
    """某机构(CIK)的最新 13F 持仓。

    Args:
        cik: 如 '0001422848'(前导零可选)

    Returns:
        {cik, firm, filing_date, accession_number,
         holdings: [{cusip, name, shares, value_usd, weight_pct, share_type}]}
    """
    data = run_cli("investors", cik)
    if is_empty(data) or not isinstance(data, dict):
        return {}
    data["holdings"] = normalize_records(data.get("holdings", []))
    return data


def get_investor_changes(cik: str) -> dict:
    """某机构最近两期 13F 的持仓变动(新建/加仓/减仓/清仓)。

    Returns:
        {added: 新建数量, changes: [{action('NEW'/'ADDED'/'REDUCED'/'EXITED'),
          cusip, name, shares, value_usd, prev_shares, prev_value_usd,
          delta_usd, delta_pct}]}
    """
    data = run_cli("investors", "changes", cik)
    if is_empty(data) or not isinstance(data, dict):
        return {"added": 0, "changes": []}
    data["changes"] = normalize_records(data.get("changes", []))
    return data


def get_fund_holders(symbol: str) -> list[dict]:
    """持有该股票的基金/ETF(做市资金面信号)。

    Returns:
        [{counter_id('ETF/US/AAPX'), code, name, position_ratio(%),
          report_date('2026.08.18'), currency}]
    """
    data = run_cli("fund-holder", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("lists", []))


def get_shareholders(symbol: str) -> list[dict]:
    """机构股东列表(含变动)。

    Returns:
        [{shareholder_name, percent_of_shares, report_date, shares_changed,
          institution_type, stocks: [{counter_id, code, market, chg}]}]
    """
    data = run_cli("shareholder", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    rows = normalize_records(data.get("shareholder_list", []))
    for r in rows:
        r["stocks"] = normalize_records(r.get("stocks", []))
    return rows


# ---- 模块②/⑧补充:指数成分 / 成交量价分布 / A-H 溢价 ----

def get_constituent(index_symbol: str, limit: int = 50, sort: str = "change",
                    order: str = "desc") -> dict:
    """指数/ETF 成分股(板块轮动监控)。

    Args:
        index_symbol: 指数用 HSI.HK / .SPX.US(美指数前缀点);
                      ETF 用 IVV.US(美股 ETF 默认拉 SEC N-PORT 全持仓)
        sort: change | price | turnover | inflow | turnover-rate | market-cap
        order: desc | asc

    Returns:
        {rise_num, fall_num, flat_num, stocks: [{counter_id, name, market,
          last_done, prev_close, chg, turnover, amount, inflow, balance,
          total_shares, circulating_shares, tags(['领涨龙头']), ...}]}
    """
    data = run_cli("constituent", index_symbol, "--limit", str(limit),
                   "--sort", sort, "--order", order)
    if is_empty(data) or not isinstance(data, dict):
        return {"rise_num": 0, "fall_num": 0, "flat_num": 0, "stocks": []}
    data["stocks"] = normalize_records(data.get("stocks", []))
    return data


def get_trade_stats(symbol: str) -> dict:
    """成交量按价位分布(近 5 日,Volume Profile)。

    Returns:
        {statistics: {avgprice, preclose, buy, sell, neutral, total_amount,
                      trades_count, timestamp, trade_date[Unix秒]},
         trades: [{price, buy_amount, sell_amount, neutral_amount}](按价位分布)}
    """
    data = run_cli("trade-stats", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return {"statistics": {}, "trades": []}
    data["statistics"] = normalize_records([data.get("statistics", {})])[0] \
        if isinstance(data.get("statistics"), dict) else {}
    data["trades"] = normalize_records(data.get("trades", []))
    return data


def get_ah_premium(symbol: str, count: int = 100, kline_type: str = "day") -> list[dict]:
    """A/H 溢价 K 线(⚠️仅 A+H 两地上市股,如 939.HK/1398.HK)。

    Returns:
        [{ahpremium_rate(-0.266=H股比A股便宜26.6%), aprice, apreclose,
          hprice, hpreclose, currency_rate, timestamp}]
    """
    data = run_cli("ah-premium", symbol, "--kline-type", kline_type,
                   "--count", str(count))
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("klines", []))


def get_ah_premium_intraday(symbol: str) -> list[dict]:
    """A/H 溢价当日分时。结构同 get_ah_premium。"""
    data = run_cli("ah-premium", "intraday", symbol)
    if is_empty(data) or not isinstance(data, dict):
        return []
    return normalize_records(data.get("klines", []))


# ---- 模块⑨补充:只读自选股 / 持仓 / 账户资产 / 可买上限 ----

_OPTION_SYM_RE = re.compile(r"^[A-Z]+\d{6}[CP]\d+(?:\.[A-Z]+)?$")


def is_equity_symbol(symbol: Any, asset_type: Any = None) -> bool:
    """判断代码是否为正股/ETF(排除期权、指数点前缀、加密 .HAS 及港股 5 位涡轮牛熊证)。"""
    s = str(symbol or "").strip().upper()
    if not s or s.startswith(".") or s.endswith(".HAS"):
        return False
    at = str(asset_type or "").strip().upper()
    if at and at not in ("STOCK", "EQUITY", "ETF"):
        return False
    if _OPTION_SYM_RE.match(s):
        return False
    ticker, mkt = parse_underlying(s)
    return not (mkt == 'HK' and ticker.isdigit() and len(ticker) == 5 and ticker[0] in ('1', '2', '5', '6'))


def get_watchlist_groups(group: str | None = None, market: str | None = None) -> list[dict]:
    """获取只读自选股分组与成分。

    Args:
        group: 可选分组 ID 或名称(不区分大小写子串匹配)
        market: 可选市场过滤 US|HK|CN|SG(None/ALL 不过滤)
    """
    data = run_cli("watchlist")
    if is_empty(data) or not isinstance(data, list):
        return []
    mkt_filter = market.strip().upper() if (market and market.strip().upper() != "ALL") else None
    grp_filter = str(group).strip() if group is not None and str(group).strip() else None
    out = []
    for g in data:
        if not isinstance(g, dict):
            continue
        gid = str(g.get("id") or "").strip()
        gname = str(g.get("name") or "").strip()
        if grp_filter and grp_filter != gid and grp_filter.lower() not in gname.lower():
            continue
        secs = []
        for s in normalize_records(g.get("securities") or []):
            sym = str(s.get("symbol") or "").strip()
            if not is_equity_symbol(sym):
                continue
            smkt = str(s.get("market") or parse_underlying(sym)[1]).upper()
            if mkt_filter and smkt != mkt_filter:
                continue
            secs.append(s)
        out.append({"id": g.get("id"), "name": gname, "securities": secs})
    return out


def get_stock_positions(market: str | None = None) -> list[dict]:
    """获取当前账户只读正股/ETF 持仓(过滤期权、空仓与衍生品)。"""
    data = run_cli("positions")
    if is_empty(data) or not isinstance(data, list):
        return []
    mkt_filter = market.strip().upper() if (market and market.strip().upper() != "ALL") else None
    out = []
    for r in normalize_records(data):
        sym = str(r.get("symbol") or "").strip()
        if not is_equity_symbol(sym, r.get("asset_type")):
            continue
        qty = to_float(r.get("quantity"))
        if qty is None or abs(qty) <= 0:
            continue
        rmkt = str(r.get("market") or parse_underlying(sym)[1]).upper()
        if mkt_filter and rmkt != mkt_filter:
            continue
        out.append(r)
    return out


def get_account_assets(currency: str = "USD") -> dict:
    """获取只读账户净资产、现金与购买力概览(兼容 v0.32.0 数组与对象结构)。"""
    ccy = (currency or "USD").strip().upper()
    data = run_cli("assets", "--currency", ccy)
    if is_empty(data):
        return {}
    rows = data if isinstance(data, list) else [data]
    entry = next((r for r in rows if isinstance(r, dict)
                  and str(r.get("currency") or "").strip().upper() == ccy), None)
    if entry is None:
        return {}
    return {
        "currency": ccy,
        "net_assets": to_float(entry.get("net_assets")),
        "total_cash": to_float(entry.get("total_cash")),
        "buy_power": to_float(entry.get("buy_power")),
        "remaining_finance_amount": to_float(entry.get("remaining_finance_amount")),
        "risk_level": entry.get("risk_level"),
    }


def estimate_max_purchase_qty(symbol: str, price: float) -> dict:
    """估算当前账户按指定限价单可买的最大股数(只读 max-qty)。"""
    px = to_float(price)
    if px is None or not math.isfinite(px) or px <= 0:
        raise ValueError("price 必须为有限正数")
    px_str = f"{px:.4f}".rstrip("0").rstrip(".") or f"{px:.2f}"
    data = run_cli("max-qty", symbol, "--side", "buy", "--price", px_str)
    cash_q = margin_q = None
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            fld = str(item.get("field") or "").strip().lower()
            val = to_int(item.get("value"))
            if "cash" in fld:
                cash_q = val
            elif "margin" in fld:
                margin_q = val
    elif isinstance(data, dict):
        cash_q = to_int(data.get("cash_max_qty"))
        margin_q = to_int(data.get("margin_max_qty"))
    return {
        "symbol": symbol,
        "price": px,
        "cash_max_qty": cash_q,
        "margin_max_qty": margin_q,
    }


# ---------------------------------------------------------------------------
# 主入口:环境自检(被 import 时不触发,仅在直接运行 check_env.py 时)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print_json(check_env(force=True))
