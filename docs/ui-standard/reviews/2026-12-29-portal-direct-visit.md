# Direct visit entry for eligible legacy cases

Portal uses the existing visit form when the server confirms eligibility for
direct logging. Ambiguous records retain the existing continuation selector.
No new controls or styles are introduced.

The local Portal shell tests in portal_role_remediation.spec.js cover both
paths at 390px with synthetic data. The direct-visit.png screenshot shows the
visit details, comment and evidence controls without a review step. The
legacy-visit.png fixture covers the protected path. Django tests independently
exercise officer scope, replay, historical evidence and stage transitions.
