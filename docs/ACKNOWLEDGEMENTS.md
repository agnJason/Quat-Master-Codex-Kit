# Acknowledgements And References

This project does not vendor external repositories, private skill files, local
chat exports, or private data. The references below acknowledge projects,
skills, and workflows that influenced the design and research process.

## External Projects

- [microsoft/qlib](https://github.com/microsoft/qlib)
  Inspired the separation between data, signal research, portfolio risk,
  execution, and analysis layers.
- [mementum/backtrader](https://github.com/mementum/backtrader)
  Informed event-driven backtesting, fills, and broker-like accounting thinking.
- [ricequant/rqalpha](https://github.com/ricequant/rqalpha)
  Informed replaceable components in algorithmic backtesting workflows.
- [akfamily/akshare](https://github.com/akfamily/akshare)
  Informed public data bootstrap and financial data interface usage.
- [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)
  Informed the multi-agent research pattern: bullish, bearish, technical,
  sentiment, risk, and final portfolio-review roles.
- [Fincept-Corporation/FinceptTerminal](https://github.com/Fincept-Corporation/FinceptTerminal)
  Informed financial terminal-style analytics and exploratory data surfaces.
- [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis)
  Informed daily decision-dashboard structure, news integration, hotspot
  surfaces, and push-ready workflow thinking.
- [Vibe_trading](https://github.com/search?q=Vibe_trading&type=repositories)
  Used as a named reference for conversational and iterative AI-assisted
  trading research. Canonical URL not confirmed.
- [QuantDinger](https://github.com/search?q=QuantDinger&type=repositories)
  Used as a named reference for quant research and strategy workflow ideas.
  Canonical URL not confirmed.
- [last30Days-skill](https://github.com/search?q=last30Days-skill&type=repositories)
  Used as a named reference for recent-window analysis and skill packaging
  ideas. Canonical URL not confirmed.

## Market-Analysis Skills And Methods

The following were local/custom market-analysis workflows used as research
methods. They are acknowledged as methods, not distributed as executable skill
assets in this migration package.

### serenity-alpha

News-to-alpha workflow:

```text
news -> observed demand change -> revenue/profit transmission -> small-cap elasticity -> validation path
```

Used to translate market-moving news into testable company-level alpha
hypotheses, with emphasis on observable demand, financial-statement impact,
business purity, market misclassification, and validation checkpoints.

### serenity-chokepoint-investing

Supply-chain bottleneck research workflow. Used to map end-demand shocks
backward through components, materials, equipment, capacity, customer
qualification, and market access constraints, then separate evidence from
inference and thesis from trade.

### gf-dma-health-index

Valuation and trend-health scoring workflow. Used to compare fundamental growth
speed with 20/50/100/200-day moving-average trend speed, price-to-DMA
divergence, ATR divergence, estimate revisions, and overheat risk.

### tam-adj-peg

Growth-valuation workflow. Used to adjust traditional PEG thinking by TAM
runway, quality factor, pricing power, margin durability, customer
concentration, capex intensity, and dilution risk.

### bayesian-intrinsic-growth-valuation

Bayesian valuation workflow. Used to compare market-implied growth with
posterior intrinsic growth hypotheses across contraction, mature growth, steady
growth, high-cycle growth, structural breakout, and platform expansion cases.

## Codex Research And QA Workflows

- Deep-research style source checking: primary sources first, then credible
  financial media, then local market data.
- Browser/UI QA habits for frontend changes.
- Local packaging and safety review: remove private env files, chat logs, local
  data, hidden agent state, and git object history before handoff.

## License Note

This section is an acknowledgement list, not a license grant. Before publishing
or redistributing this repository publicly, review each referenced project's
license and replace discovery/search links with exact canonical upstream URLs
when known.
