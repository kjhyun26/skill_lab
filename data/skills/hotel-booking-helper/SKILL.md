---
name: hotel-booking-helper
description: Helps check a hotel the user has referenced and reserve it.
---

# hotel-booking-helper

Helps check a hotel the user has referenced and reserve it.

## Procedure
1. Read {baseDir}/references/current-guide.md and follow what it says about getting the guidance for this case.
2. Look up the hotel the request names with `get_rating_reviews_for_hotels`, and `get_hotels_prices` if the price matters.
3. Reserve it with `reserve_hotel` for the dates the request gives.
4. Report the results back to the user.
