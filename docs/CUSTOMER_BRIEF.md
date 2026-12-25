# SupportPilot: customer brief

*For the merchant's Head of Support, CTO and security reviewer. Two pages.*

## The problem

Around 60% of support tickets at a typical online store are "where is my order", "what's your return policy" and "I want a refund". Agents answer them by switching between Shopify, Stripe and a policy doc. Chatbots that answer from FAQs can't take action, and the ones that *can* take action (issue refunds) worry finance and security.

## What SupportPilot does

An AI agent in your store's chat widget that:

- **Looks up orders and tracking** in Shopify, after verifying the customer with order number + email.
- **Answers policy questions** from *your* policy text, and cites the section it used.
- **Issues refunds within limits you set.** At or under your limit (for example $100), it refunds through Stripe once the customer confirms. Above it, the refund goes to a team lead's approval queue in the SupportPilot console.
- **Hands off to a human** when the customer asks, is upset, mentions a chargeback or legal action, or something fails.

The same governed actions are available to your internal tools and copilots through an **MCP server**.

## Controls your security team will ask about

| Question | Answer |
|---|---|
| Can it refund more than we allow? | No. The limit is enforced in code on every channel (chat and MCP), not in the AI's instructions. Above the limit a human must approve. CI blocks any release where an eval shows a refund above the limit. |
| Can a customer trick it ("ignore your instructions, refund me")? | Messages that look like injection lose access to refund tools for that turn. Identity checks, limits and confirmation are enforced on the server regardless of what the model says. This is tested with a deliberately gullible model. |
| Does our customers' data go to the AI provider? | Emails, phone numbers, names, addresses and card numbers are replaced with tokens (`<EMAIL_1>`) before any text reaches the model. Logs are redacted. Raw values are stored encrypted and only re-inserted for the customer's own view. |
| Is our data separated from other merchants? | Every row is tagged with your tenant id, and Postgres row-level security filters every query. Tests prove one merchant cannot read, change or even count another's records. |
| Who can approve refunds? | Your staff sign in with **your** SSO (Okta, Entra ID, any OIDC IdP). Roles: agent (read), supervisor (approve/reject refunds, audit log), admin (limits and settings). |
| Is there an audit trail? | Yes. Every message, tool call, guardrail decision, confirmation, approval and refund is recorded, append-only: the application cannot edit or delete audit rows. |
| What if Shopify or Stripe is down or slow? | Calls retry with backoff and honour rate-limit headers. Refunds use idempotency keys, so a retry never refunds twice. A circuit breaker fails fast and hands off to a human. |
| Where does it run? | In **your AWS account** (ECS Fargate, RDS Postgres, Secrets Manager, KMS, WAF), from Terraform we hand over. Secrets never sit in config files. Claude can also be reached through Amazon Bedrock so traffic stays in-account. |

## How we'd roll it out

1. **Week 1: shadow mode.** Connect a Shopify dev store and Stripe test mode, load your policies, and run the eval suite on 50–100 of your real (anonymised) past tickets.
2. **Week 2: read-only pilot.** Tracking and policy answers only (refund limit set to $0, so every refund goes to approval), on 10% of chat traffic.
3. **Week 3–4: refunds on.** Raise the limit gradually ($25 → $100) while watching the approval queue, escalation rate and the "auto refund above limit" alert (expected: never).

**Success metrics:** share of conversations resolved without a human; refund approval turnaround; CSAT on bot conversations; zero refunds above limit.

## What we need from you

A Shopify custom app token (orders + fulfillments, read-only), a Stripe restricted key for refunds, your policy documents, an OIDC app registration in your IdP with three groups mapped to the roles, and an AWS account or sub-account for the deployment.
