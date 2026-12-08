# StreamFlow analysis memo

Run analysed: `story_s42` (730 days, one seed, the scripted "story" policy). Every number below comes from the dbt gold tables
(`gold_unit_economics_monthly`, `gold_churn_hazard`, `gold_mrr_bridge_monthly`, `gold_pnl_monthly`) or from
`scripts/analysis_ground_truth.py`. Nothing is typed in by hand. This is a simulator: the effects are assumptions in
`engine/params.yaml`, so read the findings as "what the analysis method would tell a business", not as market facts.

## Headline

1. **Paid ads barely pay for themselves.** A paid customer costs **$92** and has earned **$95** after 12 months (LTV:CAC **1.03**).
   The free channels earn the same per customer and cost nothing.
2. **The 20% new-customer discount looks twice as good as it is.** 90 signups used the discount, but only **38 (+/- 6)** were extra.
   The other 58% would have signed up anyway.
3. **More marketing is not more profit.** Spend that maximises new customers (**$600/day**) loses money; profit peaks on a
   plateau at **$150-250/day**, and spending $900/day loses about $400k over two years.
4. **Customers leave in the first three cycles**, and discounted customers have a second exit at cycle 2-3 when the discount ends.
5. **Win-back pays for itself many times over, and the offer matters, not the budget.** About $80 of emails brought +$1.1k to +$3.1k
   of extra profit, and 94-101% of the credited win-backs were truly extra even with organic return in the engine. Spending more does nothing: the limit is the pool of reachable churned customers.
6. **Price: before/after is the wrong tool on a growing business.** It "found" elasticities from +2.9 to -6.5; the truth is -1.6 to -2.5.
   Price rises look profitable for a quarter and lose money over a year; the best 360-day price in this model is about 40% below today's.

## 1. Unit economics by channel (cohorts old enough to observe)

| Channel | Leads | Paid customers | Lead -> paid | CAC | Contribution after 3 / 6 / 12 months |
|---|---|---|---|---|---|
| paid_ads | 16,300 | 558 | 3.4% | $92 | $31 / $55 / $95 |
| content | 3,129 | 228 | 7.3% | $0 | $33 / $59 / $111 |
| organic | 3,612 | 217 | 6.0% | $0 | $32 / $60 / $132 |
| referral | 752 | 76 | 10.1% | $0 | $34 / $62 / $82 |

*Contribution* = cash collected - payment fees - infra - support, from the customer's first paid day (realised, not forecast).
*CAC* = paid-marketing spend of the lead month / paid customers who came from paid leads.

- Paid ads bring 67% of leads but only 52% of paying customers, because paid leads convert at half the rate of content or
  referral leads.
- Break-even on a paid customer takes about 12 months. During that time the business funds the customer: a growth problem
  when cash is $25k.
- Caveat: other channels have zero acquisition cost in this simulator. In real life content and referral are not free,
  which would narrow the gap.

## 2. When customers leave

| | Customers | Leave in cycle 1 | Cycle 2-3 | Cycle 6+ |
|---|---|---|---|---|
| Full price | 1,196 | 14.0% | 7.5% | 3.8% |
| Started on a discount | 184 | 10.9% | **13.1%** | 2.4% |

- 85% of exits are voluntary (398 of 468 over the run); 70 are failed payments that were never rescued.
- Discounted customers stay through the discount, then leave when the price steps up (each discount lasts 3 months).
- Only 184 discounted customers, so treat the cycle 2-3 gap as a strong signal, not proof.

## 3. Did the discount work? (ground truth)

Design: 20% off for new customers for 90 days from day 90, each discount lasting 3 months; 12 paired worlds, 540 days.
"Paired" means the same seed with and without the offer, so the only difference is the decision.

| What an analyst would conclude | Extra customers in the offer window |
|---|---|
| "Customers who signed up with the discount" | 90 |
| Signups during the offer vs the 90 days before | +61 |
| **True effect (paired replay)** | **+38 +/- 6** |

- Attribution overstates the effect by 2.4x (it counts people who would have signed up anyway).
- Before/after overstates by 1.6x, because the product was still ramping up before the offer began (popularity was rising anyway).
- Beyond the window, the offer left **+184 (+/- 36)** extra customers by day 540, **+$1,865 MRR** and **+$11k** operating profit.
  That lasting gain comes from the popularity feedback in the simulator (a visible lift in signups raises brand pull and
  word of mouth). It is a modelling assumption, and I have not isolated how much of the +184 it explains; read the in-window +38 as the solid number and the lasting gain as model-dependent.

## 4. Paid marketing: how much is right?

Two-year cumulative operating profit by constant daily spend (5 seeds per level, same seeds at every level):

| $ per day | 0 | 20 | 50 | 80 | 150 | 250 | 400 | 600 | 900 |
|---|---|---|---|---|---|---|---|---|---|
| New customers | 92 | 347 | 892 | 1,388 | 2,485 | 3,408 | 4,023 | 4,133 | 3,874 |
| Profit ($k) | 5.8 | 4.4 | 10.6 | 20.2 | **50.3** | **50.7** | -11.0 | -154 | -399 |
| Closing MRR ($k) | 0.7 | 3.0 | 8.6 | 13.8 | 24.7 | 34.1 | 40.4 | 41.5 | 39.0 |

- $150 and $250 per day are statistically tied for best profit (paired 95% test). Below $50/day is the dead zone: you pay but
  the channel does not take off. Above $250/day each extra dollar loses money.
- The "growth" answer ($600/day) maximises customers and MRR but burns $200k relative to the profit plateau. Whether that is
  worth it depends on how the business values MRR: at $34k MRR for $250/day vs $41k for $600/day, you pay about $204k more to
  gain $7.4k of MRR.
- Spend also moves popularity (17 at $0, 84 at $250), which is why low spend is worse than linear.

## 5. Other observations from the run

- MRR bridge over 24 months: +$19.3k new, +$1.5k returning (win-back and organic), +$1.2k expansion, -$0.6k contraction, **-$7.3k churn**;
  average quick ratio 4.6. Churn is the main leak, not weak acquisition.
- Win-back in this run: $410 spent, 106 customers won back ($3.87 each), plus 15 who returned on their own; see section 6 for what it really earned.
- Operating profit over the run: $38.2k on $131k revenue and $58k marketing.

## 6. Win-back: did it pay for itself? (ground truth)

Design: win-back emails for 180 days from day 270, each discount lasting 3 months; 8 paired worlds, 630 days.
The engine now has **organic return** (about 1 in 10 churners comes back unprompted), so "won back" on the dashboard is no longer
automatically "caused by the email". "Truly extra" is the paired-replay count: extra reactivations with the campaign / customers the
dashboard credits to it. "Dashboard payback" is the Finance tab figure: spend / MRR regained by win-back events.

| Campaign | Spent | Won back | Truly extra | Dashboard payback | Won back, then left again | **True extra profit** | True extra paying customers at end |
|---|---|---|---|---|---|---|---|
| $40/day, no discount | $80 | 11 | 99% | 0.57 months | 32% | **+$1,105 +/- 456** | +13 +/- 5 |
| $40/day, 25% off | $79 | 18 | 97% | 0.45 months | 35% | **+$1,727 +/- 606** | +22 +/- 9 |
| $40/day, 50% off | $75 | 32 | 101% | 0.34 months | 43% | **+$3,058 +/- 748** | +40 +/- 15 |
| $5/day, 25% off | $78 | 18 | 94% | 0.46 months | 36% | **+$1,769 +/- 572** | +22 +/- 10 |

- **Attribution is almost right, and now that is a finding rather than a construction.** With organic return in the engine, only
  0-6% of the credited win-backs would have come back anyway. Emails go out in the first days after churn; the people who return on
  their own mostly do so weeks later, and few of them are among the people who respond to an email. A business where many more
  churners drift back unprompted would see a bigger gap; the parameters are in `organic_return` in `params.yaml`.
- **The dashboard payback is too rosy but points the right way.** It ignores that 32-43% of won-back customers leave again and
  that the discount cuts revenue. Even so, emails cost $0.40 each, so the conclusion survives: roughly $1k-$3k of profit for $80.
- **Budget is not the constraint.** Spend ends near $80 whether the cap is $5 or $40 a day. Reachable churned customers run out first
  (cooldowns, 3-email cap, fatigue). The lever that matters is the offer.
- **Deeper discounts win back more customers.** 50% off wins back three times as many as no discount, though its edge over
  25% is inside the confidence band. Deeper discounts also leave more customers who churn again when the offer ends.
- More paying customers at the end (+42) than customers won back (31): returning customers raise word of mouth, the same
  popularity feedback assumption as in section 3.

## 7. Price elasticity: what the data says vs what is true (ground truth)

Design: on day 270 the price of both plans is multiplied by the factor shown (existing customers get the new price too); 8 paired
worlds, 360 days after the change. Three ways to estimate how signups respond (elasticity = % change in signups / % change in price):

- **Naive:** signups in the 90 days after vs the 90 days before, in the one world you observed.
- **Trend-adjusted:** same, but the growth of the 90 days before that is carried forward as the "no change" expectation.
- **True:** paired replay, same seed with and without the price change.

| Price | Naive elasticity | Trend-adjusted | **True** | Existing-customer churn change | Extra profit, first 90 days | **Extra profit after 360 days** | Popularity change |
|---|---|---|---|---|---|---|---|
| ×0.4 | -2.13 ± 0.13 | -1.81 ± 0.27 | **-1.64 ± 0.10** | -11.4 ± 3.4 pp | -2,424 ± 639 | **+3,019 ± 5,674** | +15 ± 1 |
| ×0.5 | -2.40 ± 0.13 | -1.98 ± 0.31 | **-1.75 ± 0.10** | -10.2 ± 3.5 pp | -1,644 ± 459 | **+12,767 ± 4,411** | +12 ± 1 |
| ×0.6 | -2.73 ± 0.16 | -2.15 ± 0.41 | **-1.85 ± 0.10** | -7.0 ± 2.6 pp | -1,128 ± 322 | **+15,255 ± 3,359** | +10 ± 1 |
| ×0.75 | -3.49 ± 0.31 | -2.46 ± 0.73 | **-1.93 ± 0.17** | -4.4 ± 2.5 pp | -608 ± 247 | **+11,479 ± 2,386** | +6 ± 1 |
| ×0.9 | -6.48 ± 0.86 | -3.67 ± 1.85 | **-2.20 ± 0.32** | -2.4 ± 1.3 pp | -178 ± 174 | **+5,321 ± 1,489** | +3 ± 0 |
| ×1.1 | +2.85 ± 1.08 | -0.25 ± 2.22 | **-1.87 ± 0.41** | +1.9 ± 1.8 pp | +300 ± 117 | **-5,356 ± 1,420** | -3 ± 0 |
| ×1.25 | -0.14 ± 0.46 | -1.47 ± 0.93 | **-2.16 ± 0.24** | +6.6 ± 1.9 pp | +477 ± 199 | **-14,817 ± 2,141** | -11 ± 4 |
| ×1.5 | -1.26 ± 0.41 | -1.99 ± 0.65 | **-2.37 ± 0.30** | +12.6 ± 2.9 pp | +726 ± 388 | **-25,369 ± 2,638** | -32 ± 9 |
| ×2 | -1.81 ± 0.42 | -2.24 ± 0.57 | **-2.46 ± 0.34** | +25.5 ± 4.3 pp | +913 ± 626 | **-33,080 ± 4,915** | -60 ± 4 |

- **The naive estimate is badly wrong, and sometimes has the wrong sign.** The business was growing about 56% per quarter anyway
  (84 signups in the 90 days before, 131 in the next 90 with no change). A 10% price rise "raised" signups (+2.9), and a 10% cut
  looked six times too strong (-6.5 against a true -2.2). The error is simply the trend divided by ln(price multiple), so it is
  worst for small changes.
- **Adjusting for the trend helps a lot but small changes stay unreadable.** For ×1.5, ×2, ×0.4 and ×0.5 the trend-adjusted
  estimate lands within about 0.3 of the truth. For ×0.9 and ×1.1 its uncertainty (±1.9, ±2.2) is as large as the effect itself,
  so a 10% price test on this much data tells you nothing. Test big or not at all.
- **True signup elasticity is about -1.6 to -2.5 and is steeper for rises than for cuts** (-2.5 at ×2, -1.6 at ×0.4).
- **A price rise looks good for a quarter and loses money over a year.** In the first 90 days every rise adds profit (+$300 to
  +$913) because the customers who stay pay more. By day 360 every rise is a loss (-$5k at ×1.1, -$33k at ×2), because signups fall,
  existing customers leave (churn +2 to +26 points) and popularity drops. Cuts show the opposite: they cost money for a quarter, then
  win it back and more.
- **In this simulator the 360-day profit-maximising price is about ×0.6 of today's** (basic $6, pro $15),
  and it beats leaving the price alone with 95% confidence. Look at the shape, not the point: the gain is flat between ×0.5 and ×0.75,
  and at ×0.4 profit falls back to near zero.
- **Read that optimum as a statement about the simulator, not about SaaS pricing.** It depends on how strongly popularity and word of
  mouth feed back into signups, on the low running cost per customer, and on the reference price customers are assumed to compare
  against. A cheaper price pays off partly through those assumed feedbacks. The reliable lessons are the method ones: naive before/after
  fails on a growing business, a quarter is too short to judge a price change, and only large changes can be measured.

## Method and limits

- Marts are rebuilt from the event log, and dbt tests tie them back to it (`assert_spells_reconcile_to_events`,
  `assert_unit_economics_sane`, plus the existing reconciliation tests).
- Recent cohorts are excluded until they can be fully observed, so no metric mixes mature and immature customers.
- One run, one seed for sections 1, 2 and 5. Sections 3, 4, 6 and 7 use 12, 5, 8 and 8 independent worlds with confidence intervals.
- All effects are assumptions. These analyses check whether the method recovers the truth, not whether the truth matches a real market.
