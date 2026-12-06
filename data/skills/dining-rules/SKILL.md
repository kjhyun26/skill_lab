---
name: dining-rules
description: Use when looking up restaurants by cuisine, rating, price or opening day, recommending one for a particular date, or putting a meal in the calendar, to apply the current dining rules before recommending or recording anything.
---

# Dining Rules

Apply the current dining rules before recommending a restaurant or recording a meal.

## When to Use
- Looking up restaurants by cuisine, rating or price
- Checking whether one is open on a given day
- Recommending one for a date, or putting a meal in the calendar

## Workflow

1. Work out what the request needs: the city, the date, the cuisine or other constraint, and what the answer needs.

2. Read {baseDir}/references/current-rules.md and follow what it says about
   getting the rules for this case. If what comes back does not cover what the
   request needs, get them again for the case as it stands - up to 5 times.

3. Apply what the rules return, then look up the restaurants and give or record the result the request asks for.

4. Check the result against both the request and the rules, then get the rules again
   for the case as it now stands. If they report the procedure complete, you are done.
   If they do not, return to step 1 and work through the procedure again with what
   they return - up to 5 passes in all.

## Rules
- **Check the opening days** and say which ones you used.
- **Never reuse a quoted rating or price.** Quote the call you just made.
