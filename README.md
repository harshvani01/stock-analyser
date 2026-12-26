# Stock analyser

Personal, long-term research on NSE stocks. It rates a company's fundamentals, looks for red flags in its filings and in RBI and SEBI announcements, lists recent headlines and what other investors say, and tells you whether a fall in the price looks like just a dip.

It's a web page that runs on your own computer. It checks your stocks every morning, can email you what's new, and keeps the past results. Everything it uses is free.

## Run it

You need [Docker](https://docs.docker.com/get-started/get-docker/) or [Podman](https://podman.io). With Podman, type `podman` instead of `docker`.

```
docker run -d --name stocks -p 127.0.0.1:8000:8000 -v stock-data:/data --restart unless-stopped ghcr.io/harshvani01/stock-analyser
```

Then open <http://localhost:8000>.

To update it, run these two commands, then the one above again. Your stocks, files and results are kept in the `stock-data` volume.

```
docker pull ghcr.io/harshvani01/stock-analyser
docker rm -f stocks
```

- The page has no login. Keep the `127.0.0.1` part, which stops other computers from opening it.
- It starts again whenever Docker does. With Podman on Windows or a Mac, run `podman machine start` and `podman start stocks` after restarting your computer.
- `docker exec stocks python -m analyser --data /data` checks your stocks and prints the results in the terminal.
- Run your own copy instead of sharing one. Screener, Alpha Vantage and BusinessLine only allow personal use, and ValuePickr's posts can't be used to make money.

To run it without a container, install [uv](https://docs.astral.sh/uv/) and run this from this folder:

```
uv run --python 3.12 --no-project python -m analyser.web
```

It then keeps everything in `data\`, which git ignores, so your key and Screener's data don't get shared.

## Use

1. Type a company's name or NSE symbol, then pick a suggestion or press **Add**. If several fit, it asks [which one you mean](#finding-a-company). For ideas, see [Find stocks](#finding-stocks). [News](#news) from RBI, SEBI and BusinessLine and [what investors say](#what-investors-say) work straight away.
2. Upload its Screener export, the first file below. Until you do, the stock shows "Not rated". To add many stocks at once, skip step 1 and upload all their exports on the home page, because each file says which company it's for.
3. For a bank, also type in its [latest ratios](#banks).
4. For daily prices and the [dip check](#dips), get a free [Alpha Vantage key](https://www.alphavantage.co/support/#api-key) and save it in **Settings**.
5. If you own any, upload your [holdings](#stocks-you-own) or type them on each stock's page. You then see what they're worth, and only the call that matters to you.
6. To get the results by email, set up the [morning email](#morning-email) in **Settings**.

The other files are for the red-flag checks and sector comparisons. You download them all yourself, because NSE's terms ban automated downloads and Screener has no API.

| File | What it's for | Where to get it | Where to upload it | Get a new one |
|---|---|---|---|---|
| Screener export | Fundamentals and price | [screener.in](https://www.screener.in) (free account): open the company, then **Export to Excel** | The home page or the stock's page | After each quarter's results |
| Holdings | [Stocks you own](#stocks-you-own) | Groww: Profile, Reports, Holdings, then **Stocks - Holdings Statement**. Zerodha's [Console](https://console.zerodha.com): Portfolio, Holdings, then **Download: XLSX** | The home page | After you buy or sell |
| NSE filings | [Red flags](#red-flags) | [Announcements](https://www.nse.in/companies-listing/corporate-filings-announcements): pick **Equity**, type the company, choose **1Y**, then **Download (.csv)** | The stock's page | Every month |
| Pledged shares | [Red flags](#red-flags) | [Pledged Data](https://www.nse.in/companies-listing/corporate-filings-pledged-data): **Download (.csv)** | Settings | Every 3 months |
| Index figures | P/E and P/B of each sector | [All Reports](https://www.nse.in/all-reports): **Daily Snapshot (csv)** | Settings | Every month |
| Nifty 500 list | The sector of each stock | [Nifty 500 page](https://www.nse.in/static/products-services/indices-nifty500-index): **Download List of Nifty 500 Stocks (.csv)** | Settings | Twice a year |

An outdated Screener export gives "No call". Old filings or pledged shares leave the red-flag checks incomplete, which lowers a "Buy".

Your stocks are checked whenever you add something, and every morning at 8:00, when the previous trading day's stock and fund prices are both out. If it was off at 8:00, it checks them a minute after it starts. SEBI's and BusinessLine's feeds only go back a few days, so leaving it off for longer leaves holes in the [news](#news).

## Finding a company

You don't need the exact name. Small spelling mistakes, old names and well-known brands work too: "asain paints" finds Asian Paints, "zomato" finds Eternal and "royal enfield" finds Eicher Motors. If it isn't clear which company you mean, it shows the closest ones to pick from. "hdfc", for example, could be HDFC Bank, HDFC Life or HDFC AMC.

- It only knows companies listed on NSE, and a new one may be missing at first. You can add that by hand on the page that says it wasn't found.
- The names and sectors come from [FinanceDatabase](https://github.com/JerBouma/FinanceDatabase), under the MIT licence. A copy comes with the program, and it downloads a newer one every week.
- FinanceDatabase often keeps a company's old name after it changes. RBI and SEBI announcements are matched by the full name, so if a stock shows an old one, add the new one to `RENAMED` in `analyser\companies.py`. Missing brands go in `ALIASES` in `analyser\names.py`.

## Finding stocks

**Find stocks**, at the top of every page, has two ways to start:

- **Strong companies** has links to three searches on Screener: all strong companies, the ones whose price has dropped more than 20% from its highest in a year, and the ones with a lower P/E than usual. Sign in there, export the companies you like, and upload the files together. The program doesn't read Screener by itself.
- **Large companies** lists about 120 of them by sector. Tick the ones you want to follow. Each needs its Screener export to be rated.

The searches use the same cut-offs as the [ratings](#how-a-call-is-made) for growth, return on capital and debt, but have no test for cash, so a company in them isn't always rated Strong. They leave out companies worth less than ₹5,000 crore, and banks. To change them, edit `STRONG_ONES` in `analyser\pages.py`.

## Stocks you own

The home page lists these first, with what they're worth, your gain or loss, and how much of your money is in each one. The call is the one for owners, such as "Hold, don't add", and only changes to that one are listed.

Holdings files from Groww and Zerodha work. With another broker, type the number of shares and the average price you paid on each stock's page.

- Every company in the file is added to your stocks. Funds, bonds and companies that aren't on NSE are left out.
- A new file replaces the last one from the same broker, and what you typed for the stocks in it.
- Do it again after you buy or sell, and after a bonus or a split, which gives you more shares at a lower price. If a price has fallen by a quarter or more since you entered your shares, it asks for them again, because the loss may not be real.
- Dividends, charges and taxes aren't counted. Without an Alpha Vantage key, it uses the price in your broker's file.
- Your holdings stay in the data folder, except for what the [morning email](#morning-email) says about them. They never change a call.

## Morning email

After the check at 8:00, this sends you one email with what's new since the last one, and where each of your stocks stands. To turn it on, add the mail account to send it from in **Settings**.

- Gmail needs an [app password](https://myaccount.google.com/apppasswords) instead of your normal one. You can make one after you turn on 2-Step Verification. Google cancels it when you change your password, so then you need a new one.
- Yahoo and iCloud also need an app password. An Outlook.com or Hotmail address can receive the email but can't send it, because Microsoft doesn't take passwords from other programs.
- An app password can open your whole mailbox, and it's kept in the data folder without encryption. A separate mail account just for sending these is safer.
- It says how many shares you own and what they're worth, which your mail provider can see.
- If it can't be sent, the home page says why, and it tries again every hour for a few hours.
- If your computer is off at 8:00, the email comes once it's on again.

## Banks

A bank shows "Not rated" until you've added both its Screener export and its latest ratios. Copy the ratios from its quarterly results release into **Bank figures** on its page. `Q2FY27` is July to September 2026. The capital ratio is the total capital adequacy ratio.

A company counts as a bank only once its ratios are saved. Other financial companies, such as NBFCs, insurers, brokers and payment companies, show "Not rated".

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

For a Strong but Expensive stock, its page also says at about what share price it would be Fair on today's figures. That price rises as the business grows.

Companies that report only every six months, like most on NSE's SME platform, also get "No call", because these rules need the last four quarters.

Three things lower "Buy" to "Wait" and "Hold, OK to add" to "Hold, don't add". None of them triggers a sell:

- a red flag
- a red-flag check that isn't complete
- an unexplained sharp fall in the last 4 weeks (see [Dips](#dips))

Three more rows only add information. They never change the call:

- **Latest quarter**: revenue and profit against the same quarter a year earlier. For a bank, it's net interest income and profit. If other income changed a lot, it also shows profit before tax without it, because that's where one-off gains and losses end up.
- **Next results**: when they're due, which is when to get a new Screener export.
- **Growth needed**: how fast profit has to grow for today's price to return 12% a year over 10 years, dividends included, next to how fast it has grown so far. 12% is about what Nifty 50 index funds have returned since 2013. It assumes the P/E ends up at 20, or at the stock's 5-year median if that's lower, and that the last four quarters' profit was normal. So don't rely on it after a one-off gain or loss, or for businesses whose profits swing a lot, such as metals.

**The charts** show up to 10 years of revenue, profit and share price, so you can see whether the business kept growing while the price fell. For a bank they show profit and book value per share instead of revenue and profit, because a merger makes its totals jump. "Latest" is the last four quarters, or the latest price. With an Alpha Vantage key you also see the weekly prices of the last year, drawn between the lowest and the highest one, so even a small fall can look big. They never change the call either.

Cut-offs are at the top of `analyser\scorecard.py` and `analyser\dips.py`, and red-flag rules at the top of `analyser\redflags.py` and `analyser\news.py`. If a stock's news is missed or isn't about it, change the names in `analyser\names.py`.

## Dips

A stock is in a dip when it's at least 10% below its highest weekly close of the last 13 weeks. If it fell 8% or more in one of the last 4 weeks, being 8% below is enough.

The fall is then compared with index funds for the stock's sector and the whole market. For a Strong business whose red-flag checks are complete and clear, with no serious headline and no weaker quarter, it says:

| What else fell | Message |
|---|---|
| The sector and the whole market | Strong company, just a dip. Don't worry. |
| Only the sector | Check whether the sector's problem will last. |
| Neither, or much less than the stock | Strong so far, but look into this before you buy more. |

- An index explains a fall if it fell at least half as much and the gap is under 10 percentage points. It also has to explain every week in which the stock fell 8% or more.
- A quarter is weaker if profit was at least 5% lower than a year earlier, with or without other income. The message is then "probably just a dip, but look at its latest quarter first".
- The sector is checked first. A stock that falls much more than its sector needs a look, even if the whole market is down.
- A week's fall of 8% or more that isn't explained holds back a "Buy" for 4 weeks, or until the stock is out of the dip.
- A Weak business in a dip gets "Avoid it, or consider selling". If it's up 10% or more in 13 weeks, the message says the business doesn't back the rally.

What to know before you rely on it:

- "Just a dip" is a reason not to panic, not a reason to buy more. In a price test on 49 large companies from 2014 to 2021, a stock that dipped with the market was as likely to lag it over the next year as to beat it.
- It compares prices only. Bad news about a company can look like a market dip if the whole market is falling too, so check the [headlines](#news).
- If a stock falls 30% or more in a week, or rises 50% or more, it says "can't say", because that may be a bonus, split or demerger.
- A free key covers 25 stocks a day, for personal, non-commercial use. With more stocks, the ones with the oldest prices go first.
- Stock prices are from BSE, looked up by NSE symbol. A stock with a different symbol on BSE gets no dip check.
- Fund prices are from [mfapi.in](https://www.mfapi.in). Sectors with no suitable fund, such as capital goods and telecom, are compared with the whole market only. The power fund tracks the BSE Power index.
- Highs are weekly closes, adjusted for dividends and bonuses, so they won't match the 52-week high in your broker's app.

## Red flags

These count as red flags, from the last 12 months:

- The chair, managing director, CEO, CFO, an independent director or the auditor resigned.
- A filing under a heading for fraud, defaults, forensic audits, audit qualifications, late results, restated accounts, restructured debt or unpaid penalties. A payment default or forensic audit counts under any heading. For a bank, fraud filings are only listed, because they're mostly about borrowers.
- NSE asked the company to explain a news report about a probe, raid, arrest, fraud, sacking or similar.
- More than 25% of the promoters' shares are pledged or otherwise tied up.
- RBI or SEBI took a serious step against the company, such as restricting its business, cancelling a licence or passing an interim order (see [News](#news)).

"Worth a look" lists vaguer filings, such as orders, litigation, credit-rating changes, legal reviews and resignations with no name. They don't change the call.

The rules only match words, so open the filing before you act. For example, a company that was the victim of a fraud is flagged too. They also miss "Rumour Verification" filings, whose summaries rarely say what the rumour was.

"Not checked" lists what's missing:

- No filings for 60 days, or for the latest 30, counts as a gap. A small company can really be that quiet, and a newly listed one has no older filings, so check its NSE page.
- NSE's pledged-data file leaves out some companies. Look up "Pledged percentage" on Screener for those.

## News

**RBI press releases**, from the last 12 months. Fines are common and small, so they're only "Worth a look". Restrictions stay a red flag until RBI says it removed them, which it doesn't always announce. Releases that name no company in the title, such as "RBI cancels Certificate of Registration of 36 NBFCs", are missed.

**SEBI orders.** SEBI's feed only holds about 5 days and its site blocks scripts from searching older orders, so these build up from the day you start. You can [search older ones by hand](https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=2&ssid=9&smid=0). An order "in the matter of" a company doesn't always mean it did something wrong.

A similar name is only "Worth a look", because it may be a group company. Group companies with a different name are missed.

**Headlines** from [BusinessLine](https://www.thehindubusinessline.com)'s companies, stock market, banking and IT pages, up to 30 days old. Ones that may be serious come first. They never change the call, because the words can't tell whether the company did something wrong or was the victim, but with one of them a dip no longer gets "Don't worry". BusinessLine allows personal, non-commercial use, and only the headline, date and link are kept.

## What investors say

Each stock's page has the newest posts about it from [ValuePickr](https://forum.valuepickr.com), a public forum for long-term Indian investors. You don't need an account. It shows up to three posts from the last year, leaves out very short ones, and says how busy the thread is compared with usual. They're opinions, so they never change the call.

The thread is found by the company's name. If it's the wrong one, open **Wrong thread?** on the stock's page and paste the right address. Most large companies have a thread, but many are quiet for weeks, and a few, such as State Bank of India and ONGC, have none.

Members share their posts under [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/), which asks for credit and bans commercial use.

Reddit's posts aren't shown, because Reddit has to approve each program that reads them. **Look further** links to a search of r/IndianStockMarket instead, along with Google News and the company's rivals, owners and annual reports on Screener.

## Track record

**Track record**, at the top of every page, shows whether the calls helped. For "Buy", "Wait" and "Avoid", it lists how your stocks did while that call stood, next to a Nifty 500 index fund over the same weeks. Dividends are included in both, but costs and taxes aren't.

- It goes back to your first check. It needs an Alpha Vantage key, but you can add that later, because older prices come with it.
- Prices are weekly, so a call counts from the end of its week. One that changed again before then doesn't count, and neither does a week if the app hadn't checked your stocks in the seven days before it.
- A week in which the price fell by 30% or rose by 50% isn't counted, because that may have been a bonus, split or demerger. The page lists those weeks, so you can judge them yourself.
- Stocks you stop tracking stay in it up to that day, so removing the bad ones doesn't make it look better.
- Give it at least a year. In the short run, a price says little about the call.

## Not built yet

Rules for NBFCs, insurers and other financial companies.

## Tests and publishing

```
uv run --python 3.12 --no-project python -m unittest
```

Each push to `main` builds the image on GitHub, runs the tests inside it, checks that the page opens, and publishes it as `ghcr.io/harshvani01/stock-analyser:latest`. If a step fails, the published image stays as it was. Each image is also tagged with its full commit ID, so you can go back to an older one.

To build it yourself, run `docker build -t stock-analyser .`

To update the list of companies that comes with the program, run this and commit `analyser\companies.csv`:

```
uv run --python 3.12 --no-project python -m analyser.companies
```
