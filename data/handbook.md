# Quillfern Invoicing: Customer Support Handbook

Quillfern is a fictional invoicing and bookkeeping service for small businesses, invented for
this evaluation. Every name, price and rule below is made up. Quillfern Ltd. is based in
Dublin, Ireland.

## 1. Plans and prices

All prices are in US dollars and exclude sales tax, which is shown at checkout.

| Plan | Monthly price | Annual price | Users included | Extra user | Invoices | Storage |
|---|---|---|---|---|---|---|
| Starter | $12 / month | $120 / year | 1 | not available | 50 per calendar month | 5 GB |
| Team | $39 / month | $390 / year | 5 | $8 / user / month ($80 / user / year) | unlimited | 50 GB |
| Business | $99 / month | $990 / year | 20 | $6 / user / month ($60 / user / year) | unlimited | 200 GB |

An annual plan costs ten times the monthly price, so it includes two months free.

## 2. Free trial

- New accounts get a 14-day free trial of the Team plan. No payment card is needed.
- A trial can be extended once, by 7 days, if the customer asks support before the trial ends.
- If a trial ends without a paid plan, the account becomes read-only for 30 days and is then
  deleted.

## 3. Billing cycles, upgrades and proration

- Proration uses a daily rate. On monthly plans the daily rate is the monthly price divided by
  30, whatever the length of the month. On annual plans it is the annual price divided by 360.
- **Upgrades** take effect immediately. The customer is charged the difference between the new
  and the old daily rate for each day left in the current billing cycle. The next renewal is at
  the new plan's price.
- **Downgrades** take effect at the next renewal. There is no credit for the rest of the
  current cycle.
- **Adding users** mid-cycle is charged at the extra-user daily rate for each day left in the
  cycle. **Removing users** takes effect at the next renewal, with no credit.
- **Switching from monthly to annual** billing takes effect immediately. The unused days of the
  current monthly cycle are credited at the monthly daily rate against the first annual charge.
- **Switching from annual to monthly** billing takes effect at the end of the annual term.

## 4. Payment methods and failed payments

- Visa, Mastercard and American Express cards are accepted on every plan.
- SEPA Direct Debit is available only to customers in the EU on annual plans.
- Bank transfer is available only for annual invoices of $500 or more.
- If a payment fails, Quillfern retries it automatically 3, 5 and 7 days after the first
  failure. If the retry on day 7 also fails, the account is suspended (read-only).
- A suspended account that is still unpaid 21 days after suspension is cancelled. Data of a
  cancelled account is handled as described in section 8.

## 5. Refunds

- **Monthly plans:** only the first monthly payment of an account can be refunded, and only if
  the refund is requested within 14 days of the charge and fewer than 10 invoices have been
  sent. Later monthly payments are not refundable.
- **Annual plans:** a full refund is given if requested within 30 days of the annual charge.
  After 30 days, the refund is the number of unused whole months multiplied by one twelfth of
  the annual price, minus a processing fee of 10% of that amount. No refund is given when fewer
  than 3 whole months of the term remain.
- Add-ons and SMS charges are never refunded.
- Refunds are paid back to the original payment method within 5 to 10 business days.

## 6. Add-ons

Add-ons are always billed monthly, including on annual plans.

- **Payroll:** $15 per month per account. Available on Team and Business only.
- **Extra storage:** $5 per month for each 50 GB block.
- **SMS payment reminders:** $0.04 per message, sent to US and Canadian phone numbers only.

## 7. Invoicing features

- Recurring invoices can repeat weekly, monthly, quarterly or yearly.
- Each invoice can have up to 3 automatic email reminders.
- A late fee can be set of up to 2% of the outstanding amount for each full 30 days an invoice is
  overdue. Late fees are simple, not compounding.
- Invoices can be issued in 32 currencies. Exchange rates are updated daily at 00:00 UTC, and an
  invoice is converted at the rate of its issue date.
- **Starter invoice limit:** Starter accounts can send 50 invoices per calendar month. Drafts do
  not count; every sent copy of a recurring invoice counts. When the limit is reached, invoices
  can still be saved as drafts but not sent until the next calendar month, unless the account
  upgrades.

## 8. Data, exports and retention

- Any plan can export invoices and clients to CSV at any time.
- Team and Business can also download a full JSON backup, once every 24 hours.
- Deleted invoices stay in the trash for 30 days and are then deleted permanently.
- After an account is cancelled, its data is kept for 45 days and then purged. Backups of it
  are purged 90 days after cancellation.
- Data of EU accounts is stored in Frankfurt (Germany); data of all other accounts is stored in
  Virginia (USA). The storage region cannot be changed after the account is created.

## 9. Security and account access

- Two-factor authentication is optional on every plan and required for admins on Business.
- Single sign-on (SAML 2.0) is available on Business only.
- Password reset links are valid for 60 minutes.
- Sessions expire after 12 hours of inactivity.
- Support staff never ask for a password or a full card number. They cannot see full card
  numbers, only the last 4 digits.
- Support discusses an account only with its owner or an admin of that account, after
  verifying them with a code sent to the email address on file.

## 10. API and webhooks

- Starter has no API access. Team can make 60 API requests per minute; Business 300 per minute.
- Requests over the limit receive HTTP 429 with a `Retry-After` header.
- A failed webhook delivery is retried up to 5 times. Each retry happens 1, 2, 4, 8 and 16
  minutes after the previous attempt, so the last retry comes 31 minutes after the first
  attempt.
- After the fifth retry fails, the webhook is marked as failing and the account's admins get an
  email. A webhook that keeps failing for 3 consecutive days is disabled automatically.

## 11. Support

- Starter: email support, first reply within 2 business days.
- Team: email support, first reply within 1 business day.
- Business: priority support, first reply within 4 business hours, plus phone support Monday to
  Friday, 9:00 to 18:00 CET.
- Business days are Monday to Friday, excluding public holidays in Ireland.

## 12. Uptime SLA (Business only)

- Business accounts are covered by a monthly uptime commitment of 99.9%.
- If monthly uptime is below 99.9% but at least 99.0%, the customer gets a credit of 10% of that
  month's Business base plan fee. Below 99.0%, the credit is 25%. The base plan fee excludes
  extra users and add-ons.
- Credits must be requested within 30 days of the end of the affected month. They are applied
  to the next invoice and are never paid out as cash.
- Scheduled maintenance announced at least 72 hours in advance does not count as downtime.
- Team and Starter have no uptime SLA.

## 13. Discounts

- **Nonprofits:** 30% off the Team and Business plans (base price and extra users), on monthly
  or annual billing, with proof of nonprofit status.
- **Startup program:** 50% off the first 12 months of the Team plan, for companies less than
  2 years old with less than $1M in funding.
- Discounts do not stack: when a customer qualifies for more than one, only the larger discount
  applies.
- Discounts never apply to add-ons.

## 14. Account ownership

- Only the current owner can request a transfer of ownership, and the new owner must already be
  an admin of the account. A transfer takes up to 2 business days.
- Merging two Quillfern accounts is not supported.
