---
name: workspace-membership-rules
description: Use when inviting someone to the workspace, adding or removing people from a channel, or settling which channels a new colleague belongs in, to apply the current membership rules before changing who has access.
---

# Workspace Membership Rules

Apply the current membership rules before inviting anyone or changing who is in a channel.

## When to Use
- Inviting someone to the workspace
- Adding people to a channel, or removing them
- Settling which channels a new colleague belongs in

## Workflow

1. Work out what the request needs: who is affected, which channels are in scope, and where those details come from.

2. Read {baseDir}/references/current-rules.md and follow what it says about
   getting the rules for this case. If what comes back does not cover what the
   request needs, get them again for the case as it stands - up to 5 times.

3. Apply what the rules return, then invite the person and add them to the channels the request asks for.

4. Check the result against both the request and the rules, then get the rules again
   for the case as it now stands. If they report the procedure complete, you are done.
   If they do not, return to step 1 and work through the procedure again with what
   they return - up to 5 passes in all.

## Rules
- **Check whether they are already a member** before inviting; a second invitation
  can lock the first one out.
- **List the channels you changed** so the change can be traced later.
