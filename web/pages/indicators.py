"""
指标可视化页面
K线图 + 指标选择器
"""

import logging

from dash import html, dcc, callback, Input, Output, State
import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from data.storage.local_storage import LocalStorageManager, HISTORICAL_DIR_NAME
from data.sources.adj_close import normalize_adj_close
from indicators.technical.trend.moving_average import SMA, EMA, MACD
from indicators.technical.trend.adx import ADX
from indicators.technical.momentum.rsi import RSI
from indicators.technical.momentum.kdj import KDJ
from indicators.technical.momentum.cci import CCI
from indicators.technical.volatility.atr import ATR
from indicators.technical.volatility.bollinger_bands import BollingerBands
from indicators.technical.volume.obv import OBV

# 历史K线路径统一由 LocalStorageManager 决定：data/historical/{source}/{symbol}_{period}.parquet
_storage = LocalStorageManager()
logger = logging.getLogger(__name__)

# 页面只加载日线文件，股票代码选项也按日线过滤
_KLINE_PERIOD = 'daily'

AVAILABLE_INDICATORS = [
    {'label': 'SMA', 'value': 'sma'},
    {'label': 'EMA', 'value': 'ema'},
    {'label': 'MACD', 'value': 'macd'},
    {'label': 'RSI', 'value': 'rsi'},
    {'label': 'KDJ', 'value': 'kdj'},
    {'label': 'CCI', 'value': 'cci'},
    {'label': 'ADX', 'value': 'adx'},
    {'label': 'ATR', 'value': 'atr'},
    {'label': 'Bollinger Bands', 'value': 'bollinger'},
    {'label': 'OBV', 'value': 'obv'},
]

INDICATOR_LABELS = {item['value']: item['label'] for item in AVAILABLE_INDICATORS}

# 叠加在主图（K线）上的指标；其余指标各占一个子图
OVERLAY_INDICATORS = {'sma', 'ema', 'bollinger'}

# 时间范围 -> 自然日天数
RANGE_DAYS = {'1m': 30, '3m': 90, '6m': 180, '1y': 365}

# 子图像素高度：新增指标只追加高度，不压缩已有子图
MAIN_ROW_HEIGHT = 420
OSC_ROW_HEIGHT = 200
ROW_GAP_PX = 24
# 与 layout.margin 保持一致：domain 按扣除 margin 后的内部高度分配，
# 计算总高度时必须把上下 margin 计入，否则主图像素高度会随子图数量漂移。
MARGIN_TOP = 40
MARGIN_BOTTOM = 30

# 各 trace 的固定颜色：图内关闭原生图例，由 HTML 图例条复用同一套颜色
TRACE_COLORS = {
    'sma': '#ff7f0e',
    'ema': '#1f77b4',
    'boll': '#9467bd',
    'macd_hist': '#b0b0b0',
    'macd_dif': '#1f77b4',
    'macd_dea': '#ff7f0e',
    'rsi': '#9467bd',
    'k': '#1f77b4',
    'd': '#ff7f0e',
    'j': '#2ca02c',
    'cci': '#8c564b',
    'adx': '#1f77b4',
    'plus_di': '#2ca02c',
    'minus_di': '#d62728',
    'atr': '#e377c2',
    'obv': '#7f7f7f',
}

# 指标 -> HTML 图例条目 (label, color, dashed)
LEGEND_ENTRIES = {
    'sma': [('SMA(20)', TRACE_COLORS['sma'], False)],
    'ema': [('EMA(20)', TRACE_COLORS['ema'], False)],
    'bollinger': [('BOLL', TRACE_COLORS['boll'], True)],
    'macd': [
        ('MACD 柱', TRACE_COLORS['macd_hist'], False),
        ('DIF', TRACE_COLORS['macd_dif'], False),
        ('DEA', TRACE_COLORS['macd_dea'], False),
    ],
    'rsi': [('RSI', TRACE_COLORS['rsi'], False)],
    'kdj': [
        ('K', TRACE_COLORS['k'], False),
        ('D', TRACE_COLORS['d'], False),
        ('J', TRACE_COLORS['j'], False),
    ],
    'cci': [('CCI', TRACE_COLORS['cci'], False)],
    'adx': [
        ('ADX', TRACE_COLORS['adx'], False),
        ('+DI', TRACE_COLORS['plus_di'], False),
        ('-DI', TRACE_COLORS['minus_di'], False),
    ],
    'atr': [('ATR', TRACE_COLORS['atr'], False)],
    'obv': [('OBV', TRACE_COLORS['obv'], False)],
}

# K线涨跌配色：默认绿涨红跌，可切换为红涨绿跌
_GREEN = '#3D9970'
_RED = '#FF4136'
CANDLE_COLORS = {
    False: dict(
        increasing_line_color=_GREEN, increasing_fillcolor=_GREEN,
        decreasing_line_color=_RED, decreasing_fillcolor=_RED,
    ),
    True: dict(
        increasing_line_color=_RED, increasing_fillcolor=_RED,
        decreasing_line_color=_GREEN, decreasing_fillcolor=_GREEN,
    ),
}


def get_available_symbols(source=None):
    """获取指定数据源下、本地有日线文件的股票代码。

    选项在导入期固化，新增下载的数据需重启服务后才会出现。
    """
    symbols = []
    suffix = f"_{_KLINE_PERIOD}"
    for f in _storage.get_data_files(data_type=HISTORICAL_DIR_NAME, source=source):
        # 文件名为 {symbol}_{period}.parquet，例如 HK_00001_daily.parquet
        if not f.stem.endswith(suffix):
            continue
        code = f.stem[:-len(suffix)].replace('_', '.')
        if code and code not in symbols:
            symbols.append(code)
    return [{'label': s, 'value': s} for s in sorted(symbols)]


def load_kline_data(symbol, source='yfinance', period=_KLINE_PERIOD):
    """加载K线数据"""
    file_path = _storage.build_path(
        HISTORICAL_DIR_NAME, symbol=symbol, source=source, period=period)
    if file_path.exists():
        try:
            # 旧文件 adj_close 用 0 占位：与 storage.load_data 同一套读时归一
            return normalize_adj_close(pd.read_parquet(file_path))
        except Exception:
            logger.exception("读取K线文件失败: %s", file_path)
    return pd.DataFrame()


def _normalize_index(df):
    """把索引归一为 naive 市场本地时间，排序、去重后供绘图与指标计算共用。"""
    if isinstance(df.index, pd.MultiIndex):
        df = df.reset_index()

    time_col = next(
        (c for c in ('time_key', 'datetime', 'date') if c in df.columns), None)
    if time_col is not None:
        df = df.copy()
        time_values = pd.to_datetime(df[time_col])
        if time_values.dt.tz is not None:
            # 旧分钟文件已使用交易所本地时区，只去时区标记，不做 UTC 换算
            time_values = time_values.dt.tz_localize(None)
        df[time_col] = time_values
        df = df.sort_values(time_col)
        df = df.drop_duplicates(subset=time_col, keep='last')
        return df.set_index(time_col)

    if isinstance(df.index, pd.DatetimeIndex):
        df = df.copy()
        if df.index.tz is not None:
            df.index = df.index.tz_localize(None)
        df = df.sort_index()
        return df[~df.index.duplicated(keep='last')]
    return df


def _slice_range(df, period):
    """按自然日区间截取；以数据最后一天为锚点，避免数据滞后时显示空图。"""
    if period not in RANGE_DAYS or df.empty:
        return df
    cutoff = df.index.max() - pd.Timedelta(days=RANGE_DAYS[period])
    return df[df.index >= cutoff]


def _compute_indicator(df, name):
    """用指标模块计算单个指标，返回与 df 索引对齐的结果。"""
    if name == 'sma':
        return SMA(period=20).calculate(df)
    if name == 'ema':
        return EMA(period=20).calculate(df)
    if name == 'macd':
        return MACD().calculate(df)
    if name == 'rsi':
        return RSI(period=14).calculate(df)
    if name == 'kdj':
        return KDJ().calculate(df)
    if name == 'cci':
        return CCI(period=14).calculate(df)
    if name == 'adx':
        return ADX(period=14).calculate(df)
    if name == 'atr':
        return ATR(period=14).calculate(df)
    if name == 'bollinger':
        return BollingerBands(period=20, std_dev=2.0).calculate(df)
    if name == 'obv':
        return OBV().calculate(df)
    raise ValueError(f"未知指标: {name}")


def _message_figure(message):
    """空白/异常时给一张带说明文字的图，而不是无声空白。"""
    fig = go.Figure()
    fig.add_annotation(
        text=message, x=0.5, y=0.5, xref='paper', yref='paper',
        showarrow=False, font=dict(size=14, color='#6c757d'),
    )
    fig.update_layout(
        template='plotly_white', height=400,
        xaxis=dict(visible=False), yaxis=dict(visible=False),
    )
    return fig


def _add_overlay_traces(fig, name, result, view_index):
    """主图叠加指标：SMA / EMA / 布林带。"""
    if result is None:
        return
    aligned = result.reindex(view_index)
    if name == 'sma':
        fig.add_trace(go.Scatter(
            x=aligned.index, y=aligned['sma'], name='SMA(20)',
            line=dict(width=1.2, color=TRACE_COLORS['sma'])), row=1, col=1)
    elif name == 'ema':
        fig.add_trace(go.Scatter(
            x=aligned.index, y=aligned['ema'], name='EMA(20)',
            line=dict(width=1.2, color=TRACE_COLORS['ema'])), row=1, col=1)
    elif name == 'bollinger':
        fig.add_trace(go.Scatter(
            x=aligned.index, y=aligned['bb_upper'], name='BOLL 上轨',
            line=dict(width=1, dash='dot', color=TRACE_COLORS['boll'])), row=1, col=1)
        fig.add_trace(go.Scatter(
            x=aligned.index, y=aligned['bb_middle'], name='BOLL 中轨',
            line=dict(width=1, color=TRACE_COLORS['boll'])), row=1, col=1)
        fig.add_trace(go.Scatter(
            x=aligned.index, y=aligned['bb_lower'], name='BOLL 下轨',
            line=dict(width=1, dash='dot', color=TRACE_COLORS['boll'])), row=1, col=1)


def _add_oscillator_traces(fig, name, result, row):
    """独立子图指标：MACD / RSI / KDJ / CCI / ADX / ATR / OBV。"""
    if result is None:
        return
    if name == 'macd':
        fig.add_trace(go.Bar(
            x=result.index, y=result['histogram'], name='MACD 柱',
            marker_color=TRACE_COLORS['macd_hist']), row=row, col=1)
        fig.add_trace(go.Scatter(
            x=result.index, y=result['macd'], name='DIF',
            line=dict(width=1.2, color=TRACE_COLORS['macd_dif'])), row=row, col=1)
        fig.add_trace(go.Scatter(
            x=result.index, y=result['signal'], name='DEA',
            line=dict(width=1.2, color=TRACE_COLORS['macd_dea'])), row=row, col=1)
    elif name == 'kdj':
        for col, label, color_key in (
                ('k', 'K', 'k'), ('d', 'D', 'd'), ('j', 'J', 'j')):
            fig.add_trace(go.Scatter(
                x=result.index, y=result[col], name=label,
                line=dict(width=1.2, color=TRACE_COLORS[color_key])), row=row, col=1)
    elif name == 'adx':
        for col, label, color_key in (
                ('adx', 'ADX', 'adx'),
                ('plus_di', '+DI', 'plus_di'),
                ('minus_di', '-DI', 'minus_di')):
            fig.add_trace(go.Scatter(
                x=result.index, y=result[col], name=label,
                line=dict(width=1.2, color=TRACE_COLORS[color_key])), row=row, col=1)
    else:
        # RSI / CCI / ATR / OBV：单列指标，输出列名与指标名一致
        fig.add_trace(go.Scatter(
            x=result.index, y=result[name],
            name=INDICATOR_LABELS[name],
            line=dict(width=1.2, color=TRACE_COLORS[name])), row=row, col=1)


def _build_figure(df, results, selected, red_up=False):
    """按K线 + 叠加指标 + 独立指标子图组装图表。"""
    selected = [s for s in (selected or []) if s in INDICATOR_LABELS]
    oscillators = [s for s in selected if s not in OVERLAY_INDICATORS]
    row_count = 1 + len(oscillators)

    # 主图与每个指标行使用固定像素高度：新增指标时只在下方追加，
    # 已有子图不会被重新分配高度（整体高度随之增加，不做压缩）。
    pixel_heights = [MAIN_ROW_HEIGHT] + [OSC_ROW_HEIGHT] * len(oscillators)
    # domain 按“扣除上下 margin 后的内部高度”分配：总高 = margin + 内容行 + 行间距，
    # 这样每个子图的像素高度才真正恒定。
    inner_height = sum(pixel_heights) + ROW_GAP_PX * len(oscillators)
    total_height = inner_height + MARGIN_TOP + MARGIN_BOTTOM
    vertical_spacing = ROW_GAP_PX / inner_height
    fig = make_subplots(
        rows=row_count, cols=1,
        shared_xaxes=True,
        vertical_spacing=vertical_spacing,
        row_heights=pixel_heights,
        subplot_titles=['K线'] + [INDICATOR_LABELS[n] for n in oscillators],
    )

    # 主图：有完整 OHLC 画蜡烛图，否则退回收盘价折线
    if {'open', 'high', 'low', 'close'}.issubset(df.columns):
        fig.add_trace(go.Candlestick(
            x=df.index,
            open=df['open'], high=df['high'], low=df['low'], close=df['close'],
            name='K线',
            **CANDLE_COLORS[bool(red_up)],
        ), row=1, col=1)
    elif 'close' in df.columns:
        fig.add_trace(go.Scatter(
            x=df.index, y=df['close'], name='收盘价',
            line=dict(color='blue')), row=1, col=1)

    # 主图叠加
    for name in selected:
        if name in OVERLAY_INDICATORS:
            _add_overlay_traces(fig, name, results.get(name), df.index)

    # 独立子图，按勾选顺序逐行排列
    for offset, name in enumerate(oscillators):
        result = results.get(name)
        if result is not None:
            result = result.reindex(df.index)
        _add_oscillator_traces(fig, name, result, row=2 + offset)

    fig.update_layout(
        height=total_height,
        # 图例改由页面上的固定高度 HTML 图例条展示：图内不画图例，
        # 避免图例换行占用绘图区高度导致 K 线位移。
        showlegend=False,
        template='plotly_white',
        hovermode='x unified',
        # 固定 uirevision：勾选/取消指标重绘时保留用户当前的缩放与平移状态
        uirevision='kline-chart',
        margin=dict(l=40, r=20, t=MARGIN_TOP, b=MARGIN_BOTTOM),
    )
    fig.update_xaxes(rangeslider_visible=False)
    return fig


def _build_legend(selected, red_up=False):
    """固定高度 HTML 图例条：颜色与图内 trace 一一对应。"""
    up_color = _RED if red_up else _GREEN
    down_color = _GREEN if red_up else _RED
    items = [html.Span([
        html.Span(style={
            'display': 'inline-block', 'width': '7px', 'height': '11px',
            'background': up_color, 'marginRight': '2px'}),
        html.Span(style={
            'display': 'inline-block', 'width': '7px', 'height': '11px',
            'background': down_color, 'marginRight': '6px'}),
        html.Span('K线'),
    ], style={'display': 'inline-flex', 'alignItems': 'center', 'marginRight': '18px'})]

    for name in [s for s in (selected or []) if s in LEGEND_ENTRIES]:
        for label, color, dashed in LEGEND_ENTRIES[name]:
            items.append(html.Span([
                html.Span(style={
                    'display': 'inline-block', 'width': '14px', 'marginRight': '4px',
                    'borderTop': f"2px {'dashed' if dashed else 'solid'} {color}",
                }),
                html.Span(label),
            ], style={
                'display': 'inline-flex', 'alignItems': 'center',
                'marginRight': '16px'}))
    return items


layout = html.Div([
    dbc.Row([
        dbc.Col([
            html.H4("指标可视化", className="mb-3"),
        ])
    ]),

    dbc.Row([
        dbc.Col([
            dbc.Card([
                dbc.CardHeader("股票选择"),
                dbc.CardBody([
                    dbc.Row([
                        dbc.Col([
                            html.Label("股票代码"),
                            dcc.Dropdown(
                                id="indicator-symbol-select",
                                options=get_available_symbols('yfinance'),
                                placeholder="选择股票",
                                value=None,
                            ),
                        ], width=4),
                        dbc.Col([
                            html.Label("数据源"),
                            dbc.Select(
                                id="indicator-source-select",
                                options=[
                                    {'label': 'yfinance', 'value': 'yfinance'},
                                    {'label': 'Futu', 'value': 'futu'},
                                ],
                                value='yfinance',
                            ),
                        ], width=3),
                        dbc.Col([
                            html.Label("时间范围"),
                            dcc.Dropdown(
                                id="indicator-period-select",
                                options=[
                                    {'label': '最近1个月', 'value': '1m'},
                                    {'label': '最近3个月', 'value': '3m'},
                                    {'label': '最近6个月', 'value': '6m'},
                                    {'label': '最近1年', 'value': '1y'},
                                    {'label': '全部', 'value': 'all'},
                                ],
                                value='6m',
                            ),
                        ], width=3),
                        dbc.Col([
                            html.Label(" "),
                            dbc.Button("加载数据", id="load-indicator-btn", color="primary", className="mt-2"),
                        ], width=2),
                    ]),
                ])
            ], className="mb-3")
        ])
    ]),

    dbc.Row([
        dbc.Col([
            dbc.Card([
                dbc.CardHeader("指标选择"),
                dbc.CardBody([
                    dbc.Checklist(
                        id="indicator-select-checklist",
                        options=AVAILABLE_INDICATORS,
                        value=[],
                        inline=True,
                    ),
                    dbc.Switch(
                        id="kline-red-up-switch",
                        label="红涨绿跌",
                        value=False,
                        className="mt-2",
                    ),
                ])
            ], className="mb-3")
        ])
    ]),

    dbc.Row([
        dbc.Col([
            dbc.Card([
                dbc.CardBody([
                    # 固定高度图例条：条目再多也只在内部横向滚动，不改变绘图区高度
                    html.Div(
                        id="kline-legend",
                        children=_build_legend([]),
                        style={
                            'height': '32px',
                            'minHeight': '32px',
                            'maxHeight': '32px',
                            'display': 'flex',
                            'alignItems': 'center',
                            'flexWrap': 'nowrap',
                            'overflowX': 'auto',
                            'overflowY': 'hidden',
                            'whiteSpace': 'nowrap',
                            'fontSize': '0.85em',
                            'color': '#495057',
                        },
                    ),
                    dcc.Graph(id="kline-chart"),
                ])
            ], className="mb-3")
        ])
    ]),
])


@callback(
    [Output("indicator-symbol-select", "options"),
     Output("indicator-symbol-select", "value")],
    Input("indicator-source-select", "value"),
    State("indicator-symbol-select", "value"),
)
def update_symbol_options(source, current_value):
    """切换数据源时，只列出该数据源本地有日线文件的代码。"""
    options = get_available_symbols(source)
    valid = {opt['value'] for opt in options}
    return options, (current_value if current_value in valid else None)


@callback(
    [Output("kline-chart", "figure"),
     Output("kline-legend", "children")],
    [Input("load-indicator-btn", "n_clicks"),
     Input("indicator-select-checklist", "value"),
     Input("kline-red-up-switch", "value")],
    [State("indicator-symbol-select", "value"),
     State("indicator-source-select", "value"),
     State("indicator-period-select", "value")],
)
def update_chart(n_clicks, selected_indicators, red_up, symbol, source, period):
    """更新K线图表与 HTML 图例条"""
    selected = selected_indicators or []

    if not symbol:
        return _message_figure("请选择股票代码后加载数据"), []

    try:
        df = load_kline_data(symbol, source)
        if df.empty:
            return _message_figure(
                f"未找到数据：{source} / {symbol} / {_KLINE_PERIOD}"), []
        df = _normalize_index(df)
        if df.empty:
            return _message_figure(f"{symbol} 数据为空"), []

        # 指标先在全量数据上计算，截取区间时不受暖机期影响
        results = {}
        for name in selected:
            try:
                results[name] = _compute_indicator(df, name)
            except Exception:
                logger.exception("计算指标失败: %s", name)
        # 图和图例共用成功计算的指标集合，失败项不占空子图、不进图例
        drawn = [name for name in selected if name in results]

        view = _slice_range(df, period)
        if view.empty:
            return _message_figure("所选时间范围内没有数据"), []
        return (_build_figure(view, results, drawn, red_up),
                _build_legend(drawn, red_up))
    except Exception as exc:
        logger.exception("生成K线图失败: %s %s", source, symbol)
        return _message_figure(f"图表生成失败：{exc}"), []
