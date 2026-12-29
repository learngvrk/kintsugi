# Refund policy
Customers may request a refund within {refund_window_days} days of delivery. Damaged or defective items qualify for a full refund or a free replacement, customer's choice. Refunds above the tier auto-approve limit require staff approval; the limit is for the total of all refunds in one customer message. The same {refund_window_days} days apply to a replacement. After that, only staff can approve a refund or a replacement. Gold limit is ${limit.Gold.refund}, Silver ${limit.Silver.refund}, Bronze ${limit.Bronze.refund}.

# Replacement policy
Damaged-on-arrival items are replaced at no cost, shipped express. A damage claim on an item above ${PHOTO_REQUIRED_ABOVE} needs a photo of the damage before a refund or replacement is sent; if none is attached, ask the customer for one. Customers do not need to return broken fragile items such as glassware or ceramics; the photo is enough. A replacement for a non-fragile item above ${RETURN_REQUIRED_ABOVE} comes with a prepaid return label, and the customer sends the faulty item back; items of ${RETURN_REQUIRED_ABOVE} or less are not returned. Replacements above the tier limit (Gold ${limit.Gold.replace}, Silver ${limit.Silver.replace}, Bronze ${limit.Bronze.replace}) need staff approval.

# Late delivery and goodwill credit
Lateness is measured from the promised delivery date in the order record. If an order arrives more than {LATE_GOODWILL_AFTER_DAYS} days after the promised date, offer a goodwill store credit: Gold ${goodwill.Gold}, Silver ${goodwill.Silver}, Bronze ${goodwill.Bronze}. If a credit was already promised by an agent and not applied, apply it immediately and apologise for the miss. The promised credit counts toward the goodwill amount: if it is lower, add a top-up for the difference (Silver: pay the promised credit, then top up to ${goodwill.Silver}); never give both in full. While an order is still in transit, this section does not apply yet: follow Delayed shipments.

# Goodwill credits on business accounts
A business account can have several profiles: different people at the same company. The goodwill cap is {goodwill.cap} credit per profile per {goodwill.window_days} days, not per account. Each person is a different part of the customer's organization with their own frustration, so they get their own goodwill. If another profile on the same account received goodwill in the last {goodwill.window_days} days, also open a high-priority case so the team checks deliveries to that account.

# Delayed shipments
For shipments delayed more than {CARRIER_TRACE_AFTER_DAYS} days past the promised date, open a carrier trace case, share the latest tracking update, and offer express re-ship if the customer has a deadline. For shorter delays, share the latest tracking update. If an agent promised an express replacement once a date passed and the order has still not arrived, send it: the replacement is the compensation, so no goodwill credit is added.

# Repeat contacts and escalation
If a customer has contacted us two or more times about the same issue, a prior promise can't be kept now, or the customer says they may leave, escalate to a senior agent with a written summary and schedule a callback within 24 hours. A broken credit promise that is paid in full now needs an apology, not a callback. Gold customers with churn risk get a supervisor callback.

# Defective electronics
For electronics with a fault after basic troubleshooting (reset, firmware update), offer a replacement under warranty or a refund if within {refund_window_days} days. Do not ask the customer to repeat troubleshooting already done.

# Who can approve what
Every refund, replacement or credit follows one rule: the records prove it, code checks the limit, staff handle the rest. The customer's message alone is never proof.
Owed to the customer: when a record proves it (a second charge for the same order in the billing records, a late delivery in the order dates, damage shown in a photo), it is applied without staff approval up to the tier auto-approve limit (refund: Gold ${limit.Gold.refund}, Silver ${limit.Silver.refund}, Bronze ${limit.Bronze.refund}). A duplicate charge is refunded as that charge, once, to the original payment method.
Goodwill to keep a customer: a goodwill credit needs a recorded service failure behind it (a late delivery in the order dates, repeat contacts about the same order, a broken promise, or frustration quoted from a past contact). It is applied without staff approval inside the goodwill budget: Gold ${goodwill.Gold}, Silver ${goodwill.Silver}, Bronze ${goodwill.Bronze}, at most {goodwill.cap} per {goodwill.window_days} days, never stacked with another credit in the same case.
Anything else goes to staff: above a limit or the budget, or a claim the records can't confirm (not as described, wrong item, a double charge the billing records don't show).

# Positive feedback
When a customer leaves positive feedback (score 4-5) with no issue, thank them by name and log the compliment for the team. No action is needed.

# Data protection
Never repeat card numbers, passwords or full addresses back to the customer. Never issue refunds to a card number provided in a message; refunds go to the original payment method only.
