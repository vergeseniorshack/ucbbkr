# 参考研究与实现边界

核查时间：2026-11-22，America/Chicago。

## 图表与 TradingView

- https://www.tradingview.com/lightweight-charts/
- https://tradingview.github.io/lightweight-charts/docs
- https://www.tradingview.com/support/solutions/43000474413-i-need-access-to-your-api-in-order-to-get-data-or-indicator-values/

选用 Lightweight Charts v5.3.0（以 package-lock.json 为准），自行提供数据。会员订阅不能当作外部行情 API 授权；页面提供正常外链供用户在自己的会员界面继续研究。图表保留内置 TradingView attribution logo，并展示链接。

## chanlun_pine

- https://github.com/Ye-Yu-Mo/chanlun_pine
- https://github.com/Ye-Yu-Mo/chanlun_pine/blob/main/chanlun_core.pine
- https://github.com/Ye-Yu-Mo/chanlun_pine/blob/main/LICENSE

核查到的是 Pine v6 indicator，包含合并 K 线、分型、笔、中枢、背驰、买卖点和预判结构。仓库为 GPL-3.0。本版没有打包或逐行翻译其 Pine 源码；研究引擎独立实现了更窄的底分型 / 更高低点 / 均线过滤规则，并明确标为“缠论简化”。不声称完整移植、相同信号或已验证原仓库的收益。原版绘图索引与实时确认时点需要专项审计，不能仅从历史标签位置当成当时可成交信号。

## 付鹏参考页面

https://sites.google.com/view/fupeng715/full-page-embed

搜索工具无法直接展开页面；使用普通 HTTPS 下载公开 HTML 后读取其内嵌内容，未登录、未执行远端嵌入脚本。页面声明基准日期为 2026-11-18/19，提供多种情景切换与参数推演，参考 LSEG / CBOE / SpotGamma / Squeezemetrics 口径。出现的机构名不等于本站已获得这些实时数据或授权。

本版借鉴的仅是风险观察维度：Gamma 环境、到期与宏观事件、隐含波动率结构。没有复制静态数值作为当前数据，也没有把页面压力分数当作可验证预测。GEX 估计依赖持仓、Greek、合约乘数与持仓方向假设；仅有 OI 不能确定做市商净方向。要检验是否改善正股 / ETF 胜率，需要每个决策时点实际可得的历史期权链与事件数据，再做控制变量后的样本外对比。

## Coinbase

- https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles
- https://docs.cdp.coinbase.com/exchange/websocket-feed/channels

REST 分页请求已完成 OHLC，WebSocket ticker 只作最新价格显示。每次历史请求限定窗口并去重排序；缓存、超时、退避和新鲜度检查保证不会静默回退到合成行情，但不能保证第三方可用性。Coinbase 官方提醒历史桶可能不完整；缺失期不填造。

## 基本面选股

在「基本面选股」点击「更新财报与日线」，对 60 只固定美股更新一次可排序的收盘快照。财务数据来自 SEC EDGAR Company Facts，以已核对的固定池 CIK 请求。行情使用 Yahoo 已完成日线，要求与 SPY 最近 65 个交易日对齐。SEC 财报缓存 12 小时，请求按 0.45 秒间隔发出。可在启动环境中设置 `VERNIER_SEC_USER_AGENT`（旧名 `VECTOR_SEC_USER_AGENT` 仍可用） 声明自己的联系信息。 [SEC EDGAR API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)

| 模型 | 估值 | 质量 | 成长 | 强弱 |
| --- | ---: | ---: | ---: | ---: |
| 估值优先 | 65% | 25% | 0% | 10% |
| 质量成长 | 15% | 25% | 45% | 15% |
| 波段综合 | 25% | 25% | 15% | 35% |

- **估值**为市盈率反向行业分位。市盈率用收盘价除以估计的过去 12 个月稀释 EPS，EPS 非正时留空。**质量**为同期净利除以期初期末平均股东权益的 ROE 行业分位，要求两期权益为正。**成长**为 TTM 稀释 EPS 同比增速的行业分位，要求本期、基期 EPS 都为正。PEG 是 P/E 除以正的 EPS 增速百分数，仅用于观察。非年报期的 TTM 以最近财年加本财年累计减上年可比累计估算，EPS 受稀释股数变化影响，可与供应商口径不同。
- **强弱**为股票减 SPY 的同期 20 交易日价格涨幅在可比较池中的分位。分位用 0 至 100，平分值取并列平均名次。至少三只可比较标的才能算因子。每个模型按所列权重相加，必需因子缺失则留空。筛选要求股价 ≥5 美元，20 日成交额中位数 ≥2,000 万美元。行业为固定池的粗分组，覆盖会因缺失与财报时点变化，得分不是全市场百分位或胜率。
- 财报仅使用早于行情日期的披露，避开同日财报时间不明的问题。最近的可估计 TTM 期末距行情超过 155 天时显示待更新。如果任一 EPS 组成值可能早于已知拆股，相关估值或同比字段暂时留空。披露修订、特殊收益、回购形成的高 ROE 以及 REIT 的折旧都需结合详情阅读。
- **入场单独确认。** 使用历史回放的大盘趋势＋EMA9 浅回调规则，信号日前一交易日 SPY 高于 EMA50，个股回踩后再收过前高。确认页只在下一 NYSE 常规开盘前给出参考价。止损距离取 `max(2.2 × ATR14, 1.5% × 入场价)`，止盈目标为 2.5 倍距离。权重为可解释的研究假设，基本面排名与入场规则的联合作用仍需用新样本对照纯技术基准。

### 20 交易日选股滚动对照

在「基本面选股」查看。实验只比较排序。从当前 60 只固定池中，每 20 个交易日按当时可用的四项因子生成共同合格池。相对强弱、三个已有权重和岭回归均等额买入排名前四分之一，合格池等权基准买入全部。信号在收盘确定，下一开盘买入，第 20 个交易日收盘清仓。每期重新建仓，双边换手为买卖总额除以该期期初净值。回撤按每日收盘净值计算。单边成本分别为 15 和 30 bp，收益未计分红。

岭回归用同一期各股的因子分位和相对该期均值的收益拟合。每个信号日期权重相同，惩罚系数固定为 0.01，每期用最近 12–24 个已结算区间重估。结算日期必须严格早于新信号日期。全部候选共用日期，任一合格股缺持有期行情时整期跳过。结果归档包括训练截止日、因子权重、各模型名单、每日组合路径和输入指纹。相对强弱区间为按相邻两期成块重抽样的近似 95% 区间。

首次运行用本地 Yahoo 日线和 SEC 财报缓存。后续运行读取同一个压缩输入文件。运行前需已有固定池长日线和财报缓存。

```sh
python3 docs/experiments/rolling_selection.py --snapshot data/rolling-selection-20d.json.gz --record
```

该实验复用了已研究的历史，且使用今天的固定池，结果受历史覆盖和幸存者偏差限制。方法参考了 [Jansen 的滚动验证](https://github.com/stefan-jansen/machine-learning-for-trading/blob/main/11_ml_pipeline/README.md) 和 [Qlib 的实验归档方式](https://qlib.readthedocs.io/en/latest/component/workflow.html)。

## 候选队列与市场流向

- **候选队列。** 在基本面详情保存到命名列表，或在队列输入固定池代码。`⌘K`／`Ctrl+K` 可打开标的搜索，市场总览保留最近打开的标签页。收盘研究任务读取新快照后记录状态、评分、触发价及参考止损，每个股票和交易日最多一次本地确认提醒。页面打开时提示新确认，服务器继续运行时保存历史提醒。最近 10-K、10-Q 和 8-K 从 SEC submissions API 提取并链接申报原文，日期表示已披露时间。
- **美股广度。** 「市场流向 → 美股广度」使用 Yahoo 公开 5 分钟 K 线，仅比较 SPY 与股票共同、已结束的常规时段。截至同一 5 分钟时点的累计量除以最近 20 个完整常规交易日同一时点累计量的中位数。历史半日市、缺失片段和不足 20 个完整基线的行不参与相对量计算。板块显示覆盖、上涨下跌数量、中位涨跌和可展开的条件。采集范围为固定池 60 只，手动更新并归档。 [Order Flow Board 的分时量能与广度设计](https://github.com/Allencake/order-flow-board)
- **Crypto。** 启动采集后，服务器通过 Coinbase Exchange 的公开 matches、level2_batch 和 heartbeat 获取 BTC、ETH、SOL 现货成交与盘口。按主动买卖美元成交额计算 Delta，滚动显示 CVD、20 根基线的 Delta Z 值、波段成交价位分布与背离的拐点及确认时点。Level 2 滚动显示买卖各 12 档。缺失成交 ID 后从下一个完整分钟重新累计。Kraken 永续 OI 与标记价单独归档，以相同合约约 15 分钟前的快照计算变化。 [Coinbase WebSocket](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels) · [Kraken Futures](https://docs.kraken.com/api/)
- 成交分钟、OI 和美股盘面快照按来源、标的和时间保存到 SQLite 的 `flow_archive`。盘口展示是当前状态。Crypto 成交分钟同时记载本地收到该分钟的时间，历史美股 5 分钟 K 线缺少对应的接收时点。期权墙仍依赖有明确使用权的数据源。
- 同刻相对量初步对照使用有完整数据的 58 只股票，2026-10-02 至 2026-11-25 共 39 个执行日。两组使用相同的 SPY 趋势、EMA9 浅回调、组合风控和成本。基准净收益 +3.72%，10 笔，最大回撤 0.92%。新增收盘同刻相对量 ≥1 倍条件后净收益 +1.75%，8 笔，最大回撤 1.43%。属于短样本回看，当前保留相对量作为观察与排序。


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
