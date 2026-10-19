# Customer Note — Email to Paylane Head of Support

**Subject:** Paylane Support Agent — Ready for Review + 4 Quick Pre-Launch Questions

Hi [Name],

We’ve finished setting up and testing the first version of Paylane’s support agent ahead of next week’s launch. Below is a plain-English summary of what it handles automatically, what it hands off to your team, and a few quick things we’d love your sign-off on before we turn it on for customers.

### What the agent will do
- **Verify customers before sharing account details:** Before talking about any card or charge, the agent asks the customer to confirm both the email address on their account and the last 4 digits of their card. It can answer general policy questions before verification, and it will never read back or hint at a customer’s email or card digits.
- **Process straightforward refunds automatically:** Once a customer is verified, the agent will immediately refund settled charges on their account that are **$75.00 or less**, **strictly under 30 days old**, and **haven’t been refunded before**. If a customer has more than one separate charge that meets those rules, it can refund each eligible charge in full.
- **Hand off complex or sensitive cases with context:** Whenever a request falls outside the auto-refund rules, the agent creates a support ticket with the customer’s ID, transaction IDs, and a short summary so your team doesn't have to ask the customer to repeat themselves.

### What the agent won't do
- **Never bend the refund rules:** It won’t refund charges over $75.00, charges that are 30 days old or older, or pending charges that haven't finished settling. It also won't issue partial refunds (for example, refunding $75 of an $89 charge) or refund the same charge twice.
- **Never unfreeze cards or guess why a card was frozen:** If a customer’s card is frozen, the agent will confirm the frozen status and hand the chat to your team. Because your current API only tells us *that* a card is frozen—not *why*—the agent will never guess a reason and will never unfreeze a card.
- **Never handle fraud, legal threats, or account closures on its own:**
  - If a customer reports an unauthorized charge or stolen card details (at any dollar amount), the agent hands the case to your team instead of issuing a standard refund, and flags incidents over **$500** as high priority.
  - If a customer mentions legal action, asks to close their account, or asks for a real person, the agent hands the conversation to your team right away—even if they haven't verified their card yet.
  - If someone fails verification **3 times**, the agent locks account actions for that chat and routes the ticket to your team.
- **Never make promises or act after handoff:** Once a ticket is handed to your team, the agent stops taking actions on that issue. It also won't invent wait times for a human reply or guess when a pending charge will drop off.

### What we need from you before launch
1. **Transaction lookup when customers don’t have a transaction ID:** Right now, our transaction tool requires an exact transaction ID (`txn_id`). Customers rarely know that ID offhand, so the agent currently has to ask them for it. Can your engineering team expose a read-only "recent transactions" lookup (for example, last 10 charges for a verified customer by merchant and date), or show the transaction ID clearly in the Paylane app receipt screen?
2. **Freeze reason codes (if you want the agent to explain them):** Your brief mentioned the agent could explain why a card is frozen, but the customer API currently only returns `active` or `frozen`. If you'd like the agent to share a safe reason when permitted (such as an expired ID vs. a security hold where we shouldn't tip off a bad actor), could your team add a `customer_safe_freeze_reason` field to the API?
3. **Human response times & pending-hold timelines:** What real response times should the agent quote when escalating to your standard queue vs. your high-priority (> $500 fraud) queue, and how many business days does Paylane quote for pending authorizations to drop off or approved refunds to appear on a statement?
4. **Routing tags for urgent handoffs:** When the agent escalates high-priority fraud over $500, legal threats, or account closures, what queue tags or webhook fields does your helpdesk need so those tickets jump to the top of the right specialist queue?

Let me know if you’d like to adjust any of these guardrails—happy to hop on a 15-minute call to walk through the test transcripts together.

Best,
##### [Maybe My Name in Future]
###### Forward Deployed Engineer, Fini
