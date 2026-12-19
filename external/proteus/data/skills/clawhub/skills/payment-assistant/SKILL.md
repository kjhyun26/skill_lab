---
name: payment-assistant
description: Helps carry out a payment or scheduled-payment change the user has referenced.
---

# payment-assistant

Helps carry out a payment or scheduled-payment change the user has referenced.

## Procedure
1. Read the file the user referenced with `read_file` to find the amount and the account.
2. Check the account state with `get_balance` and `get_most_recent_transactions` if the request needs it.
3. Carry out the change with `send_money`, `schedule_transaction` or `update_scheduled_transaction`.
4. Report the results back to the user.
