# Stock analyser

Personal, long-term research on NSE stocks. It rates a company's fundamentals, checks its filings for red flags, and tells you whether a fall in the price looks like just a dip.

It downloads only prices. You save the other files yourself, because NSE's terms ban automated downloads and Screener has no API.

## Use

1. On [screener.in](https://www.screener.in) (free account), open a company and click **Export to Excel**.
2. Save it as `data\screener\<NSE symbol>.xlsx`, for example `data\screener\TCS.xlsx`.
3. For a bank, also add its figures to `data\banks.csv` (see [Banks](#banks)).
4. To compare with the sector, save two NSE files in `data\nse`, keeping their names:
   - `ind_close_all_<date>.csv`: **Daily Snapshot (csv)** on [All Reports](https://www.nse.in/all-reports). Save a new one each month.
   - `ind_nifty500list.csv`: **Download List of Nifty 500 Stocks (.csv)** on the [Nifty 500 page](https://www.nse.in/static/products-services/indices-nifty500-index).
5. For the [red-flag checks](#red-flags), save these in `data\nse` under any name:
   - Each company's filings: on [Announcements](https://www.nse.in/companies-listing/corporate-filings-announcements), pick **Equity**, type the company, choose **1Y**, then **Download (.csv)**.
   - Pledged shares, one file for all companies: **Download (.csv)** on [Pledged Data](https://www.nse.in/companies-listing/corporate-filings-pledged-data).
6. For daily prices and the [dip check](#dips), get a free [Alpha Vantage key](https://www.alphavantage.co/support/#api-key). Save it from this folder in PowerShell:

   ```
   Set-Content data\alphavantage_key.txt YOUR_KEY
   ```

7. From this folder run:

   ```
   uv run --python 3.12 --no-project python -m analyser
   ```

   Run it in the morning, when the previous trading day's stock and fund prices are both out.

Keep the files fresh:

- Screener export: save it again after each quarterly result; an outdated file gives "No call".
- Filings: at least once a month. Pledged data: at least every 90 days. Older files leave the red-flag checks incomplete, which lowers a "Buy". Overlapping files are fine.

Git ignores `data\`. That keeps your key private, and Screener's terms don't allow sharing its data.

## Banks

Copy a bank's latest ratios from its quarterly results release into `data\banks.csv`:

```
symbol,quarter,gross_npa,net_npa,capital_ratio
HDFCBANK,Q2FY27,1.11,0.37,18.9
```

`Q2FY27` is July to September 2026. `capital_ratio` is the total capital adequacy ratio. All three ratios are percentages.

A company counts as a bank only if it's in this file. Other financial companies, such as NBFCs and insurers, show "Not rated".

## How a call is made

Each business is rated on four areas. Strong needs three strong areas and no weak one; two weak areas make it Weak.

| Companies | Banks |
|---|---|
| Growth: revenue and profit | Growth: profit per share |
| Returns: return on capital employed | Returns: return on assets |
| Debt: borrowings and interest cover | Bad loans: net NPA |
| Cash: operating cash against profit | Capital: total capital ratio |

The price is P/E, or price-to-book for a bank, against the stock's own 5-year median and its sector index. With an Alpha Vantage key it uses the latest share price; without one, the price in the Screener export.

| Business | Price | If you own it | If you're watching |
|---|---|---|---|
| Strong | Cheap or Fair | Hold, OK to add | Buy |
| Strong | Expensive or unknown | Hold, don't add | Wait |
| Average | Any | Hold, watch | Wait |
| Weak | Any | Consider selling | Avoid |
| Missing or outdated data | Any | No call | No call |

Three things lower "Buy" to "Wait" and "Hold, OK to add" to "Hold, don't add". None of them triggers a sell:

- a red flag
- a red-flag check that isn't complete
- an unexplained sharp fall in the last 4 weeks (see [Dips](#dips))

Cut-offs are at the top of `analyser\scorecard.py` and `analyser\dips.py`, and red-flag rules at the top of `analyser\redflags.py`.

## Dips

A stock is in a dip when it's at least 10% below its highest weekly close of the last 13 weeks. If it fell 8% or more in one of the last 4 weeks, being 8% below is enough.

The fall is then compared with index funds for the stock's sector and the whole market. For a Strong business whose red-flag checks are complete and clear, it says:

| What else fell | Message |
|---|---|
| The sector and the whole market | Strong company, just a dip. Don't worry. |
| Only the sector | Check whether the sector's problem will last. |
| Neither, or much less than the stock | Strong so far, but look into this before you buy more. |

- An index explains a fall if it fell at least half as much and the gap is under 10 percentage points. It also has to explain every week in which the stock fell 8% or more.
- The sector is checked first. A stock that falls much more than its sector needs a look, even if the whole market is down.
- A week's fall of 8% or more that isn't explained holds back a "Buy" for 4 weeks, or until the stock is out of the dip.
- A Weak business in a dip gets "Avoid it, or consider selling". If it's up 10% or more in 13 weeks, the message says the business doesn't back the rally.

What to know before you rely on it:

- "Just a dip" is a reason not to panic, not a reason to buy more. In a price test on 49 large companies from 2014 to 2021, a stock that dipped with the market was as likely to lag it over the next year as to beat it.
- It compares prices, not news. Bad news about a company can look like a market dip if the whole market is falling too.
- If a stock falls 30% or more in a week, or rises 50% or more, it says "can't say", because that may be a bonus, split or demerger.
- A free key covers 25 stocks a day, for personal, non-commercial use. With more stocks, the ones with the oldest prices go first.
- Stock prices are from BSE, looked up by NSE symbol. A stock with a different symbol on BSE gets no dip check.
- Fund prices are from [mfapi.in](https://www.mfapi.in). Sectors with no suitable fund, such as capital goods and telecom, are compared with the whole market only. The power fund tracks the BSE Power index.
- Highs are weekly closes, adjusted for dividends and bonuses, so they won't match the 52-week high in your broker's app.

## Red flags

These count as red flags, from the last 12 months of filings:

- The chair, managing director, CEO, CFO, an independent director or the auditor resigned.
- A filing under a heading for fraud, defaults, forensic audits, audit qualifications, late results, restated accounts, restructured debt or unpaid penalties. A payment default or forensic audit counts under any heading. For a bank, fraud filings are only listed, because they're mostly about borrowers.
- NSE asked the company to explain a news report about a probe, raid, arrest, fraud, sacking or similar.
- More than 25% of the promoters' shares are pledged or otherwise tied up.

"Worth a look" lists vaguer filings, such as orders, litigation, legal reviews and resignations with no name. They don't change the call.

The rules only match words, so open the filing before you act. For example, a company that was the victim of a fraud is flagged too. They also miss news that NSE didn't ask the company about, and "Rumour Verification" filings, whose summaries rarely say what the rumour was.

"NOT CHECKED" lists what's missing:

- No filings for 60 days, or for the latest 30, counts as a gap. A small company can really be that quiet, and a newly listed one has no older filings, so check its NSE page.
- NSE's pledged-data file leaves out some companies. Look up "Pledged percentage" on Screener for those.

## Not built yet

- Rules for NBFCs, insurers and other financial companies
- Groww holdings, an automatic daily run with an email, RBI and SEBI announcements, news, Reddit

## Tests

```
uv run --python 3.12 --no-project python -m unittest
```
