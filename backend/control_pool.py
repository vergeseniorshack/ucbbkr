# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Versioned starting cohorts; keep membership fixed between replay runs."""
VERSION = 'us-swing-control-v1'
SECTORS = {
    '科技': 'AAPL MSFT NVDA AMD ORCL AVGO',
    '通信': 'GOOGL META NFLX DIS TMUS VZ',
    '金融': 'JPM BAC GS MS V MA',
    '医疗': 'UNH JNJ LLY ABBV MRK PFE',
    '工业': 'CAT DE GE HON UPS RTX',
    '可选消费': 'AMZN TSLA HD LOW MCD NKE',
    '必需消费': 'WMT COST PG KO PEP',
    '能源': 'XOM CVX COP SLB OXY',
    '公用事业': 'NEE DUK SO AEP EXC',
    '材料': 'LIN APD FCX NUE NEM',
    '地产': 'PLD AMT EQIX O',
}
STOCKS = {s: group for group, symbols in SECTORS.items() for s in symbols.split()}
ETFS = {
    **dict.fromkeys('SPY QQQ IWM DIA'.split(), '美国宽基'),
    **{symbol: sector for symbol, sector in zip(
        'XLK XLC XLF XLV XLI XLY XLP XLE XLU XLB XLRE'.split(), SECTORS
    )},
}
POOLS = {'stock': STOCKS, 'etf': ETFS}
