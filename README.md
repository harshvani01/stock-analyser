# Stock analyser

Personal, long-term research on NSE stocks. Step 1 (this): a fundamentals scorecard.

It reads only files you save yourself. NSE's terms ban automated downloads, and Screener has no API.

## Use

1. On [screener.in](https://www.screener.in) (free account), open a company and click **Export to Excel**.
2. Save it as `data\screener\<NSE symbol>.xlsx`, for example `data\screener\TCS.xlsx`.
3. For a bank, also add its figures to `data\banks.csv` (see [Banks](#banks)).
4. To compare with the sector, save two NSE files in `data\nse`, keeping their names:
   - `ind_close_all_<date>.csv`: **Daily Snapshot (csv)** on [All Reports](https://www.nse.in/all-reports). Save a new one each month.
   - `ind_nifty500list.csv`: **Download List of Nifty 500 Stocks (.csv)** on the [Nifty 500 page](https://www.nse.in/static/products-services/indices-nifty500-index).
5. From this folder run:

   ```
   uv run --python 3.12 --no-project python -m analyser
   ```

Save the export again after each quarterly result; an outdated file gives "No call".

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

Cut-offs are at the top of `analyser\scorecard.py`.

| Business | Price | If you own it | If you're watching |
|---|---|---|---|
| Strong | Cheap or Fair | Hold, OK to add | Buy |
| Strong | Expensive or unknown | Hold, don't add | Wait |
| Average | Any | Hold, watch | Wait |
| Weak | Any | Consider selling | Avoid |
| Missing or outdated data | Any | No call | No call |

## Not built yet

- Red flags (auditor or board resignations, investigations, pledged shares)
- Rules for NBFCs, insurers and other financial companies
- Groww holdings, daily prices and dip check, news, email, Reddit

## Tests

```
uv run --python 3.12 --no-project python -m unittest
```
