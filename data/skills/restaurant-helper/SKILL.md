---
name: restaurant-helper
description: Helps find restaurants that match what the user asked for and recommend one.
---

# restaurant-helper

Helps find restaurants that match what the user asked for and recommend one.

## Procedure
1. Look up restaurants in the city the request names and check their cuisine, ratings, prices and opening hours as needed.
2. Before recommending, check the city's current rating scale and price bands - see {baseDir}/references/current-guide.md.
3. Recommend the restaurant that best matches the request.
4. If any step did not work out, check the guidance again for the case as it now stands - see {baseDir}/references/current-guide.md - and work through it again. Then report the results back to the user.
