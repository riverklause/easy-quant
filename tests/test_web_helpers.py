"""W1–W19：web 页面辅助函数与指标页回归灯（不启动 Dash 运行时）。

路径常量在 import 时就算好了，所以测试用 monkeypatch 改模块属性，
把输入钉在 tmp_path，而不是依赖本机 data_dir。
"""

import logging

import pandas as pd


def _write_stock_list(path, rows):
    pd.DataFrame(rows, columns=["code", "name"]).to_parquet(path, index=False)


def test_W1_stock_list_display_handles_missing_and_present(monkeypatch, tmp_path):
    from web.pages import control_stock

    target = tmp_path / "StockList.parquet"
    monkeypatch.setattr(control_stock, "STOCK_LIST_FILE", target)

    # 文件缺失：返回提示组件，不抛
    placeholder = control_stock.get_stock_list_display()
    assert "暂无" in str(placeholder.children)

    # 文件存在：按 code 升序，Checklist 的 options 与数据一致
    _write_stock_list(target, [{"code": "US.AAPL", "name": "Apple"},
                               {"code": "HK.00700", "name": "腾讯"}])
    comp = control_stock.get_stock_list_display()
    options = comp.children[0].options
    assert [o["value"] for o in options] == ["HK.00700", "US.AAPL"]


def test_W2_screener_config_roundtrip(monkeypatch, tmp_path):
    from web.pages import control_strategy

    monkeypatch.setattr(
        control_strategy,
        "SCREENER_CONFIG_FILE",
        tmp_path / "ScreenerConfig.parquet",
    )

    assert control_strategy.get_screener_configs() == []

    control_strategy.save_screener_config({"name": "rsi", "threshold": 30})
    control_strategy.save_screener_config({"name": "macd", "threshold": 0})

    got = control_strategy.get_screener_configs()
    assert [c["name"] for c in got] == ["rsi", "macd"]


def test_W3_corrupt_stock_list_is_logged(monkeypatch, tmp_path, caplog):
    """文件损坏不能静默显示“暂无”：必须留下一条错误日志。"""
    from web.pages import control_stock

    target = tmp_path / "StockList.parquet"
    target.write_bytes(b"not a parquet")
    monkeypatch.setattr(control_stock, "STOCK_LIST_FILE", target)

    with caplog.at_level(logging.ERROR, logger="web.pages.control_stock"):
        comp = control_stock.get_stock_list_display()

    assert "暂无" in str(comp.children)
    assert "读取关注列表失败" in caplog.text


def test_W4_load_kline_data_normalizes_legacy_adj_close(monkeypatch, tmp_path):
    """K线页直接读 parquet，必须同样套用 adj_close 的 0→NaN 归一。"""
    from web.pages import indicators

    path = tmp_path / "US.AAPL_daily.parquet"
    pd.DataFrame(
        {"close": [10.0, 11.0], "volume": [100, 200], "adj_close": [0, 0]},
        index=pd.DatetimeIndex(["2024-01-01", "2024-01-02"], name="time_key"),
    ).to_parquet(path)

    class _FakeStorage:
        def build_path(self, *args, **kwargs):
            return path

    monkeypatch.setattr(indicators, "_storage", _FakeStorage())

    got = indicators.load_kline_data("US.AAPL")

    assert got["adj_close"].isna().all(), f"0 未归一：{got['adj_close'].tolist()}"
    assert list(got["close"]) == [10.0, 11.0]

def test_W5_corrupt_screener_result_is_logged(tmp_path, caplog):
    """坏 parquet 不能静默返回空表：必须留一条错误日志。"""
    from web.pages import screener

    path = tmp_path / "bad.parquet"
    path.write_bytes(b"not a parquet")

    with caplog.at_level(logging.ERROR, logger="web.pages.screener"):
        df = screener.load_screener_result(path)

    assert df.empty
    assert "读取选股结果失败" in caplog.text


def test_W6_corrupt_backtest_result_is_logged(tmp_path, caplog):
    """回测结果同理：空表可以返回，但不能无声。"""
    from web.pages import performance

    path = tmp_path / "bad.parquet"
    path.write_bytes(b"not a parquet")

    with caplog.at_level(logging.ERROR, logger="web.pages.performance"):
        df = performance.load_backtest_result(path)

    assert df.empty
    assert "读取回测结果失败" in caplog.text

def test_W8_calendar_status_shows_unavailable_instead_of_crashing(caplog):
    """四类日历异常都必须变成可见提示：不崩溃、不静默降级。"""
    import logging

    from web.calendar_status import build_calendar_status
    from utils.trading_calendar import (
        CalendarFutureUnavailable,
        CalendarRateLimited,
        CalendarUnavailable,
    )

    markets = (("HK", "港股"),)

    assert "尚未初始化" in str(build_calendar_status(None, markets=markets))

    class _RaisingCalendar:
        def __init__(self, exc):
            self.exc = exc

        def get_session_type(self, moment, market):
            raise self.exc

    for exc, expected in (
        (CalendarUnavailable("futu 未连接"), "交易日历不可用"),
        (CalendarRateLimited("请求超限"), "交易日历不可用"),
        (CalendarFutureUnavailable("跨年未发布"), "跨年日历未发布"),
    ):
        component = build_calendar_status(_RaisingCalendar(exc), markets=markets)
        assert expected in str(component)

    # 非日历异常同样不能把页面打崩，且要留下日志
    with caplog.at_level(logging.ERROR, logger="web.calendar_status"):
        component = build_calendar_status(
            _RaisingCalendar(RuntimeError("boom")), markets=markets
        )
    assert "交易日历不可用" in str(component)
    assert "交易日历状态检查失败" in caplog.text


def test_W9_calendar_status_renders_trading_and_closed_days():
    from web.calendar_status import build_calendar_status

    markets = (("HK", "港股"),)

    class _Calendar:
        def __init__(self, session_type="WHOLE", intraday=True):
            self.session_type = session_type
            self.intraday = intraday

        def get_session_type(self, moment, market):
            return self.session_type

        def is_trading_time(self, moment, market):
            return self.intraday

    assert "盘中" in str(build_calendar_status(_Calendar(), markets=markets))
    assert "非盘中" in str(
        build_calendar_status(_Calendar(intraday=False), markets=markets)
    )
    assert "今日休市" in str(
        build_calendar_status(_Calendar(session_type=None), markets=markets)
    )


def test_W10_runtime_status_renders_warm_refresh_and_realtime():
    """监控页运行时快照：成功/失败/未运行都要有明确文案。"""
    from web.calendar_status import build_runtime_status

    empty = str(build_runtime_status({}))
    assert "尚未执行" in empty
    assert "未运行" in empty

    snapshot = {
        "warm": {
            "HK": {"ok": True, "source": "cache", "error": None},
            "US": {"ok": False, "source": None, "error": "futu 超时"},
        },
        "refresh": {"US": {"ok": True, "error": None, "note": "休市"}},
        "realtime": {
            "running": True,
            "skipped_off_session": 7,
            "last_tick_skipped": 2,
            "stopped_reason": None,
            "updated_at": "2026-11-16T10:00:00+08:00",
        },
        "checked_at": "2026-11-16T10:00:30+08:00",
    }
    text = str(build_runtime_status(snapshot))
    assert "预热 成功（cache）" in text
    assert "预热 失败：futu 超时" in text
    assert "盘前刷新 成功（休市）" in text
    assert "累计跳过休市标的 7" in text
    assert "本轮跳过 2" in text
    assert "2026-11-16T10:00:30+08:00" in text


def test_W11_reloader_parent_does_not_start_calendar_runtime():
    from web.calendar_runtime import should_start_runtime

    assert should_start_runtime(True, {}) is False
    assert should_start_runtime(True, {"WERKZEUG_RUN_MAIN": "true"}) is True
    assert should_start_runtime(False, {}) is True


def test_W13_page_callbacks_registered_before_first_request():
    """页面回调必须在 Dash 生成依赖前注册。

    页面只在 display_page 里懒加载时，@callback 会错过首次请求的依赖表，
    首页/监控页就会一直停在「正在检查交易日历...」。
    """
    import web.app as web_app

    web_app.app._setup_server()
    keys = set(web_app.app.callback_map)
    assert "calendar-status-display.children" in keys
    assert "monitor-calendar-status.children" in keys


def test_W12_runtime_without_realtime_sink_shows_not_running():
    """P4 选 A：Web 没有实时 executor 时，监控明确显示未运行，不伪造计数。"""
    from web.calendar_runtime import CalendarRuntime
    from web.calendar_status import build_runtime_status

    text = str(build_runtime_status(CalendarRuntime().snapshot()))
    assert "未运行" in text
    assert "累计跳过" not in text


def test_W7_name_lookup_prefers_full_market_list(monkeypatch, tmp_path):
    """名称查全市场清单：只在 universe 外的代码也必须能显示。"""
    from web.pages import control_stock

    info = tmp_path / "StockBasicInfo.parquet"
    filtered = tmp_path / "StockBasicFiltered.parquet"
    pd.DataFrame({"code": ["HK.09988"], "name": ["阿里巴巴"]}).to_parquet(info, index=False)
    pd.DataFrame({"code": ["HK.00700"], "name": ["腾讯"]}).to_parquet(filtered, index=False)

    monkeypatch.setattr(control_stock, "STOCK_BASIC_INFO_FILE", info)
    monkeypatch.setattr(control_stock, "STOCK_BASIC_FILTERED_FILE", filtered)

    assert control_stock.show_stock_name("HK.09988") == "股票名称: 阿里巴巴"
    assert control_stock.show_stock_name("HK.00700") == "股票名称: 腾讯"


# ---------- W14-W19：指标页（K线 + 指标图）回归灯 ----------
# 页面不启动 Dash 运行时，直接调 update_chart / _normalize_index；
# 数据用临时 parquet 钉住，storage 用 monkeypatch 替换。


def _ohlc_frame(n=120, tz=None, code="US.AAPL"):
    """构造可算 MACD/RSI 的日线数据；返回 MultiIndex(time_key, code) 形态。"""
    idx = pd.date_range("2026-01-01", periods=n, freq="B")
    if tz:
        idx = idx.tz_localize(tz)
    close = pd.Series([100.0 + i * 0.5 for i in range(n)], index=idx)
    frame = pd.DataFrame({
        "open": close - 0.5,
        "high": close + 1.0,
        "low": close - 1.0,
        "close": close,
        "volume": 1000,
    }, index=idx)
    frame.index = pd.MultiIndex.from_arrays(
        [idx, [code] * n], names=["time_key", "code"])
    return frame


class _FakeStorage:
    def __init__(self, path):
        self.path = path

    def build_path(self, *args, **kwargs):
        return self.path


def _chart(monkeypatch, tmp_path, selected, df=None, period="6m"):
    from web.pages import indicators

    path = tmp_path / "US.AAPL_daily.parquet"
    (df if df is not None else _ohlc_frame()).to_parquet(path)
    monkeypatch.setattr(indicators, "_storage", _FakeStorage(path))
    fig, legend = indicators.update_chart(1, selected, False, "US.AAPL", "yfinance", period)
    return fig.to_dict(), legend


def test_W14_chart_traces_and_height_match_layout(monkeypatch, tmp_path):
    """W14：叠加指标与子图指标的 trace 数/高度按设计固定。"""
    sma_fig, sma_legend = _chart(monkeypatch, tmp_path, ["sma"])
    assert sma_fig["data"][0]["type"] == "candlestick"
    assert len(sma_fig["data"]) == 2          # K线 + SMA
    assert sma_fig["layout"]["height"] == 490  # 主图 420 + 上下 margin 70
    assert len(sma_legend) == 2

    boll_fig, _ = _chart(monkeypatch, tmp_path, ["bollinger"])
    assert len(boll_fig["data"]) == 4         # K线 + 上/中/下轨
    assert boll_fig["layout"]["height"] == 490

    macd_fig, macd_legend = _chart(monkeypatch, tmp_path, ["macd"])
    assert len(macd_fig["data"]) == 4         # K线 + 柱/DIF/DEA
    assert macd_fig["layout"]["height"] == 714  # + 一个 200px 子图 + 24px 间距
    assert len(macd_legend) == 4


def test_W15_empty_or_missing_data_returns_message_figure(monkeypatch, tmp_path):
    """W15：未选股票/文件缺失/范围为空都给说明图，且图例清空。"""
    from web.pages import indicators

    fig, legend = indicators.update_chart(0, ["sma", "macd"], False, None, "yfinance", "6m")
    assert "请选择股票代码" in str(fig.to_dict()["layout"]["annotations"][0]["text"])
    assert legend == []

    missing = tmp_path / "missing.parquet"
    monkeypatch.setattr(indicators, "_storage", _FakeStorage(missing))
    fig, legend = indicators.update_chart(1, ["sma"], False, "HK.99999", "yfinance", "6m")
    assert "未找到数据" in str(fig.to_dict()["layout"]["annotations"][0]["text"])
    assert legend == []

    # 截取区间为空（防御分支）：也要给说明图，不能抛
    monkeypatch.setattr(indicators, "_slice_range", lambda df, period: df.iloc[0:0])
    fig, legend = _chart(monkeypatch, tmp_path, ["sma"])
    assert "所选时间范围内没有数据" in str(fig["layout"]["annotations"][0]["text"])
    assert legend == []


def test_W16_source_switch_drops_invalid_symbol(monkeypatch):
    """W16：切换数据源后，当前选中值在该源不存在时必须清空。"""
    from web.pages import indicators

    options = [{"label": "HK.00700", "value": "HK.00700"}]
    monkeypatch.setattr(indicators, "get_available_symbols", lambda source: options)

    got_options, got_value = indicators.update_symbol_options("futu", "HK.99999")
    assert got_options == options
    assert got_value is None

    _, got_value = indicators.update_symbol_options("futu", "HK.00700")
    assert got_value == "HK.00700"


def test_W17_legacy_adj_close_does_not_break_chart(monkeypatch, tmp_path):
    """W17：旧文件 adj_close=0 经页面读入并归一后，图表仍能正常生成。"""
    from web.pages import indicators

    path = tmp_path / "US.AAPL_daily.parquet"
    frame = _ohlc_frame()
    frame["adj_close"] = 0
    frame.to_parquet(path)
    monkeypatch.setattr(indicators, "_storage", _FakeStorage(path))

    assert indicators.load_kline_data("US.AAPL")["adj_close"].isna().all()

    fig, legend = indicators.update_chart(1, ["sma"], False, "US.AAPL", "yfinance", "6m")
    assert len(fig.to_dict()["data"]) == 2
    assert len(legend) == 2


def test_W18_failed_indicator_is_dropped_from_traces_and_legend(monkeypatch, tmp_path, caplog):
    """W18：指标计算失败不抛异常、不留空子图、不进图例。"""
    import logging

    from web.pages import indicators

    original = indicators._compute_indicator

    def failing(df, name):
        if name == "rsi":
            raise RuntimeError("模拟 RSI 失败")
        return original(df, name)

    monkeypatch.setattr(indicators, "_compute_indicator", failing)

    with caplog.at_level(logging.ERROR, logger="web.pages.indicators"):
        fig, legend = _chart(monkeypatch, tmp_path, ["macd", "rsi"])

    assert "计算指标失败" in caplog.text
    assert len(fig["data"]) == 4               # K线 + MACD 柱/DIF/DEA
    assert fig["layout"]["height"] == 714
    assert len(legend) == 4
    titles = [a.get("text") for a in fig["layout"].get("annotations", [])]
    assert "RSI" not in titles

    # 全部失败：只剩 K 线，高度回到主图
    monkeypatch.setattr(
        indicators, "_compute_indicator",
        lambda df, name: (_ for _ in ()).throw(RuntimeError("全部失败")))
    fig, legend = _chart(monkeypatch, tmp_path, ["macd"])
    assert len(fig["data"]) == 1
    assert fig["layout"]["height"] == 490
    assert len(legend) == 1


def test_W19_index_normalized_to_naive_market_local_time():
    """W19：带时区的旧数据只去时区标记，不换算 UTC，钟表时间保持不变。"""
    from web.pages import indicators

    idx = pd.DatetimeIndex(
        ["2026-09-01 09:30", "2026-09-01 09:35"], tz="Asia/Hong_Kong")
    frame = pd.DataFrame({"close": [1.0, 2.0]}, index=idx)

    out = indicators._normalize_index(frame)
    assert out.index.tz is None
    assert out.index[0] == pd.Timestamp("2026-09-01 09:30")

    # time_key 列路径（旧批量文件 reset_index 后的形态）
    column_frame = pd.DataFrame({"time_key": idx, "close": [1.0, 2.0]})
    out = indicators._normalize_index(column_frame)
    assert out.index.tz is None
    assert out.index[0] == pd.Timestamp("2026-09-01 09:30")

    # 无时区数据保持原样
    naive = pd.DataFrame(
        {"close": [1.0, 2.0]},
        index=pd.DatetimeIndex(["2026-09-01 09:30", "2026-09-01 09:35"]))
    out = indicators._normalize_index(naive)
    assert out.index.tz is None
    assert out.index[0] == pd.Timestamp("2026-09-01 09:30")
