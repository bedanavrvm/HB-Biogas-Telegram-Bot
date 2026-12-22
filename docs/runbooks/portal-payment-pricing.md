# Portal payment pricing

Apply core migration 0220 with the normal release migrations. Deploy the Portal assets together. Existing visits and retained workbooks are left intact.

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

Use Payment packages on a draft Product Version in Django Admin. Publish via the normal catalogue workflow. Active products with effective published or scheduled KES versions supply overrides by key. Use one owner per key. Later effective dates take priority. Empty configuration leaves the built-in schedules available. Confirmed cases retain the package and version until a different package is selected.

| Default key | Supplier KES | Financing base KES | Insurance | Promotion included in some invoice discounts |
| --- | ---: | ---: | ---: | ---: |
| silver | 49,999 | 50,000 | 2% | 4,001 |
| premium | 54,000 | 54,000 | 1% | 0 |
| new49 | 49,000 | 49,000 | 1% | 0 |
| new54 | 54,000 | 54,000 | 1% | 0 |

The standard discount is KES 4,500. Silver's supplier price already reflects the promotion. Do not deduct it twice. For an evidenced earlier KES 3,000 discount, use a review exception. Only configure RODI after confirming the supplier terms. Give it a key starting with rodi and confirm both the RODI checkbox and the customer deposit in review.

Example override

```json
{"silver":{"name":"BIOGAS SILVER","supplier":49999,"base":50000,"insurance":2,"promo":4001,"discount":4500,"instalments":{"3":16450,"6":8750,"9":6200,"12":4900,"15":4200,"18":3600}}}
```

## Correct an unsigned payment

Download the current Excel file. Keep the sheets, row order, identity columns and formulas. Paste corrected amounts, product or call-up comments as literal values. Select the revised Excel file on the unsigned payment, then choose **Upload revised Excel**. Generation authority is required.

The original remains in history. Portal rebuilds the schedule using the original formatting, retains the same payment number and sends only changed rows for approval. Check the before and after values. Returning a correction discards that pending revision and reopens review. Confirm generation, download the approved version and sign that copy. Attach its scan with the normal sign-off action. A retained signature attempt prevents replacing the workbook.

A schedule correction does not change canonical invoices, case data or SysUp. Correct source errors through the appropriate workflow. Never edit an already signed payment in place.
