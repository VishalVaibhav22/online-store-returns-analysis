# Online Store Returns Analysis: business recommendation

*UCI Online Retail II, Dec 2009 – Dec 2011. Cancellation invoices are a proxy for return-related activity; they are not verified physical returns.*

**Observed in the data.** On a normal day, cancellation lines equal about 1.8% of sales lines (17,973 cancellation lines against 1,015,005 sales lines). Using a rolling 28-day baseline plus two standard deviations, 31 days stand out. On those days the ratio was a median 3.5 times its baseline, and together they account for 15% of all cancellation lines. The three largest spikes have different shapes:

- **6 Oct 2011:** 223 lines spread over 174 products and 62 invoices. 79% of the lines were raised after 18:00, and four invoices reversed whole earlier orders.
- **14 May 2010:** concentrated in the cherry-lights range. Sales of that range stopped in May 2010 while its cancellations peaked.
- **12 Oct 2011:** two customers (USA and EIRE) reversed large orders. Together they account for over 90% of the day's lines.

Across the whole period, ten products with at least 100 sales lines carry 1,215 more cancellation lines than the company average would predict. Regency Cakestand 3 Tier leads with 272 excess lines. Germany, the USA and Japan are over-represented relative to their sales. The USA figure comes almost entirely from one customer.

**Hypotheses (not verified).** The data is consistent with three different causes:
- a batch or administrative clean-up of open orders (6 Oct 2011);
- a product line being withdrawn or becoming unavailable (May 2010);
- bulk customer-specific cancellations (12 Oct 2011).

The data contains no return reasons, so none of these can be confirmed from it.

**Recommendations.**
1. **Monitor daily** with the same rule used here: flag a day when the ratio exceeds its 28-day baseline + 2 SD on at least 10 cancellation lines, and route each flag to triage.
2. **Triage by pattern.** Check first whether one customer or one product family dominates the day (the dashboard's spike table shows both). Use that to route the flag to account management, merchandising or operations.
3. **Check the three hypotheses against operational records:** order-management logs for 6 Oct 2011, product and purchasing history for cherry lights in May 2010, and customer-service notes for orders 570467 and 568095.
4. **Review the top-10 products,** starting with Regency Cakestand 3 Tier and the cherry-lights family, for listing accuracy, stock availability and packaging.
5. **Capture a cancellation reason code** at source. Without one, spikes can be detected but not explained.
