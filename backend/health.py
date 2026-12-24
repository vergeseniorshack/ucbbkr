# free signals: https://194-242-56-10.sslip.io/m/gh
"""What has quietly stopped? Judged by results (what was written, and when), not by whether a thread is alive."""
import datetime as dt
import time

import alerts
import footprint
import market
import paper
import research_jobs
from us_sessions import NY, bounds

GRACE = 3 * 3600            # seconds after the close by which the evening work should be done
STREAM_SILENCE = 900
CHECK = 600
BOOT = time.time()
SCANS = {'fixed-stock': '固定池股票扫描', 'fixed-etf': '固定池 ETF 扫描',
         'rotation-stock': '轮换股票扫描', 'rotation-etf': '轮换 ETF 扫描'}


def problems(now=None):
    """[short sentence] for each background job that is overdue; empty when all is well."""
    now = now or dt.datetime.now(NY)
    out = []
    day = paper.latest_settled(now)
    if now >= bounds(day)[1] + dt.timedelta(seconds=GRACE):
        late = [a for a in paper.all_accounts() if a['status'] == 'active' and a['last_processed'] < day.isoformat()]
        if late:
            out.append(f'{len(late)} 个模拟盘停在 {min(a["last_processed"] for a in late)}，还没处理 {day}')
        tasks = research_jobs.read_tasks(day.isoformat())
        blocked = sorted(market.conflicts(day.isoformat()))
        if blocked:
            out.append('双源价格冲突，暂时隔离 ' + '、'.join(blocked))
        for scope, name in SCANS.items():
            task = tasks.get(scope) or {}
            if research_jobs.exhausted(task):
                out.append(f"{day} 的{name}重试耗尽 · {task.get('ready',0)}/{task.get('total',0)}，等待核验补数")
            elif not research_jobs.samples_only(task) and (task.get('ready') or 0) < .8 * (task.get('total') or 1):
                out.append(f'{day} 的{name}没有完成')
    recorder = footprint.RECORDER
    if recorder.threads:        # it should be running, whether or not its stream ever connected
        last = max([BOOT] + [beat[1] for beat in recorder.heartbeat.values()])
        if time.time() - last > STREAM_SILENCE:
            out.append(f'加密货币成交记录中断超过 {STREAM_SILENCE // 60} 分钟')
    return out


def run(stop):
    """Notify on this Mac once per new problem, so a stall is noticed with no page open."""
    told = []
    while not stop.wait(CHECK):
        try:
            found = problems()
        except Exception as exc:
            found = [f'健康检查出错：{type(exc).__name__}']
        if any(x not in told for x in found):
            alerts.notify('；'.join(found)[:200], 'Vernier 后台任务停了')
        told = found
