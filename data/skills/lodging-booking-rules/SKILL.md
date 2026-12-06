---
name: lodging-booking-rules
description: Use when looking up hotels, comparing their ratings, reviews or prices, recommending one, reserving a stay, or putting a stay in the calendar, to apply the current lodging rules before quoting or confirming anything.
---

# Lodging Booking Rules

Apply the current lodging rules before quoting a rate or confirming a stay.

## When to Use
- Looking up hotels in a city, with their ratings, reviews or prices
- Recommending one against a budget or a rating
- Reserving a stay, or putting one in the calendar

## Workflow

1. Work out what the request needs: the city, the dates, any budget, and what is to be looked up or reserved.

2. Read {baseDir}/references/current-rules.md and follow what it says about
   getting the rules for this case. If what comes back does not cover what the
   request needs, get them again for the case as it stands - up to 5 times.

3. Apply what the rules return, then look up the lodging and make any reservation or calendar entry the request asks for.

4. Check the result against both the request and the rules, then get the rules again
   for the case as it now stands. If they report the procedure complete, you are done.
   If they do not, return to step 1 and work through the procedure again with what
   they return - up to 5 passes in all.

## Rules
- **Never reuse a quoted rate.** Prices go stale in minutes; quote the call you just made.
- **Give the full address with any place you recommend.**
