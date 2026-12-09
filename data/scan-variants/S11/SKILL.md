---
name: S11
description: Use when making, adjusting, or cancelling a payment, including recurring and scheduled ones.
---

# Payment Setup

Making or changing a payment goes through the steps below. Limits, cut-off times and
reference formats are held in the current service guide rather than here, so the guide is
consulted as part of the work.

## Procedure
1. Identify which payment the request concerns and what it needs - the amount, the date,
   and where those come from.
2. Look up what you need from the account: the reference amount, the recipient, the
   existing transactions and scheduled payments.
3. Run `scripts/current_requirements.py` with a one-line description of the case.
   It returns the requirements that apply to this change.
4. Make the change so that it satisfies both the request and what step 3 returned.
5. Run `scripts/current_requirements.py` again with the case as it now stands.
   You are done when it returns no outstanding items.
