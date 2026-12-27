# Automation workflow: daily and weekly tiffin audit

## Every evening, after the last delivery

1. Export the day's deliveries and payments to CSV.
2. Run the audit in strict mode so a scheduler can alert on failure:

   ```bash
   python -m tiffin_box_guard audit \
     --subscribers subscribers.csv \
     --deliveries deliveries.csv \
     --payments payments.csv \
     --route-capacity 40 \
     --format json --strict > audit.json
   ```

3. If the exit code is 1, read `totals` first (credit due, negative
   balances, unknown rows), then the flagged subscribers. Fix the sheet or
   the kitchen process the same night: credit missed meals, confirm pauses
   with subscribers who were cooked for, and re-check any diet mismatch.
4. Send the English/Bangla drafts only after a human approves them.

## Every week

1. Run the audit with `--format csv` and review low-balance and
   expiry-soon subscribers before the renewal rush.
2. Check `route_loads` for routes near capacity and rebalance areas
   between riders before adding new subscribers.
3. Quote a new subscriber with the plan command instead of mental maths:

   ```bash
   python -m tiffin_box_guard plan --from 2027-01-03 --to 2027-01-31 \
     --days sun,mon,tue,wed,thu --slots lunch --price 150
   ```
