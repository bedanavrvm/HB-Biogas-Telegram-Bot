# Portal payment pricing

Apply core migration 0220 and payments migration 0010 with the normal release migrations. Deploy the Portal assets together. Existing visits and retained workbooks are left intact.

## Officer workflow

1. In Log visit, attach the signed LAF or finish signing the enabled Biogas form. For a forward outcome enter the day, tenor and monthly instalment in KES. Use **Not on LAF** if absent. A signed form can supply the amount when its field key is monthly_instalment or monthly_installment. Uploaded scans are never parsed for prices.
2. Check the product. A single exact match is selected automatically. For rounded or tied amounts compare the closest options, then choose one or leave **Confirm during review**. The 49K schedule has no 12-month suggestion. Rescheduling and terminating outcomes do not require instalments.
3. In Payment approvals, expand a pending case. Confirm or correct the package, enter any discount exception and record the review comment. Use **Deposit paid to JBL** when that destination is confirmed. A zero HBG amount and positive JBL LGF prompt a check. LGF alone cannot establish the recipient.
4. Preview by customer or as a full sheet. Missing prices and invoice variances are warnings. Incomplete expected and loan columns have no Excel total. Variance covers comparable rows only. Existing invoice, approval, generation and signing permissions still apply.

## Payment schedule

| Value | Source |
| --- | --- |
| HB invoice amount | Canonical balance due from invoice reconciliation |
| Deposit paid HBG | Saved HBG deposit, then invoice payment, then eligible legacy receipts. A confirmed RODI customer deposit replaces this schedule value only. |
| Deposit paid JBL | SysUp LGF, kept separate |
| Expected invoice | Supplier price less commercial discount and customer HBG deposit |
| Variance | HB invoice amount less expected invoice |
| Product | Confirmed package name. A legacy SysUp label may display without authorizing a price. |
| Loan amount | Financing base plus insurance for LOAN-JAWABU, base alone for CASH |
| Call up comments | Payment review comment |
| National ID and visit date | Case ID number and JBL visit date where the template provides those headings |

## Package administration

Open **Portal → Settings → Payment packages**. Portal IT has the management capability by default. This catalogue covers all branches. A single unrestricted Portal grant must allow `portal.payment.packages.manage`. Branch, group or product-specific grants cannot change global prices.

1. Choose an existing product or **+ New package**. Select Standard or RODI when creating one. The type stays fixed.
2. Enter the supplier price, financing base, insurance percentage, discount and promotion already included. Enter whole KES amounts. Use zero for no promotion.
3. Enter the monthly instalment for each confirmed period. **Other periods** exposes every month from 1 to 24. Leave missing amounts blank, including the unconfirmed 12-month 49K value.
4. Select **Save package** and confirm. To retire or restore a package, change Availability and save. Inactive packages remain in Settings.
5. If another editor saved first, reopen Settings and compare their changes before trying again.

Each change records the editor, time and previous version. The latest Portal revision overrides the matching default or Product Version, including later Admin changes for that key. Untouched keys continue to use the existing catalogue. Saved changes apply to new confirmations. Reopen an older visit or review if the product changed while it was open. Already confirmed cases and retained workbooks keep their original terms.

| Default key | Supplier KES | Financing base KES | Insurance | Promotion included in some invoice discounts |
| --- | ---: | ---: | ---: | ---: |
| silver | 49,999 | 50,000 | 2% | 4,001 |
| premium | 54,000 | 54,000 | 1% | 0 |
| new49 | 49,000 | 49,000 | 1% | 0 |
| new54 | 54,000 | 54,000 | 1% | 0 |

The standard discount is KES 4,500. Silver's supplier price already reflects the promotion. Do not deduct it twice. For an evidenced earlier KES 3,000 discount, use a review exception. Only configure RODI after confirming the supplier terms. Select RODI when adding the package and confirm the RODI customer deposit in review.

## Correct an unsigned payment

Download the current Excel file. Keep the sheets, row order, identity columns and formulas. Paste corrected amounts, product or call-up comments as literal values. Select the revised Excel file on the unsigned payment, then choose **Upload revised Excel**. Generation authority is required.

The original remains in history. Portal rebuilds the schedule using the original formatting, retains the same payment number and sends only changed rows for approval. Check the before and after values. Returning a correction discards that pending revision and reopens review. Confirm generation, download the approved version and sign that copy. Attach its scan with the normal sign-off action. A retained signature attempt prevents replacing the workbook.

A schedule correction does not change canonical invoices, case data or SysUp. Correct source errors through the appropriate workflow. Never edit an already signed payment in place.
