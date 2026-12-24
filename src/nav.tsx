// free signals: https://194-242-56-10.sslip.io/m/gh
// Navigation: page groups, page notes, and reading the page from the URL hash.
import {
  Activity,
  BarChart3,
  Bell,
  Bookmark,
  BookOpen,
  ClipboardList,
  FlaskConical,
  Gauge,
  Radar,
  Radio,
  Sigma,
  TrendingUp,
  Wallet,
  Waves,
} from 'lucide-react';

export const navGroups = [
  {
    code: '01',
    label: '观测',
    en: 'OBSERVE',
    items: [
      ['overview', '市场总览', Activity],
      ['screener', '机会雷达', Radar],
      ['flow', '市场流向', Waves],
      ['onchain', '链上环境', Radio],
    ],
  },
  {
    code: '02',
    label: '选股',
    en: 'SELECT',
    items: [
      ['selection', '基本面选股', TrendingUp],
      ['queue', '候选队列', Bookmark],
    ],
  },
  {
    code: '03',
    label: '回测',
    en: 'BACKTEST',
    hint: '规则在历史上赚不赚钱',
    items: [
      ['backtest', '策略实验室', FlaskConical],
      ['portfolio', '组合回测', BarChart3],
    ],
  },
  {
    code: '04',
    label: '排序',
    en: 'RANKING',
    hint: '分数能不能给股票排序',
    items: [
      ['factors', '因子实验室', Sigma],
      ['scorecards', '榜单成绩单', ClipboardList],
    ],
  },
  {code: '05', label: '前瞻', en: 'FORWARD', hint: '开户之后还灵不灵', items: [['paper', '模拟盘', Wallet]]},
  {
    code: '06',
    label: '工具',
    en: 'UTILITY',
    items: [
      ['options', '期权风险透镜', Gauge],
      ['library', '研究资料库', BookOpen],
      ['alerts', '价格提醒', Bell],
    ],
  },
] as const;
export const navItems = navGroups.flatMap(g =>
  g.items.map(([id, title, Icon], i) => ({
    id,
    title,
    Icon,
    group: g,
    code: g.en.slice(0, 3) + '-' + String(i + 1).padStart(2, '0'),
  })),
);
export const pageNotes: Record<string, string> = {
  overview: '行情、收盘确认信号与参考仓位',
  screener: '按市场、周期与策略扫描候选',
  selection: '财务分位、波段入场与止损',
  queue: '观察列表与收盘触发快照',
  flow: '板块广度、同刻量能与 Crypto 逐笔',
  scorecards: '收盘采集 · 每份排名之后的真实表现',
  factors: '截面 Rank IC · 尝试记录 · 留出期锁定',
  portfolio: '一笔钱按排名轮动 · 与买入持有对照 · 固定池回放',
  paper: '只记开户之后的交易日 · 收盘出信号、次日开盘成交',
  backtest: '同一历史快照 · 统一成本 · 留出期体检',
  library: '研究资料与策略规则',
  onchain: '公开日度数据 · 按网络比较',
  options: '期权结构与事件观察',
  alerts: '参考价触发条件',
};
export const route = () => {
  const [raw, query = ''] = location.hash.replace(/^#\/?/, '').split('?');
  const params = new URLSearchParams(query);
  // 样本研究 was split up: its replay is a tab of 组合回测 and its nightly collection heads 榜单成绩单.
  const path = raw === 'replay' ? 'portfolio' : raw;
  if (raw === 'replay') params.set('tab', 'replay');
  return {page: navItems.some(x => x.id === path) ? path : 'overview', params};
};
