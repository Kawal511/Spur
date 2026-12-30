# How Money Is Laundered, and What Spur Can See

Written on 30 December 2026, before phase 4. It answers three questions: how each method works, whether our data can show it, and what the agents need.

A warning sign is a reason to look closer. It is not proof. The US bank examiners' manual says the same about its own list.

## The three stages

1. **Placement:** criminal money enters the financial system.
2. **Layering:** it is moved around to hide where it came from.
3. **Integration:** it comes back looking like normal income or property.

Our data is a list of bank payments, so it mostly shows layering.

## The eight shapes labelled in our data

The dataset names eight shapes. We checked all 134 cases from days 7 and 8 that contain one.

| Shape | How it works | Named by our tool before phase 4 | With the new relay check |
|---|---|---|---|
| Fan-out | One account pays many | 1 of 5 | 1 of 5 |
| Fan-in | Many accounts pay one | 4 of 6 | 0 of 6 |
| Gather-scatter | Many pay one, which then pays many | 0 of 2 | 1 of 2 |
| Scatter-gather | One pays many, and they all pay the same final account | 1 of 4 | 3 of 4 |
| Cycle | Money returns to where it started | 0 of 9 | 9 of 9 |
| Random | Money walks through several accounts and does not return | 4 of 6 | 6 of 6 |
| Stack | Money passes through layers of accounts | 0 of 70 | 65 of 70 |
| Bipartite | A set of accounts pays another set | 0 of 32 | 3 of 32 |

- "Named" means that the tool gave the right name. "Relay" means only that similar money was seen going in and out, not that the full shape was named.
- **Relay check:** an account receives money and sends on a similar amount (within 10%) within 72 hours. It fires in 88 of 157 laundering cases and in 27 of 334 normal cases.
- **It does not help with low scores.** In cases where the risk score is under 40%, it fires in 1 of 28 laundering cases and 24 of 326 normal ones.
- **Cycles:** the tool had a fault (E-025). The repaired search finds 3 of the 9 full loops, and no normal case has a loop of three or more payments.
- **Bipartite cannot be seen as a shape.** Most of these schemes are separate pairs of accounts with no payment linking them. Only the risk score can point to them.
- These settings were chosen on these same cases, so the numbers are hopeful. Phase 5 must measure them on other cases.

## Methods used in the real world

| Method | How it works | Can we see it? | What Spur will do |
|---|---|---|---|
| Pass-through | Money stays in an account only briefly | Yes | Relay check |
| Money mules and funnel accounts | Other people's accounts collect money and pass it on for a fee | Partly | Relay, fan-in and customer profile together |
| Professional networks | Paid launderers move many clients' money through chains of companies | Partly | Relay, chain and gather-scatter checks |
| Round-tripping | Money leaves and returns looking like an investment | Partly | Loop check. The stated reason for a payment is not in our data |
| Structuring (smurfing) | Cash is split to stay under a reporting limit, such as $10,000 in the US | Partly | Report it as a neutral fact, see below |
| Sleeping account wakes up | A quiet account suddenly moves large sums | Partly | Days since the last payment. We have only days of history, not months |
| Shell companies | A company with no real business hides the owner | Partly | Compare activity with the customer's type, sector and size, which are invented data |
| Cash businesses | Criminal cash is mixed with real sales | Partly | Compare the share of cash with the sector, also invented |
| Corruption and listed people | Officials or their relatives hide money | Partly | Our invented watchlist |
| Crypto | Money moves through coins to break the trail | Barely | We know only that a payment was "Bitcoin". No wallets or mixers |
| Currency hopping | Money is changed between currencies | Yes, but useless here | Report it as neutral |
| Cuckoo smurfing | Criminal cash is paid to someone who expects an honest transfer from abroad | No | Needs transfer orders and branch records |
| Trade-based | False prices or goods on invoices | No | Needs invoices and shipping papers |
| Loan-back | A person "borrows" their own criminal money | No | Needs loan papers. At most we see a loop |
| Underground banking (hawala) | Debts are settled outside the banks | No | It never appears in bank payments |
| Property, casinos, insurance | Criminal money buys something that is later sold or cashed in | No | Needs records from those businesses |
| High-risk countries | Money goes through places with weak rules | No | Our data has no countries |

**In short:** 2 of these 17 are visible, 9 are partly or barely visible, and 6 are not. An agent must not claim one of the last six. It may list them under "what this data cannot show".

## Textbook signs that do not work in our data

We tested common signs on 2.3 million payments from days 3 to 8, leaving out payments from an account to itself. "Times the average" compares the laundering rate of these payments with that of all payments.

| Sign | Payments | Laundering | Times the average |
|---|---|---|---|
| $9,000 to $9,999, any type | 19,006 | 74 | 3.2 |
| $10,000 to $10,999, any type | 16,848 | 90 | 4.3 |
| $9,000 to $9,999 in cash | 1,706 | 1 | 0.5 |
| Paid in cash | 246,524 | 54 | 0.2 |
| Bitcoin | 62,327 | 36 | 0.5 |
| Currency exchange | 1,102 | 0 | 0 |
| Five or more payments out in the previous 24 hours | 1,087,521 | 669 | 0.5 |
| First payment after three quiet days | 24,123 | 215 | 7.2 |

- **Structuring is not simulated.** Payments just above $10,000 are more suspicious than payments just below, so "just under the limit" means nothing here. An agent that has read about it would call it suspicious anyway, and be wrong.
- **Quiet accounts** stand out among all payments, but only 2.4 times among bank transfers (ACH). Among alerts the sign is useless: 14% of normal cases have it and 11% of laundering cases (D-056).

## What the agents got in phase 4

1. **A relay check**, and a repaired loop check that also looks at payments before the alert.
2. **More facts:** earlier payments between the two sides, days of silence, and the numbers of cash payments and of payments just under a limit. The last two are always neutral.
3. **A methods guide:** one short card per method, saved in the repository with a link to its official source. Code picks the cards that fit the evidence, so prompts stay short.
4. **A "cannot be seen" list** in every report.

## Outside services

| Service | Needed? | Why |
|---|---|---|
| Groq and Gemini | Yes, already in use | They run the agents |
| Firecrawl or web search | No | Our customers are invented, so a search would find nothing or a real stranger with the same name. Web pages could also carry hidden instructions to the agents |
| OpenSanctions | No | Same reason. Its full list is free for student projects without a key, if real names are ever used |
| FATF country lists | No | Our data has no countries |

The methods guide needs the web only once, while it is written.

## Sources

Read in full:
- [FFIEC manual, Appendix F: warning signs](https://bsaaml.ffiec.gov/manual/Appendices/07) and [Appendix G: structuring](https://bsaaml.ffiec.gov/manual/Appendices/08)
- [Council of Europe: money laundering methods in Moldova](https://rm.coe.int/ml-typologies-brochure-for-journalists-en/1680a016df)
- [AUSTRAC: cuckoo smurfing guide](https://www.austrac.gov.au/sites/default/files/2021-06/AUSTRAC_FCG_CuckooSmurfing_web.pdf)
- [OpenSanctions: free use](https://www.opensanctions.org/docs/commercial/exemption/)

Read in part:
- [FATF: Professional Money Laundering, 2018](https://www.fatf-gafi.org/content/dam/fatf-gafi/reports/Professional-Money-Laundering.pdf.coredownload.pdf)
- [A review of 105 reports on laundering methods](https://link.springer.com/article/10.1007/s11292-024-09623-y)
- [AMLworld, the paper behind our data](https://arxiv.org/pdf/2306.16424)
- [Asia/Pacific Group: list of methods](https://apgml.org/typologies/introduction-apg-typologies), search extract only
- Round-tripping: [speech of the Monetary Authority of Singapore, 2018](https://www.mas.gov.sg/news/speeches/2018/speech-at-the-amlcft-industry-partnership-dialogues)
- Loan-back: [CAMS exam notes](https://amlcertprep.com/blog/aml-red-flags-and-typologies), search extract only. There is no card for it, because our data cannot show it.
