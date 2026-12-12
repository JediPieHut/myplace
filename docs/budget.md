# Budget (Paycycle)

Budget uses the pay-cycle model from **Paycycle** (MIT): plan from payday to payday, review statement rows before importing them, file merchants with category rules and compare spending across cycles. The MyPlace implementation is an independent browser port of those ideas. It does not import the original source files, fixtures, settings, database or history.

## Set up a budget

1. Install and enable **Budget**. In **Plan**, set a payday, the income you expect each cycle and any extra reserve you want to keep. Monthly paydays past the end of a month fall on its last day. Weekly or fortnightly schedules use a known payday as their anchor.
2. Add expense categories and optional limits. Add bills with their first due date and recurrence. Use **Add a pay schedule** to keep a separate budget with its own currency, transactions, categories, rules and bills. Changing a schedule's payday recalculates past cycle boundaries without changing transaction dates.
3. In **Activity**, log transactions or choose **Review CSV**. Confirm which new rows to include and their categories, then choose **Import**. Imported rows can be edited. The **Uncategorised** filter helps find rows that still need attention.
4. Return to **Overview** for safe to spend, bills, category spending and comparisons. Mark a bill paid once you have logged or imported the payment. Marking it paid does not add a transaction.

**Safe to spend** is an estimate, not the bank balance: planned income minus recorded spending, net money moved to savings (if positive), the extra reserve and unpaid bills due within the current cycle. Category limits track spending targets and are not deducted again. Bills due in an earlier cycle are not carried forward. The comparison uses the same number of days in both cycles, ending at the last recorded transaction in the selected cycle or earlier if the previous cycle was shorter. If the selected cycle has no recorded transactions through today, Budget shows no comparison. Import regularly: missing transactions make both estimates and comparisons less useful.

Expense refunds reduce spending. Transfers do not count as spending or income. Uncategorised outflows count as spending, but uncategorised inflows are not assumed to be income. Rules match exact merchants first, then prefixes, then substrings. Within a type, longer matches win. Rules use normalised text (case and punctuation are ignored and long reference numbers become `#`). They apply to new and existing transactions without a manually selected category.

## CSV format and limits

Use a UTF-8 Revolut statement, or a comma- or semicolon-separated CSV with `date`, `description` and `amount`. Use `YYYY-MM-DD` dates (ISO-style timestamps also work), a negative amount for money out and a positive amount for money in. An example with invented data:

```csv
date,description,amount,currency
2025-01-03,Fictional Bakery,-4.25,EUR
```

Optional columns: `currency`, `account` (or `product`), `id` (or `transaction id`), `state` and `fee`. An omitted currency uses the schedule's currency. Other currencies and non-final rows are skipped and counted in review. Fees are subtracted from the signed amount. Nothing is sent to a bank or a cloud service. The browser reads the CSV; the final save sends only the selected, parsed rows to MyPlace on the same origin. The original file, its filename and any bank-provided transaction IDs are not saved.

Re-importing the same or overlapping exports skips previously imported rows. With IDs, use the same account label and ID on later exports; with no IDs, otherwise identical rows in one file are counted individually. A shorter export containing indistinguishable no-ID purchases may match an older import, so include stable IDs or timestamps when you can. Re-exports that change identifying fields can appear as new rows. Review before saving. Imports are atomic and use MyPlace's 1 MiB per-tab data limit. No partial import is written when the limit is reached.

## Integration

- Load `/static/paycycle/budget.css` and deferred scripts `/static/paycycle/core.js`, then `/static/paycycle/budget.js`, before the shell startup script.
- For a tab with `kind === 'budget'`, call `window.MyPlaceBudget.mount(root, tab, context)` instead of `MyPlaceTools.mount`. Pass the current view's `signal` and `watchDirty` callback. Prefer the shell's `storage.load(): Promise<{data, etag}>` and `storage.save(data, etag): Promise<string>` adapter; otherwise Budget uses the same-origin tab data API directly.
- No extra API router, database or Python package is required. The bundle belongs under the existing `static` wheel include. Budget stores `{paycycle: {version: 1, schedules: [...]}}` under the Budget tab's data object, and uses `If-Match` for every save. A conflict preserves the draft on screen and offers to reload rather than overwrite newer data.
- An older MyPlace Budget's categories, manual entries and settings are shown as the first schedule. The first successful save replaces `payday`, `income`, `categories` and `entries` with `paycycle` in one conditional write. Unrelated keys stay as they are. Entries dated from `1900-01-01` are supported. If a legacy row is invalid, Budget reports it and leaves the saved data unchanged. The standalone Paycycle app and its database are not accessed.

Run `python -m unittest discover -s tests -p 'test_budget*.py' -v`. Node, when installed, runs the same calculations and CSV parser used by the browser. The storage test uses an isolated MyPlace state directory.
