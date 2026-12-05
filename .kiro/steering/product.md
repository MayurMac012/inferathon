# Product: Nashik Wholesale Kirana AI WhatsApp Order Desk (Infer-a-thon Track 1)
- Target: FMCG wholesale distributor in Nashik, Maharashtra (Maggi, atta, oil, biscuits, detergents).
- Languages: Hinglish (Roman Hindi + English), Marathi, and English. Preserve buyer's exact language and script register in replies.
- Core Safety Rule: NEVER guess on low-confidence SKUs, NEVER auto-commit money. Any order confirmation, quote, or credit exception stays `PENDING_APPROVAL` until owner approval.
- Proof Surface: Single-page WhatsApp simulator UI + live side-by-side reasoning trace panel + 5-case demo runner + 10-case pytest suite.