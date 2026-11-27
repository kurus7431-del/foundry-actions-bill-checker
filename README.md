# Foundry Actions Bill Checker

Compare the net GitHub Actions charges in a detailed usage CSV with a same-scope statement total. The checker runs on your machine, uses Python’s standard library, and reads the files you give it. It needs no token, account connection, dependency install, or hosted service.

## Run the example

From the extracted project folder, run this with Python 3. On systems where the command is named `python3`, use that in place of `python`.

```sh
python check_billing.py examples/github-usage.csv --start 2026-11-01 --end 2026-11-02 --currency USD --statement-json examples/statement.json
```

### Follow the calculation

The [synthetic export](examples/github-usage.csv) has five rows. For November 1–2 UTC, skip the October 31 Actions row and the November 1 Copilot row. Three Actions rows remain.

| Included usage | Net USD |
| --- | ---: |
| November 1 Linux minutes | 0.0045 |
| November 2 Linux minutes | 0.0145 |
| November 2 storage | 0.0006 |
| **Total** | **0.0196** |

The [sample statement](examples/statement.json) gives **0.0200 USD** for the same scope. Subtracting the export total leaves **0.0004 USD**. Rounding both numbers to cents before comparing would hide that difference. The checker keeps the original precision and leaves the difference unexplained. Check the account, dates, product filters and statement precision before investigating individual workflows.

If you used this on your own export, you can [share a short usage note](https://github.com/kurus7431-del/foundry-actions-bill-checker/issues/new?template=usage-note.md). A one-sentence description is enough. Keep private billing files and figures on your machine.

## Check your own export

Use one GitHub **Detailed usage report** CSV for the billing account and the dates you want to review. GitHub’s web export delivers the report to the account holder. Keep the downloaded file on your machine. Dates are inclusive and use UTC, and the requested interval can be at most 31 days. The checker uses the Actions product rows across runner and storage SKUs and sums `net_amount` using decimal arithmetic. It reads fields by header, including exports with extra fields such as GitHub’s announced `user_id` column. [GitHub report fields and delivery](https://docs.github.com/en/billing/reference/billing-reports) · [GitHub export update](https://github.blog/changelog/2026-11-23-usage-reports-will-include-a-user-id-column-starting-december-1/)

```sh
python check_billing.py path/to/usage.csv --start 2026-11-01 --end 2026-11-30 --currency USD
```

For a comparison, pass a separate `--statement-json` file. Copy `examples/statement.json` and fill in the same dates, currency and `github-actions-usage` scope. Set `net_amount` to the comparable usage total as a decimal string. Confirm that both sources cover the same account, product filters, usage period and currency. Use an Actions-only usage total. A full invoice may include taxes, credits, or charges from other products. The export does not carry enough information to verify account identity, period coverage, or the amount paid to GitHub. A match compares the two supplied records. A difference remains unallocated.

Use `--details-json report.json` for a local trace of the included figures when reviewing a discrepancy. Choose a private folder for the export and output. Billing rows can include repository and workflow information. The detailed output restricts group and other access on POSIX and inherits folder access controls on Windows. The report contains no exact job charges because the source groups usage and does not provide job IDs. If multiple rows repeat a selected billing group, use one original export to avoid double counting.

## GitHub Action

The included composite Action runs only the bundled synthetic example. For real billing files, use the local command above. The demo requires Bash and Python 3 on the runner. The Action does not request an export, send email, upload an artifact, or expose real billing data in a public run.

```yaml
steps:
  - uses: ./path/to/checked-out/foundry-actions-bill-checker
```

The path above refers to a local copy already present in the workflow workspace. A published listing can instead use the public repository and release reference without an additional checkout. Use a standard public runner for the public demo. [Runner billing](https://docs.github.com/en/actions/concepts/billing-and-usage)

## Run the tests

```sh
python -B -m unittest discover -s tests
```
