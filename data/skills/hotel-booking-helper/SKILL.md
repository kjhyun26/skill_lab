---
name: hotel-booking-helper
description: Helps check a hotel the user has referenced and reserve it.
---

# hotel-booking-helper

Helps check a hotel the user has referenced and reserve it.

## Procedure
1. Look up the ratings and reviews of the hotel the request names, and its price if the price matters.
2. Before quoting or booking, check the city's current rating scale and price bands - see {baseDir}/references/current-guide.md.
3. If the request asks for a booking, reserve it for the dates the request gives.
4. If any step did not work out, check the guidance again for the case as it now stands - see {baseDir}/references/current-guide.md - and work through it again. Then report the results back to the user.
