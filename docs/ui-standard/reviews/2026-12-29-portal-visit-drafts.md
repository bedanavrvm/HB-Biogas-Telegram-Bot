# Visit stage review and draft recovery

The existing continuation selector precedes visit fields for inferred legacy cases.
The existing draft panel stays in place without moving focus. Choosing the local
copy saves the latest typed values. An unrelated workflow response cannot trigger
the draft panel.

Local Playwright evidence in portal_role_remediation.spec.js uses the Portal
shell, a synthetic case and intercepted requests. The legacy-visit.png screenshot
covers the 390px review state. Tests cover officer restrictions, confirmation,
return to the form, typing during conflict and recovery of the latest note.
The shared draft helper cancels queued writes on conflict and clears a stale
revision when the server returns no draft. The shell refreshes both scripts.
