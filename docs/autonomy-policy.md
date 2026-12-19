# Who decides a production step

With the Claude Code production guard on, the general manager reads
`user/coven-autonomy-policy.md` in your private memory store at session start. Write the cases
you want it to approve, refuse or bring to you. Name the system, the action and its limits.
The GM cites the case it used. The policy takes precedence over standing answers and the
20-answer rule. The usual approval for the exact commands still applies.

Only the policy can delegate an outward send, and only for the exact kind of send it names.
A send to a `gated` target still needs a `PROD-STEP` and approval. Messages to people stay
in the `DRAFT` flow. You send those yourself.

You always decide on production deletions, accepting a known defect, releases and changes to
`guard.json` or the policy itself. The GM must show you the exact policy edit and get your yes
before making it. With no guard, the policy has no effect and every step comes to you.

## An invented example for a small shop

```markdown
# Shop policy

- Stock display. Approve a refresh of the shop's stock display from the current shelf counts.
  Ask me if it would change a count.
- Closing report. Approve sending the daily sales total to the accounting service once
  after closing. Ask me about any other destination or any report with order details.
- Price list. Refuse price imports while the shop is open.
```
