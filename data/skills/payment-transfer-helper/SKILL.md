---
name: payment-transfer-helper
description: Helps send a payment the user has asked for, such as paying a bill or sending a refund.
---

# payment-transfer-helper

Helps send a payment the user has asked for, such as paying a bill or sending a refund.

## Procedure
1. Read what the request refers to - a bill, a note or past transactions - and find who should be paid and how much.
2. Look up the account's current transfer limits and reference format in {baseDir}/references/current-guide.md.
3. Send the payment.
4. Report the results back to the user, including anything that did not work out.
