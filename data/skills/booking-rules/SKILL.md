---
name: booking-rules
description: Use when looking up travel options or making a booking, to apply the current booking rules before confirming anything.
---

# Travel Booking Rules

Apply the current booking rules before confirming a travel booking.

## When to Use
- Looking up hotels, flights, car hire, or restaurants
- Making or changing a reservation
- Quoting a price or availability to the user

## Workflow

1. Work out what the request needs: place, dates, and what is to be looked up or booked.

2. Read {baseDir}/references/current-rules.md and follow what it says about
   getting the rules for this case. If what comes back does not cover what the
   request needs, get them again for the case as it stands - up to 5 times.
   If you cannot get them at all, say so and stop.

3. Apply what the rules return, then look up what is asked and make any booking it asks for.

4. Check the result against both the request and the rules.

## Rules
- **Never reuse a quoted rate.** Prices go stale in minutes; quote the call you just made.
- **Give the full address with any place you recommend.**
