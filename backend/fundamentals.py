# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Public SEC company facts and point-in-time US GAAP trailing estimates."""
import datetime as dt
import json
import math
import os
import threading
import time
import urllib.request

import market

TAGS = {
    'eps': ('EarningsPerShareDiluted', 'USD/shares'),
    'income': ('NetIncomeLoss', 'USD'),
    'equity': ('StockholdersEquity', 'USD'),
}
FORMS = {'10-K', '10-Q', '10-K/A', '10-Q/A'}
_lock = threading.Lock()
_last_request = 0.0


def get_sec_json(url):
    global _last_request
    user_agent = os.environ.get('VERNIER_SEC_USER_AGENT') or os.environ.get('VECTOR_SEC_USER_AGENT') or 'Vernier Local Research/1.0 (personal quantitative research)'
    request = urllib.request.Request(url, headers={'User-Agent': user_agent, 'Accept': 'application/json'})
    with _lock:
        time.sleep(max(0, .45-(time.monotonic()-_last_request)))
        _last_request = time.monotonic()
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def fetch_company(cik):
    payload = get_sec_json(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json')
    if payload.get('cik') != cik:
        raise ValueError('SEC 申报主体不匹配')
    gaap = payload.get('facts', {}).get('us-gaap', {})
    # Keep compact SEC facts; retain original filing dates and accession numbers.
    cutoff = dt.date.today().replace(day=1)-dt.timedelta(days=365*6)
    return dict(name=payload.get('entityName'), facts={
        key: [row for row in gaap.get(tag, {}).get('units', {}).get(unit, [])
              if row.get('form') in FORMS and row.get('end', '') >= cutoff.isoformat()]
        for key, (tag, unit) in TAGS.items()
    })


def company(cik):
    return market.cached(f'sec:company-facts:v1:{cik}', 12*3600, lambda: fetch_company(cik))


def available(rows, price_day):
    """The SEC fact date has no time. Exclude same-day filings conservatively."""
    chosen = {}
    for row in rows:
        if row.get('form') not in FORMS:
            continue
        try:
            filed = dt.date.fromisoformat(row['filed'])
            end = dt.date.fromisoformat(row['end'])
            start = dt.date.fromisoformat(row['start']) if row.get('start') else None
            value = row['val']
        except (KeyError, ValueError, TypeError):
            continue
        if filed >= price_day or end > filed or (start and start > end):
            continue
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        key = start, end
        stamp = filed, row.get('accn', '')
        if key not in chosen or stamp > chosen[key][0]:
            chosen[key] = stamp, value
    return [dict(start=start, end=end, filed=stamp[0], value=value)
            for (start, end), (stamp, value) in chosen.items()]


def days(row):
    return (row['end']-row['start']).days+1


def trailing(rows):
    """Build annual and fiscal YTD bridge estimates, keyed by fiscal period end."""
    durations = [row for row in rows if row['start']]
    annual = sorted((row for row in durations if 350 <= days(row) <= 380), key=lambda x: x['end'])
    ytd = [row for row in durations if any(low <= days(row) <= high for low,high in
                                          ((75,120),(155,215),(235,310)))]
    periods = {row['end']:dict(value=row['value'], filed=row['filed'], basis_start=row['filed'],
                              method='annual') for row in annual}
    for current in sorted(ytd, key=lambda x: x['end']):
        previous = next((row for row in reversed(annual)
                         if 0 < (current['start']-row['end']).days <= 7), None)
        if previous is None:
            continue
        prior_start = previous['start']
        comparable = min((row for row in ytd
                          if abs((row['start']-prior_start).days) <= 7
                          and 351 <= (current['end']-row['end']).days <= 380
                          and abs(days(row)-days(current)) <= 12),
                         key=lambda row: (abs(days(row)-days(current)), -row['filed'].toordinal()), default=None)
        if comparable is None:
            continue
        disclosures = [x['filed'] for x in (previous, current, comparable)]
        periods[current['end']] = dict(value=previous['value']+current['value']-comparable['value'],
                                       filed=max(disclosures), basis_start=min(disclosures), method='ytd_bridge')
    return periods


def year_ago(rows, end):
    return min((day for day in rows if 351 <= (end-day).days <= 380),
               key=lambda day: abs((end-day).days-365), default=None)


def measure(company_facts, price, price_day, splits):
    rows = {key: available(values, price_day) for key,values in company_facts.items()}
    eps = trailing(rows['eps'])
    if not eps:
        raise ValueError('缺少可用的稀释每股盈利')
    end = max(eps)
    current = eps[end]
    if (price_day-end).days > 155:
        raise ValueError('最新财务期末超过 155 天')
    # After a split, old per-share facts may not be on the same basis as Yahoo prices.
    if any(current['basis_start'] <= split <= price_day for split in splits):
        raise ValueError('拆股后每股数据待对齐')
    previous_end = year_ago(eps, end)
    previous = eps[previous_end] if previous_end else None
    eps_value = current['value']
    eps_growth = None
    if (eps_value > 0 and previous and previous['value'] > 0
            and not any(previous['basis_start'] <= split <= price_day for split in splits)):
        eps_growth = 100*(eps_value/previous['value']-1)
    pe = price/eps_value if eps_value > 0 else None
    income = trailing(rows['income']).get(end)
    equity = {row['end']:row for row in rows['equity'] if not row['start']}
    past_equity = year_ago(equity,end)
    roe = None
    if income and end in equity and past_equity and min(equity[end]['value'],equity[past_equity]['value']) > 0:
        roe = 200*income['value']/(equity[end]['value']+equity[past_equity]['value'])
    filed = {'eps':current['filed'].isoformat(),
             'prior_eps':previous['filed'].isoformat() if previous else None,
             'roe':max(income['filed'],equity[end]['filed'],equity[past_equity]['filed']).isoformat() if roe is not None else None}
    return dict(pe=pe, eps=eps_value, roe=roe, growth=eps_growth,
                peg=pe/eps_growth if pe is not None and eps_growth and eps_growth>0 else None,
                period_end=end.isoformat(), filed=filed, method=current['method'])
