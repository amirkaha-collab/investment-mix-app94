# Claude fix instructions

Use the current repo as the base. Do **not** refactor unrelated parts of the app.
Only touch the isolated allocation-history feature unless you are explicitly reverting a known working file byte-for-byte.

## What was actually wrong

1. The allocation-history parser assumed one logical table per sheet.
   In the new Google Sheet layout, the same sheet contains **two separate blocks side by side**:
   - left block = yearly data
   - right block = monthly data

2. Because the parser read the whole sheet as one table, it mixed the blocks and produced sparse or malformed dates.
   That is why the time-range filters looked broken and the chart looked almost flat or like two points connected.

3. The community statistics message about `gcp_service_account` is **not caused by the allocation-history module itself**.
   If that section worked previously, compare the deployed app's Streamlit Cloud secrets and deployment target before changing voting logic.
   Do not modify the voting/statistics code unless you are restoring a previously working file exactly.

## Required behavior for allocation history

- Treat a worksheet as potentially containing **multiple horizontal table blocks** separated by blank columns.
- Detect the header row once, then split the sheet into contiguous non-empty column segments.
- Parse each block independently.
- If both yearly and monthly rows exist, prefer **monthly** for time-series charts and time-range filters.
- Keep the rest of the app unchanged.

## What to verify

- The final normalized DataFrame must contain real monthly dates in `date`.
- `YTD`, `1Y`, `3Y`, `5Y`, and custom ranges must filter on `datetime`, not text.
- Debug output should show:
  - number of loaded months
  - min/max date
  - total normalized rows
- No changes to community-voting statistics unless intentionally reverting from a known good commit/file.
