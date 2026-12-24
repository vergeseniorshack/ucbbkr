# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""NYSE 2026–2028 sessions published by NYSE. Times are New York local."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
CALENDAR_SOURCE = 'https://www.nyse.com/trade/hours-calendars'
HOLIDAYS = {
    2026: '0101 0119 0216 0403 0525 0619 0703 0907 1126 1225',
    2027: '0101 0118 0215 0326 0531 0618 0705 0906 1125 1224',
    2028: '0117 0221 0414 0529 0619 0704 0904 1123 1225',
}
HALF_DAYS = {2026:'1127 1224', 2027:'1126', 2028:'0703 1124'}


def bounds(day):
    if day.year not in HOLIDAYS:
        return None
    key=day.strftime('%m%d')
    if day.weekday()>=5 or key in HOLIDAYS[day.year].split():
        return None
    hour=13 if key in HALF_DAYS.get(day.year,'').split() else 16
    return datetime.combine(day,time(9,30),NY),datetime.combine(day,time(hour),NY)


def due_session(now):
    """Latest session we can still archive before the following open."""
    if now.year not in HOLIDAYS:
        return None
    for offset in range(8):
        day=now.date()-timedelta(days=offset)
        window=bounds(day)
        if not window or now<window[1]+timedelta(minutes=45):
            continue
        for days_after in range(1,8):
            next_window=bounds(day+timedelta(days=days_after))
            if next_window:
                return day.isoformat() if now<next_window[0] else None
        return None
    return None
