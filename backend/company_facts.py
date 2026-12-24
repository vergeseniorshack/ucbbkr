# free signals: https://194-242-56-10.sslip.io/m/gh
"""Annual company facts for the factor lab, from the SEC's public XBRL frames (one request = one item, all filers).

    python3 backend/company_facts.py            # download what is missing (about 200 requests, a few minutes)

Frames carry no filing date, and a later annual report that restates a year replaces its first-reported value.
So every value is used only LAG days after its fiscal period ended, and small restatements can leak in.
Companies are matched to tickers by their exact normalised name (the SEC's ticker list needs a contact e-mail).
"""
import bisect
import datetime as dt
import re
import sys
import time
import urllib.error
from array import array
from collections import defaultdict
from itertools import repeat
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fundamentals  # noqa: E402
import market  # noqa: E402
from selection import CIKS  # noqa: E402

NAN = float('nan')
LAG = 120               # days after the period end before a value is used (10-K deadline: 60 to 90 days)
SHARES_LAG = 30         # cover-page share counts are dated just before the filing
STALE = 550             # days after the period end when a value is dropped
FIRST, LAST = 2010, 2025
REVENUE = ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet')
COST = ('CostOfRevenue', 'CostOfGoodsAndServicesSold', 'CostOfGoodsSold')
FLOWS = dict(gross_profit='GrossProfit', net_income='NetIncomeLoss',
             cash_flow='NetCashProvidedByUsedInOperatingActivities',
             repurchase='PaymentsForRepurchaseOfCommonStock', issuance='ProceedsFromIssuanceOfCommonStock')
FIELDS = {
    'gross_profit': '财报：全年毛利（缺失时用营收减成本）', 'net_income': '财报：全年净利润',
    'cash_flow': '财报：全年经营现金流', 'repurchase': '财报：全年回购金额（没有则为 0）',
    'issuance': '财报：全年增发金额（没有则为 0）', 'assets': '财报：年底总资产',
    'mcap': '市值：最近公布的股本 × 当天价格',
}


def requests():
    """(taxonomy, tag, unit, period) for every frame the fields need."""
    out = []
    for year in range(FIRST, LAST + 1):
        for tag in FLOWS.values():
            out.append(('us-gaap', tag, 'USD', f'CY{year}'))
        for tag in REVENUE + COST:
            if tag in ('SalesRevenueNet', 'CostOfGoodsSold') and year > 2018:
                continue
            if tag in (REVENUE[0], COST[1]) and year < 2017:
                continue
            out.append(('us-gaap', tag, 'USD', f'CY{year}'))
    out += [('us-gaap', 'Assets', 'USD', f'CY{y}Q4I') for y in range(FIRST - 1, LAST + 1)]
    out += [('dei', 'EntityCommonStockSharesOutstanding', 'shares', f'CY{y}Q{q}I')
            for y in range(FIRST + 1, LAST + 2) for q in (1, 3) if (y, q) <= (2026, 3)]
    return out


def key(item):
    return 'secframe:v1:' + ':'.join(item)


def fetch(item):
    taxonomy, tag, unit, period = item
    try:
        data = fundamentals.get_sec_json(f'https://data.sec.gov/api/xbrl/frames/{taxonomy}/{tag}/{unit}/{period}.json')
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        data = dict(data=[])                        # nobody filed this item for this period
    return dict(rows=[[x['cik'], x['end'], x['val']] for x in data['data']],
                names={str(x['cik']): x['entityName'] for x in data['data']} if tag == 'Assets' else {})


def download():
    missing = [x for x in requests() if market.peek(key(x)) is None]
    print(f'共 {len(requests())} 项，缺 {len(missing)} 项', flush=True)
    for i, item in enumerate(missing, 1):
        market.cached(key(item), 10 * 365 * 86400, lambda: fetch(item))
        if i % 20 == 0:
            print(f'{i}/{len(missing)}', flush=True)
    print('完成', flush=True)


# ---------------------------------------------------------------- ticker matching

NOISE = re.compile(r'\b(common stock|common shares?|ordinary shares?|(class|series) [a-c]|american depositary (shares|receipts)|'
                   r'depositary (shares|receipts)|shares of beneficial interest|each representing.*|par value.*|no par.*)\b')
LEGAL = {'inc', 'incorporated', 'corp', 'corporation', 'co', 'company', 'companies', 'ltd', 'limited', 'plc', 'llc', 'lp',
         'l', 'p', 'sa', 'nv', 'ag', 'se', 'the', 'new', 'and', 'of', 'trust'}


def normal(name):
    """Company name without legal form, share class, punctuation or spaces."""
    text = re.sub(r'\([^)]*\)|/[a-z]{2,4}/?\s*$', ' ', (name or '').lower().split(' - ')[0])
    text = NOISE.sub(' ', re.sub("['\u2019\u2018`]", '', text))
    return ''.join(w for w in re.sub(r'[^a-z0-9 ]', ' ', text).split() if w not in LEGAL)


def mapping():
    """{symbol: cik} by exact normalised name. Parents and subsidiaries filing together share a name, but only
    the parent has a full history, so the longest one is used. When several listed symbols and several filers share a name, none is used."""
    names, years = {}, defaultdict(int)
    for year in range(LAST, FIRST - 2, -1):
        for cik, name in (market.peek(key(('us-gaap', 'Assets', 'USD', f'CY{year}Q4I'))) or {}).get('names', {}).items():
            years[int(cik)] += 1
            if year > LAST - 3:
                names.setdefault(int(cik), name)        # the latest name
    owners = defaultdict(dict)
    for cik, name in names.items():
        owners[normal(name)][cik] = years[cik]
    listed = defaultdict(list)
    for x in (market.peek('directory:v2:us') or {}).get('items', []):
        if x.get('asset') == 'stock':
            listed[normal(x.get('name'))].append(x)
    out = {}
    for name, items in listed.items():
        hits = owners.get(name)
        if not name or not hits:
            continue
        classes = all(re.search(r'\bclass [a-c]\b', x['name'].lower()) for x in items)
        if len(hits) == 1 or len(items) == 1 or classes:
            cik = max(hits, key=hits.get)
            out.update({x['symbol']: cik for x in items})
    out.update({symbol: cik for symbol, cik in CIKS.items()})        # checked by hand for the fixed pool
    return out


# ---------------------------------------------------------------- point-in-time arrays

def _rows(taxonomy, tag, unit, periods):
    """{cik: [(end, value)]} over the given periods, one value per period end (last one wins)."""
    out = defaultdict(dict)
    for period in periods:
        for cik, end, value in (market.peek(key((taxonomy, tag, unit, period))) or {}).get('rows', []):
            out[cik][end] = float(value)
    return out


def annual(tag):
    return _rows('us-gaap', tag, 'USD', [f'CY{y}' for y in range(FIRST, LAST + 1)])


def _steps(values, days, lag, stale):
    """Per-date value: the latest known figure, or NaN before any or once too old."""
    ends = sorted(values)
    available = [(dt.date.fromisoformat(e) + dt.timedelta(days=lag)).isoformat() for e in ends]
    out = array('d', repeat(NAN, len(days)))
    for i, day in enumerate(days):
        k = bisect.bisect_right(available, day) - 1
        if k >= 0 and (dt.date.fromisoformat(day) - dt.date.fromisoformat(ends[k])).days <= stale:
            out[i] = values[ends[k]]
    return out


def arrays(panel, name):
    """One array per panel symbol; NaN where the figure is not known or the company has no match."""
    ciks = mapping()
    days = panel.dates
    blank = array('d', repeat(NAN, panel.T))
    if name == 'mcap':
        rows = _rows('dei', 'EntityCommonStockSharesOutstanding', 'shares', [f'CY{y}Q{q}I' for y in range(FIRST + 1, LAST + 2) for q in (1, 3)])
        out = []
        for s, symbol in enumerate(panel.symbols):
            counts = rows.get(ciks.get(symbol)) or {}
            at = {}                     # shares in today's split units: count on its own date x later splits
            for end, count in counts.items():
                i = bisect.bisect_left(days, end)
                while i < panel.T and not panel.close[s][i] > 0:
                    i += 1
                if i < panel.T:
                    at[end] = count * panel.raw_close[s][i] / panel.close[s][i]
            shares = _steps(at, days, SHARES_LAG, STALE)
            # Some filers report thousands as units: no company turns over a tenth of itself every day.
            out.append(array('d', (x * c if x * c > 10 * v / 20 else NAN
                                   for x, c, v in zip(shares, panel.close[s], panel.traded[s]))))
        return out
    if name == 'assets':
        facts = _rows('us-gaap', 'Assets', 'USD', [f'CY{y}Q4I' for y in range(FIRST - 1, LAST + 1)])
    elif name == 'gross_profit':
        facts = annual(FLOWS['gross_profit'])
        revenue, cost = defaultdict(dict), defaultdict(dict)
        for target, tags in ((revenue, REVENUE), (cost, COST)):
            for tag in tags:
                for cik, values in annual(tag).items():
                    for end, value in values.items():
                        target[cik].setdefault(end, value)
        for cik, values in revenue.items():
            for end, value in values.items():
                if end in cost.get(cik, {}):
                    facts.setdefault(cik, {}).setdefault(end, value - cost[cik][end])
    else:
        facts = annual(FLOWS[name])
        if name in ('repurchase', 'issuance'):      # an item a company did not report is zero, if it reported a year at all
            for cik, values in annual(FLOWS['net_income']).items():
                for end in values:
                    facts.setdefault(cik, {}).setdefault(end, 0.0)
    return [_steps(facts[c], days, LAG, STALE) if (c := ciks.get(x)) in facts else blank for x in panel.symbols]


if __name__ == '__main__':
    download()
