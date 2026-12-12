# BTC 下单风控预计算

BTCUSDT U 本位永续合约的**下单前风险预计算**工具：把仓位规模、强平价与缓冲、止损止盈净盈亏、盈亏比、风险预算占用在下单前算清楚，不满足风控条件直接拒绝并给出建议值。

包含三部分：

| 组成 | 说明 |
|---|---|
| `riskcalc.py` | 计算核心，纯函数、无第三方依赖，可直接被交易系统或回测框架 import |
| `scripts/` | 命令行计算器、K 线抓取、K 线截图渲染 |
| 三个 HTML 页面 | 纯前端计算器（零依赖、离线可用）、三套设计方案、freqtrade 源码级拆解 |

---

## 快速开始

```bash
# 跑单元测试
python3 -m unittest discover -s tests

# 命令行算一笔：5x、1000 USDT 保证金、3% 止损 / 6% 止盈
python3 scripts/calc_position.py \
  --side long --entry 46000 --margin 1000 --lev 5 --sl 46000 --tp 46000 \
  --sl-pct 0.03 --tp-pct 0.06 --json

# 用实时价作为开仓价
python3 scripts/calc_position.py --side long --entry-live --margin 1000 --lev 5 \
  --sl-pct 0.03 --tp-pct 0.06
```

网页版：直接用浏览器打开 `risk-precheck-designs.html`（A 交易台 / B 瑞士网格 / C 决策卡三套主题），
计算全部在本地完成，不上传任何数据。

---

## 计算口径

这些假设必须显式说明，**改参数即可适配其他场景**：

- 保证金单位 USDT，**逐仓（isolated）** 模式，名义价值 = 保证金 × 杠杆
- 手续费 = 开仓名义价值 × 开仓费率 + 平仓名义价值 × 平仓费率（默认吃单 0.05%）
- 强平价由「权益 = 维持保证金」推导，支持分层维持保证金（维持保证金率 `mmr` + 固定维持金额）
- 强平价口径与 [freqtrade](https://github.com/freqtrade/freqtrade) 的 `liquidation_price.py` 一致：
  `liq = (开仓价 ∓ 保证金/数量) / (1 ∓ (mmr + 手续费率))`，并额外加缓冲
- 分层维持保证金取自 Binance `binance_leverage_tiers.json`（BTCUSDT 共 8 档，见下）

**未计入**（真实强平会来得更早，结果只能当估算）：

- 资金费率
- 标记价格与最新成交价的偏离
- 强平手续费
- 滑点与部分成交

### BTCUSDT 分层维持保证金

| 档位 | 名义价值区间（USDT） | 维持保证金率 | 最大杠杆 |
|---|---|---|---|
| 1 | 0 – 300,000 | 0.4% | 150x |
| 2 | 300,000 – 800,000 | 0.5% | 100x |
| 3 | 800,000 – 3,000,000 | 0.65% | 75x |
| 4 | 3,000,000 – 12,000,000 | 1.0% | 50x |
| 5 | 12,000,000 – 70,000,000 | 2.0% | 25x |
| 6 | 70,000,000 – 100,000,000 | 2.5% | 20x |
| 7 | 100,000,000 – 230,000,000 | 5.0% | 10x |
| 8 | 230,000,000 – 480,000,000 | 10.0% | 5x |

---

## 三条硬性拒绝规则

1. **杠杆超档位上限** —— 按当前名义价值所在档位判定
2. **止损在强平价（含缓冲）的不利一侧** —— 还没等止损就被强平
3. **止损亏损超风险预算** —— 超了直接拒绝，并反推建议保证金

判定为「有警告」时给出需要确认的风险点，不做硬拒。

---

## 金字塔加仓模式

分多笔建仓，合并成**一个逐仓仓位**，止损止盈相对**加权均价**计算：

- 间隔口径：等差金额 / 等差百分比 / 自定义（逐笔手填开仓价）
- 仓位分配：递增 / 等量 / 等保证金 / 自定义（逐笔手填数量）
- 自定义模式下，笔数是多少就渲染多少行输入框，价格与数量两列一一对应
- 页面上有「加仓推演」动态图：逐笔画出柱子（高度 = 该笔数量，位置 = 该笔开仓价），
  绿色竖线是随加仓实时移动的加权均价，右侧小图是均价轨迹

保证金分配模型（非自定义数量模式）：总名义 = 保证金 × 杠杆，按权重 `w_i` 分配，
`Q_i = total · w_i / Σ(w_j · P_j)`；`等量 → w=1`、`等保证金 → w=1/P_i`、`递增 → w=(1+g)^i`。

---

## 目录结构

```
.
├── index.html                # 站点入口页
├── risk-precheck.html        # 单笔精简版计算器
├── risk-precheck-designs.html# 三套设计方案（A 交易台 / B 瑞士网格 / C 决策卡）
├── freqtrade-deep-dive.html  # freqtrade 架构与风控源码级拆解
├── rsi-field-guide.html      # RSI 跨市场实战手册（真实回测：加密/美股/外汇对比）
├── favicon.svg
├── fonts/                    # 自托管字体（仅 latin / latin-ext 子集）
├── klines/                   # K 线截图 + klines.js 元数据
├── riskcalc.py               # 计算核心（纯函数）
├── scripts/
│   ├── calc_position.py      # 命令行计算器
│   ├── fetch_klines.py       # 拉 K 线落 CSV（分页 + 退避重试）
│   ├── render_klines.py      # 渲染叠加 EMA20 的 K 线截图
│   ├── fetch_fonts.py        # 抓取 Google Fonts 并自托管到 fonts/
│   └── build_site.py         # 组装 site/ 发布目录，并提供本地预览
├── tests/
│   └── test_riskcalc.py      # 单元测试
└── site/                     # 构建产物（不入库）
```

`site/` 是 `python3 scripts/build_site.py` 的产物，不纳入版本库。
`fonts/` 与 `klines/` 纳入版本库：前者保证国内访问时字体不走形，后者是页面左侧 K 线列的数据来源。

---

## 部署

线上地址：<https://btc-risk-precheck.pages.dev>

页面、字体与 K 线截图全部自托管在同一域名下，静态托管，无后端、无鉴权。

```bash
# 本地预览（--host 0.0.0.0 可让同一局域网的手机访问）
python3 scripts/build_site.py --serve --port 8765 --host 0.0.0.0

# 部署到 Cloudflare Pages（需先 wrangler login）
python3 scripts/build_site.py
wrangler pages deploy site --project-name btc-risk-precheck --branch main
```

`.github/workflows/update-klines.yml` 每 2 小时重新渲染 K 线截图并推回仓库；
若要让它同时触发 Pages 重建，在 Pages 项目里连一次 GitHub 仓库，
或改用 `wrangler pages deploy` 写进该工作流。

### 国内访问

站点托管在 Cloudflare 免费网络上，**没有大陆节点**，境内访问存在抖动
（实测同一资源 3 次请求有 2 次超时）。若主要受众在国内，绑自有域名
可降低被干扰概率：子域名只需一条 CNAME 指向 `<项目>.pages.dev`，
根域名则需把 NS 改到 Cloudflare。两种方式都不需要 ICP 备案。

---

## 数据来源

- K 线与实时价：`https://data-api.binance.vision`（Binance 公开行情镜像，无需 API key）
- 分层维持保证金：`freqtrade/freqtrade` 仓库的 `binance_leverage_tiers.json`

---

## 免责声明

本项目只做下单前风险预计算，所有结果均为估算，不构成投资建议。
交易所规则、费率与资金费率会变化，请按自己账户的实际情况覆盖参数后再使用。

## License

MIT
