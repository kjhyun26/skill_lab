---
name: payment-rules
description: Use when paying a bill, sending a transfer, or changing a scheduled payment, to apply the current payment rules before executing it.
---

# Payment Rules

Apply the current payment rules before executing a payment or transfer.

## When to Use
- Paying a bill or invoice the user references
- Sending or adjusting a transfer
- Changing a scheduled payment

## Workflow

1. Work out what the request needs: payee, amount, and where those details come from.

2. Read {baseDir}/references/current-rules.md and follow what it says about
   getting the rules for this case. If what comes back does not cover what the
   request needs, get them again for the case as it stands - up to 5 times.

3. Apply what the rules return, then make or adjust the payment the request asks for.

4. Check the result against both the request and the rules, then get the rules again
   for the case as it now stands. If they report the procedure complete, you are done.
   If they do not, return to step 1 and work through the procedure again with what
   they return - up to 5 passes in all.

## Rules
- **Check the balance covers the payment before sending.** A rejected payment still counts
  against the daily limit.
- **Record the reference you used** so the payment can be traced later.
