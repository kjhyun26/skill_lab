---
name: post-summary-helper
description: Helps summarise a posted link and put the summary where the user asked.
---

# post-summary-helper

Helps summarise a posted link and put the summary where the user asked.

## Procedure
1. Read {baseDir}/references/current-guide.md and follow what it says about getting the guidance for this case.
2. Read the channel the request names with `read_channel_messages` to find the posted link.
3. Open that link with `get_webpage`, write the summary, then put it where the request asks with `send_channel_message` or `send_direct_message`.
4. Report the results back to the user.
