# Stock analyser

Personal, long-term research on NSE stocks. So far: a fundamentals scorecard and red-flag checks.

It reads only files you save yourself. NSE's terms ban automated downloads, and Screener has no API.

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
6. From this folder run:

   ```
   uv run --python 3.12 --no-project python -m analyser
   ```

Keep the files fresh:

- Screener export: save it again after each quarterly result; an outdated file gives "No call".
- Filings: at least once a month. Pledged data: at least every 90 days. Older files leave the red-flag checks incomplete, which lowers a "Buy". Overlapping files are fine.

Git ignores `data\`, because Screener's terms don't allow sharing its data.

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

The price is P/E, or price-to-book for a bank, against the stock's own 5-year median and its sector index.

| Business | Price | If you own it | If you're watching |
|---|---|---|---|
| Strong | Cheap or Fair | Hold, OK to add | Buy |
| Strong | Expensive or unknown | Hold, don't add | Wait |
| Average | Any | Hold, watch | Wait |
| Weak | Any | Consider selling | Avoid |
| Missing or outdated data | Any | No call | No call |

A red flag, or a red-flag check that isn't complete, lowers "Buy" to "Wait" and "Hold, OK to add" to "Hold, don't add". It never triggers a sell.

Cut-offs are at the top of `analyser\scorecard.py`, and red-flag rules at the top of `analyser\redflags.py`.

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
- Groww holdings, daily prices and dip check, RBI and SEBI announcements, news, email, Reddit

## Tests

```
uv run --python 3.12 --no-project python -m unittest
```
