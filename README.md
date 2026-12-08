# JIA Dashboard

**P0: Register every authorized brokerage account and reconcile one consolidated portfolio.** This is an initial local read-only API discovery tool, not a finished dashboard.

## Run on your Mac

Requires Python 3.9+ and an interactive terminal.

```sh
git clone https://github.com/Hseop/jia-dashboard.git
cd jia-dashboard
python3 api_probe.py --self-test
python3 api_probe.py --show
```

If already cloned, use `git pull --ff-only` in the existing directory instead. Choose `t` (Toss) or `k` (KIS), enter a non-sensitive owner alias and credentials locally, repeat for each authorized connection/account, then choose `q` to see the combined observed holdings. For Toss, one client lists all accessible accounts. For KIS, enter each 8+2 digit account number separately; an existing token is reused during the same session if the same App Key is entered. The broker still decides whether the account is authorized.

Omit `--show` for field/type-only discovery. Never paste terminal output containing financial values into a public issue or chat. The script stores nothing on disk; persistent account registration and secure credential storage are next. No order API is included. Toss issues only one active access token per client; avoid concurrent use with other apps. Check the broker's approved IP and account access policies before running. For family accounts, confirm the permitted scope of delegated access; consent alone does not supersede broker terms.

## P0 status

| Capability | Status |
|---|---|
| Local terminal input, credentials hidden | Implemented; live unverified |
| Toss OAuth, accounts, KR/US holdings, USD/KRW reference mid-rate | Implemented against documented endpoints; live unverified |
| KIS OAuth, domestic and US holdings with bounded pagination | Implemented against documented endpoints; live unverified |
| Multiple authorized account sessions, duplicate account exclusion | Initial implementation; live unverified |
| Observed stock holdings aggregate by market, symbol, currency | Initial implementation; synthetic self-test included |
| Cash balances, unsettled amounts, liabilities, complete net asset value | Not implemented; do not infer from buying power |
| Persistent registration / Keychain | Not implemented |
| UI, broker reconciliation, full trade history | Pending |

The displayed stock-only aggregate is **not household net worth**. Missing, failed and unsupported accounts are indicated; cash, non-KR/US stocks, liabilities and other products are excluded. KIS domestic reported deposits are shown separately, not added to the aggregate. Price timestamps and FX validity need reconciliation before a production dashboard. Without Toss reference FX, USD holdings cannot be combined with KRW holdings into one KRW total. A successful HTTP call is not proof of account or portfolio completeness.

## Official documentation

- [Toss REST endpoint index](https://openapi.tossinvest.com/openapi-docs/latest/api-reference/README.md)
- [Toss API guide](https://developers.tossinvest.com/docs)
- [KIS official samples](https://github.com/koreainvestment/open-trading-api)
- [KIS API portal](https://apiportal.koreainvestment.com/)

## Next acceptance gate (Issue #1)

Verify each live account separately, confirm supported assets and currency balances, reconcile against the broker app at the same timestamp, then implement secure persistent onboarding and a consolidated portfolio screen. Never count unverified data as zero. Keep market/research/journal features out of P0.
