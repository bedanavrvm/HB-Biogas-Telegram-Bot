# Database Catalogue

Generated from the current Django model graph. PostgreSQL remains authoritative for live row and storage estimates.

| Domain | Table | Django model | Classification | Lifecycle | Purpose |
|---|---|---|---|---|---|
| complaint_legacy | `complaint_legacy_chunk_evidence` | `complaint_legacy.ImportChunk` | source_evidence | active | Checksummed original historical Complaints workbook bytes. |
| complaint_legacy | `complaint_legacy_row_record` | `complaint_legacy.ImportRow` | source_evidence | active | Original and proposed historical facts with explicit import approval and canonical case provenance. |
| complaint_legacy | `complaint_legacy_upload_session` | `complaint_legacy.ImportUpload` | authoritative_record | active | Private reviewed historical Complaints source and bounded processing checkpoints. |
| complaints | `complaints_branch_team` | `complaint_workflow.BranchTeam` | authoritative_record | active | Escalation roster independent of grants. |
| complaints | `complaints_case_workflow` | `complaint_workflow.CaseWorkflow` | authoritative_record | active | Native verification policy, fix time and explicit repeat relationship. |
| complaints | `complaints_comment_context` | `complaint_conversations.CommentContext` | authoritative_record | active | Immutable browser staff-comment authorship, reply and retry bindings over canonical CaseUpdate text. |
| complaints | `complaints_hb_digest_delivery` | `complaint_workflow.HBDigest` | authoritative_record | active | Group-wide private HB reminder receipts. |
| complaints | `complaints_mention_link` | `complaint_conversations.CommentMention` | authoritative_record | active | Explicit authorized staff mentions retained as comment content; no authority or notification delivery. |
| complaints | `complaints_reaction_state` | `complaint_conversations.CommentReaction` | authoritative_record | active | Versioned per-actor comment acknowledgement; accepted changes have immutable compliance-audit receipts. |
| complaints | `complaints_reminder_delivery` | `complaint_workflow.Reminder` | authoritative_record | active | Daily channel and recipient reminder reservations and receipts. |
| complaints | `complaints_reminder_policy` | `complaint_workflow.ReminderPolicy` | authoritative_record | active | IT-selected escalation channels. |
| complaints | `complaints_upload_attempt` | `complaint_publications.UploadAttempt` | authoritative_record | active | Browser-only upload command, owner, manifest and idempotency binding. |
| complaints | `complaints_upload_file` | `complaint_publications.UploadFile` | source_evidence | active | Durable private evidence bytes and measured browser/Drive publication progress. |
| complaints | `complaints_whatsapp_consent` | `complaint_workflow.WhatsAppConsent` | authoritative_record | active | Staff WhatsApp reminder opt-in. |
| access | `core_accesscontrolchangerequest` | `core.AccessControlChangeRequest` | authoritative_record | active | Maker-checker request for permanent Mini App access changes. |
| access | `core_accesscontrolcheckerassignment` | `core.AccessControlCheckerAssignment` | business_assignment | active | Auditable appointment of an independent Mini App access checker. Django superusers are root technical approvers and therefore do not need an assignment. Non-superuser checkers are appointed only through the access control service so the designation, its reason, and any later revocation remain visible in the compliance ledger. |
| access | `core_accesscontrolnotification` | `core.AccessControlNotification` | authoritative_record | active | Delivery ledger; notification failure never undoes an applied control. |
| access | `core_accesscontrolpolicysnapshot` | `core.AccessControlPolicySnapshot` | authoritative_record | active | Immutable recoverable state created whenever an approved request applies. |
| access | `core_accesscontrolpolicystate` | `core.AccessControlPolicyState` | configuration_state | active | Single locked counter used to prevent approval of a stale policy diff. |
| access | `core_accessgrant` | `core.AccessGrant` | authoritative_record | active | Workflow-specific scope supplementing Django Groups/Permissions. |
| catalog | `core_branchservicearea` | `core.BranchServiceArea` | authoritative_record | active | Current governed coverage of one branch over a county or sub-county. |
| tat | `core_businesscalendarholiday` | `core.BusinessCalendarHoliday` | authoritative_record | active | Admin-managed public holiday excluded from the official JBL SLA clock. |
| access | `core_capabilityusagedaily` | `core.CapabilityUsageDaily` | authoritative_record | active | Small daily aggregate used for least-privilege drift reports. |
| complaints | `core_caseupdate` | `core.CaseUpdate` | authoritative_record | active | Audit trail for chat-driven case status/resolution updates. |
| complaints | `core_complaintcasecontrol` | `core.ComplaintCaseControl` | authoritative_record | active | Canonical complaint controls, immutable receiving team, revision, SLA target and publication state. |
| complaints | `core_complaintcaseevent` | `core.ComplaintCaseEvent` | immutable_event | active | Append-only evidence of every governed complaint-case change. |
| complaints | `core_complaintcaseevidence` | `core.ComplaintCaseEvidence` | authoritative_record | active | Drive-backed, append-only evidence uploaded for a complaint case. |
| complaints | `core_complaintcaseimportbatch` | `core.ComplaintCaseImportBatch` | processing_record | active | Auditable source record for one Superuser-initiated complaint import. |
| complaints | `core_complaintcaseimportitem` | `core.ComplaintCaseImportItem` | processing_record | active | Immutable source snapshot plus resumable outcome for one import row. |
| complaints | `core_complaintcasesequence` | `core.ComplaintCaseSequence` | authoritative_record | active | Durable sequence scope for complaint identifiers and staff-facing references. |
| complaints | `core_complaintcategory` | `core.ComplaintCategory` | authoritative_record | active | Governed, reusable complaint category and its default service target. |
| complaints | `core_complaintcategoryalias` | `core.ComplaintCategoryAlias` | business_link | active | Legacy label resolved to one canonical complaint category. |
| complaints | `core_complaintcategoryavailability` | `core.ComplaintCategoryAvailability` | business_link | active | Optional category restriction to a configured Telegram workflow group. |
| audit | `core_complianceauditchainstate` | `core.ComplianceAuditChainState` | audit_evidence | active | Single locked cursor used to serialize the compliance-evidence chain. |
| audit | `core_complianceauditcheckpoint` | `core.ComplianceAuditCheckpoint` | immutable_snapshot | active | Supervised daily checkpoint of the compliance hash-chain head. |
| audit | `core_complianceauditevent` | `core.ComplianceAuditEvent` | immutable_event | active | Immutable cross-workflow compliance evidence in the verified hash chain. |
| platform | `core_deleteduseridentity` | `core.DeletedUserIdentity` | authoritative_record | active | Minimal identity and relationship manifest retained after hard deletion. |
| platform | `core_documentphysicalsignoff` | `core.DocumentPhysicalSignoff` | authoritative_record | active | Immutable physical-signature scan and the exact workbook it confirms. The system records an authorised staff attestation after a paper document has been signed and stamped. It does not manufacture or verify an electronic signature. |
| platform | `core_documentphysicalsignoffevent` | `core.DocumentPhysicalSignoffEvent` | immutable_event | active | Append-only audit trail for physical document sign-off attempts. |
| integration | `core_documentsignoffpolicy` | `core.DocumentSignoffPolicy` | configuration_state | active | Maker-checker controlled Portal roles allowed to attest physical sign-off. |
| platform | `core_durablejobrunnerheartbeat` | `core.DurableJobRunnerHeartbeat` | authoritative_record | temporary | Privacy-safe liveness evidence for database-backed scheduled runners. |
| access | `core_emergencyaccessgrant` | `core.EmergencyAccessGrant` | authoritative_record | active | Short-lived, separately audited access for an operational emergency. |
| jawabu | `core_fcaimportrecord` | `core.FcaImportRecord` | processing_record | active | Auditable staging and review row for one FCA workbook record. |
| platform | `core_groupsheetconfiguration` | `core.GroupSheetConfiguration` | configuration | active | Admin-managed routing and workflow configuration for a Telegram group. Environment settings remain supported as bootstrap/fallback config, but rows in this model are the editable UI source for group-specific sheets, schemas, workflows, and parser rules. |
| integration | `core_integrationcircuitstate` | `core.IntegrationCircuitState` | configuration_state | active | One persisted bounded circuit per outbound integration. |
| integration | `core_integrationoperation` | `core.IntegrationOperation` | authoritative_record | active | Durable, redacted record of a manually retriable external operation. This is an operations register, not a hidden task queue. No background worker is enabled: the owning workflow may retry a dead-lettered operation when its dependency is healthy. Raw payloads never belong here. |
| jawabu | `core_invoiceidentityreview` | `core.InvoiceIdentityReview` | authoritative_record | active | Append-oriented decision about invoice identity versus the JBL applicant. |
| jawabu | `core_invoicenamechangebatch` | `core.InvoiceNameChangeBatch` | processing_record | active | One manual/generated letter covering one or more invoice corrections. |
| jawabu | `core_invoicenamechangeitem` | `core.InvoiceNameChangeItem` | processing_record | active | A case-level correction preserving original and replacement invoices. |
| jawabu | `core_invoicenamechangeletterartifact` | `core.InvoiceNameChangeLetterArtifact` | authoritative_record | active | Immutable, versioned DOCX and PDF rendered from one batch snapshot. |
| jawabu | `core_invoicenamechangelettertemplate` | `core.InvoiceNameChangeLetterTemplate` | configuration | active | Admin-governed DOCX template for invoice-name-change letters. |
| jawabu | `core_invoiceuploadbatch` | `core.InvoiceUploadBatch` | processing_record | active | Drive-backed invoice PDF upload batch kept before reconciliation. |
| jawabu | `core_jawabuapprovalcondition` | `core.JawabuApprovalCondition` | authoritative_record | active | A condition that blocks a conditional approval until explicitly cleared. |
| jawabu | `core_jawabuapprovaldelegation` | `core.JawabuApprovalDelegation` | authoritative_record | active | Time-boxed authority to approve one Portal gate for another staff user. |
| jawabu | `core_jawabuapprovaldelegationevent` | `core.JawabuApprovalDelegationEvent` | immutable_event | active | Append-only delegation lifecycle evidence. |
| jawabu | `core_jawabuapprovalrecord` | `core.JawabuApprovalRecord` | authoritative_record | active | Append-only effective/expired/inactivated approval evidence for one case. |
| jawabu | `core_jawabucasecomment` | `core.JawabuCaseComment` | authoritative_record | active | Immutable human-authored Portal remark projected to Master Data. |
| jawabu | `core_jawabucustomer` | `core.JawabuCustomer` | authoritative_record | active | Canonical Jawabu identity shared by one or more unit applications. |
| jawabu | `core_jawabucustomerfieldprovenance` | `core.JawabuCustomerFieldProvenance` | authoritative_record | active | Append-only source history for customer fields that cross system boundaries. |
| jawabu | `core_jawabucustomerphonehistory` | `core.JawabuCustomerPhoneHistory` | immutable_event | active | Observed customer phone numbers without discarding a previous SIM. |
| jawabu | `core_jawabudataqualityissue` | `core.JawabuDataQualityIssue` | authoritative_record | active | Active/resolved canonical-data warning for a Jawabu application. |
| jawabu | `core_jawabudataqualityresolution` | `core.JawabuDataQualityResolution` | authoritative_record | active | Append-only staff decision for a Jawabu data-quality exception. |
| jawabu | `core_jawabufarmermaster` | `core.JawabuFarmerMaster` | authoritative_record | active | Clean internal master data for Jawabu farmers used by visit forms. |
| jawabu | `core_jawabufarmeruploadbatch` | `core.JawabuFarmerUploadBatch` | processing_record | active | Staged FarmUp/system-export upload awaiting staff review and commit. The original source is retained as a bounded binary payload so an accepted import can be archived to Drive after a free-Render request returns. The parsed rows remain the review surface; they are not a replacement for the submitted source document. |
| jawabu | `core_jawabuhouseholdrelationship` | `core.JawabuHouseholdRelationship` | authoritative_record | active | Verified relationship used to explain an invoice issued to another person. |
| jawabu | `core_jawabumediaaccessevent` | `core.JawabuMediaAccessEvent` | immutable_event | active | Audit every Portal-mediated retrieval of sensitive JBL visit evidence. |
| jawabu | `core_jawabupipelineevent` | `core.JawabuPipelineEvent` | immutable_event | active | Append-only audit event for Jawabu application state changes. |
| jawabu | `core_jawaburelatedperson` | `core.JawabuRelatedPerson` | authoritative_record | active | A spouse/household member kept distinct from the applicant identity. |
| jawabu | `core_jawabuvisitrecord` | `core.JawabuVisitRecord` | authoritative_record | active | Audit/import record for Jawabu HomeBiogas WhatsApp visit exports. |
| integration | `core_livesheetrecordchange` | `core.LiveSheetRecordChange` | authoritative_record | active | Audit trail for Django admin edits and deletes applied to live sheet rows. |
| origination | `core_loanoriginationapplication` | `origination.LoanOriginationApplication` | authoritative_record | active | Canonical, revision-controlled application captured by a field officer. |
| catalog | `core_locationconfigurationevent` | `core.LocationConfigurationEvent` | immutable_event | active | Append-only evidence for global location and coverage changes. |
| catalog | `core_locationmappingissue` | `core.LocationMappingIssue` | authoritative_record | active | Persists location mapping issues for the owning workflow. |
| catalog | `core_locationpolicystate` | `core.LocationPolicyState` | configuration_state | active | Persists Location enforcement policy for the owning workflow. |
| order_approval | `core_mediaattachment` | `core.MediaAttachment` | authoritative_record | active | Visit evidence can be successfully stored locally before Drive publication. |
| platform | `core_miniappdiagnosticdailyaggregate` | `core.MiniAppDiagnosticDailyAggregate` | derived_metric | active | Anonymous daily Mini App diagnostic trend totals. |
| platform | `core_miniappdiagnosticevent` | `core.MiniAppDiagnosticEvent` | operational_telemetry | temporary | Privacy-safe events belonging to a Mini App diagnostic session. |
| platform | `core_miniappdiagnosticsession` | `core.MiniAppDiagnosticSession` | operational_telemetry | temporary | Privacy-safe Mini App lifecycle session telemetry. |
| platform | `core_miniappdraft` | `core.MiniAppDraft` | authoritative_record | temporary | Short-lived, server-owned recovery state for interrupted Mini App work. Drafts intentionally hold fields only. Attachments remain on the device until the staff member explicitly submits the workflow action, so an interrupted upload never becomes an untracked copy of a customer document. |
| platform | `core_miniapplegacywritedailyaggregate` | `core.MiniAppLegacyWriteDailyAggregate` | derived_metric | compatibility | Anonymous readiness totals for outdated Mini App writes missing retry keys. |
| catalog | `core_operationallocation` | `core.OperationalLocation` | authoritative_record | active | Stable branch, county, or sub-county identity shared by all workflows. |
| catalog | `core_operationallocationalias` | `core.OperationalLocationAlias` | business_link | active | Approved legacy or alternate spelling for a canonical location. |
| order_approval | `core_orderapprovalupdate` | `core.OrderApprovalUpdate` | authoritative_record | archived | Audit trail for Telegram-driven order approval BRO updates. |
| origination | `core_originationapplicationdocument` | `origination.OriginationApplicationDocument` | authoritative_record | active | Application-scoped snapshot and progress for one generated packet document. |
| origination | `core_originationapplicationevent` | `origination.OriginationApplicationEvent` | immutable_event | active | Append-only operational history for an origination application. |
| origination | `core_originationcommercialexception` | `origination.OriginationCommercialException` | authoritative_record | active | Immutable Superuser approval for exact policy mismatches on one revision. |
| origination | `core_originationconsentpolicyversion` | `origination.OriginationConsentPolicyVersion` | authoritative_record | active | Immutable approved wording bound to a conditional signing packet. |
| origination | `core_originationcorrectionitem` | `origination.OriginationCorrectionItem` | processing_record | active | Immutable field or requirement target within a correction request. |
| origination | `core_originationcorrectionrequest` | `origination.OriginationCorrectionRequest` | authoritative_record | active | Append-preserving reviewer instructions for one submitted revision. |
| origination | `core_originationdatafield` | `origination.OriginationDataField` | authoritative_record | active | Global semantic field used by product forms and legal PDF mappings. |
| origination | `core_originationdatafieldevent` | `origination.OriginationDataFieldEvent` | immutable_event | active | Append-only, value-free audit trail for catalogue governance. |
| origination | `core_originationdocumentproducteligibility` | `origination.OriginationDocumentProductEligibility` | business_link | active | Current product allowlist for one immutable Origination catalogue document version. |
| origination | `core_originationdocumenttemplate` | `origination.OriginationDocumentTemplate` | configuration | active | Immutable Drive-backed PDF/config pair approved for origination rendering. |
| origination | `core_originationdocumenttemplateevent` | `origination.OriginationDocumentTemplateEvent` | immutable_event | active | Append-only audit trail for legal template lifecycle changes. |
| origination | `core_originationotpchallenge` | `origination.OriginationOtpChallenge` | processing_record | temporary | Hashed, bounded OTP challenge; provider delivery never proves signing. |
| origination | `core_originationproductdefinition` | `origination.OriginationProductDefinition` | configuration | active | Versioned, inactive-by-default contract for one loan-origination form. |
| origination | `core_originationproductdefinitionevent` | `origination.OriginationProductDefinitionEvent` | immutable_event | active | Append-only lifecycle history for a versioned origination product. |
| origination | `core_originationreportingvalue` | `origination.OriginationReportingValue` | authoritative_record | active | Rebuildable typed projection of explicitly reportable application values. |
| origination | `core_originationrequirementevidence` | `origination.OriginationRequirementEvidence` | authoritative_record | active | Audited Drive-backed evidence for one snapshotted product requirement. |
| origination | `core_originationreviewernotice` | `origination.OriginationReviewerNotice` | authoritative_record | active | Persistent in-app attention item for an Origination checker. |
| origination | `core_originationsignersession` | `origination.OriginationSignerSession` | authoritative_record | temporary | Revocable bearer session for one signer of one immutable packet. |
| origination | `core_originationsigningaction` | `origination.OriginationSigningAction` | authoritative_record | active | Append-only evidence for one simulated or provider-verified slot action. |
| origination | `core_originationsigningactioninvalidation` | `origination.OriginationSigningActionInvalidation` | authoritative_record | active | Append-only checker evidence invalidating one otherwise immutable action. |
| origination | `core_originationsigningpackage` | `origination.OriginationSigningPackage` | authoritative_record | active | Stable cross-system link from one frozen revision to e-signatures. |
| origination | `core_originationsigningrequestevent` | `origination.OriginationSigningRequestEvent` | immutable_event | active | Minimal append-only database throttle evidence for public signing writes. |
| origination | `core_originationstampasset` | `origination.OriginationStampAsset` | authoritative_record | active | Versioned, controlled PNG used only in calibrated stamp slots. |
| origination | `core_originationtemplateconfigurationrevision` | `origination.OriginationTemplateConfigurationRevision` | authoritative_record | active | Append-only saved calibration revision for one immutable source PDF. |
| jawabu | `core_parsedinvoice` | `core.ParsedInvoice` | authoritative_record | active | One parsed invoice page/record from a Drive-backed invoice upload batch. |
| jawabu | `core_parsedinvoiceevent` | `core.ParsedInvoiceEvent` | immutable_event | active | Append-only operational event for manual invoice reconciliation. |
| complaints | `core_parsedmessage` | `core.ParsedMessage` | authoritative_record | active | Structured data extracted from raw messages. Maps directly to Google Sheets schema. |
| jawabu | `core_paymentdocument` | `core.PaymentDocument` | authoritative_record | active | Drive-backed payment workbook, review snapshot, or final artifact. A workbook generated for operations is deliberately not a final payment. It remains a review snapshot until Head of Rural approves it and supplies the batch Call Up Comment used in the payment template's COL column. |
| jawabu | `core_paymentdocumenttemplate` | `core.PaymentDocumentTemplate` | configuration | active | Admin-uploaded Excel template used for HB payment document generation. |
| platform | `core_portalcaseworkspace` | `core.PortalCaseWorkspace` | authoritative_record | active | Private pin/recent metadata retained separately from the customer case. |
| platform | `core_portalmaintenancestate` | `core.PortalMaintenanceState` | configuration_state | active | Singleton operational mode for safe, staff-visible Portal maintenance. |
| platform | `core_portalreportchart` | `core.PortalReportChart` | authoritative_record | active | A constrained chart attached to a Portal report definition. |
| platform | `core_portalreportdefinition` | `core.PortalReportDefinition` | configuration | active | An IT-owned, validated definition for a read-only Portal report. The JSON configuration contains only keys from the server-owned Portal reporting catalogue. It intentionally never stores arbitrary ORM paths, SQL, source data, Drive links, or customer snapshots. |
| platform | `core_portalsavedview` | `core.PortalSavedView` | authoritative_record | active | A private, validated Portal workspace view; never a workflow assignment. |
| platform | `core_portalvoicetranscriptionattempt` | `core.PortalVoiceTranscriptionAttempt` | authoritative_record | active | Append-oriented audit and retry state for bounded workflow dictation. |
| complaints | `core_processedmessage` | `core.ProcessedMessage` | authoritative_record | active | Tracks which messages have been processed to prevent duplicates. message_hash is the deduplication key. |
| catalog | `core_product` | `core.Product` | authoritative_record | active | Stable global identity for a financial product used by every workflow. |
| catalog | `core_productalias` | `core.ProductAlias` | business_link | active | Approved external/import spelling for one canonical product. |
| catalog | `core_productavailability` | `core.ProductAvailability` | business_link | active | Persists product availabilitys for the owning workflow. |
| catalog | `core_productcustomattribute` | `core.ProductCustomAttribute` | authoritative_record | active | Persists product custom attributes for the owning workflow. |
| catalog | `core_productfee` | `core.ProductFee` | authoritative_record | active | Persists product fees for the owning workflow. |
| catalog | `core_productionreleaseaudit` | `core.ProductionReleaseAudit` | audit_evidence | active | Durable, secret-free evidence and attempt history for one release. |
| catalog | `core_productmappingissue` | `core.ProductMappingIssue` | authoritative_record | active | Persists product mapping issues for the owning workflow. |
| catalog | `core_productrequirement` | `core.ProductRequirement` | authoritative_record | active | Persists product requirements for the owning workflow. |
| catalog | `core_producttatconfiguration` | `core.ProductTatConfiguration` | configuration | active | Versioned TAT and Sheet adapter for one product version. |
| catalog | `core_productversion` | `core.ProductVersion` | authoritative_record | active | Immutable, effective-dated commercial terms for a global product. |
| catalog | `core_productversionevent` | `core.ProductVersionEvent` | immutable_event | active | Append-only product-terms publication and lifecycle evidence. |
| platform | `core_publicendpointthrottlebucket` | `core.PublicEndpointThrottleBucket` | authoritative_record | active | Fixed-window abuse counter keyed only by a one-way privacy-safe digest. |
| complaints | `core_rawmessage` | `core.RawMessage` | authoritative_record | active | Stores original message data for traceability. Never modified after creation - audit trail guarantee. |
| jawabu | `core_requisitionbatch` | `core.RequisitionBatch` | processing_record | active | Generated requisition/order batch output kept for portal reference. |
| jawabu | `core_requisitiontemplate` | `core.RequisitionTemplate` | configuration | active | Admin-uploaded Excel templates used for Requisition/Order generation. |
| integration | `core_sheetregistercontract` | `core.SheetRegisterContract` | authoritative_record | active | Admin-owned publication contract for one Sheets operational register. Contracts make the field-level owner explicit even though the current platform deliberately supports only Django-to-Sheets publication. They are never an authorization or inbound-import mechanism. |
| integration | `core_sheetsyncauditsnapshot` | `core.SheetSyncAuditSnapshot` | audit_evidence | active | Append-only outcome of one read-only Sheet register audit. |
| integration | `core_sheetsyncdiscrepancy` | `core.SheetSyncDiscrepancy` | authoritative_record | active | One privacy-preserving difference found by a register audit. |
| spin | `core_spinbatchreviewitem` | `core.SpinBatchReviewItem` | processing_record | active | An uncertain WhatsApp batch message retained for staff classification. |
| spin | `core_spincreditrequest` | `core.SpinCreditRequest` | authoritative_record | active | Parsed SPIN / CRB request imported from WhatsApp exports or Mini App forms. |
| spin | `core_spinrequestsequence` | `core.SpinRequestSequence` | authoritative_record | active | Durable per-group/year sequence for staff-facing SPIN references. |
| access | `core_stafflifecyclechangeplan` | `core.StaffLifecycleChangePlan` | authoritative_record | active | One atomic direct or independently reviewed staff authority change. |
| access | `core_stafftelegramgroupinvitation` | `core.StaffTelegramGroupInvitation` | authoritative_record | active | One governed, expiring Telegram-group invitation for staff onboarding. |
| access | `core_stafftelegramonboarding` | `core.StaffTelegramOnboarding` | authoritative_record | active | Durable Telegram handoff created by an applied staff onboarding plan. |
| tat | `core_tatactiontask` | `core.TatActionTask` | processing_record | active | Durable, revision-bound inbox task for the next TAT stage. |
| tat | `core_tatactiontasklocator` | `core.TatActionTaskLocator` | authoritative_record | active | Hash-only record for an issued task deep link; raw tokens are never stored. |
| tat | `core_tatactiontaskrecipient` | `core.TatActionTaskRecipient` | authoritative_record | active | Per-user inbox and private-delivery state for one TAT task. |
| tat | `core_tatcasesequence` | `core.TatCaseSequence` | authoritative_record | active | Durable TAT case counter; purging pilot rows must never reuse a case ID. |
| tat | `core_tatconfigurationevent` | `core.TatConfigurationEvent` | immutable_event | active | Append-only evidence for guided TAT configuration changes. |
| tat | `core_tatescalationrule` | `core.TatEscalationRule` | authoritative_record | active | Approved, branch-aware escalation routing for the TAT tracker. |
| tat | `core_tatgroupexceptionstatus` | `core.TatGroupExceptionStatus` | authoritative_record | active | One cumulative, privacy-safe group notification for unreachable tasks. |
| tat | `core_tatnotificationprocessorrun` | `core.TatNotificationProcessorRun` | authoritative_record | active | Privacy-safe, append-oriented health evidence for the TAT alert runner. |
| tat | `core_tatpresentationsettings` | `core.TatPresentationSettings` | configuration_state | active | Global, audited presentation policy for the TAT Mini App. |
| tat | `core_tatprivatealertconnection` | `core.TatPrivateAlertConnection` | authoritative_record | active | TAT-only knowledge of whether Telegram can privately reach a user. |
| tat | `core_tatprivatealertconnectionevent` | `core.TatPrivateAlertConnectionEvent` | immutable_event | active | Append-only connection and delivery evidence for private TAT alerts. |
| tat | `core_tatrepairjob` | `core.TatRepairJob` | processing_record | active | Persistent progress for an asynchronous TAT Sheet repair. |
| tat | `core_tatresponsibilityassignment` | `core.TatResponsibilityAssignment` | business_assignment | active | Operational TAT owner for one scoped role, without granting access. |
| tat | `core_tatresponsibilitybackup` | `core.TatResponsibilityBackup` | authoritative_record | active | Ordered, SLA-triggered backup for a responsibility assignment. |
| tat | `core_tatresponsibilitychangeplan` | `core.TatResponsibilityChangePlan` | authoritative_record | active | Durable, revision-checked plan for an operational roster change. |
| tat | `core_tatresponsibilityevent` | `core.TatResponsibilityEvent` | immutable_event | active | Append-only evidence for changes to TAT operational ownership. |
| tat | `core_tattaskrerouteevent` | `core.TatTaskRerouteEvent` | immutable_event | active | Append-only evidence for one explicit reroute of a pending TAT task. |
| tat | `core_tattrackerapprovalcertificate` | `core.TatTrackerApprovalCertificate` | authoritative_record | active | External e-signature evidence for a completed TAT approval stage. |
| tat | `core_tattrackercase` | `core.TatTrackerCase` | authoritative_record | active | Authoritative TAT case and its current workflow stage. |
| tat | `core_tattrackerevent` | `core.TatTrackerEvent` | immutable_event | active | Append-only audit event for TAT tracker case creation and stage updates. |
| tat | `core_tatupdatesideeffectdispatch` | `core.TatUpdateSideEffectDispatch` | authoritative_record | active | Durable, privacy-safe work created after an authoritative TAT update. |
| platform | `core_telegramstaffactivation` | `core.TelegramStaffActivation` | authoritative_record | active | Hashed, short-lived proof for the first Telegram staff binding. |
| platform | `core_userharddeletionbatch` | `core.UserHardDeletionBatch` | processing_record | active | Immutable evidence for one Superuser-authorised physical user deletion. |
| platform | `core_userminiapppreference` | `core.UserMiniAppPreference` | authoritative_record | active | Validated, user-owned preferences kept separate from Telegram identity. |
| access | `core_userprofile` | `core.UserProfile` | authoritative_record | active | Telegram identity attached to Django's canonical staff account. |
| platform | `core_workflowconfigurationchangerequest` | `core.WorkflowConfigurationChangeRequest` | authoritative_record | active | Maker-checker proposal for high-impact workflow configuration. |
| platform | `core_workflowdatamodeevent` | `core.WorkflowDataModeEvent` | immutable_event | active | Append-only, non-PII evidence for mode, cycle, and purge actions. |
| platform | `core_workflowdatamodestate` | `core.WorkflowDataModeState` | configuration_state | active | Singleton switchboard for SPIN/TAT creation modes and active pilot cycles. |
| platform | `core_workflowpilotformulareadiness` | `core.WorkflowPilotFormulaReadiness` | authoritative_record | active | Superuser acknowledgement that deleting rows is safe for one Sheet layout. |
| platform | `core_workflowpilotpurgerun` | `core.WorkflowPilotPurgeRun` | authoritative_record | active | Durable manifest and progress for a resumable, verified pilot purge. |
| access | `core_workflowrolecapability` | `core.WorkflowRoleCapability` | authoritative_record | active | An administrator-managed capability assignment for a controlled role. Roles and capability keys are deliberately code-owned. This table only decides which of those reviewed capabilities a role receives; it cannot create a new unguarded permission by typo or by an Admin edit. |
| access | `core_workflowrolecapabilityauditevent` | `core.WorkflowRoleCapabilityAuditEvent` | immutable_event | active | Append-only record of a policy-matrix change made in Django Admin. |
| platform | `core_workflowslaescalation` | `core.WorkflowSlaEscalation` | authoritative_record | active | Idempotent overdue-stage record for supervised operational follow-up. |
| tat | `core_workflowtatdailymetric` | `core.WorkflowTatDailyMetric` | derived_metric | active | Idempotent daily operational TAT trend snapshot. This is a reporting projection only. It never replaces workflow events or changes a case's current state. |
| tat | `core_workflowtatmetricrebuildrequest` | `core.WorkflowTatMetricRebuildRequest` | authoritative_record | active | Durable, mergeable request to rebuild corrected TAT report dates. |
| platform | `core_workflowtimelineannotation` | `core.WorkflowTimelineAnnotation` | authoritative_record | active | Append-only correction/redaction evidence for a projected timeline entry. Original workflow events remain immutable. This record carries the relationship to the original entry and, when authorised, masks sensitive display content without destroying the event shell required for audit. |
| credit_assessment | `credit_assessment_analysis_package` | `credit_assessments.AnalysisPackage` | authoritative_record | active | Immutable analyst report and question-set revision. |
| credit_assessment | `credit_assessment_audit_event` | `credit_assessments.AssessmentEvent` | immutable_event | active | Append-only customer-data-minimized assessment audit history. |
| credit_assessment | `credit_assessment_case_root` | `credit_assessments.CreditAssessment` | authoritative_record | active | Authoritative evidence-and-decision lifecycle linked to one TAT case. |
| credit_assessment | `credit_assessment_document_evidence` | `credit_assessments.AssessmentDocument` | source_evidence | active | Immutable version binding assessment decisions to exact document bytes. |
| credit_assessment | `credit_assessment_engine_job` | `credit_assessments.EngineJob` | integration_job | dormant | Dormant versioned boundary for a future isolated analysis engine. |
| credit_assessment | `credit_assessment_mailbox_cursor` | `credit_assessments.MailboxCursor` | configuration_state | active | Singleton Gmail polling cursor, lease, and health state. |
| credit_assessment | `credit_assessment_manager_decision` | `credit_assessments.AssessmentDecision` | immutable_event | active | Immutable manager action bound to exact evidence and revision. |
| credit_assessment | `credit_assessment_question_item` | `credit_assessments.AnalysisQuestion` | authoritative_record | active | Immutable analyst question in a frozen package. |
| credit_assessment | `credit_assessment_question_response` | `credit_assessments.QuestionResponse` | immutable_event | active | Append-only BRO response revision to an analyst question. |
| credit_assessment | `credit_assessment_response_validation` | `credit_assessments.QuestionValidationEvent` | immutable_event | active | Append-only analyst validation of an exact BRO response. |
| credit_assessment | `credit_assessment_statement_receipt` | `credit_assessments.StatementMailReceipt` | source_evidence | active | Immutable Gmail receipt metadata and restricted statement artifact pointer. |
| credit_assessment | `credit_assessment_statement_secret` | `credit_assessments.AssessmentSecret` | protected_secret | temporary | Short-lived authenticated ciphertext for a statement passcode. |
| homebiogas_operations | `hb_operations_action_event` | `hb_operations.HomeBiogasActionEvent` | immutable_event | active | Append-only evidence for release, progress, and audited milestone corrections. |
| homebiogas_operations | `hb_operations_action_root` | `hb_operations.HomeBiogasAction` | authoritative_record | active | Authoritative post-order installation and commissioning state for one Portal case. |
| origination | `origination_application_reference_state` | `origination.OriginationApplicationReferenceSequence` | processing_record | active | Permanent deployment-wide ORG application reference allocator. |
| origination | `origination_phone_identity_check_record` | `origination.OriginationPhoneIdentityCheck` | source_evidence | active | Fenced advisory provider attempt, independent of application/signing state. |
| origination | `origination_phone_identity_daily_usage` | `origination.OriginationPhoneIdentityDailyUsage` | processing_record | active | Atomic deployment-wide Nairobi-day dispatch allowance, independent of credential rotation. |
| origination | `origination_phone_identity_subject_state` | `origination.OriginationPhoneIdentitySubject` | processing_record | active | Pseudonymous account-bound subject mutex for shared phone registration evidence. |
| origination | `origination_signing_participant_record` | `origination.OriginationSigningParticipant` | authoritative_record | active | Immutable application-owned individual signer and document obligations. |
| payments | `payment_batch` | `payments.PaymentBatch` | authoritative_record | active | Authoritative payment batch from editable preparation through accepted signed scan. |
| payments | `payment_batch_case` | `payments.PaymentBatchCase` | business_assignment | active | Auditable current and removed membership of a Portal case in one payment batch. |
| payments | `payment_batch_event` | `payments.PaymentBatchEvent` | immutable_event | active | Append-only customer-data-minimized history of payment batch mutations. |
| payments | `payment_case_review` | `payments.PaymentCaseReview` | authoritative_record | active | Current per-case Head of Rural decision bound to exact payment data. |
| payments | `payment_invoice_name_agreement` | `payments.InvoiceNameAgreement` | source_evidence | active | Exact signed letter and household facts permitting an invoice-name payment exception. |
| payments | `payment_number_claim` | `payments.PaymentNumberClaim` | authoritative_record | active | Authoritative locked payment-number ownership and explicitly released slots. |
| payments | `payment_package_revision` | `payments.PackageRevision` | immutable_event | active | Authoritative append-only Portal pricing overrides. Permanent finance audit history. |
| platform | `payment_receipt_batch` | `payments.PaymentReceiptBatch` | processing_record | active | One received HomeBiogas invoice delivery, reconciled as a unit. This is deliberately separate from ``InvoiceUploadBatch``: the latter is evidence for one uploaded PDF while a real HB delivery can contain one combined PDF or several files and must yield one payment preparation run. |
| platform | `payment_receipt_item` | `payments.PaymentReceiptItem` | processing_record | active | One parsed invoice and its payment disposition within a receipt batch. |
| payments | `payment_sequence_event` | `payments.PaymentSequenceEvent` | immutable_event | active | Immutable evidence for every official payment-number allocation or adjustment. |
| payments | `payment_sequence_state` | `payments.PaymentSequenceState` | configuration_state | active | Group-scoped source of truth for the next official payment number. |
| portal_fca | `portal_fca_number_claim` | `portal_fca.FcaNumber` | authoritative_record | active | Permanent short display-number assignment to one UUID Portal FCA plan. |
| portal_fca | `portal_fca_officer_membership` | `portal_fca.FcaParticipant` | authoritative_record | active | Named officer membership of one daily FCA; never an access grant. |
| portal_fca | `portal_fca_plan_root` | `portal_fca.Fca` | authoritative_record | active | One daily Portal officer plan filled from native visit logs, with an explicitly finalized report and completion actor/time. |
| portal_lafs | `portal_lafs_case_record` | `portal_lafs.PortalLaf` | authoritative_record | active | Portal case active LAF source and current-version ownership. |
| portal_lafs | `portal_lafs_document_version` | `portal_lafs.PortalLafVersion` | source_evidence | active | Captured Biogas document contract, draft answers and immutable signed bytes. |
| portal_lafs | `portal_lafs_request_event` | `portal_lafs.PortalLafRequest` | immutable_event | active | Idempotent mutation receipts and document access audit. |
| portal_lafs | `portal_lafs_signature_evidence` | `portal_lafs.PortalLafSignature` | immutable_event | active | Append-only signature, consent and exact-document evidence. |
| portal_legacy | `portal_legacy_batch_root` | `portal_legacy.LegacyBatch` | authoritative_record | active | Scoped legacy changeover source manifest. |
| portal_legacy | `portal_legacy_chunk_evidence` | `portal_legacy.LegacyChunk` | source_evidence | active | Checksummed source and pre-replacement Sheet snapshot bytes. |
| portal_legacy | `portal_legacy_draft_record` | `portal_legacy.LegacyDraft` | source_evidence | active | Isolated versioned row review and explicit selection. |
| portal_legacy | `portal_legacy_event_audit` | `portal_legacy.LegacyEvent` | immutable_event | active | Append-only import and continuation confirmation evidence. |
| portal_legacy | `portal_legacy_row_record` | `portal_legacy.LegacyRow` | authoritative_record | active | Reviewed source evidence and explicit historical exceptions. |
| portal_legacy | `portal_legacy_upload_session` | `portal_legacy.LegacyUpload` | authoritative_record | active | Private bounded upload and durable cutover progress bound to one selected source register. |
| portal_recognition | `portal_recognition_live_standing` | `portal_recognition.PortalRecognitionLiveStanding` | derived_cache | active | Expiring, per-viewer live Portal rank baseline for one authorized standing. |
| portal_recognition | `portal_recognition_period_snapshot` | `portal_recognition.PortalRecognitionPeriodSnapshot` | immutable_event | active | Frozen attributed Portal performance facts for one group and settled calendar period. |
| portal | `portal_reminder_delivery` | `portal_reminders.Delivery` | authoritative_record | active | Portal escalation reservations and provider receipts. |
| portal | `portal_reminder_preference` | `portal_reminders.Preference` | authoritative_record | active | Personal Portal reminder channels and consent. |
| report_delivery | `report_delivery_message_root` | `report_delivery.ReportDelivery` | authoritative_record | active | Durable scheduled or one-off export submission, requester/destination evidence and retry ownership; one-off destinations do not approve recurring disclosure. |
| report_delivery | `report_delivery_recipient_link` | `report_delivery.ScheduleRecipient` | configuration_state | active | Explicit approved recipient membership in a report schedule. |
| report_delivery | `report_delivery_recipient_root` | `report_delivery.ApprovedRecipient` | authoritative_record | active | Approved report recipient and explicit disclosure scope. |
| report_delivery | `report_delivery_schedule_root` | `report_delivery.ReportSchedule` | authoritative_record | active | Scoped recurring Portal report configuration and Nairobi dispatch cadence. |
| report_delivery | `report_delivery_webhook_event` | `report_delivery.WebhookReceipt` | immutable_event | active | Verified immutable provider event receipt and replay guard. |
| requisitions | `requisition_order_number_claim` | `requisitions.OrderNumberClaim` | authoritative_record | active | Authoritative locked order-number ownership and explicitly released slots. |
| requisitions | `requisition_order_sequence_event` | `requisitions.OrderSequenceEvent` | immutable_event | active | Immutable customer-data-free evidence for each official sequence mutation. |
| requisitions | `requisition_order_sequence_state` | `requisitions.OrderSequenceState` | configuration_state | active | Group-scoped source of truth for the next official requisition order number. |
| requisitions | `requisition_order_workbook_version` | `requisitions.OrderWorkbookVersion` | source_evidence | active | Exact immutable generated workbook bytes and membership for each order version. |
| requisitions | `requisition_order_workspace_event` | `requisitions.OrderWorkspaceEvent` | immutable_event | active | Append-only generation, amendment and cancellation evidence. |
| sheets | `sheets_publication_state` | `sheet_publications.PublicationState` | derived_cache | active | Coordinate Google Sheets capacity, recovery and reconciliation between processes. |
| staff_auth | `staff_auth_browser_admission` | `staff_auth.StaffBrowserAdmission` | authoritative_record | active | Explicit existing-staff browser opt-in and current browser-only session revocation generation; never workflow authority. |
| staff_auth | `staff_auth_browser_security_state` | `staff_auth.StaffBrowserSecurityState` | security_state | temporary | Shared PostgreSQL native authentication histories, owner-bound lock leases and used-code markers; no identity assurance or workflow grant. |
| staff_auth | `staff_auth_browser_setup_grant` | `staff_auth.StaffBrowserSetupGrant` | security_state | temporary | Expiring mailbox-proof and optional first-password state for the exact existing admitted account. Existing passwords are never replaced; no login or workflow authority. |
| staff_auth | `staff_auth_totp_replay_state` | `staff_auth.StaffTOTPReplayState` | security_state | temporary | Atomically reserve successful native browser TOTP use across workers without retaining plaintext codes or identities. |
| tat_recognition | `tat_recognition_live_standing` | `tat_recognition.TatRecognitionLiveStanding` | derived_cache | active | Expiring, per-viewer live rank baseline for one authorized period and filter scope. |
| tat_recognition | `tat_recognition_period_snapshot` | `tat_recognition.TatRecognitionPeriodSnapshot` | immutable_event | active | Frozen completed-stage facts for one TAT group and settled calendar period. |
| ui_review | `ui_review_decision_event` | `ui_review.ReviewDecision` | immutable_event | active | Append-only human design choices and explicitly recorded device checks. |
| ui_review | `ui_review_revision_root` | `ui_review.ReviewRevision` | source_evidence | active | Exact source-bound synthetic UI comparisons and evidence manifests. |
| ui_review | `ui_review_standard_root` | `ui_review.StandardRelease` | authoritative_record | active | Immutable approved design selections; never authorizes app migration. |

## Relationship and usage details

### `complaint_legacy_chunk_evidence`

- Application identity: `complaint_legacy.ImportChunk` in **Complaint Legacy**
- Source of truth: **Yes**
- Retention: Retain with imported cases; explicit uncommitted discard only.
- Parents: `complaint_legacy.ImportUpload`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/publication.py`, `complaint_legacy/services.py`
- Used by: `complaint_legacy/migrations/0001_initial.py`, `complaint_legacy/models.py`, `complaint_legacy/publication.py`, `complaint_legacy/services.py`, `complaint_legacy/tests_projection.py`, `core/services/database_catalog.py`

### `complaint_legacy_row_record`

- Application identity: `complaint_legacy.ImportRow` in **Complaint Legacy**
- Source of truth: **Yes**
- Retention: Retain committed facts with their case; explicit uncommitted discard only.
- Parents: `complaint_legacy.ImportUpload`, `core.ParsedMessage`
- Children: None
- Cross-domain parents: `core.ParsedMessage`
- Direct ORM writers: `complaint_legacy/services.py`
- Used by: `complaint_legacy/migrations/0001_initial.py`, `complaint_legacy/models.py`, `complaint_legacy/publication.py`, `complaint_legacy/reconciliation.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_projection.py`, `complaint_legacy/tests_reconciliation.py`, `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/report_provenance.py`

### `complaint_legacy_upload_session`

- Application identity: `complaint_legacy.ImportUpload` in **Complaint Legacy**
- Source of truth: **Yes**
- Retention: Retain with imported cases; only explicitly discarded uncommitted uploads may lose source bytes. No automatic purge.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `complaint_legacy.ImportChunk`, `complaint_legacy.ImportRow`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `core/services/group_reset.py`
- Used by: `complaint_legacy/migrations/0001_initial.py`, `complaint_legacy/models.py`, `complaint_legacy/publication.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_projection.py`, `complaint_legacy/tests_reconciliation.py`, `complaint_legacy/views.py`, `core/services/database_catalog.py`, `core/services/group_reset.py`

### `complaints_branch_team`

- Application identity: `complaint_workflow.BranchTeam` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain until owning group deletion.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.OperationalLocation`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`, `core.OperationalLocation`
- Direct ORM writers: `complaint_workflow/services.py`
- Used by: `complaint_workflow/catalogue.py`, `complaint_workflow/migrations/0001_initial.py`, `complaint_workflow/models.py`, `complaint_workflow/reminders.py`, `complaint_workflow/services.py`, `complaint_workflow/tests.py`

### `complaints_case_workflow`

- Application identity: `complaint_workflow.CaseWorkflow` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with owning case and audit history.
- Parents: `core.ComplaintCaseControl`, `core.OperationalLocation`
- Children: `complaint_workflow.Reminder`
- Cross-domain parents: `core.OperationalLocation`
- Direct ORM writers: `complaint_workflow/services.py`, `complaint_workflow/tests.py`
- Used by: `complaint_workflow/catalogue.py`, `complaint_workflow/migrations/0001_initial.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/models.py`, `complaint_workflow/reminders.py`, `complaint_workflow/services.py`, `complaint_workflow/tests.py`

### `complaints_comment_context`

- Application identity: `complaint_conversations.CommentContext` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with the owning complaint and its audit history; no automatic purge. Scoped testing deletion follows the disclosed case closure; external Drive files survive.
- Parents: `auth.User`, `core.CaseUpdate`
- Children: `complaint_conversations.CommentMention`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_conversations/services.py`
- Used by: `complaint_conversations/catalogue.py`, `complaint_conversations/migrations/0001_initial.py`, `complaint_conversations/models.py`, `complaint_conversations/services.py`, `core/services/miniapp_deletion_registry.py`

### `complaints_hb_digest_delivery`

- Application identity: `complaint_workflow.HBDigest` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain until group or recipient deletion.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_workflow/hb_digest.py`
- Used by: `complaint_workflow/catalogue.py`, `complaint_workflow/hb_digest.py`, `complaint_workflow/migrations/0005_hb_digest.py`, `complaint_workflow/models.py`, `complaint_workflow/tests.py`

### `complaints_mention_link`

- Application identity: `complaint_conversations.CommentMention` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with the owning complaint and its audit history; no automatic purge. Scoped testing deletion follows the disclosed case closure; external Drive files survive.
- Parents: `auth.User`, `complaint_conversations.CommentContext`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_conversations/services.py`
- Used by: `complaint_conversations/catalogue.py`, `complaint_conversations/migrations/0001_initial.py`, `complaint_conversations/models.py`, `complaint_conversations/services.py`, `core/services/miniapp_deletion_registry.py`

### `complaints_reaction_state`

- Application identity: `complaint_conversations.CommentReaction` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with the owning complaint and its audit history; no automatic purge. Scoped testing deletion follows the disclosed case closure; external Drive files survive.
- Parents: `auth.User`, `core.CaseUpdate`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_conversations/services.py`
- Used by: `complaint_conversations/catalogue.py`, `complaint_conversations/migrations/0001_initial.py`, `complaint_conversations/models.py`, `complaint_conversations/services.py`, `core/services/miniapp_deletion_registry.py`

### `complaints_reminder_delivery`

- Application identity: `complaint_workflow.Reminder` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with owning case. No automatic purge.
- Parents: `complaint_workflow.CaseWorkflow`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `complaint_workflow/reminders.py`, `complaint_workflow/tests.py`
- Used by: `complaint_publications/management/commands/drain_complaint_publications.py`, `complaint_workflow/catalogue.py`, `complaint_workflow/migrations/0001_initial.py`, `complaint_workflow/models.py`, `complaint_workflow/reminders.py`, `complaint_workflow/tests.py`, `report_delivery/reminder_email.py`, `report_delivery/tests_reminder_email.py`, `sheet_publications/management/commands/drain_sheet_publications.py`

### `complaints_reminder_policy`

- Application identity: `complaint_workflow.ReminderPolicy` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain until group deletion.
- Parents: `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_workflow/channels.py`, `complaint_workflow/tests.py`
- Used by: `complaint_workflow/catalogue.py`, `complaint_workflow/channels.py`, `complaint_workflow/migrations/0003_reminder_channels.py`, `complaint_workflow/models.py`, `complaint_workflow/tests.py`

### `complaints_upload_attempt`

- Application identity: `complaint_publications.UploadAttempt` in **Complaints**
- Source of truth: **Yes**
- Retention: Uncommitted attempts expire after 24 hours; committed metadata follows owning complaint retention.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.ParsedMessage`
- Children: `complaint_publications.UploadFile`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_publications/services.py`
- Used by: `complaint_publications/admin.py`, `complaint_publications/catalogue.py`, `complaint_publications/migrations/0001_initial.py`, `complaint_publications/models.py`, `complaint_publications/services.py`, `core/services/group_reset.py`

### `complaints_upload_file`

- Application identity: `complaint_publications.UploadFile` in **Complaints**
- Source of truth: **Yes**
- Retention: Unpublished bytes retained for IT resolution; successful bytes purged 24 hours after verified publication. Metadata follows the case.
- Parents: `complaint_publications.UploadAttempt`, `core.ComplaintCaseEvidence`, `core.IntegrationOperation`
- Children: None
- Cross-domain parents: `core.IntegrationOperation`
- Direct ORM writers: `complaint_publications/services.py`, `complaint_publications/worker.py`, `core/services/group_reset.py`
- Used by: `complaint_publications/admin.py`, `complaint_publications/catalogue.py`, `complaint_publications/migrations/0001_initial.py`, `complaint_publications/models.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `core/services/complaint_cases.py`, `core/services/group_reset.py`

### `complaints_whatsapp_consent`

- Application identity: `complaint_workflow.WhatsAppConsent` in **Complaints**
- Source of truth: **Yes**
- Retention: Remove on withdrawal, account or group deletion.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_workflow/channels.py`
- Used by: `complaint_workflow/catalogue.py`, `complaint_workflow/channels.py`, `complaint_workflow/migrations/0003_reminder_channels.py`, `complaint_workflow/models.py`

### `core_accesscontrolchangerequest`

- Application identity: `core.AccessControlChangeRequest` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.AccessControlChangeRequest`
- Children: `core.AccessControlChangeRequest`, `core.AccessControlNotification`, `core.AccessControlPolicySnapshot`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/access_control.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/business_admin.py`, `core/services/user_hard_delete.py`

### `core_accesscontrolcheckerassignment`

- Application identity: `core.AccessControlCheckerAssignment` in **Access**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/access_control.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/access_control.py`, `core/services/user_hard_delete.py`

### `core_accesscontrolnotification`

- Application identity: `core.AccessControlNotification` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.AccessControlChangeRequest`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/access_control.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/access_control.py`, `core/services/user_hard_delete.py`

### `core_accesscontrolpolicysnapshot`

- Application identity: `core.AccessControlPolicySnapshot` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.AccessControlChangeRequest`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/access_control.py`, `core/services/staff_lifecycle.py`
- Used by: `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/staff_lifecycle.py`

### `core_accesscontrolpolicystate`

- Application identity: `core.AccessControlPolicyState` in **Access**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/access_control.py`, `core/services/user_hard_delete.py`, `portal_fca/tests.py`
- Used by: `complaint_legacy/migrations/0002_it_capability.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `core/services/access_control.py`, `core/services/fresh_database_baseline.py`, `core/services/staff_lifecycle.py`, `core/services/user_hard_delete.py`, `origination/migrations/0003_independent_capabilities.py`, `origination/migrations/0011_phone_identity_pilot_capability.py`, `origination/migrations/0015_application_invalidation.py`, `portal_fca/migrations/0002_fca_capabilities.py`, `portal_fca/tests.py`, `portal_legacy/migrations/0005_it_import_capability.py`, `report_delivery/one_off.py`

### `core_accessgrant`

- Application identity: `core.AccessGrant` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.OperationalLocation`, `core.Product`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`, `core.OperationalLocation`, `core.Product`
- Direct ORM writers: `complaint_legacy/tests.py`, `complaint_workflow/tests.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/staff_access_readiness.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_phone_identity.py`, `origination/tests_references.py`, `origination/tests_signing_presentation.py`, `origination/tests_workflow_improvements.py`, `portal_fca/tests.py`, `portal_lafs/tests.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `report_delivery/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_settings.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`, `staff_auth/tests_complaints_tasks_transport.py`, `staff_auth/tests_complaints_transport.py`
- Used by: `complaint_conversations/services.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/services.py`, `complaint_workflow/tests.py`, `core/api/portal_fca_views.py`, `core/api/portal_views.py`, `core/management/commands/check_portal_role_separation.py`, `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/access_grant_governance.py`, `core/services/access_policies.py`, `core/services/business_admin.py`, `core/services/fresh_database_baseline.py`, `core/services/jawabu_approvals.py`, `core/services/jawabu_comments.py`, `core/services/location_catalog.py`, `core/services/locations.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_imports.py`, `core/services/portal_navigation.py`, `core/services/portal_recognition.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/staff_access_readiness.py`, `core/services/staff_lifecycle.py`, `core/services/table_layouts.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_reporting.py`, `core/services/tat_responsibilities.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`, `core/services/telegram_identity.py`, `core/services/user_hard_delete.py`, `core/services/workflow_access.py`, `core/services/workflow_recognition.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/services/origination_dispatch.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_migrations.py`, `origination/tests_phone_identity.py`, `origination/tests_references.py`, `origination/tests_signing_plans.py`, `origination/tests_signing_presentation.py`, `origination/tests_workflow_improvements.py`, `portal_fca/tests.py`, `portal_lafs/tests.py`, `portal_legacy/importer.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `report_delivery/one_off.py`, `report_delivery/services.py`, `report_delivery/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_settings.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`, `staff_auth/tests_complaints_tasks_transport.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`, `staff_auth/tests_transport.py`

### `core_branchservicearea`

- Application identity: `core.BranchServiceArea` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.OperationalLocation`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`
- Used by: `core/services/database_catalog.py`, `core/services/location_catalog.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`

### `core_businesscalendarholiday`

- Application identity: `core.BusinessCalendarHoliday` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_settings.py`
- Used by: `core/services/business_calendar.py`, `core/services/miniapp_settings.py`

### `core_capabilityusagedaily`

- Application identity: `core.CapabilityUsageDaily` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/access_control.py`
- Used by: `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/user_hard_delete.py`

### `core_caseupdate`

- Application identity: `core.CaseUpdate` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ParsedMessage`
- Children: `complaint_conversations.CommentContext`, `complaint_conversations.CommentReaction`, `core.ComplaintCaseEvidence`
- Cross-domain parents: None
- Direct ORM writers: `complaint_conversations/services.py`, `complaint_publications/worker.py`, `complaint_workflow/services.py`, `core/services/case_updates.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/group_reset.py`, `staff_auth/tests_complaints_operations_transport.py`, `staff_auth/tests_complaints_transport.py`
- Used by: `complaint_conversations/catalogue.py`, `complaint_conversations/models.py`, `complaint_conversations/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_reconciliation.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `complaint_workflow/services.py`, `core/services/case_updates.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/complaint_register.py`, `core/services/complaint_timing.py`, `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/reporting_relationships.py`, `staff_auth/tests_complaints_operations_transport.py`, `staff_auth/tests_complaints_transport.py`

### `core_complaintcasecontrol`

- Application identity: `core.ComplaintCaseControl` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain with the complaint and its audit history; only disclosed owning-workflow testing deletion may remove it.
- Parents: `auth.User`, `core.ComplaintCategory`, `core.JawabuCustomer`, `core.OperationalLocation`, `core.ParsedMessage`
- Children: `complaint_workflow.CaseWorkflow`, `core.ComplaintCaseEvent`
- Cross-domain parents: `auth.User`, `core.JawabuCustomer`, `core.OperationalLocation`
- Direct ORM writers: `complaint_legacy/publication.py`, `complaint_legacy/services.py`, `complaint_legacy/tests_browser.py`, `complaint_legacy/tests_projection.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `complaint_workflow/tests.py`, `core/services/complaint_cases.py`, `core/services/complaint_publication.py`, `core/services/group_reset.py`, `core/services/portal_full_reset.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`
- Used by: `complaint_legacy/publication.py`, `complaint_legacy/reconciliation.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_browser.py`, `complaint_legacy/tests_projection.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `complaint_workflow/hb_digest.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/models.py`, `complaint_workflow/services.py`, `complaint_workflow/tests.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/complaint_publication.py`, `core/services/complaint_register.py`, `core/services/complaint_routing.py`, `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`, `sheet_publications/reconcile.py`

### `core_complaintcaseevent`

- Application identity: `core.ComplaintCaseEvent` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.ComplaintCaseControl`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_legacy/reconciliation.py`, `complaint_legacy/services.py`, `complaint_workflow/services.py`, `core/services/case_updates.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/group_reset.py`
- Used by: `complaint_legacy/reconciliation.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_reconciliation.py`, `complaint_workflow/services.py`, `core/services/case_updates.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/complaint_timing.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`

### `core_complaintcaseevidence`

- Application identity: `core.ComplaintCaseEvidence` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.CaseUpdate`, `core.ParsedMessage`
- Children: `complaint_publications.UploadFile`
- Cross-domain parents: None
- Direct ORM writers: `complaint_publications/services.py`, `core/services/complaint_cases.py`, `core/services/group_reset.py`, `staff_auth/tests_complaints_operations_transport.py`
- Used by: `complaint_publications/models.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `core/api/browser_complaint_operations.py`, `core/services/complaint_cases.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/reporting_relationships.py`, `staff_auth/tests_complaints_operations_transport.py`

### `core_complaintcaseimportbatch`

- Application identity: `core.ComplaintCaseImportBatch` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `core.ComplaintCaseImportItem`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/complaint_imports.py`, `core/services/group_reset.py`
- Used by: `core/services/complaint_imports.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`

### `core_complaintcaseimportitem`

- Application identity: `core.ComplaintCaseImportItem` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ComplaintCaseImportBatch`, `core.ParsedMessage`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/complaint_imports.py`, `core/services/group_reset.py`
- Used by: `core/services/complaint_cases.py`, `core/services/complaint_imports.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/report_provenance.py`

### `core_complaintcasesequence`

- Application identity: `core.ComplaintCaseSequence` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/complaint_cases.py`
- Used by: `core/services/complaint_cases.py`

### `core_complaintcategory`

- Application identity: `core.ComplaintCategory` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `core.ComplaintCaseControl`, `core.ComplaintCategoryAlias`, `core.ComplaintCategoryAvailability`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`
- Used by: `core/services/complaint_cases.py`, `core/services/complaint_register.py`, `core/services/database_catalog.py`, `core/services/fresh_database_baseline.py`, `core/services/miniapp_deletion_registry.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`

### `core_complaintcategoryalias`

- Application identity: `core.ComplaintCategoryAlias` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `core.ComplaintCategory`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/complaint_cases.py`, `core/services/miniapp_deletion_registry.py`

### `core_complaintcategoryavailability`

- Application identity: `core.ComplaintCategoryAvailability` in **Complaints**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `core.ComplaintCategory`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`

### `core_complianceauditchainstate`

- Application identity: `core.ComplianceAuditChainState` in **Audit**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/tests.py`, `core/services/compliance_audit.py`, `hb_operations/tests_deposits.py`, `origination/tests_application_downloads.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_simplification.py`, `origination/tests_identity_copies.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_phone_identity.py`, `origination/tests_signing_plans.py`, `origination/tests_unsigned_applications.py`, `payments/tests.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_enrollment.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`, `staff_auth/tests_production.py`, `staff_auth/tests_production_transport.py`, `staff_auth/tests_security_cache.py`, `staff_auth/tests_transport.py`, `staff_auth/transport_test_runner.py`
- Used by: `complaint_legacy/tests.py`, `core/services/compliance_audit.py`, `hb_operations/tests_deposits.py`, `origination/tests_application_downloads.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_simplification.py`, `origination/tests_identity_copies.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_phone_identity.py`, `origination/tests_signing_plans.py`, `origination/tests_unsigned_applications.py`, `payments/tests.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_enrollment.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`, `staff_auth/tests_production.py`, `staff_auth/tests_production_transport.py`, `staff_auth/tests_security_cache.py`, `staff_auth/tests_transport.py`, `staff_auth/transport_test_runner.py`

### `core_complianceauditcheckpoint`

- Application identity: `core.ComplianceAuditCheckpoint` in **Audit**
- Source of truth: **No**
- Retention: Retained as compliance evidence; created only by the supervised checkpoint command.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/compliance_audit.py`
- Used by: `core/services/compliance_audit.py`, `core/services/database_catalog.py`

### `core_complianceauditevent`

- Application identity: `core.ComplianceAuditEvent` in **Audit**
- Source of truth: **Yes**
- Retention: Permanent; application deletion is prohibited.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_conversations/services.py`, `core/services/compliance_audit.py`, `core/services/portal_maintenance.py`, `origination/tests_workflow_improvements.py`, `portal_lafs/tests_deletion.py`, `staff_auth/transport_test_runner.py`
- Used by: `complaint_conversations/services.py`, `complaint_workflow/channels.py`, `complaint_workflow/services.py`, `core/management/commands/sample_compliance_audit.py`, `core/services/complaint_cases.py`, `core/services/complaint_timing.py`, `core/services/compliance_audit.py`, `core/services/database_catalog.py`, `core/services/miniapp_deletion.py`, `core/services/portal_maintenance.py`, `core/services/portal_reporting.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `core/services/tat_full_reset.py`, `core/services/user_hard_delete.py`, `origination/services/application_lifecycle.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_laf_bootstrap.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_workflow_improvements.py`, `payments/receipt_batches.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/tests_completion.py`, `portal_legacy/tests_report_reads.py`, `staff_auth/browser_api.py`, `staff_auth/enrollment_state.py`, `staff_auth/initial_setup.py`, `staff_auth/invitations.py`, `staff_auth/lifecycle.py`, `staff_auth/setup_api.py`, `staff_auth/tests_abuse.py`, `staff_auth/tests_browser_api.py`, `staff_auth/tests_enrollment.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`, `staff_auth/tests_production.py`, `staff_auth/tests_replay.py`, `staff_auth/tests_transport.py`, `staff_auth/transport_test_runner.py`

### `core_deleteduseridentity`

- Application identity: `core.DeletedUserIdentity` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.UserHardDeletionBatch`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/user_hard_delete.py`
- Used by: `core/services/user_hard_delete.py`

### `core_documentphysicalsignoff`

- Application identity: `core.DocumentPhysicalSignoff` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.PaymentDocument`, `core.RequisitionBatch`
- Children: `core.DocumentPhysicalSignoffEvent`, `hb_operations.HomeBiogasAction`
- Cross-domain parents: `core.PaymentDocument`, `core.RequisitionBatch`
- Direct ORM writers: `core/services/portal_full_reset.py`, `hb_operations/tests.py`, `portal_reminders/tests.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`
- Used by: `core/api/portal_views.py`, `core/services/document_signoffs.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_recovery.py`, `hb_operations/models.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `payments/services.py`, `payments/tests_signed_scan_upload.py`, `portal_legacy/fence.py`, `portal_legacy/tests_order_handover.py`, `portal_reminders/tests.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`

### `core_documentphysicalsignoffevent`

- Application identity: `core.DocumentPhysicalSignoffEvent` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.DocumentPhysicalSignoff`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/document_signoffs.py`
- Used by: `core/services/document_signoffs.py`, `core/services/miniapp_deletion_registry.py`

### `core_documentsignoffpolicy`

- Application identity: `core.DocumentSignoffPolicy` in **Integration**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/access_control.py`, `payments/tests_signed_scan_upload.py`, `portal_legacy/tests_order_handover.py`, `requisitions/tests_archive.py`, `requisitions/tests_repairs.py`
- Used by: `core/services/access_control.py`, `core/services/document_signoffs.py`, `core/services/miniapp_deletion_registry.py`, `hb_operations/services.py`, `payments/tests.py`, `payments/tests_signed_scan_upload.py`, `portal_legacy/tests_order_handover.py`, `requisitions/tests_archive.py`, `requisitions/tests_repairs.py`

### `core_durablejobrunnerheartbeat`

- Application identity: `core.DurableJobRunnerHeartbeat` in **Platform**
- Source of truth: **Yes**
- Retention: Service-managed bounded retention; see the owning service and deployment settings.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/durable_jobs.py`
- Used by: `complaint_publications/services.py`, `core/services/durable_jobs.py`, `core/services/portal_publication.py`, `core/services/tat_full_reset.py`, `origination/services/origination_sms_delivery.py`

### `core_emergencyaccessgrant`

- Application identity: `core.EmergencyAccessGrant` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.Product`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`, `core.Product`
- Direct ORM writers: `core/services/access_control.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `origination/tests.py`
- Used by: `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/staff_access_readiness.py`, `core/services/telegram_identity.py`, `core/services/user_hard_delete.py`, `origination/tests.py`

### `core_fcaimportrecord`

- Application identity: `core.FcaImportRecord` in **Jawabu**
- Source of truth: **No**
- Retention: Retained with its FCA import and Jawabu workflow evidence.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/fca.py`, `core/services/group_reset.py`, `core/services/portal_full_reset.py`, `origination/tests.py`
- Used by: `core/api/views.py`, `core/services/database_catalog.py`, `core/services/fca.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/sheet_publication.py`, `core/services/workflow_links.py`, `origination/tests.py`

### `core_groupsheetconfiguration`

- Application identity: `core.GroupSheetConfiguration` in **Platform**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: `complaint_legacy.ImportUpload`, `complaint_publications.UploadAttempt`, `complaint_workflow.BranchTeam`, `complaint_workflow.HBDigest`, `complaint_workflow.ReminderPolicy`, `complaint_workflow.WhatsAppConsent`, `core.AccessGrant`, `core.ComplaintCategoryAvailability`, `core.EmergencyAccessGrant`, `core.InvoiceUploadBatch`, `core.JawabuFarmerMaster`, `core.LiveSheetRecordChange`, `core.PortalVoiceTranscriptionAttempt`, `core.RequisitionBatch`, `core.SheetRegisterContract`, `core.StaffTelegramGroupInvitation`, `core.TatActionTask`, `core.TatConfigurationEvent`, `core.TatEscalationRule`, `core.TatGroupExceptionStatus`, `core.TatRepairJob`, `core.TatResponsibilityAssignment`, `core.WorkflowConfigurationChangeRequest`, `core.WorkflowPilotFormulaReadiness`, `origination.LoanOriginationApplication`, `payments.PaymentBatch`, `payments.PaymentReceiptBatch`, `payments.PaymentSequenceState`, `portal_legacy.LegacyBatch`, `portal_reminders.Delivery`, `report_delivery.ApprovedRecipient`, `report_delivery.ReportSchedule`, `requisitions.OrderSequenceState`
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/tests.py`, `complaint_publications/worker.py`, `core/services/fca.py`, `core/services/portal_publication.py`, `core/services/staff_telegram_onboarding.py`, `core/services/tat_reporting.py`, `core/services/tat_setup.py`, `core/services/workflow_pilot_purge.py`, `credit_assessments/tests.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/tests.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_invoice_agreements.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/tests.py`, `portal_legacy/tests_reconciliation.py`, `portal_reminders/tests.py`, `report_delivery/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_settings.py`, `requisitions/tests.py`, `requisitions/tests_number_concurrency.py`, `requisitions/tests_operations_api.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_production_transport.py`, `staff_auth/tests_transport.py`
- Used by: `complaint_legacy/models.py`, `complaint_legacy/publication.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_publications/admin.py`, `complaint_publications/models.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `complaint_workflow/channels.py`, `complaint_workflow/hb_digest.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/models.py`, `complaint_workflow/services.py`, `core/api/browser_complaint_operations.py`, `core/api/browser_complaint_views.py`, `core/api/complaint_case_views.py`, `core/api/portal_views.py`, `core/management/commands/audit_named_sheet_columns.py`, `core/management/commands/probe_integrations.py`, `core/management/commands/repair_portal_sheet_numbers.py`, `core/management/commands/repair_tat_sheet_duplicates.py`, `core/management/commands/resync_tat_tracker_cases.py`, `core/management/commands/seed_sheet_register_contracts.py`, `core/management/commands/sync_telegram_commands.py`, `core/management/commands/sync_telegram_launchers.py`, `core/services/access_control.py`, `core/services/complaint_cases.py`, `core/services/complaint_register.py`, `core/services/document_signoffs.py`, `core/services/fca.py`, `core/services/fresh_database_baseline.py`, `core/services/group_config.py`, `core/services/group_reset.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_parser.py`, `core/services/jawabu.py`, `core/services/jawabu_case360.py`, `core/services/jawabu_master.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/miniapp_launcher.py`, `core/services/miniapp_settings.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/portal_publication.py`, `core/services/sheet_analyzer.py`, `core/services/sheet_publication.py`, `core/services/spin_credit.py`, `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`, `core/services/sync_governance.py`, `core/services/tat_comments.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_recovery.py`, `core/services/tat_register.py`, `core/services/tat_repair_jobs.py`, `core/services/tat_reporting.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`, `core/services/tat_update_dispatch.py`, `core/services/telegram_identity.py`, `core/services/telegram_launchers.py`, `core/services/user_hard_delete.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_sla.py`, `credit_assessments/services.py`, `credit_assessments/tests.py`, `hb_operations/management/commands/reconcile_hb_deposit_holds.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/models.py`, `origination/tests.py`, `origination/views.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_invoice_agreements.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/import_views.py`, `portal_legacy/importer.py`, `portal_legacy/models.py`, `portal_legacy/tests.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/views.py`, `portal_reminders/models.py`, `portal_reminders/policy.py`, `portal_reminders/tests.py`, `report_delivery/models.py`, `report_delivery/settings.py`, `report_delivery/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_settings.py`, `requisitions/management/commands/audit_finance_order_links.py`, `requisitions/models.py`, `requisitions/tests.py`, `requisitions/tests_number_concurrency.py`, `requisitions/tests_operations_api.py`, `sheet_publications/reconcile.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_production_transport.py`, `staff_auth/tests_transport.py`, `staff_auth/transport_test_urls.py`

### `core_integrationcircuitstate`

- Application identity: `core.IntegrationCircuitState` in **Integration**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/external_resilience.py`, `core/services/miniapp_deletion_sheets.py`, `origination/tests_phone_identity.py`
- Used by: `core/api/portal_views.py`, `core/services/external_resilience.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/portal_publication.py`, `core/services/portal_visit_storage.py`, `origination/tests_phone_identity.py`

### `core_integrationoperation`

- Application identity: `core.IntegrationOperation` in **Integration**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `complaint_publications.UploadFile`, `origination.OriginationPhoneIdentityCheck`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_legacy/publication.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `core/api/portal_views.py`, `core/services/complaint_publication.py`, `core/services/external_resilience.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion.py`, `core/services/portal_full_reset.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_laf_bootstrap.py`, `origination/services/origination_sms_delivery.py`, `origination/tests_advanta_sms.py`, `origination/tests_approval.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_phone_identity.py`, `origination/tests_workflow_improvements.py`, `portal_lafs/publication.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/tests.py`, `portal_legacy/tests_live_cases.py`, `sheet_publications/management/commands/drain_sheet_publications.py`
- Used by: `complaint_legacy/publication.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_browser.py`, `complaint_legacy/tests_projection.py`, `complaint_publications/models.py`, `complaint_publications/services.py`, `complaint_publications/worker.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/tests.py`, `core/api/portal_views.py`, `core/api/views.py`, `core/management/commands/drain_portal_publications.py`, `core/management/commands/probe_integrations.py`, `core/services/complaint_cases.py`, `core/services/complaint_imports.py`, `core/services/complaint_publication.py`, `core/services/complaint_recovery.py`, `core/services/external_resilience.py`, `core/services/group_reset.py`, `core/services/invoice_cleanup.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/portal_publication.py`, `core/services/portal_recovery.py`, `core/services/portal_visit_storage.py`, `core/services/tat_comments.py`, `core/services/tat_recovery.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`, `origination/migrations/0009_signer_sms_provider.py`, `origination/models.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_esign.py`, `origination/services/origination_laf_bootstrap.py`, `origination/services/origination_sms_delivery.py`, `origination/services/phone_identity.py`, `origination/tests_advanta_sms.py`, `origination/tests_approval.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_phone_identity.py`, `origination/tests_signing_migrations.py`, `origination/tests_workflow_improvements.py`, `portal_lafs/management/commands/drain_portal_lafs.py`, `portal_lafs/publication.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/fence.py`, `portal_legacy/tests.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_previsit.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`, `sheet_publications/health.py`, `sheet_publications/management/commands/drain_sheet_publications.py`, `sheet_publications/reconcile.py`, `sheet_publications/tests.py`

### `core_invoiceidentityreview`

- Application identity: `core.InvoiceIdentityReview` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuFarmerMaster`, `core.ParsedInvoice`
- Children: `core.InvoiceNameChangeItem`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`
- Used by: `core/services/invoice_identity.py`, `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_dashboard.py`, `payments/tests_invoice_agreements.py`

### `core_invoicenamechangebatch`

- Application identity: `core.InvoiceNameChangeBatch` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.InvoiceNameChangeLetterArtifact`
- Children: `core.InvoiceNameChangeItem`, `core.InvoiceNameChangeLetterArtifact`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`, `core/services/portal_full_reset.py`
- Used by: `core/api/portal_views.py`, `core/services/invoice_identity.py`, `core/services/invoice_name_change_letters.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`

### `core_invoicenamechangeitem`

- Application identity: `core.InvoiceNameChangeItem` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.InvoiceIdentityReview`, `core.InvoiceNameChangeBatch`, `core.InvoiceNameChangeItem`, `core.JawabuFarmerMaster`, `core.JawabuHouseholdRelationship`, `core.ParsedInvoice`
- Children: `core.InvoiceNameChangeItem`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`, `core/services/portal_full_reset.py`
- Used by: `core/api/portal_views.py`, `core/services/invoice_identity.py`, `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`

### `core_invoicenamechangeletterartifact`

- Application identity: `core.InvoiceNameChangeLetterArtifact` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.InvoiceNameChangeBatch`, `core.InvoiceNameChangeLetterTemplate`
- Children: `core.InvoiceNameChangeBatch`, `payments.InvoiceNameAgreement`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_name_change_letters.py`, `core/services/portal_full_reset.py`
- Used by: `core/api/portal_views.py`, `core/services/invoice_identity.py`, `core/services/invoice_name_change_letters.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`, `payments/models.py`

### `core_invoicenamechangelettertemplate`

- Application identity: `core.InvoiceNameChangeLetterTemplate` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: `core.InvoiceNameChangeLetterArtifact`
- Cross-domain parents: None
- Direct ORM writers: `payments/tests_invoice_agreements.py`
- Used by: `core/services/invoice_name_change_letters.py`, `core/services/miniapp_deletion_registry.py`, `payments/tests_invoice_agreements.py`

### `core_invoiceuploadbatch`

- Application identity: `core.InvoiceUploadBatch` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`
- Children: `core.ParsedInvoice`, `payments.PaymentReceiptItem`
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/invoice_cleanup.py`, `core/services/invoice_parser.py`, `core/services/portal_full_reset.py`, `hb_operations/tests.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `requisitions/tests_operations_api.py`
- Used by: `core/api/portal_views.py`, `core/management/commands/inventory_invoice_recovery.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_identity.py`, `core/services/invoice_parser.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_recovery.py`, `hb_operations/tests.py`, `payments/models.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `portal_legacy/fence.py`, `requisitions/tests_operations_api.py`

### `core_jawabuapprovalcondition`

- Application identity: `core.JawabuApprovalCondition` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.JawabuApprovalRecord`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/api/portal_views.py`, `core/services/jawabu_approvals.py`, `core/services/miniapp_deletion_registry.py`

### `core_jawabuapprovaldelegation`

- Application identity: `core.JawabuApprovalDelegation` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.Product`
- Children: `core.JawabuApprovalDelegationEvent`, `core.JawabuApprovalRecord`
- Cross-domain parents: `auth.User`, `core.Product`
- Direct ORM writers: `core/services/access_control.py`, `core/services/jawabu_approvals.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/user_hard_delete.py`
- Used by: `core/api/portal_views.py`, `core/services/access_control.py`, `core/services/jawabu_approvals.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/staff_lifecycle.py`, `core/services/user_hard_delete.py`

### `core_jawabuapprovaldelegationevent`

- Application identity: `core.JawabuApprovalDelegationEvent` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.JawabuApprovalDelegation`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/jawabu_approvals.py`
- Used by: `core/services/jawabu_approvals.py`

### `core_jawabuapprovalrecord`

- Application identity: `core.JawabuApprovalRecord` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.JawabuApprovalDelegation`, `core.JawabuFarmerMaster`, `core.PaymentDocument`
- Children: `core.JawabuApprovalCondition`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/jawabu_approvals.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `requisitions/tests.py`
- Used by: `core/services/jawabu_approvals.py`, `core/services/jawabu_case360.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_full_reset.py`, `core/services/portal_report_insights.py`, `portal_reminders/worklist.py`, `requisitions/tests.py`

### `core_jawabucasecomment`

- Application identity: `core.JawabuCaseComment` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.JawabuFarmerMaster`, `core.JawabuPipelineEvent`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/jawabu_comments.py`, `core/services/portal_full_reset.py`
- Used by: `core/services/jawabu_comments.py`, `core/services/jawabu_master.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/sheet_publication.py`

### `core_jawabucustomer`

- Application identity: `core.JawabuCustomer` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: `core.ComplaintCaseControl`, `core.JawabuCustomerPhoneHistory`, `core.JawabuFarmerMaster`, `core.JawabuRelatedPerson`, `origination.LoanOriginationApplication`
- Cross-domain parents: None
- Direct ORM writers: `core/services/jawabu_identity.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `core/services/system_export.py`, `portal_legacy/services.py`, `portal_legacy/tests_review.py`
- Used by: `core/services/complaint_cases.py`, `core/services/invoice_identity.py`, `core/services/jawabu_customer_quality.py`, `core/services/jawabu_data_quality.py`, `core/services/jawabu_identity.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/system_export.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `portal_legacy/services.py`, `portal_legacy/tests_review.py`

### `core_jawabucustomerfieldprovenance`

- Application identity: `core.JawabuCustomerFieldProvenance` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuFarmerMaster`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/jawabu_customer_quality.py`
- Used by: `core/services/jawabu_customer_quality.py`, `core/services/miniapp_deletion_registry.py`, `core/services/workflow_timeline.py`

### `core_jawabucustomerphonehistory`

- Application identity: `core.JawabuCustomerPhoneHistory` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `core.JawabuCustomer`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/jawabu_customer_quality.py`
- Used by: `core/services/jawabu_customer_quality.py`, `core/services/jawabu_identity.py`, `core/services/portal_imports.py`

### `core_jawabudataqualityissue`

- Application identity: `core.JawabuDataQualityIssue` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuFarmerMaster`
- Children: `core.JawabuDataQualityResolution`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`, `core/services/jawabu_validation.py`, `portal_legacy/services.py`
- Used by: `core/services/invoice_identity.py`, `core/services/jawabu_validation.py`, `core/services/miniapp_deletion_registry.py`, `portal_legacy/services.py`

### `core_jawabudataqualityresolution`

- Application identity: `core.JawabuDataQualityResolution` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuDataQualityIssue`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/workflow_timeline.py`

### `core_jawabufarmermaster`

- Application identity: `core.JawabuFarmerMaster` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`, `core.JawabuCustomer`, `core.OperationalLocation`, `core.Product`, `core.ProductVersion`, `core.RequisitionBatch`
- Children: `core.InvoiceIdentityReview`, `core.InvoiceNameChangeItem`, `core.JawabuApprovalRecord`, `core.JawabuCaseComment`, `core.JawabuCustomerFieldProvenance`, `core.JawabuDataQualityIssue`, `core.JawabuHouseholdRelationship`, `core.JawabuMediaAccessEvent`, `core.JawabuPipelineEvent`, `core.MediaAttachment`, `core.ParsedInvoice`, `core.PortalCaseWorkspace`, `core.PortalVoiceTranscriptionAttempt`, `hb_operations.HomeBiogasAction`, `payments.PaymentBatchCase`, `payments.PaymentReceiptItem`, `portal_lafs.PortalLaf`, `portal_legacy.LegacyRow`
- Cross-domain parents: `core.GroupSheetConfiguration`, `core.OperationalLocation`, `core.Product`, `core.ProductVersion`
- Direct ORM writers: `core/api/portal_views.py`, `core/services/fca.py`, `core/services/jawabu_master.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `core/services/portal_visit_storage.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/tests.py`, `payments/receipt_batches.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_browser.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_report_reads.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_updates.py`, `portal_reminders/tests.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`, `sheet_publications/management/commands/drain_sheet_publications.py`
- Used by: `core/api/portal_fca_views.py`, `core/api/portal_views.py`, `core/management/commands/backfill_jbl_schedule_status.py`, `core/management/commands/drain_portal_publications.py`, `core/management/commands/normalize_jawabu_dates.py`, `core/services/complaint_customer_lookup.py`, `core/services/fca.py`, `core/services/fresh_database_baseline.py`, `core/services/group_reset.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_identity.py`, `core/services/invoice_parser.py`, `core/services/jawabu_approvals.py`, `core/services/jawabu_case360.py`, `core/services/jawabu_case_reference.py`, `core/services/jawabu_comments.py`, `core/services/jawabu_customer_quality.py`, `core/services/jawabu_data_quality.py`, `core/services/jawabu_identity.py`, `core/services/jawabu_master.py`, `core/services/jawabu_media_access.py`, `core/services/jawabu_pipeline.py`, `core/services/jawabu_validation.py`, `core/services/location_catalog.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/payment_documents.py`, `core/services/portal_case_corrections.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/portal_publication.py`, `core/services/portal_reporting.py`, `core/services/portal_visit_storage.py`, `core/services/portal_withdrawals.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `core/services/reporting_relationships.py`, `core/services/requisition.py`, `core/services/sheet_publication.py`, `core/services/system_export.py`, `core/services/sysup_review.py`, `core/services/workflow_links.py`, `core/services/workflow_sla.py`, `core/services/workflow_timeline.py`, `hb_operations/deposits.py`, `hb_operations/management/commands/backfill_invoice_serials.py`, `hb_operations/management/commands/reconcile_hb_deposit_holds.py`, `hb_operations/models.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/tests.py`, `payments/invoice_agreements.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_signed_scan_upload.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_lafs/models.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`, `portal_lafs/views.py`, `portal_legacy/continuation.py`, `portal_legacy/fence.py`, `portal_legacy/importer.py`, `portal_legacy/models.py`, `portal_legacy/projection.py`, `portal_legacy/registers.py`, `portal_legacy/row_sync.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_browser.py`, `portal_legacy/tests_completion.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_report_reads.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`, `portal_reminders/tests.py`, `portal_reminders/worklist.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `requisitions/management/commands/audit_finance_order_links.py`, `requisitions/migrations/0004_bind_order_workspaces.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`, `sheet_publications/management/commands/drain_sheet_publications.py`, `sheet_publications/reconcile.py`

### `core_jawabufarmeruploadbatch`

- Application identity: `core.JawabuFarmerUploadBatch` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu_master.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/system_export.py`, `origination/tests.py`
- Used by: `core/api/portal_views.py`, `core/api/views.py`, `core/management/commands/audit_jawabu_data_quality.py`, `core/services/group_reset.py`, `core/services/jawabu_data_quality.py`, `core/services/jawabu_master.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_imports.py`, `core/services/portal_recovery.py`, `core/services/system_export.py`, `core/services/sysup_review.py`, `core/services/workflow_links.py`, `origination/tests.py`

### `core_jawabuhouseholdrelationship`

- Application identity: `core.JawabuHouseholdRelationship` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuFarmerMaster`, `core.JawabuRelatedPerson`
- Children: `core.InvoiceNameChangeItem`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`, `core/services/portal_full_reset.py`
- Used by: `core/services/invoice_identity.py`, `core/services/jawabu_case360.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`

### `core_jawabumediaaccessevent`

- Application identity: `core.JawabuMediaAccessEvent` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.JawabuFarmerMaster`, `core.MediaAttachment`
- Children: None
- Cross-domain parents: `auth.User`, `core.MediaAttachment`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu_media_access.py`, `core/services/portal_full_reset.py`, `portal_legacy/tests_browser.py`
- Used by: `core/services/group_reset.py`, `core/services/jawabu_media_access.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `portal_legacy/tests_browser.py`

### `core_jawabupipelineevent`

- Application identity: `core.JawabuPipelineEvent` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.JawabuFarmerMaster`
- Children: `core.JawabuCaseComment`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu_case360.py`, `core/services/portal_full_reset.py`, `core/services/portal_recognition.py`, `portal_fca/tests.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/updates.py`
- Used by: `core/api/portal_fca_views.py`, `core/api/portal_views.py`, `core/services/group_reset.py`, `core/services/jawabu_case360.py`, `core/services/jawabu_comments.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_payment_candidates.py`, `core/services/portal_permissions.py`, `core/services/portal_recognition.py`, `core/services/portal_report_insights.py`, `core/services/workflow_recognition.py`, `core/services/workflow_timeline.py`, `hb_operations/management/commands/reconcile_hb_deposit_holds.py`, `payments/services.py`, `portal_fca/services.py`, `portal_fca/tests.py`, `portal_legacy/continuation.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/updates.py`

### `core_jawaburelatedperson`

- Application identity: `core.JawabuRelatedPerson` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuCustomer`
- Children: `core.JawabuHouseholdRelationship`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_identity.py`, `core/services/portal_full_reset.py`
- Used by: `core/services/invoice_identity.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`

### `core_jawabuvisitrecord`

- Application identity: `core.JawabuVisitRecord` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu.py`, `core/services/portal_full_reset.py`
- Used by: `core/services/commands.py`, `core/services/group_reset.py`, `core/services/jawabu.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`

### `core_livesheetrecordchange`

- Application identity: `core.LiveSheetRecordChange` in **Integration**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `core/services/portal_publication.py`, `core/services/tat_tracker.py`
- Used by: `core/services/group_reset.py`, `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `core/services/portal_publication.py`, `core/services/portal_recovery.py`, `core/services/tat_full_reset.py`, `core/services/tat_tracker.py`

### `core_loanoriginationapplication`

- Application identity: `origination.LoanOriginationApplication` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.JawabuCustomer`, `core.OperationalLocation`, `core.ProductVersion`, `origination.LoanOriginationApplication`, `origination.OriginationProductDefinition`
- Children: `origination.LoanOriginationApplication`, `origination.OriginationApplicationDocument`, `origination.OriginationApplicationEvent`, `origination.OriginationCommercialException`, `origination.OriginationCorrectionRequest`, `origination.OriginationReportingValue`, `origination.OriginationRequirementEvidence`, `origination.OriginationReviewerNotice`, `origination.OriginationSigningPackage`, `origination.OriginationSigningParticipant`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`, `core.JawabuCustomer`, `core.OperationalLocation`, `core.ProductVersion`
- Direct ORM writers: `core/services/portal_full_reset.py`, `origination/services/loan_origination.py`, `origination/services/origination_god_mode.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_field_rules.py`, `origination/tests_identity_copies.py`, `origination/tests_phone_identity.py`, `origination/tests_references.py`, `origination/tests_signing_plans.py`, `origination/tests_value_contracts.py`, `origination/tests_workflow_improvements.py`
- Used by: `core/services/fresh_database_baseline.py`, `core/services/location_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `core/services/workflow_links.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0007_originationsigningparticipant_and_more.py`, `origination/migrations/0012_application_display_references.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/application_copies.py`, `origination/services/application_lifecycle.py`, `origination/services/application_references.py`, `origination/services/loan_origination.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_consent.py`, `origination/services/origination_document_refresh.py`, `origination/services/origination_documents.py`, `origination/services/origination_esign.py`, `origination/services/origination_evidence.py`, `origination/services/origination_fields.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_signing_plans.py`, `origination/services/phone_identity.py`, `origination/services/recovery.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_document_management.py`, `origination/tests_document_refresh.py`, `origination/tests_field_rules.py`, `origination/tests_form_projection.py`, `origination/tests_identity_copies.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_migrations.py`, `origination/tests_phone_identity.py`, `origination/tests_references.py`, `origination/tests_signing_migrations.py`, `origination/tests_signing_plans.py`, `origination/tests_value_contracts.py`, `origination/tests_workflow_improvements.py`, `origination/views.py`, `portal_lafs/tests.py`

### `core_locationconfigurationevent`

- Application identity: `core.LocationConfigurationEvent` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/location_catalog.py`
- Used by: `core/services/location_catalog.py`

### `core_locationmappingissue`

- Application identity: `core.LocationMappingIssue` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.OperationalLocation`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/location_catalog.py`, `core/services/portal_full_reset.py`
- Used by: `core/services/location_catalog.py`, `core/services/portal_full_reset.py`

### `core_locationpolicystate`

- Application identity: `core.LocationPolicyState` in **Catalog**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/fresh_database_baseline.py`, `core/services/location_catalog.py`
- Used by: `core/services/fresh_database_baseline.py`, `core/services/location_catalog.py`

### `core_mediaattachment`

- Application identity: `core.MediaAttachment` in **Order Approval**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.JawabuFarmerMaster`, `core.OrderApprovalUpdate`
- Children: `core.JawabuMediaAccessEvent`
- Cross-domain parents: `core.JawabuFarmerMaster`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/jawabu_pipeline.py`, `core/services/order_approval.py`, `core/services/portal_full_reset.py`, `core/services/portal_visit_storage.py`, `portal_legacy/tests_browser.py`
- Used by: `core/api/portal_views.py`, `core/services/commands.py`, `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/jawabu_approvals.py`, `core/services/jawabu_media_access.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/order_approval.py`, `core/services/portal_full_reset.py`, `core/services/portal_reporting.py`, `core/services/portal_visit_storage.py`, `core/services/workflow_timeline.py`, `portal_legacy/tests_browser.py`

### `core_miniappdiagnosticdailyaggregate`

- Application identity: `core.MiniAppDiagnosticDailyAggregate` in **Platform**
- Source of truth: **No**
- Retention: Retention is configured by MINIAPP_DIAGNOSTICS_AGGREGATE_RETENTION_DAYS.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_diagnostics.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_diagnostics.py`

### `core_miniappdiagnosticevent`

- Application identity: `core.MiniAppDiagnosticEvent` in **Platform**
- Source of truth: **No**
- Retention: Deleted with expired raw diagnostic sessions after aggregation.
- Parents: `core.MiniAppDiagnosticSession`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_diagnostics.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_diagnostics.py`

### `core_miniappdiagnosticsession`

- Application identity: `core.MiniAppDiagnosticSession` in **Platform**
- Source of truth: **No**
- Retention: Raw retention is configured by MINIAPP_DIAGNOSTICS_RAW_RETENTION_DAYS, then aggregated.
- Parents: `auth.User`
- Children: `core.MiniAppDiagnosticEvent`
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_diagnostics.py`
- Used by: `core/api/miniapp_diagnostic_views.py`, `core/services/database_catalog.py`, `core/services/miniapp_diagnostics.py`, `core/services/user_hard_delete.py`

### `core_miniappdraft`

- Application identity: `core.MiniAppDraft` in **Platform**
- Source of truth: **Yes**
- Retention: Service-managed bounded retention; see the owning service and deployment settings.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/api/browser_complaint_operations.py`, `core/services/miniapp_drafts.py`
- Used by: `core/api/browser_complaint_operations.py`, `core/services/miniapp_drafts.py`, `core/services/user_hard_delete.py`

### `core_miniapplegacywritedailyaggregate`

- Application identity: `core.MiniAppLegacyWriteDailyAggregate` in **Platform**
- Source of truth: **No**
- Retention: Bounded by the idempotency readiness observation window and operational policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_idempotency.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_idempotency.py`

### `core_operationallocation`

- Application identity: `core.OperationalLocation` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.OperationalLocation`
- Children: `complaint_workflow.BranchTeam`, `complaint_workflow.CaseWorkflow`, `core.AccessGrant`, `core.BranchServiceArea`, `core.ComplaintCaseControl`, `core.JawabuFarmerMaster`, `core.LocationMappingIssue`, `core.OperationalLocation`, `core.OperationalLocationAlias`, `core.OrderApprovalUpdate`, `core.ProductAvailability`, `origination.LoanOriginationApplication`, `origination.OriginationStampAsset`
- Cross-domain parents: None
- Direct ORM writers: `core/services/fresh_database_baseline.py`, `origination/tests_configuration_isolation.py`, `origination/tests_field_rules.py`, `origination/tests_form_projection.py`, `origination/tests_unsigned_applications.py`, `portal_legacy/tests.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`
- Used by: `complaint_workflow/models.py`, `core/services/complaint_cases.py`, `core/services/database_catalog.py`, `core/services/fresh_database_baseline.py`, `core/services/jawabu_pipeline.py`, `core/services/location_catalog.py`, `core/services/locations.py`, `core/services/product_availability.py`, `core/services/spin_credit.py`, `core/services/tat_tracker.py`, `core/services/workflow_catalog.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/origination_setup_forms.py`, `origination/services/origination_templates.py`, `origination/tests_configuration_isolation.py`, `origination/tests_field_rules.py`, `origination/tests_form_projection.py`, `origination/tests_unsigned_applications.py`, `origination/views.py`, `portal_legacy/tests.py`, `staff_auth/local_complaints_review.py`, `staff_auth/tests_complaints_operations_transport.py`

### `core_operationallocationalias`

- Application identity: `core.OperationalLocationAlias` in **Catalog**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`, `core.OperationalLocation`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/location_catalog.py`, `core/services/locations.py`

### `core_orderapprovalupdate`

- Application identity: `core.OrderApprovalUpdate` in **Order Approval**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.OperationalLocation`
- Children: `core.MediaAttachment`
- Cross-domain parents: `core.OperationalLocation`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/order_approval.py`, `origination/tests.py`
- Used by: `core/services/commands.py`, `core/services/group_reset.py`, `core/services/location_catalog.py`, `core/services/order_approval.py`, `core/services/workflow_links.py`, `origination/tests.py`

### `core_originationapplicationdocument`

- Application identity: `origination.OriginationApplicationDocument` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `origination.LoanOriginationApplication`, `origination.OriginationDocumentTemplate`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/origination_document_choices.py`, `origination/services/origination_documents.py`, `origination/services/origination_god_mode.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_signing_plans.py`, `origination/tests_value_contracts.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_permanent_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/origination_document_choices.py`, `origination/services/origination_documents.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_signing_plans.py`, `origination/tests_value_contracts.py`

### `core_originationapplicationevent`

- Application identity: `origination.OriginationApplicationEvent` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `origination.LoanOriginationApplication`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/admin.py`, `origination/services/loan_origination.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/loan_origination.py`, `origination/services/origination_god_mode.py`

### `core_originationcommercialexception`

- Application identity: `origination.OriginationCommercialException` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.ProductVersion`, `origination.LoanOriginationApplication`
- Children: None
- Cross-domain parents: `auth.User`, `core.ProductVersion`
- Direct ORM writers: `origination/services/origination_commercial_terms.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_god_mode.py`

### `core_originationconsentpolicyversion`

- Application identity: `origination.OriginationConsentPolicyVersion` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `origination.OriginationDocumentTemplate`, `origination.OriginationSigningPackage`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/admin.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_signing_configuration.py`, `origination/tests_signing_plans.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/origination_consent.py`, `origination/services/origination_god_mode.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_signing_configuration.py`, `origination/tests_signing_plans.py`

### `core_originationcorrectionitem`

- Application identity: `origination.OriginationCorrectionItem` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `origination.OriginationCorrectionRequest`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`

### `core_originationcorrectionrequest`

- Application identity: `origination.OriginationCorrectionRequest` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.LoanOriginationApplication`
- Children: `origination.OriginationCorrectionItem`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`

### `core_originationdatafield`

- Application identity: `origination.OriginationDataField` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.OriginationDataField`
- Children: `origination.OriginationDataField`, `origination.OriginationDataFieldEvent`, `origination.OriginationReportingValue`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/origination_commercial_terms.py`, `origination/services/origination_fields.py`, `origination/services/origination_main_laf_seeds.py`, `origination/tests_field_rules.py`, `origination/tests_value_contracts.py`
- Used by: `core/management/commands/upgrade_origination_commercial_contract.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_templates.py`, `origination/tests_field_rules.py`, `origination/tests_value_contracts.py`

### `core_originationdatafieldevent`

- Application identity: `origination.OriginationDataFieldEvent` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `origination.OriginationDataField`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/admin.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_fields.py`, `origination/services/origination_main_laf_seeds.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`

### `core_originationdocumentproducteligibility`

- Application identity: `origination.OriginationDocumentProductEligibility` in **Origination**
- Source of truth: **Yes**
- Retention: Retained while the catalogue document or product history requires it.
- Parents: `auth.User`, `core.Product`, `origination.OriginationDocumentTemplate`
- Children: None
- Cross-domain parents: `auth.User`, `core.Product`
- Direct ORM writers: `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `origination/admin.py`, `origination/services/document_editor.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests_configuration_isolation.py`, `origination/tests_unsigned_applications.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/document_editor_admin.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/document_editor.py`, `origination/services/origination_document_catalogue.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_unsigned_applications.py`

### `core_originationdocumenttemplate`

- Application identity: `origination.OriginationDocumentTemplate` in **Origination**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`, `origination.OriginationConsentPolicyVersion`, `origination.OriginationProductDefinition`, `origination.OriginationTemplateConfigurationRevision`
- Children: `origination.OriginationApplicationDocument`, `origination.OriginationDocumentProductEligibility`, `origination.OriginationDocumentTemplateEvent`, `origination.OriginationTemplateConfigurationRevision`, `portal_lafs.PortalLafVersion`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `origination/services/document_editor.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/origination_document_choices.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_refresh.py`, `origination/tests_document_simplification.py`, `origination/tests_field_rules.py`, `origination/tests_signing_plans.py`, `origination/tests_unsigned_applications.py`, `origination/tests_value_contracts.py`, `portal_lafs/tests.py`
- Used by: `core/management/commands/upgrade_origination_commercial_contract.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/document_editor_admin.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/origination_setup_admin.py`, `origination/origination_setup_forms.py`, `origination/services/document_editor.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/loan_origination.py`, `origination/services/origination_consent.py`, `origination/services/origination_document_catalogue.py`, `origination/services/origination_document_choices.py`, `origination/services/origination_document_refresh.py`, `origination/services/origination_documents.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_approval.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_refresh.py`, `origination/tests_document_simplification.py`, `origination/tests_field_rules.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_signing_plans.py`, `origination/tests_support_laf_seeds.py`, `origination/tests_unsigned_applications.py`, `origination/tests_value_contracts.py`, `portal_lafs/models.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`

### `core_originationdocumenttemplateevent`

- Application identity: `origination.OriginationDocumentTemplateEvent` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `origination.OriginationDocumentTemplate`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/admin.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/document_editor.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`

### `core_originationotpchallenge`

- Application identity: `origination.OriginationOtpChallenge` in **Origination**
- Source of truth: **Yes**
- Retention: Service-managed bounded retention; see the owning service and deployment settings.
- Parents: `origination.OriginationSignerSession`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/origination_esign.py`, `origination/services/origination_sms_delivery.py`, `origination/tests_advanta_sms.py`, `origination/tests_document_refresh.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_esign.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_sms_delivery.py`, `origination/tests_advanta_sms.py`, `origination/tests_document_refresh.py`

### `core_originationproductdefinition`

- Application identity: `origination.OriginationProductDefinition` in **Origination**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`, `core.ProductVersion`, `origination.OriginationProductDefinition`
- Children: `origination.LoanOriginationApplication`, `origination.OriginationDocumentTemplate`, `origination.OriginationProductDefinition`, `origination.OriginationProductDefinitionEvent`
- Cross-domain parents: `auth.User`, `core.ProductVersion`
- Direct ORM writers: `core/services/fresh_database_baseline.py`, `origination/admin.py`, `origination/origination_setup_admin.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_approval.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_simplification.py`, `origination/tests_field_rules.py`, `origination/tests_identity_copies.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_phone_identity.py`, `origination/tests_signing_plans.py`, `origination/tests_unsigned_applications.py`, `origination/tests_value_contracts.py`, `origination/tests_workflow_improvements.py`
- Used by: `core/management/commands/upgrade_origination_commercial_contract.py`, `core/services/fresh_database_baseline.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `core/services/tat_bm_stage_rollout.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/migrations/0014_originationproductdefinition_workflow_configuration.py`, `origination/models.py`, `origination/origination_setup_admin.py`, `origination/origination_setup_forms.py`, `origination/services/document_editor.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/loan_origination.py`, `origination/services/origination_document_catalogue.py`, `origination/services/origination_documents.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_approval.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_simplification.py`, `origination/tests_field_rules.py`, `origination/tests_identity_copies.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_migrations.py`, `origination/tests_phone_identity.py`, `origination/tests_signing_migrations.py`, `origination/tests_signing_plans.py`, `origination/tests_unsigned_applications.py`, `origination/tests_value_contracts.py`, `origination/tests_workflow_improvements.py`, `origination/views.py`

### `core_originationproductdefinitionevent`

- Application identity: `origination.OriginationProductDefinitionEvent` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `origination.OriginationProductDefinition`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/management/commands/upgrade_origination_commercial_contract.py`, `origination/admin.py`, `origination/origination_setup_admin.py`, `origination/services/document_editor.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`
- Used by: `core/management/commands/upgrade_origination_commercial_contract.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/origination_setup_admin.py`, `origination/services/document_editor.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`

### `core_originationreportingvalue`

- Application identity: `origination.OriginationReportingValue` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `origination.LoanOriginationApplication`, `origination.OriginationDataField`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`

### `core_originationrequirementevidence`

- Application identity: `origination.OriginationRequirementEvidence` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.LoanOriginationApplication`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/origination_evidence.py`, `origination/services/origination_god_mode.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_evidence.py`, `origination/services/origination_god_mode.py`, `origination/views.py`

### `core_originationreviewernotice`

- Application identity: `origination.OriginationReviewerNotice` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.LoanOriginationApplication`, `origination.OriginationSigningPackage`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/loan_origination.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_document_refresh.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/application_lifecycle.py`, `origination/services/loan_origination.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_document_refresh.py`, `origination/services/origination_god_mode.py`, `origination/tests.py`, `origination/views.py`

### `core_originationsignersession`

- Application identity: `origination.OriginationSignerSession` in **Origination**
- Source of truth: **Yes**
- Retention: Service-managed bounded retention; see the owning service and deployment settings.
- Parents: `auth.User`, `origination.OriginationSigningPackage`, `origination.OriginationSigningParticipant`
- Children: `origination.OriginationOtpChallenge`, `origination.OriginationSigningAction`, `origination.OriginationSigningRequestEvent`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/application_lifecycle.py`, `origination/services/origination_esign.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_signing_plans.py`, `origination/tests_workflow_improvements.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0007_originationsigningparticipant_and_more.py`, `origination/models.py`, `origination/services/application_lifecycle.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_document_refresh.py`, `origination/services/origination_esign.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_production.py`, `origination/services/recovery.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_production_readiness.py`, `origination/tests_signing_migrations.py`, `origination/tests_signing_plans.py`, `origination/tests_workflow_improvements.py`, `origination/views.py`

### `core_originationsigningaction`

- Application identity: `origination.OriginationSigningAction` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.OriginationSignerSession`, `origination.OriginationSigningAction`, `origination.OriginationSigningPackage`, `origination.OriginationSigningParticipant`, `origination.OriginationStampAsset`
- Children: `origination.OriginationSigningAction`, `origination.OriginationSigningActionInvalidation`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/origination_esign.py`, `origination/services/origination_signing.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_workflow_improvements.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `document_signing/appearance.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0007_originationsigningparticipant_and_more.py`, `origination/models.py`, `origination/services/application_lifecycle.py`, `origination/services/origination_approval.py`, `origination/services/origination_document_refresh.py`, `origination/services/origination_esign.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_signing.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_workflow_improvements.py`

### `core_originationsigningactioninvalidation`

- Application identity: `origination.OriginationSigningActionInvalidation` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.OriginationSigningAction`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`, `origination/tests_document_refresh.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/loan_origination.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`, `origination/tests_document_refresh.py`

### `core_originationsigningpackage`

- Application identity: `origination.OriginationSigningPackage` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.LoanOriginationApplication`, `origination.OriginationConsentPolicyVersion`
- Children: `origination.OriginationReviewerNotice`, `origination.OriginationSignerSession`, `origination.OriginationSigningAction`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/origination_esign.py`, `origination/tests_application_downloads.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_workflow_improvements.py`
- Used by: `core/management/commands/repair_origination_frozen_packet.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_permanent_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/application_lifecycle.py`, `origination/services/loan_origination.py`, `origination/services/origination_dispatch.py`, `origination/services/origination_esign.py`, `origination/services/origination_evidence.py`, `origination/services/origination_final_review.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_queues.py`, `origination/services/origination_signing.py`, `origination/services/recovery.py`, `origination/tests_application_downloads.py`, `origination/tests_approval.py`, `origination/tests_document_refresh.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_migrations.py`, `origination/tests_signing_migrations.py`, `origination/tests_signing_plans.py`, `origination/tests_workflow_improvements.py`, `origination/views.py`

### `core_originationsigningrequestevent`

- Application identity: `origination.OriginationSigningRequestEvent` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `origination.OriginationSignerSession`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/origination_esign.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_esign.py`, `origination/services/origination_god_mode.py`

### `core_originationstampasset`

- Application identity: `origination.OriginationStampAsset` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.OperationalLocation`
- Children: `origination.OriginationSigningAction`
- Cross-domain parents: `auth.User`, `core.OperationalLocation`
- Direct ORM writers: `origination/admin.py`, `origination/services/origination_god_mode.py`, `origination/tests_approval.py`, `origination/tests_signing_plans.py`, `portal_lafs/services.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_esign.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_signing.py`, `origination/tests_approval.py`, `origination/tests_signing_plans.py`, `portal_lafs/services.py`

### `core_originationtemplateconfigurationrevision`

- Application identity: `origination.OriginationTemplateConfigurationRevision` in **Origination**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `origination.OriginationDocumentTemplate`
- Children: `origination.OriginationDocumentTemplate`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/document_editor.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_templates.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_simplification.py`, `origination/tests_unsigned_applications.py`, `portal_lafs/tests.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `origination/admin.py`, `origination/catalogue.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/services/document_editor.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_templates.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_management.py`, `origination/tests_document_refresh.py`, `origination/tests_document_simplification.py`, `origination/tests_unsigned_applications.py`, `portal_lafs/tests.py`

### `core_parsedinvoice`

- Application identity: `core.ParsedInvoice` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.InvoiceUploadBatch`, `core.JawabuFarmerMaster`
- Children: `core.InvoiceIdentityReview`, `core.InvoiceNameChangeItem`, `core.ParsedInvoiceEvent`, `payments.PaymentReceiptItem`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_parser.py`, `hb_operations/tests.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `portal_legacy/fence.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_identity.py`, `core/services/invoice_parser.py`, `core/services/jawabu_case360.py`, `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_full_reset.py`, `core/services/portal_reporting.py`, `core/services/workflow_timeline.py`, `hb_operations/management/commands/backfill_invoice_serials.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `payments/invoice_agreements.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `portal_legacy/fence.py`, `portal_legacy/reconciliation.py`, `portal_legacy/updates.py`

### `core_parsedinvoiceevent`

- Application identity: `core.ParsedInvoiceEvent` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `core.ParsedInvoice`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_parser.py`
- Used by: `core/services/invoice_parser.py`, `core/services/miniapp_deletion_registry.py`

### `core_parsedmessage`

- Application identity: `core.ParsedMessage` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ProcessedMessage`
- Children: `complaint_legacy.ImportRow`, `complaint_publications.UploadAttempt`, `core.CaseUpdate`, `core.ComplaintCaseControl`, `core.ComplaintCaseEvidence`, `core.ComplaintCaseImportItem`, `core.PortalVoiceTranscriptionAttempt`
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/publication.py`, `complaint_legacy/services.py`, `complaint_legacy/tests_browser.py`, `complaint_legacy/tests_projection.py`, `complaint_publications/worker.py`, `complaint_workflow/tests.py`, `core/api/browser_complaint_operations.py`, `core/api/views.py`, `core/services/complaint_cases.py`, `core/services/sheet_sync.py`, `core/services/sheets.py`, `core/services/storage.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`
- Used by: `complaint_conversations/services.py`, `complaint_legacy/models.py`, `complaint_legacy/publication.py`, `complaint_legacy/reconciliation.py`, `complaint_legacy/services.py`, `complaint_legacy/tests.py`, `complaint_legacy/tests_browser.py`, `complaint_legacy/tests_projection.py`, `complaint_legacy/tests_reconciliation.py`, `complaint_publications/admin.py`, `complaint_publications/management/commands/refresh_complaint_links.py`, `complaint_publications/models.py`, `complaint_publications/services.py`, `complaint_publications/views.py`, `complaint_publications/worker.py`, `complaint_workflow/reminders.py`, `complaint_workflow/services.py`, `complaint_workflow/tests.py`, `core/api/browser_complaint_operations.py`, `core/api/browser_complaint_views.py`, `core/api/complaint_case_views.py`, `core/api/views.py`, `core/services/case_updates.py`, `core/services/commands.py`, `core/services/complaint_cases.py`, `core/services/complaint_corrections.py`, `core/services/complaint_imports.py`, `core/services/complaint_publication.py`, `core/services/complaint_register.py`, `core/services/database_catalog.py`, `core/services/fresh_database_baseline.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/reporting_relationships.py`, `core/services/sheet_publication.py`, `core/services/sheet_sync.py`, `core/services/sheets.py`, `core/services/storage.py`, `core/services/workflow_catalog.py`, `core/services/workflow_links.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`, `staff_auth/tests_complaints_operations_transport.py`, `staff_auth/tests_complaints_transport.py`

### `core_paymentdocument`

- Application identity: `core.PaymentDocument` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: `core.DocumentPhysicalSignoff`, `core.JawabuApprovalRecord`, `payments.PaymentBatch`
- Cross-domain parents: None
- Direct ORM writers: `core/services/payment_documents.py`, `core/services/portal_full_reset.py`, `payments/revisions.py`, `payments/tests.py`, `payments/tests_signed_scan_upload.py`, `requisitions/tests.py`, `requisitions/tests_repairs.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/document_signoffs.py`, `core/services/invoice_cleanup.py`, `core/services/jawabu_case360.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_full_reset.py`, `core/services/portal_health.py`, `core/services/portal_reconciliation.py`, `core/services/portal_recovery.py`, `core/services/workflow_timeline.py`, `payments/models.py`, `payments/revisions.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_signed_scan_upload.py`, `portal_legacy/fence.py`, `requisitions/tests.py`, `requisitions/tests_repairs.py`

### `core_paymentdocumenttemplate`

- Application identity: `core.PaymentDocumentTemplate` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/payment_documents.py`, `core/services/portal_health.py`

### `core_portalcaseworkspace`

- Application identity: `core.PortalCaseWorkspace` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.JawabuFarmerMaster`
- Children: None
- Cross-domain parents: `core.JawabuFarmerMaster`
- Direct ORM writers: `core/services/portal_workspace.py`
- Used by: `core/api/portal_views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_workspace.py`, `core/services/user_hard_delete.py`

### `core_portalmaintenancestate`

- Application identity: `core.PortalMaintenanceState` in **Platform**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_maintenance.py`, `payments/tests_invoice_agreements.py`, `portal_lafs/tests.py`, `portal_legacy/tests_report_reads.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_sync.py`
- Used by: `core/services/portal_maintenance.py`, `payments/tests_invoice_agreements.py`, `portal_lafs/tests.py`, `portal_legacy/tests_report_reads.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_sync.py`

### `core_portalreportchart`

- Application identity: `core.PortalReportChart` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.PortalReportDefinition`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_reporting.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/portal_reporting.py`

### `core_portalreportdefinition`

- Application identity: `core.PortalReportDefinition` in **Platform**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: `core.PortalReportChart`
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_reporting.py`
- Used by: `core/api/portal_views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_reporting.py`

### `core_portalsavedview`

- Application identity: `core.PortalSavedView` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_workspace.py`
- Used by: `core/services/portal_workspace.py`, `core/services/user_hard_delete.py`

### `core_portalvoicetranscriptionattempt`

- Application identity: `core.PortalVoiceTranscriptionAttempt` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.JawabuFarmerMaster`, `core.ParsedMessage`, `core.PortalVoiceTranscriptionAttempt`
- Children: `core.PortalVoiceTranscriptionAttempt`
- Cross-domain parents: `core.JawabuFarmerMaster`, `core.ParsedMessage`
- Direct ORM writers: `core/services/portal_voice.py`
- Used by: `core/api/browser_complaint_operations.py`, `core/api/complaint_case_views.py`, `core/api/portal_views.py`, `core/services/complaint_cases.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_voice.py`

### `core_processedmessage`

- Application identity: `core.ProcessedMessage` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.RawMessage`
- Children: `core.ParsedMessage`
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/services.py`, `complaint_legacy/tests_projection.py`, `core/services/complaint_cases.py`, `core/services/deduplication.py`, `core/services/group_reset.py`, `core/services/sheet_sync.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`
- Used by: `complaint_legacy/services.py`, `complaint_legacy/tests_projection.py`, `core/services/complaint_cases.py`, `core/services/database_catalog.py`, `core/services/deduplication.py`, `core/services/group_reset.py`, `core/services/reporting_relationships.py`, `core/services/sheet_sync.py`, `core/services/storage.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`

### `core_product`

- Application identity: `core.Product` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: `core.AccessGrant`, `core.EmergencyAccessGrant`, `core.JawabuApprovalDelegation`, `core.JawabuFarmerMaster`, `core.ProductAlias`, `core.ProductAvailability`, `core.ProductMappingIssue`, `core.ProductVersion`, `core.SpinCreditRequest`, `core.TatRepairJob`, `core.TatTrackerCase`, `core.WorkflowTatDailyMetric`, `origination.OriginationDocumentProductEligibility`
- Cross-domain parents: None
- Direct ORM writers: `core/services/product_catalog_full_reset.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_simplification.py`, `origination/tests_unsigned_applications.py`
- Used by: `core/api/views.py`, `core/management/commands/seed_origination_support_lafs.py`, `core/services/access_policies.py`, `core/services/activity_changes.py`, `core/services/database_catalog.py`, `core/services/fresh_database_baseline.py`, `core/services/jawabu_customer_quality.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_availability.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `core/services/sheet_publication.py`, `core/services/spin_credit.py`, `core/services/system_export.py`, `core/services/sysup_review.py`, `core/services/tat_bm_stage_rollout.py`, `core/services/tat_register.py`, `core/services/tat_reporting.py`, `core/services/tat_sheet_schema.py`, `core/services/tat_tracker.py`, `core/services/workflow_catalog.py`, `origination/admin.py`, `origination/document_editor_admin.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/origination_setup_admin.py`, `origination/origination_setup_forms.py`, `origination/services/application_completion.py`, `origination/services/document_editor.py`, `origination/services/generic_jawabu_laf_seed.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/loan_origination.py`, `origination/services/origination_document_catalogue.py`, `origination/services/origination_fields.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_setup.py`, `origination/services/origination_setup_documents.py`, `origination/services/origination_templates.py`, `origination/services/origination_terminology.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`, `origination/tests_document_simplification.py`, `origination/tests_laf_bootstrap.py`, `origination/tests_unsigned_applications.py`, `payments/services.py`, `report_delivery/sources.py`

### `core_productalias`

- Application identity: `core.ProductAlias` in **Catalog**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `core.Product`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/product_catalog.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`

### `core_productavailability`

- Application identity: `core.ProductAvailability` in **Catalog**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `core.OperationalLocation`, `core.Product`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/product_availability.py`, `core/services/product_catalog_full_reset.py`, `origination/origination_setup_admin.py`, `origination/tests_configuration_isolation.py`, `origination/tests_unsigned_applications.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_availability.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/tat_full_reset.py`, `origination/origination_setup_admin.py`, `origination/tests_configuration_isolation.py`, `origination/tests_unsigned_applications.py`

### `core_productcustomattribute`

- Application identity: `core.ProductCustomAttribute` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ProductVersion`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/tests_configuration_isolation.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `origination/migrations/0014_originationproductdefinition_workflow_configuration.py`, `origination/origination_setup_forms.py`, `origination/services/origination_product_configuration.py`, `origination/tests_configuration_isolation.py`

### `core_productfee`

- Application identity: `core.ProductFee` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ProductVersion`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `core/services/product_quotes.py`, `origination/origination_setup_forms.py`, `origination/services/origination_commercial_terms.py`

### `core_productionreleaseaudit`

- Application identity: `core.ProductionReleaseAudit` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/management/commands/release_production.py`, `core/services/production_release.py`

### `core_productmappingissue`

- Application identity: `core.ProductMappingIssue` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.Product`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`

### `core_productrequirement`

- Application identity: `core.ProductRequirement` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.ProductVersion`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/tests_configuration_isolation.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `origination/migrations/0014_originationproductdefinition_workflow_configuration.py`, `origination/origination_setup_forms.py`, `origination/services/origination_product_configuration.py`, `origination/tests_configuration_isolation.py`

### `core_producttatconfiguration`

- Application identity: `core.ProductTatConfiguration` in **Catalog**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `core.ProductVersion`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_deletion.py`, `core/services/tat_configuration.py`, `core/services/tat_full_reset.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`

### `core_productversion`

- Application identity: `core.ProductVersion` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.Product`, `core.ProductVersion`
- Children: `core.JawabuFarmerMaster`, `core.ProductCustomAttribute`, `core.ProductFee`, `core.ProductRequirement`, `core.ProductTatConfiguration`, `core.ProductVersion`, `core.ProductVersionEvent`, `core.SpinCreditRequest`, `core.TatTrackerCase`, `origination.LoanOriginationApplication`, `origination.OriginationCommercialException`, `origination.OriginationProductDefinition`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/fresh_database_baseline.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `origination/origination_setup_admin.py`, `origination/services/origination_god_mode.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`, `origination/tests_unsigned_applications.py`
- Used by: `core/services/fresh_database_baseline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_catalog_full_reset.py`, `core/services/product_deletion.py`, `core/services/product_permanent_deletion.py`, `core/services/product_quotes.py`, `core/services/tat_bm_stage_rollout.py`, `core/services/tat_configuration.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`, `origination/admin.py`, `origination/migrations/0001_domain_ownership.py`, `origination/migrations/0012_remove_legacy_authoring_models.py`, `origination/models.py`, `origination/origination_setup_admin.py`, `origination/origination_setup_forms.py`, `origination/services/invoice_finance_origination_seed.py`, `origination/services/origination_commercial_terms.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_main_laf_seeds.py`, `origination/services/origination_product_configuration.py`, `origination/services/origination_setup.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`, `origination/tests_unsigned_applications.py`, `payments/pricing.py`

### `core_productversionevent`

- Application identity: `core.ProductVersionEvent` in **Catalog**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.ProductVersion`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/product_catalog.py`, `core/services/product_deletion.py`, `origination/origination_setup_admin.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `origination/origination_setup_admin.py`, `origination/services/origination_setup.py`

### `core_publicendpointthrottlebucket`

- Application identity: `core.PublicEndpointThrottleBucket` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/request_throttling.py`
- Used by: `core/services/request_throttling.py`, `staff_auth/tests_abuse.py`

### `core_rawmessage`

- Application identity: `core.RawMessage` in **Complaints**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: `core.ProcessedMessage`
- Cross-domain parents: None
- Direct ORM writers: `complaint_legacy/services.py`, `complaint_legacy/tests_projection.py`, `core/services/complaint_cases.py`, `core/services/group_reset.py`, `core/services/sheet_sync.py`, `core/services/storage.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`
- Used by: `complaint_legacy/services.py`, `complaint_legacy/tests_projection.py`, `core/services/complaint_cases.py`, `core/services/database_catalog.py`, `core/services/deduplication.py`, `core/services/group_reset.py`, `core/services/reporting_relationships.py`, `core/services/sheet_sync.py`, `core/services/storage.py`, `origination/tests.py`, `report_delivery/tests_complaint_reports.py`, `report_delivery/tests_settings.py`

### `core_requisitionbatch`

- Application identity: `core.RequisitionBatch` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.RequisitionTemplate`
- Children: `core.DocumentPhysicalSignoff`, `core.JawabuFarmerMaster`, `hb_operations.HomeBiogasAction`, `requisitions.OrderNumberClaim`, `requisitions.OrderWorkbookVersion`, `requisitions.OrderWorkspaceEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/api/portal_views.py`, `core/services/portal_full_reset.py`, `hb_operations/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/fence.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_reminders/tests.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`
- Used by: `core/api/portal_views.py`, `core/services/document_signoffs.py`, `core/services/document_sync.py`, `core/services/invoice_parser.py`, `core/services/jawabu_case360.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_health.py`, `core/services/portal_reconciliation.py`, `core/services/portal_recovery.py`, `core/services/workflow_timeline.py`, `hb_operations/models.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/fence.py`, `portal_legacy/reconciliation.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/updates.py`, `portal_reminders/tests.py`, `portal_reminders/worklist.py`, `requisitions/migrations/0004_bind_order_workspaces.py`, `requisitions/models.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`

### `core_requisitiontemplate`

- Application identity: `core.RequisitionTemplate` in **Jawabu**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: None
- Children: `core.RequisitionBatch`
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/portal_health.py`, `core/services/requisition.py`

### `core_sheetregistercontract`

- Application identity: `core.SheetRegisterContract` in **Integration**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`
- Children: `core.SheetSyncAuditSnapshot`
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/management/commands/seed_sheet_register_contracts.py`, `core/services/sync_governance.py`, `core/services/tat_production.py`, `core/services/tat_setup.py`

### `core_sheetsyncauditsnapshot`

- Application identity: `core.SheetSyncAuditSnapshot` in **Integration**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `core.SheetRegisterContract`
- Children: `core.SheetSyncDiscrepancy`
- Cross-domain parents: None
- Direct ORM writers: `core/services/sync_governance.py`
- Used by: `core/services/sync_governance.py`, `core/services/tat_setup.py`

### `core_sheetsyncdiscrepancy`

- Application identity: `core.SheetSyncDiscrepancy` in **Integration**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.SheetSyncAuditSnapshot`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/sync_governance.py`
- Used by: `core/services/sync_governance.py`

### `core_spinbatchreviewitem`

- Application identity: `core.SpinBatchReviewItem` in **Spin**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.SpinCreditRequest`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/spin_credit.py`, `core/services/workflow_pilot_purge.py`
- Used by: `core/api/views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/spin_credit.py`, `core/services/workflow_data_mode.py`, `core/services/workflow_pilot_purge.py`

### `core_spincreditrequest`

- Application identity: `core.SpinCreditRequest` in **Spin**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.Product`, `core.ProductVersion`
- Children: `core.SpinBatchReviewItem`
- Cross-domain parents: `core.Product`, `core.ProductVersion`
- Direct ORM writers: `core/services/spin_credit.py`, `core/services/workflow_pilot_purge.py`, `origination/tests.py`
- Used by: `core/api/portal_views.py`, `core/api/views.py`, `core/services/fresh_database_baseline.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `core/services/reporting_relationships.py`, `core/services/sheet_publication.py`, `core/services/spin_credit.py`, `core/services/workflow_data_mode.py`, `core/services/workflow_links.py`, `core/services/workflow_pilot_purge.py`, `origination/tests.py`

### `core_spinrequestsequence`

- Application identity: `core.SpinRequestSequence` in **Spin**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/spin_credit.py`
- Used by: `core/services/spin_credit.py`

### `core_stafflifecyclechangeplan`

- Application identity: `core.StaffLifecycleChangePlan` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `core.StaffTelegramOnboarding`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/staff_lifecycle.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`, `core/services/user_hard_delete.py`

### `core_stafftelegramgroupinvitation`

- Application identity: `core.StaffTelegramGroupInvitation` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`, `core.StaffTelegramOnboarding`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/staff_telegram_onboarding.py`
- Used by: `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`

### `core_stafftelegramonboarding`

- Application identity: `core.StaffTelegramOnboarding` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.StaffLifecycleChangePlan`
- Children: `core.StaffTelegramGroupInvitation`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/staff_telegram_onboarding.py`
- Used by: `core/management/commands/audit_staff_launcher_readiness.py`, `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`, `core/services/user_hard_delete.py`

### `core_tatactiontask`

- Application identity: `core.TatActionTask` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.TatActionTask`, `core.TatResponsibilityAssignment`, `core.TatTrackerCase`
- Children: `core.TatActionTask`, `core.TatActionTaskLocator`, `core.TatActionTaskRecipient`, `core.TatTaskRerouteEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/api/views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/staff_lifecycle.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_register.py`, `core/services/user_hard_delete.py`, `core/services/workflow_recognition.py`

### `core_tatactiontasklocator`

- Application identity: `core.TatActionTaskLocator` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatActionTask`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/user_hard_delete.py`

### `core_tatactiontaskrecipient`

- Application identity: `core.TatActionTaskRecipient` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatActionTask`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_register.py`, `core/services/user_hard_delete.py`, `core/services/workflow_recognition.py`

### `core_tatcasesequence`

- Application identity: `core.TatCaseSequence` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/tat_tracker.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_tracker.py`

### `core_tatconfigurationevent`

- Application identity: `core.TatConfigurationEvent` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/tat_bm_stage_rollout.py`, `core/services/tat_configuration.py`, `core/services/tat_presentation.py`, `core/services/tat_setup.py`
- Used by: `core/services/tat_bm_stage_rollout.py`, `core/services/tat_configuration.py`, `core/services/tat_full_reset.py`, `core/services/tat_presentation.py`, `core/services/tat_setup.py`

### `core_tatescalationrule`

- Application identity: `core.TatEscalationRule` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/miniapp_settings.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/miniapp_settings.py`, `core/services/tat_full_reset.py`, `core/services/workflow_sla.py`

### `core_tatgroupexceptionstatus`

- Application identity: `core.TatGroupExceptionStatus` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`

### `core_tatnotificationprocessorrun`

- Application identity: `core.TatNotificationProcessorRun` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`

### `core_tatpresentationsettings`

- Application identity: `core.TatPresentationSettings` in **Tat**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/fresh_database_baseline.py`
- Used by: `core/services/fresh_database_baseline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_presentation.py`

### `core_tatprivatealertconnection`

- Application identity: `core.TatPrivateAlertConnection` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `core.TatPrivateAlertConnectionEvent`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_responsibilities.py`, `core/services/user_hard_delete.py`

### `core_tatprivatealertconnectionevent`

- Application identity: `core.TatPrivateAlertConnectionEvent` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `core.TatPrivateAlertConnection`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`

### `core_tatrepairjob`

- Application identity: `core.TatRepairJob` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.GroupSheetConfiguration`, `core.Product`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`, `core.Product`
- Direct ORM writers: `core/services/tat_repair_jobs.py`
- Used by: `core/services/durable_jobs.py`, `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `core/services/tat_full_reset.py`, `core/services/tat_repair_jobs.py`

### `core_tatresponsibilityassignment`

- Application identity: `core.TatResponsibilityAssignment` in **Tat**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `core.TatActionTask`, `core.TatResponsibilityBackup`, `core.TatResponsibilityChangePlan`, `core.TatResponsibilityEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/tat_responsibilities.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/staff_lifecycle.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_reporting.py`, `core/services/tat_responsibilities.py`, `core/services/tat_setup.py`, `core/services/user_hard_delete.py`

### `core_tatresponsibilitybackup`

- Application identity: `core.TatResponsibilityBackup` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatResponsibilityAssignment`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/staff_lifecycle.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/staff_lifecycle.py`, `core/services/tat_full_reset.py`, `core/services/user_hard_delete.py`

### `core_tatresponsibilitychangeplan`

- Application identity: `core.TatResponsibilityChangePlan` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatResponsibilityAssignment`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_responsibilities.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_responsibilities.py`

### `core_tatresponsibilityevent`

- Application identity: `core.TatResponsibilityEvent` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.TatResponsibilityAssignment`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_responsibilities.py`, `core/services/user_hard_delete.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_responsibilities.py`, `core/services/user_hard_delete.py`

### `core_tattaskrerouteevent`

- Application identity: `core.TatTaskRerouteEvent` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.TatActionTask`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_notifications.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`

### `core_tattrackerapprovalcertificate`

- Application identity: `core.TatTrackerApprovalCertificate` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatTrackerCase`, `core.TatTrackerEvent`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_tracker.py`, `core/services/tat_update_dispatch.py`, `core/services/workflow_pilot_purge.py`
- Used by: `core/api/views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_signature.py`, `core/services/tat_tracker.py`, `core/services/tat_update_dispatch.py`, `core/services/workflow_pilot_purge.py`

### `core_tattrackercase`

- Application identity: `core.TatTrackerCase` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent TAT operational record.
- Parents: `core.Product`, `core.ProductVersion`
- Children: `core.TatActionTask`, `core.TatTrackerApprovalCertificate`, `core.TatTrackerEvent`, `core.TatUpdateSideEffectDispatch`, `core.WorkflowTatMetricRebuildRequest`, `credit_assessments.CreditAssessment`
- Cross-domain parents: `core.Product`, `core.ProductVersion`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/tat_comments.py`, `core/services/tat_tracker.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`, `credit_assessments/tests.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`
- Used by: `core/api/views.py`, `core/services/database_catalog.py`, `core/services/fresh_database_baseline.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `core/services/reporting_relationships.py`, `core/services/sheet_publication.py`, `core/services/sync_governance.py`, `core/services/tat_comments.py`, `core/services/tat_configuration.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_recovery.py`, `core/services/tat_register.py`, `core/services/tat_repair_jobs.py`, `core/services/tat_reporting.py`, `core/services/tat_setup.py`, `core/services/tat_tracker.py`, `core/services/tat_update_dispatch.py`, `core/services/workflow_data_mode.py`, `core/services/workflow_links.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`, `core/services/workflow_sla.py`, `core/services/workflow_timeline.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/tests.py`, `credit_assessments/views.py`, `origination/tests.py`, `origination/tests_configuration_isolation.py`

### `core_tattrackerevent`

- Application identity: `core.TatTrackerEvent` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`, `core.TatTrackerCase`
- Children: `core.TatTrackerApprovalCertificate`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_comments.py`, `core/services/tat_tracker.py`
- Used by: `core/api/views.py`, `core/services/group_reset.py`, `core/services/miniapp_deletion_registry.py`, `core/services/tat_comments.py`, `core/services/tat_full_reset.py`, `core/services/tat_recovery.py`, `core/services/tat_tracker.py`, `core/services/workflow_recognition.py`

### `core_tatupdatesideeffectdispatch`

- Application identity: `core.TatUpdateSideEffectDispatch` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.TatTrackerCase`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/tat_update_dispatch.py`
- Used by: `core/api/views.py`, `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_notifications.py`, `core/services/tat_production.py`, `core/services/tat_recovery.py`, `core/services/tat_update_dispatch.py`

### `core_telegramstaffactivation`

- Application identity: `core.TelegramStaffActivation` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/staff_lifecycle.py`
- Used by: `core/services/staff_lifecycle.py`, `core/services/user_hard_delete.py`

### `core_userharddeletionbatch`

- Application identity: `core.UserHardDeletionBatch` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: `core.DeletedUserIdentity`
- Cross-domain parents: None
- Direct ORM writers: `core/services/user_hard_delete.py`
- Used by: `core/services/user_hard_delete.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`

### `core_userminiapppreference`

- Application identity: `core.UserMiniAppPreference` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_settings.py`
- Used by: `core/services/miniapp_settings.py`, `core/services/user_hard_delete.py`

### `core_userprofile`

- Application identity: `core.UserProfile` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `complaint_legacy/tests.py`, `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`, `origination/tests_phone_identity.py`, `portal_fca/tests.py`, `portal_lafs/tests.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `requisitions/tests_operations_api.py`, `staff_auth/tests_initial_setup.py`
- Used by: `complaint_legacy/tests.py`, `core/services/access_control.py`, `core/services/database_catalog.py`, `core/services/staff_lifecycle.py`, `core/services/staff_telegram_onboarding.py`, `core/services/telegram_identity.py`, `core/services/user_hard_delete.py`, `origination/tests_phone_identity.py`, `portal_fca/tests.py`, `portal_lafs/tests.py`, `portal_legacy/tests.py`, `portal_reminders/tests.py`, `requisitions/tests_operations_api.py`, `staff_auth/tests_initial_setup.py`

### `core_workflowconfigurationchangerequest`

- Application identity: `core.WorkflowConfigurationChangeRequest` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/miniapp_settings.py`, `core/services/user_hard_delete.py`
- Used by: `core/api/views.py`, `core/services/miniapp_settings.py`, `core/services/tat_full_reset.py`, `core/services/tat_presentation.py`, `core/services/user_hard_delete.py`

### `core_workflowdatamodeevent`

- Application identity: `core.WorkflowDataModeEvent` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/workflow_data_mode.py`, `core/services/workflow_pilot_purge.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/workflow_data_mode.py`, `core/services/workflow_pilot_purge.py`

### `core_workflowdatamodestate`

- Application identity: `core.WorkflowDataModeState` in **Platform**
- Source of truth: **Yes**
- Retention: Retain while referenced; retire or deactivate instead of deleting governed history.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/tat_full_reset.py`, `core/services/workflow_data_mode.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/tat_production.py`, `core/services/workflow_data_mode.py`, `core/services/workflow_pilot_purge.py`

### `core_workflowpilotformulareadiness`

- Application identity: `core.WorkflowPilotFormulaReadiness` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/workflow_pilot_purge.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/workflow_pilot_purge.py`

### `core_workflowpilotpurgerun`

- Application identity: `core.WorkflowPilotPurgeRun` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/workflow_pilot_purge.py`
- Used by: `core/services/tat_full_reset.py`, `core/services/workflow_pilot_purge.py`

### `core_workflowrolecapability`

- Application identity: `core.WorkflowRoleCapability` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `complaint_workflow/tests.py`, `core/services/access_control.py`, `core/services/fresh_database_baseline.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_references.py`, `origination/tests_signing_presentation.py`, `portal_fca/tests.py`, `report_delivery/tests_one_off.py`
- Used by: `complaint_legacy/migrations/0002_it_capability.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `complaint_workflow/tests.py`, `core/management/commands/repair_portal_operations_policy.py`, `core/services/access_control.py`, `core/services/access_control_reporting.py`, `core/services/fresh_database_baseline.py`, `core/services/staff_lifecycle.py`, `core/services/tat_bm_stage_rollout.py`, `core/services/workflow_access.py`, `core/services/workflow_capabilities.py`, `hb_operations/tests.py`, `hb_operations/tests_deposits.py`, `origination/migrations/0003_independent_capabilities.py`, `origination/migrations/0011_phone_identity_pilot_capability.py`, `origination/migrations/0015_application_invalidation.py`, `origination/tests.py`, `origination/tests_application_downloads.py`, `origination/tests_application_presentation.py`, `origination/tests_references.py`, `origination/tests_signing_presentation.py`, `payments/migrations/0010_package_revision.py`, `portal_fca/migrations/0002_fca_capabilities.py`, `portal_fca/tests.py`, `portal_legacy/migrations/0005_it_import_capability.py`, `report_delivery/tests_one_off.py`

### `core_workflowrolecapabilityauditevent`

- Application identity: `core.WorkflowRoleCapabilityAuditEvent` in **Access**
- Source of truth: **Yes**
- Retention: Retained with the permanent workflow or compliance audit record.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/access_control.py`
- Used by: `complaint_legacy/migrations/0002_it_capability.py`, `complaint_workflow/migrations/0002_verified_closure.py`, `core/services/access_control.py`, `hb_operations/tests_deposits.py`, `portal_fca/migrations/0002_fca_capabilities.py`, `portal_legacy/migrations/0005_it_import_capability.py`

### `core_workflowslaescalation`

- Application identity: `core.WorkflowSlaEscalation` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/workflow_pilot_purge.py`, `core/services/workflow_sla.py`
- Used by: `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/tat_full_reset.py`, `core/services/workflow_escalations.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_sla.py`

### `core_workflowtatdailymetric`

- Application identity: `core.WorkflowTatDailyMetric` in **Tat**
- Source of truth: **No**
- Retention: Retained according to the reporting or telemetry aggregation policy.
- Parents: `core.Product`
- Children: None
- Cross-domain parents: `core.Product`
- Direct ORM writers: `core/services/tat_reporting.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_sla.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/product_catalog.py`, `core/services/product_deletion.py`, `core/services/tat_full_reset.py`, `core/services/tat_reporting.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_sla.py`

### `core_workflowtatmetricrebuildrequest`

- Application identity: `core.WorkflowTatMetricRebuildRequest` in **Tat**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.TatTrackerCase`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/tat_presentation.py`, `core/services/tat_reporting.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `core/services/tat_full_reset.py`, `core/services/tat_presentation.py`, `core/services/tat_reporting.py`

### `core_workflowtimelineannotation`

- Application identity: `core.WorkflowTimelineAnnotation` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_full_reset.py`
- Used by: `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/tat_full_reset.py`, `core/services/workflow_timeline.py`

### `credit_assessment_analysis_package`

- Application identity: `credit_assessments.AnalysisPackage` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the assessment decision.
- Parents: `auth.User`, `credit_assessments.AssessmentDocument`, `credit_assessments.CreditAssessment`
- Children: `credit_assessments.AnalysisQuestion`, `credit_assessments.AssessmentDecision`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`

### `credit_assessment_audit_event`

- Application identity: `credit_assessments.AssessmentEvent` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the assessment.
- Parents: `auth.User`, `credit_assessments.CreditAssessment`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`, `credit_assessments/views.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/views.py`

### `credit_assessment_case_root`

- Application identity: `credit_assessments.CreditAssessment` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Retain with the permanent TAT case and lending decision.
- Parents: `auth.User`, `core.TatTrackerCase`, `credit_assessments.StatementMailReceipt`
- Children: `credit_assessments.AnalysisPackage`, `credit_assessments.AssessmentDecision`, `credit_assessments.AssessmentDocument`, `credit_assessments.AssessmentEvent`, `credit_assessments.AssessmentSecret`, `credit_assessments.EngineJob`
- Cross-domain parents: `auth.User`, `core.TatTrackerCase`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/tests.py`, `credit_assessments/views.py`

### `credit_assessment_document_evidence`

- Application identity: `credit_assessments.AssessmentDocument` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the assessment; Drive holds bytes and Django holds hashes and versions.
- Parents: `auth.User`, `credit_assessments.CreditAssessment`
- Children: `credit_assessments.AnalysisPackage`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/views.py`

### `credit_assessment_engine_job`

- Application identity: `credit_assessments.EngineJob` in **Credit Assessment**
- Source of truth: **No**
- Retention: Retain with the assessment when the engine is enabled; no jobs are created in this release.
- Parents: `credit_assessments.CreditAssessment`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`

### `credit_assessment_mailbox_cursor`

- Application identity: `credit_assessments.MailboxCursor` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Retain while mailbox ingestion is configured.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `credit_assessments/mailbox.py`
- Used by: `core/services/database_catalog.py`, `credit_assessments/admin.py`, `credit_assessments/mailbox.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`

### `credit_assessment_manager_decision`

- Application identity: `credit_assessments.AssessmentDecision` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent lending-decision evidence.
- Parents: `auth.User`, `credit_assessments.AnalysisPackage`, `credit_assessments.CreditAssessment`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/tests.py`

### `credit_assessment_question_item`

- Application identity: `credit_assessments.AnalysisQuestion` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the package and responses.
- Parents: `auth.User`, `credit_assessments.AnalysisPackage`
- Children: `credit_assessments.QuestionResponse`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`

### `credit_assessment_question_response`

- Application identity: `credit_assessments.QuestionResponse` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the lending decision.
- Parents: `auth.User`, `credit_assessments.AnalysisQuestion`
- Children: `credit_assessments.QuestionValidationEvent`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`

### `credit_assessment_response_validation`

- Application identity: `credit_assessments.QuestionValidationEvent` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Permanent with the lending decision.
- Parents: `auth.User`, `credit_assessments.QuestionResponse`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`

### `credit_assessment_statement_receipt`

- Application identity: `credit_assessments.StatementMailReceipt` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Retain with linked assessment evidence; unlinked receipts follow the controlled inbox retention policy.
- Parents: None
- Children: `credit_assessments.CreditAssessment`
- Cross-domain parents: None
- Direct ORM writers: `credit_assessments/mailbox.py`, `credit_assessments/tests.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/mailbox.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`, `credit_assessments/tests.py`, `credit_assessments/views.py`

### `credit_assessment_statement_secret`

- Application identity: `credit_assessments.AssessmentSecret` in **Credit Assessment**
- Source of truth: **Yes**
- Retention: Destroy ciphertext immediately after analyst use; retain reveal and destruction metadata.
- Parents: `credit_assessments.CreditAssessment`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `credit_assessments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `credit_assessments/admin.py`, `credit_assessments/migrations/0001_initial.py`, `credit_assessments/models.py`, `credit_assessments/services.py`

### `hb_operations_action_event`

- Application identity: `hb_operations.HomeBiogasActionEvent` in **Homebiogas Operations**
- Source of truth: **Yes**
- Retention: Permanent; retained with the HomeBiogas action and never edited or deleted.
- Parents: `auth.User`, `hb_operations.HomeBiogasAction`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `hb_operations/services.py`, `hb_operations/tests.py`
- Used by: `core/services/database_catalog.py`, `core/services/jawabu_case360.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_recognition.py`, `core/services/portal_report_insights.py`, `core/services/workflow_timeline.py`, `hb_operations/admin.py`, `hb_operations/migrations/0001_initial.py`, `hb_operations/models.py`, `hb_operations/services.py`, `hb_operations/tests.py`

### `hb_operations_action_root`

- Application identity: `hb_operations.HomeBiogasAction` in **Homebiogas Operations**
- Source of truth: **Yes**
- Retention: Retain permanently with the accepted requisition, case, and installation evidence.
- Parents: `auth.User`, `core.DocumentPhysicalSignoff`, `core.JawabuFarmerMaster`, `core.RequisitionBatch`, `portal_legacy.LegacyRow`
- Children: `hb_operations.HomeBiogasActionEvent`
- Cross-domain parents: `auth.User`, `core.DocumentPhysicalSignoff`, `core.JawabuFarmerMaster`, `core.RequisitionBatch`, `portal_legacy.LegacyRow`
- Direct ORM writers: `core/services/jawabu_pipeline.py`, `core/services/portal_full_reset.py`, `hb_operations/services.py`, `portal_legacy/fence.py`, `portal_legacy/services.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_updates.py`, `portal_reminders/tests.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/jawabu_case360.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_sheet_status.py`, `core/services/portal_withdrawals.py`, `core/services/sheet_publication.py`, `hb_operations/admin.py`, `hb_operations/management/commands/backfill_invoice_serials.py`, `hb_operations/migrations/0001_initial.py`, `hb_operations/migrations/0002_simplify_fulfilment_states.py`, `hb_operations/models.py`, `hb_operations/services.py`, `hb_operations/tests.py`, `hb_operations/views.py`, `portal_legacy/continuation.py`, `portal_legacy/fence.py`, `portal_legacy/services.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`, `portal_reminders/tests.py`

### `origination_application_reference_state`

- Application identity: `origination.OriginationApplicationReferenceSequence` in **Origination**
- Source of truth: **Yes**
- Retention: Permanent; excluded from application/testing deletion and never reset.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `origination/services/application_references.py`, `origination/tests_references.py`
- Used by: `origination/catalogue.py`, `origination/migrations/0012_application_display_references.py`, `origination/models.py`, `origination/services/application_references.py`, `origination/tests.py`, `origination/tests_legacy_cleanup.py`, `origination/tests_references.py`

### `origination_phone_identity_check_record`

- Application identity: `origination.OriginationPhoneIdentityCheck` in **Origination**
- Source of truth: **Yes**
- Retention: Retain with Origination/compliance evidence; thirty-day expiry ends reuse, not retention.
- Parents: `core.IntegrationOperation`, `origination.OriginationPhoneIdentitySubject`
- Children: None
- Cross-domain parents: `core.IntegrationOperation`
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `origination/catalogue.py`, `origination/migrations/0010_originationphoneidentitydailyusage_and_more.py`, `origination/models.py`, `origination/services/phone_identity.py`, `origination/tests.py`, `origination/tests_phone_identity.py`

### `origination_phone_identity_daily_usage`

- Application identity: `origination.OriginationPhoneIdentityDailyUsage` in **Origination**
- Source of truth: **Yes**
- Retention: Retain operational allowance evidence; no automatic purge or testing reset.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `origination/catalogue.py`, `origination/migrations/0010_originationphoneidentitydailyusage_and_more.py`, `origination/models.py`, `origination/services/phone_identity.py`, `origination/tests.py`, `origination/tests_phone_identity.py`

### `origination_phone_identity_subject_state`

- Application identity: `origination.OriginationPhoneIdentitySubject` in **Origination**
- Source of truth: **Yes**
- Retention: Retain with Origination/compliance evidence; no automatic purge.
- Parents: None
- Children: `origination.OriginationPhoneIdentityCheck`
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `origination/catalogue.py`, `origination/migrations/0010_originationphoneidentitydailyusage_and_more.py`, `origination/models.py`, `origination/services/phone_identity.py`, `origination/tests.py`

### `origination_signing_participant_record`

- Application identity: `origination.OriginationSigningParticipant` in **Origination**
- Source of truth: **Yes**
- Retention: Retain with application and signing evidence; scoped testing deletion only.
- Parents: `auth.User`, `origination.LoanOriginationApplication`
- Children: `origination.OriginationSignerSession`, `origination.OriginationSigningAction`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `origination/services/origination_god_mode.py`, `origination/services/origination_signing_plans.py`, `origination/tests_document_management.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `origination/admin.py`, `origination/migrations/0007_originationsigningparticipant_and_more.py`, `origination/models.py`, `origination/services/origination_god_mode.py`, `origination/services/origination_signing_plans.py`, `origination/tests_document_management.py`, `origination/tests_signing_migrations.py`, `origination/tests_signing_plans.py`

### `payment_batch`

- Application identity: `payments.PaymentBatch` in **Payments**
- Source of truth: **Yes**
- Retention: Retained permanently with payment and signed-document evidence.
- Parents: `auth.User`, `core.GroupSheetConfiguration`, `core.PaymentDocument`, `payments.PaymentReceiptBatch`
- Children: `payments.PaymentBatchCase`, `payments.PaymentBatchEvent`, `payments.PaymentNumberClaim`, `payments.PaymentSequenceEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`, `core.PaymentDocument`, `payments.PaymentReceiptBatch`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_delivery_allocation_postgres.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/fence.py`, `portal_reminders/tests.py`, `requisitions/tests.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/document_signoffs.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_identity.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `core/services/portal_payment_candidates.py`, `payments/migrations/0001_initial.py`, `payments/migrations/0005_paymentnumberclaim_and_more.py`, `payments/migrations/0006_bind_payment_numbers.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/revisions.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `payments/tests_delivery_allocation_postgres.py`, `payments/tests_signed_scan_upload.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/fence.py`, `portal_reminders/tests.py`, `requisitions/tests.py`

### `payment_batch_case`

- Application identity: `payments.PaymentBatchCase` in **Payments**
- Source of truth: **Yes**
- Retention: Retained permanently with the owning payment batch.
- Parents: `auth.User`, `core.JawabuFarmerMaster`, `payments.PaymentBatch`
- Children: `payments.PaymentCaseReview`
- Cross-domain parents: `auth.User`, `core.JawabuFarmerMaster`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`, `payments/tests_delivery_allocation.py`, `portal_lafs/tests_deletion.py`, `portal_reminders/tests.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/invoice_cleanup.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_payment_candidates.py`, `core/services/portal_withdrawals.py`, `payments/migrations/0001_initial.py`, `payments/migrations/0002_case_specific_payment_mode.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/services.py`, `payments/tests_delivery_allocation.py`, `payments/tests_delivery_allocation_postgres.py`, `portal_lafs/tests_deletion.py`, `portal_legacy/reconciliation.py`, `portal_legacy/updates.py`, `portal_reminders/tests.py`, `portal_reminders/worklist.py`, `requisitions/services.py`

### `payment_batch_event`

- Application identity: `payments.PaymentBatchEvent` in **Payments**
- Source of truth: **Yes**
- Retention: Permanent; retained with the payment batch and signed-document evidence.
- Parents: `auth.User`, `payments.PaymentBatch`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/migrations/0001_initial.py`, `payments/models.py`, `payments/services.py`

### `payment_case_review`

- Application identity: `payments.PaymentCaseReview` in **Payments**
- Source of truth: **Yes**
- Retention: Retained permanently with the owning payment batch.
- Parents: `auth.User`, `payments.PaymentBatchCase`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_dashboard.py`, `core/services/portal_full_reset.py`, `payments/migrations/0001_initial.py`, `payments/models.py`, `payments/services.py`, `payments/tests.py`

### `payment_invoice_name_agreement`

- Application identity: `payments.InvoiceNameAgreement` in **Payments**
- Source of truth: **Yes**
- Retention: Lifetime protected evidence; removed only by the owning configuration reset. No automatic purge.
- Parents: `core.InvoiceNameChangeLetterArtifact`
- Children: None
- Cross-domain parents: `core.InvoiceNameChangeLetterArtifact`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/invoice_name_change_letters.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/invoice_agreements.py`, `payments/migrations/0007_invoicenameagreement.py`, `payments/models.py`, `payments/tests_invoice_agreements.py`

### `payment_number_claim`

- Application identity: `payments.PaymentNumberClaim` in **Payments**
- Source of truth: **Yes**
- Retention: Lifetime financial evidence; removed only by an owning configuration reset.
- Parents: `payments.PaymentBatch`, `payments.PaymentSequenceState`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`, `portal_legacy/tests.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/migrations/0005_paymentnumberclaim_and_more.py`, `payments/migrations/0006_bind_payment_numbers.py`, `payments/models.py`, `payments/services.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `requisitions/tests.py`

### `payment_package_revision`

- Application identity: `payments.PackageRevision` in **Payments**
- Source of truth: **Yes**
- Retention: Permanent evidence for package confirmations and payment workbooks.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `payments/pricing.py`
- Used by: `core/services/database_catalog.py`, `payments/migrations/0010_package_revision.py`, `payments/models.py`, `payments/pricing.py`, `payments/tests_package_settings.py`

### `payment_receipt_batch`

- Application identity: `payments.PaymentReceiptBatch` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `payments.PaymentBatch`, `payments.PaymentReceiptItem`
- Cross-domain parents: None
- Direct ORM writers: `core/services/invoice_cleanup.py`, `core/services/portal_full_reset.py`, `payments/receipt_batches.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `requisitions/tests.py`, `requisitions/tests_operations_api.py`
- Used by: `core/api/portal_views.py`, `core/services/document_signoffs.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_parser.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/migrations/0004_payment_receipt_batches.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `requisitions/tests.py`, `requisitions/tests_operations_api.py`

### `payment_receipt_item`

- Application identity: `payments.PaymentReceiptItem` in **Platform**
- Source of truth: **Yes**
- Retention: Retained with the owning business record according to its workflow policy.
- Parents: `core.InvoiceUploadBatch`, `core.JawabuFarmerMaster`, `core.ParsedInvoice`, `payments.PaymentReceiptBatch`
- Children: None
- Cross-domain parents: `core.InvoiceUploadBatch`, `core.JawabuFarmerMaster`, `core.ParsedInvoice`
- Direct ORM writers: `core/services/invoice_cleanup.py`, `core/services/invoice_parser.py`, `core/services/portal_full_reset.py`, `payments/receipt_batches.py`, `payments/tests_delivery_allocation.py`, `requisitions/tests_operations_api.py`
- Used by: `core/api/portal_views.py`, `core/services/invoice_cleanup.py`, `core/services/invoice_identity.py`, `core/services/invoice_parser.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/migrations/0004_payment_receipt_batches.py`, `payments/models.py`, `payments/receipt_batches.py`, `payments/services.py`, `payments/tests.py`, `payments/tests_delivery_allocation.py`, `requisitions/tests_operations_api.py`

### `payment_sequence_event`

- Application identity: `payments.PaymentSequenceEvent` in **Payments**
- Source of truth: **Yes**
- Retention: Permanent; sequence evidence is never edited or deleted.
- Parents: `auth.User`, `payments.PaymentBatch`, `payments.PaymentSequenceState`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `payments/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `payments/migrations/0001_initial.py`, `payments/models.py`, `payments/services.py`, `portal_legacy/services.py`

### `payment_sequence_state`

- Application identity: `payments.PaymentSequenceState` in **Payments**
- Source of truth: **Yes**
- Retention: Retain permanently; only explicitly released unsigned slots may be reused; signed numbers and attribution remain retained.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `payments.PaymentNumberClaim`, `payments.PaymentSequenceEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `payments/services.py`, `portal_legacy/tests.py`, `requisitions/tests.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/portal_full_reset.py`, `payments/migrations/0001_initial.py`, `payments/migrations/0006_bind_payment_numbers.py`, `payments/models.py`, `payments/services.py`, `payments/tests.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `requisitions/tests.py`

### `portal_fca_number_claim`

- Application identity: `portal_fca.FcaNumber` in **Portal Fca**
- Source of truth: **Yes**
- Retention: Plan lifetime; removed only with separately reviewed plan deletion. The native number sequence is never manually reset or recycled.
- Parents: `portal_fca.Fca`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `portal_fca/services.py`, `portal_fca/tests.py`
- Used by: `core/services/database_catalog.py`, `portal_fca/migrations/0004_short_reference_numbers.py`, `portal_fca/models.py`, `portal_fca/services.py`, `portal_fca/tests.py`

### `portal_fca_officer_membership`

- Application identity: `portal_fca.FcaParticipant` in **Portal Fca**
- Source of truth: **Yes**
- Retention: Plan lifetime; removed with the owning plan. Staff identities remain protected.
- Parents: `auth.User`, `portal_fca.Fca`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `portal_fca/services.py`
- Used by: `core/services/database_catalog.py`, `portal_fca/migrations/0001_initial.py`, `portal_fca/models.py`, `portal_fca/services.py`

### `portal_fca_plan_root`

- Application identity: `portal_fca.Fca` in **Portal Fca**
- Source of truth: **Yes**
- Retention: Plan lifetime; no automatic purge. Deletion requires separately reviewed administrative backup and scope.
- Parents: `auth.User`
- Children: `portal_fca.FcaNumber`, `portal_fca.FcaParticipant`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `portal_fca/services.py`, `portal_fca/tests.py`
- Used by: `core/api/portal_fca_views.py`, `core/services/database_catalog.py`, `portal_fca/migrations/0001_initial.py`, `portal_fca/migrations/0004_short_reference_numbers.py`, `portal_fca/models.py`, `portal_fca/services.py`, `portal_fca/tests.py`

### `portal_lafs_case_record`

- Application identity: `portal_lafs.PortalLaf` in **Portal Lafs**
- Source of truth: **Yes**
- Retention: Retain with the Portal case and signed evidence. No automatic deletion; reviewed evidence export before schema rollback.
- Parents: `core.JawabuFarmerMaster`, `portal_lafs.PortalLafVersion`
- Children: `portal_lafs.PortalLafRequest`, `portal_lafs.PortalLafVersion`
- Cross-domain parents: `core.JawabuFarmerMaster`
- Direct ORM writers: `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `portal_lafs/catalogue.py`, `portal_lafs/migrations/0001_initial.py`, `portal_lafs/models.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`

### `portal_lafs_document_version`

- Application identity: `portal_lafs.PortalLafVersion` in **Portal Lafs**
- Source of truth: **Yes**
- Retention: Retain with the Portal case and signed evidence. No automatic deletion; reviewed evidence export before schema rollback.
- Parents: `auth.User`, `origination.OriginationDocumentTemplate`, `portal_lafs.PortalLaf`
- Children: `portal_lafs.PortalLaf`, `portal_lafs.PortalLafSignature`
- Cross-domain parents: `auth.User`, `origination.OriginationDocumentTemplate`
- Direct ORM writers: `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `portal_lafs/catalogue.py`, `portal_lafs/migrations/0001_initial.py`, `portal_lafs/models.py`, `portal_lafs/publication.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`, `portal_lafs/views.py`

### `portal_lafs_request_event`

- Application identity: `portal_lafs.PortalLafRequest` in **Portal Lafs**
- Source of truth: **Yes**
- Retention: Retain with the Portal case and signed evidence. No automatic deletion; reviewed evidence export before schema rollback.
- Parents: `portal_lafs.PortalLaf`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/views.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `portal_lafs/catalogue.py`, `portal_lafs/migrations/0001_initial.py`, `portal_lafs/models.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`, `portal_lafs/views.py`

### `portal_lafs_signature_evidence`

- Application identity: `portal_lafs.PortalLafSignature` in **Portal Lafs**
- Source of truth: **Yes**
- Retention: Retain with the Portal case and signed evidence. No automatic deletion; reviewed evidence export before schema rollback.
- Parents: `auth.User`, `portal_lafs.PortalLafVersion`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `portal_lafs/services.py`
- Used by: `core/services/miniapp_deletion_registry.py`, `portal_lafs/catalogue.py`, `portal_lafs/migrations/0001_initial.py`, `portal_lafs/models.py`, `portal_lafs/services.py`, `portal_lafs/tests.py`, `portal_lafs/tests_deletion.py`

### `portal_legacy_batch_root`

- Application identity: `portal_legacy.LegacyBatch` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain with the canonical case; no automatic purge.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `portal_legacy.LegacyRow`, `portal_legacy.LegacyUpload`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `core/services/portal_full_reset.py`, `portal_legacy/importer.py`, `portal_legacy/services.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_updates.py`, `requisitions/tests_repairs.py`
- Used by: `core/services/database_catalog.py`, `core/services/portal_full_reset.py`, `portal_legacy/importer.py`, `portal_legacy/management/commands/bind_portal_legacy.py`, `portal_legacy/migrations/0001_initial.py`, `portal_legacy/models.py`, `portal_legacy/services.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_updates.py`, `portal_legacy/views.py`, `requisitions/tests_repairs.py`

### `portal_legacy_chunk_evidence`

- Application identity: `portal_legacy.LegacyChunk` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.
- Parents: `portal_legacy.LegacyUpload`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `portal_legacy/importer.py`, `portal_legacy/projection.py`, `portal_legacy/tests.py`, `portal_legacy/tests_updates.py`
- Used by: `core/services/database_catalog.py`, `portal_legacy/importer.py`, `portal_legacy/migrations/0004_resumable_master_cutover.py`, `portal_legacy/models.py`, `portal_legacy/projection.py`, `portal_legacy/tests.py`, `portal_legacy/tests_updates.py`

### `portal_legacy_draft_record`

- Application identity: `portal_legacy.LegacyDraft` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.
- Parents: `portal_legacy.LegacyRow`, `portal_legacy.LegacyUpload`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `portal_legacy/importer.py`, `portal_legacy/tests.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_updates.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `portal_legacy/importer.py`, `portal_legacy/migrations/0004_resumable_master_cutover.py`, `portal_legacy/models.py`, `portal_legacy/tests.py`, `portal_legacy/tests_browser.py`, `portal_legacy/tests_completion.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`

### `portal_legacy_event_audit`

- Application identity: `portal_legacy.LegacyEvent` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain with the canonical case; no automatic purge.
- Parents: `auth.User`, `portal_legacy.LegacyRow`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `portal_legacy/management/commands/bind_portal_legacy.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/updates.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `portal_legacy/continuation.py`, `portal_legacy/management/commands/bind_portal_legacy.py`, `portal_legacy/migrations/0001_initial.py`, `portal_legacy/models.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`

### `portal_legacy_row_record`

- Application identity: `portal_legacy.LegacyRow` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain with the canonical case; no automatic purge.
- Parents: `core.JawabuFarmerMaster`, `portal_legacy.LegacyBatch`
- Children: `hb_operations.HomeBiogasAction`, `portal_legacy.LegacyDraft`, `portal_legacy.LegacyEvent`
- Cross-domain parents: `core.JawabuFarmerMaster`
- Direct ORM writers: `portal_legacy/fence.py`, `portal_legacy/importer.py`, `portal_legacy/management/commands/bind_portal_legacy.py`, `portal_legacy/projection.py`, `portal_legacy/row_sync.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_sync.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`, `requisitions/tests_repairs.py`
- Used by: `core/services/database_catalog.py`, `core/services/jawabu_comments.py`, `core/services/jawabu_pipeline.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `core/services/portal_publication.py`, `core/services/report_provenance.py`, `hb_operations/models.py`, `portal_legacy/continuation.py`, `portal_legacy/fence.py`, `portal_legacy/importer.py`, `portal_legacy/management/commands/bind_portal_legacy.py`, `portal_legacy/migrations/0001_initial.py`, `portal_legacy/models.py`, `portal_legacy/projection.py`, `portal_legacy/row_sync.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_browser.py`, `portal_legacy/tests_continuation_stages.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_order_handover.py`, `portal_legacy/tests_previsit.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_review.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_sync.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`, `portal_legacy/views.py`, `requisitions/tests_repairs.py`

### `portal_legacy_upload_session`

- Application identity: `portal_legacy.LegacyUpload` in **Portal Legacy**
- Source of truth: **Yes**
- Retention: Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.
- Parents: `auth.User`, `portal_legacy.LegacyBatch`
- Children: `portal_legacy.LegacyChunk`, `portal_legacy.LegacyDraft`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `portal_legacy/importer.py`, `portal_legacy/tests.py`, `portal_legacy/tests_completion.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_updates.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/miniapp_deletion_sheets.py`, `core/services/portal_full_reset.py`, `portal_legacy/completion.py`, `portal_legacy/fence.py`, `portal_legacy/import_views.py`, `portal_legacy/importer.py`, `portal_legacy/migrations/0004_resumable_master_cutover.py`, `portal_legacy/models.py`, `portal_legacy/tests.py`, `portal_legacy/tests_browser.py`, `portal_legacy/tests_completion.py`, `portal_legacy/tests_live_cases.py`, `portal_legacy/tests_reconciliation.py`, `portal_legacy/tests_row_sync.py`, `portal_legacy/tests_sync.py`, `portal_legacy/tests_updates.py`, `portal_legacy/updates.py`

### `portal_recognition_live_standing`

- Application identity: `portal_recognition.PortalRecognitionLiveStanding` in **Portal Recognition**
- Source of truth: **No**
- Retention: Delete expired rows in bounded on-demand batches after 45 days, or on owning group reset.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/portal_recognition.py`
- Used by: `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/portal_recognition.py`, `core/services/user_hard_delete.py`, `portal_recognition/migrations/0001_initial.py`, `portal_recognition/models.py`

### `portal_recognition_period_snapshot`

- Application identity: `portal_recognition.PortalRecognitionPeriodSnapshot` in **Portal Recognition**
- Source of truth: **Yes**
- Retention: Retain until a configuration-scoped Portal reset; no customer names or media.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/group_reset.py`, `core/services/portal_recognition.py`
- Used by: `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/portal_recognition.py`, `portal_recognition/migrations/0001_initial.py`, `portal_recognition/models.py`

### `portal_reminder_delivery`

- Application identity: `portal_reminders.Delivery` in **Portal**
- Source of truth: **Yes**
- Retention: Retain for audit. No automatic purge.
- Parents: `core.GroupSheetConfiguration`
- Children: None
- Cross-domain parents: `core.GroupSheetConfiguration`
- Direct ORM writers: `portal_reminders/delivery.py`
- Used by: `complaint_workflow/migrations/0001_initial.py`, `complaint_workflow/models.py`, `core/api/portal_views.py`, `core/api/views.py`, `core/services/staff_telegram_onboarding.py`, `core/services/tat_notifications.py`, `core/services/workflow_sla.py`, `origination/migrations/0001_domain_ownership.py`, `origination/models.py`, `origination/services/origination_production.py`, `portal_reminders/catalogue.py`, `portal_reminders/delivery.py`, `portal_reminders/migrations/0001_initial.py`, `portal_reminders/models.py`, `portal_reminders/tests.py`, `portal_reminders/views.py`, `report_delivery/admin.py`, `report_delivery/recovery.py`, `report_delivery/services.py`

### `portal_reminder_preference`

- Application identity: `portal_reminders.Preference` in **Portal**
- Source of truth: **Yes**
- Retention: Delete with staff account.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `portal_reminders/policy.py`
- Used by: `portal_reminders/catalogue.py`, `portal_reminders/migrations/0001_initial.py`, `portal_reminders/models.py`, `portal_reminders/policy.py`

### `report_delivery_message_root`

- Application identity: `report_delivery.ReportDelivery` in **Report Delivery**
- Source of truth: **Yes**
- Retention: Erase payload and report snapshot after 30 days; delete delivery metadata including one-off destination after 180 days.
- Parents: `auth.User`, `report_delivery.ApprovedRecipient`, `report_delivery.ReportSchedule`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `report_delivery/one_off.py`, `report_delivery/services.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`
- Used by: `report_delivery/admin.py`, `report_delivery/catalogue.py`, `report_delivery/migrations/0001_initial.py`, `report_delivery/migrations/0004_reportdelivery_one_off.py`, `report_delivery/models.py`, `report_delivery/one_off.py`, `report_delivery/recovery.py`, `report_delivery/services.py`, `report_delivery/settings.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `report_delivery/views.py`

### `report_delivery_recipient_link`

- Application identity: `report_delivery.ScheduleRecipient` in **Report Delivery**
- Source of truth: **Yes**
- Retention: Retain with schedule configuration.
- Parents: `report_delivery.ApprovedRecipient`, `report_delivery.ReportSchedule`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: No direct manager mutation found; inspect owning service
- Used by: `report_delivery/catalogue.py`, `report_delivery/migrations/0001_initial.py`, `report_delivery/models.py`

### `report_delivery_recipient_root`

- Application identity: `report_delivery.ApprovedRecipient` in **Report Delivery**
- Source of truth: **Yes**
- Retention: Retain until explicit administrative removal; protected while deliveries reference it.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `report_delivery.ReportDelivery`, `report_delivery.ScheduleRecipient`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `complaint_workflow/tests.py`, `report_delivery/services.py`, `report_delivery/settings.py`, `report_delivery/tests.py`
- Used by: `complaint_workflow/channels.py`, `complaint_workflow/tests.py`, `report_delivery/admin.py`, `report_delivery/catalogue.py`, `report_delivery/migrations/0001_initial.py`, `report_delivery/models.py`, `report_delivery/one_off.py`, `report_delivery/services.py`, `report_delivery/settings.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_settings.py`

### `report_delivery_schedule_root`

- Application identity: `report_delivery.ReportSchedule` in **Report Delivery**
- Source of truth: **Yes**
- Retention: Retain until administrative removal; protected while deliveries reference it.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `report_delivery.ReportDelivery`, `report_delivery.ScheduleRecipient`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `report_delivery/admin.py`, `report_delivery/tests.py`
- Used by: `core/api/portal_views.py`, `report_delivery/admin.py`, `report_delivery/catalogue.py`, `report_delivery/migrations/0001_initial.py`, `report_delivery/models.py`, `report_delivery/recovery.py`, `report_delivery/services.py`, `report_delivery/settings.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `report_delivery/tests_schedule_periods.py`, `report_delivery/tests_settings.py`

### `report_delivery_webhook_event`

- Application identity: `report_delivery.WebhookReceipt` in **Report Delivery**
- Source of truth: **Yes**
- Retention: Delete provider receipt metadata after 180 days.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `report_delivery/services.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `report_delivery/views.py`
- Used by: `report_delivery/catalogue.py`, `report_delivery/migrations/0001_initial.py`, `report_delivery/models.py`, `report_delivery/services.py`, `report_delivery/tests.py`, `report_delivery/tests_one_off.py`, `report_delivery/views.py`

### `requisition_order_number_claim`

- Application identity: `requisitions.OrderNumberClaim` in **Requisitions**
- Source of truth: **Yes**
- Retention: Lifetime financial evidence; removed only by an owning configuration reset.
- Parents: `core.RequisitionBatch`, `requisitions.OrderSequenceState`
- Children: None
- Cross-domain parents: `core.RequisitionBatch`
- Direct ORM writers: `core/services/portal_full_reset.py`, `requisitions/services.py`, `requisitions/tests_operations_api.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `portal_legacy/tests_updates.py`, `requisitions/migrations/0003_ordernumberclaim_orderworkbookversion_and_more.py`, `requisitions/migrations/0004_bind_order_workspaces.py`, `requisitions/models.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_operations_api.py`

### `requisition_order_sequence_event`

- Application identity: `requisitions.OrderSequenceEvent` in **Requisitions**
- Source of truth: **Yes**
- Retention: Permanent; sequence audit events are never edited or deleted.
- Parents: `auth.User`, `requisitions.OrderSequenceState`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/portal_full_reset.py`, `requisitions/services.py`, `requisitions/tests_operations_api.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/portal_full_reset.py`, `portal_legacy/services.py`, `portal_legacy/tests_updates.py`, `requisitions/migrations/0001_initial.py`, `requisitions/models.py`, `requisitions/services.py`, `requisitions/tests_operations_api.py`

### `requisition_order_sequence_state`

- Application identity: `requisitions.OrderSequenceState` in **Requisitions**
- Source of truth: **Yes**
- Retention: Retain permanently; adjustments are attributed and finalized numbers are never rewritten.
- Parents: `auth.User`, `core.GroupSheetConfiguration`
- Children: `requisitions.OrderNumberClaim`, `requisitions.OrderSequenceEvent`
- Cross-domain parents: `auth.User`, `core.GroupSheetConfiguration`
- Direct ORM writers: `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_number_concurrency.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/portal_full_reset.py`, `portal_legacy/services.py`, `portal_legacy/tests.py`, `requisitions/migrations/0001_initial.py`, `requisitions/migrations/0004_bind_order_workspaces.py`, `requisitions/models.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_archive.py`, `requisitions/tests_number_concurrency.py`, `requisitions/tests_operations_api.py`, `requisitions/tests_repairs.py`

### `requisition_order_workbook_version`

- Application identity: `requisitions.OrderWorkbookVersion` in **Requisitions**
- Source of truth: **Yes**
- Retention: Lifetime financial evidence; removed only by an owning configuration reset.
- Parents: `auth.User`, `core.RequisitionBatch`
- Children: None
- Cross-domain parents: `auth.User`, `core.RequisitionBatch`
- Direct ORM writers: `core/services/portal_full_reset.py`, `requisitions/services.py`
- Used by: `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `requisitions/migrations/0003_ordernumberclaim_orderworkbookversion_and_more.py`, `requisitions/migrations/0004_bind_order_workspaces.py`, `requisitions/models.py`, `requisitions/services.py`, `requisitions/tests.py`, `requisitions/tests_operations_api.py`

### `requisition_order_workspace_event`

- Application identity: `requisitions.OrderWorkspaceEvent` in **Requisitions**
- Source of truth: **Yes**
- Retention: Lifetime financial evidence; removed only by an owning configuration reset.
- Parents: `auth.User`, `core.RequisitionBatch`
- Children: None
- Cross-domain parents: `auth.User`, `core.RequisitionBatch`
- Direct ORM writers: `core/services/portal_full_reset.py`, `requisitions/services.py`
- Used by: `core/api/portal_views.py`, `core/services/database_catalog.py`, `core/services/miniapp_deletion_registry.py`, `core/services/portal_full_reset.py`, `requisitions/migrations/0003_ordernumberclaim_orderworkbookversion_and_more.py`, `requisitions/models.py`, `requisitions/services.py`

### `sheets_publication_state`

- Application identity: `sheet_publications.PublicationState` in **Sheets**
- Source of truth: **No**
- Retention: Rolling counters expire after 60 seconds. Replace runner and destination checkpoints in place.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `sheet_publications/health.py`, `sheet_publications/management/commands/drain_sheet_publications.py`, `sheet_publications/quota.py`, `sheet_publications/reconcile.py`, `sheet_publications/tests.py`
- Used by: `sheet_publications/catalogue.py`, `sheet_publications/health.py`, `sheet_publications/management/commands/drain_sheet_publications.py`, `sheet_publications/migrations/0001_initial.py`, `sheet_publications/models.py`, `sheet_publications/quota.py`, `sheet_publications/reconcile.py`, `sheet_publications/tests.py`

### `staff_auth_browser_admission`

- Application identity: `staff_auth.StaffBrowserAdmission` in **Staff Auth**
- Source of truth: **Yes**
- Retention: Retain admission/original staff ID for investigation after user detachment; no automatic purge. Immutable action evidence remains in the compliance ledger.
- Parents: `auth.User`
- Children: `staff_auth.StaffBrowserSetupGrant`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`
- Used by: `core/api/browser_complaint_operations.py`, `staff_auth/admin.py`, `staff_auth/assurance.py`, `staff_auth/browser_api.py`, `staff_auth/catalogue.py`, `staff_auth/enrollment.py`, `staff_auth/initial_setup.py`, `staff_auth/lifecycle.py`, `staff_auth/migrations/0001_initial.py`, `staff_auth/models.py`, `staff_auth/session_protection.py`, `staff_auth/setup_api.py`, `staff_auth/tests.py`, `staff_auth/tests_complaints_transport.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_lifecycle.py`, `staff_auth/tests_production.py`, `staff_auth/tests_transport.py`

### `staff_auth_browser_security_state`

- Application identity: `staff_auth.StaffBrowserSecurityState` in **Staff Auth**
- Source of truth: **Yes**
- Retention: Retain every live row until database-clock expiry. Bounded preview-first purge_staff_browser_security removes expired rows only; no eviction, global clear or deletion of audit evidence.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `staff_auth/management/commands/purge_staff_browser_security.py`
- Used by: `staff_auth/catalogue.py`, `staff_auth/management/commands/purge_staff_browser_security.py`, `staff_auth/migrations/0004_staffbrowsersecuritystate.py`, `staff_auth/models.py`, `staff_auth/security_cache.py`, `staff_auth/tests_security_cache.py`

### `staff_auth_browser_setup_grant`

- Application identity: `staff_auth.StaffBrowserSetupGrant` in **Staff Auth**
- Source of truth: **Yes**
- Retention: Erase native proof at completion. Purge only expired grants with bounded preview-first purge_staff_browser_setups; retain native addresses/passwords and immutable compliance receipts. No automatic scheduler until operational owner acceptance.
- Parents: `staff_auth.StaffBrowserAdmission`
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `staff_auth/initial_setup.py`, `staff_auth/management/commands/purge_staff_browser_setups.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_production.py`, `staff_auth/tests_production_transport.py`
- Used by: `staff_auth/admin.py`, `staff_auth/catalogue.py`, `staff_auth/initial_setup.py`, `staff_auth/invitations.py`, `staff_auth/management/commands/purge_staff_browser_setups.py`, `staff_auth/migrations/0003_staffbrowsersetupgrant.py`, `staff_auth/migrations/0005_browser_setup_purpose.py`, `staff_auth/models.py`, `staff_auth/setup_api.py`, `staff_auth/tests_initial_setup.py`, `staff_auth/tests_production.py`, `staff_auth/tests_production_transport.py`, `staff_auth/tests_transport.py`

### `staff_auth_totp_replay_state`

- Application identity: `staff_auth.StaffTOTPReplayState` in **Staff Auth**
- Source of truth: **Yes**
- Retention: Keep every live claim until expiry. Expired claims may be renewed in place or removed by bounded preview-first purge_staff_totp_replays; schedule/owner acceptance precedes operational use. No credentials or compliance events are removed.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `staff_auth/management/commands/purge_staff_totp_replays.py`, `staff_auth/replay.py`, `staff_auth/tests_replay.py`
- Used by: `staff_auth/admin.py`, `staff_auth/catalogue.py`, `staff_auth/management/commands/purge_staff_totp_replays.py`, `staff_auth/migrations/0002_stafftotpreplaystate.py`, `staff_auth/models.py`, `staff_auth/replay.py`, `staff_auth/tests_replay.py`

### `tat_recognition_live_standing`

- Application identity: `tat_recognition.TatRecognitionLiveStanding` in **Tat Recognition**
- Source of truth: **No**
- Retention: Delete expired rows in bounded batches after 45 days without a view, and on TAT or group reset; never a final score.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `core/services/group_reset.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`
- Used by: `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/tat_full_reset.py`, `core/services/user_hard_delete.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`, `tat_recognition/migrations/0002_tatrecognitionlivestanding.py`, `tat_recognition/models.py`

### `tat_recognition_period_snapshot`

- Application identity: `tat_recognition.TatRecognitionPeriodSnapshot` in **Tat Recognition**
- Source of truth: **Yes**
- Retention: Retain permanently as the final recognition record; no customer names or external media.
- Parents: None
- Children: None
- Cross-domain parents: None
- Direct ORM writers: `core/services/group_reset.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`
- Used by: `core/services/database_catalog.py`, `core/services/group_reset.py`, `core/services/tat_full_reset.py`, `core/services/workflow_pilot_purge.py`, `core/services/workflow_recognition.py`, `tat_recognition/migrations/0001_initial.py`, `tat_recognition/models.py`

### `ui_review_decision_event`

- Application identity: `ui_review.ReviewDecision` in **Ui Review**
- Source of truth: **Yes**
- Retention: Retain indefinitely until a separately approved design-history retention policy. No operational or external deletion.
- Parents: `auth.User`, `ui_review.ReviewRevision`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `ui_review/services.py`
- Used by: `ui_review/admin.py`, `ui_review/catalogue.py`, `ui_review/migrations/0001_initial.py`, `ui_review/models.py`, `ui_review/services.py`, `ui_review/tests.py`

### `ui_review_revision_root`

- Application identity: `ui_review.ReviewRevision` in **Ui Review**
- Source of truth: **Yes**
- Retention: Retain indefinitely until a separately approved design-history retention policy. No operational or external deletion.
- Parents: `auth.User`
- Children: `ui_review.ReviewDecision`
- Cross-domain parents: `auth.User`
- Direct ORM writers: `ui_review/services.py`
- Used by: `ui_review/admin.py`, `ui_review/catalogue.py`, `ui_review/migrations/0001_initial.py`, `ui_review/models.py`, `ui_review/services.py`, `ui_review/tests.py`, `ui_review/views.py`

### `ui_review_standard_root`

- Application identity: `ui_review.StandardRelease` in **Ui Review**
- Source of truth: **Yes**
- Retention: Retain indefinitely until a separately approved design-history retention policy. No operational or external deletion.
- Parents: `auth.User`
- Children: None
- Cross-domain parents: `auth.User`
- Direct ORM writers: `ui_review/services.py`
- Used by: `ui_review/admin.py`, `ui_review/catalogue.py`, `ui_review/migrations/0001_initial.py`, `ui_review/models.py`, `ui_review/services.py`, `ui_review/tests.py`, `ui_review/views.py`
