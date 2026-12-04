import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import Button from '@atlaskit/button/default/button';
import { IconButton } from '@atlaskit/button/new';
import CheckedIcon from '@atlaskit/icon/core/checkbox-checked';
import UncheckedIcon from '@atlaskit/icon/core/checkbox-unchecked';
import SettingsIcon from '@atlaskit/icon/core/settings';
import MoreIcon from '@atlaskit/icon/core/show-more-horizontal';
import EditIcon from '@atlaskit/icon/core/edit';
import SuccessIcon from '@atlaskit/icon/core/status-success';
import { Reports } from './complaints-operations-reports';
import { VoiceInput } from './complaints-operations-media';
import { DetailMap } from './complaints-detail-map';
import { QueuePeriodFields } from './complaints-report-filters';
import { CustomerSuggestions } from './complaints-customer-suggestions';
import { WorkspaceSettings } from './complaints-operations-settings';
import { ComplaintDetailPage,useStitchFont } from './complaints-detail-page';
import {LoadingSkeletons,PublicationAttention,SheetRecovery} from './complaints-publication';
import { cssMap } from '@atlaskit/css';
import Form, { ErrorMessage, Field, Label, MessageWrapper } from '@atlaskit/form';
import Heading from '@atlaskit/heading';
import { Root } from '@atlaskit/navigation-system/layout/root';
import { Main } from '@atlaskit/navigation-system/layout/main';
import { TopNav, TopNavStart } from '@atlaskit/navigation-system/layout/top-nav';
import { BrowserActions, notify, dismissNotice } from './browser-interactions';
import { Box } from '@atlaskit/primitives/compiled/box';
import { Grid } from '@atlaskit/primitives/compiled/grid';
import { Inline } from '@atlaskit/primitives/compiled/inline';
import { Stack } from '@atlaskit/primitives/compiled/stack';
import { Text } from '@atlaskit/primitives/compiled/text';
import SectionMessage from '@atlaskit/section-message';
import { AdaptiveSelect as Select, ActionButton, DialogFooter, DialogStatus, DraftStatus, Section, useValidationFocus } from './complaints-ui';
import NextIcon from '@atlaskit/icon/core/arrow-right';
import PersonIcon from '@atlaskit/icon/core/person-avatar';
import SearchIcon from '@atlaskit/icon/core/search';
import PreviousIcon from '@atlaskit/icon/core/arrow-left';
import Textfield from '@atlaskit/textfield';
import { token } from '@atlaskit/tokens';
import { groups as loadGroups, operation, OperationError, type Bootstrap, type Complaint, type Detail, type Group, type Locations, type Queue, type QueueItem } from './complaints-operations-transport';
import { download } from './complaints-operations-transport';
import { readRoute, writeRoute, initialQueuePreferences, historyPosition, type WorkspaceRoute } from './workspace-navigation';
import { TaskDialog, displayDate, confirmAction, ActionMenu, HeaderGutter } from './complaints-ui';
import { TaskSession } from './workspace-task';
import { WorkspaceRecovery, useRetainedValue, type RecoverySlot, type Submission } from './workspace-recovery';
const SessionRecheck = TaskSession;
import {Files, LockedForm} from './complaints-operation-files';
import {ComplaintsQueuePage} from './complaints-queue-page';
import QueueIcon from '@atlaskit/icon/core/board';
import ReportsIcon from '@atlaskit/icon/core/chart-bar';
const styles = cssMap({
    full: { width: '100%', minWidth: 0 },
    canvas: { minHeight: '100%', backgroundColor: token('elevation.surface.sunken') },

    page: { width: '100%', maxWidth: '120rem', marginInline: 'auto', boxSizing: 'border-box', padding: token('space.200'), '@media (min-width: 64rem)': { padding: token('space.300') } },
    fields: { gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 16rem), 1fr))', alignItems: 'start' },
    textarea: { width: '100%', boxSizing: 'border-box', padding: token('space.100'), borderStyle: 'solid', borderWidth: token('border.width'), borderColor: token('color.border.input'), borderRadius: token('radius.small'), backgroundColor: token('color.background.input'), color: token('color.text'), font: token('font.body.large'), resize: 'vertical' },
    form: { width: '100%', maxWidth: '42rem', marginInline: 'auto' },
    syncRow: { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr)', alignItems: 'center', gap: token('space.100'), paddingBlock: token('space.100'), borderBlockEnd: `${token('border.width')} solid ${token('color.border')}`, '@media (min-width: 48rem)': { gridTemplateColumns: 'minmax(0, 1fr) auto' } },
});
const statuses = [{ value: 'all', label: 'All complaints' }, { value: 'pending', label: 'Open + Reopened' }, { value: 'needs_details', label: 'Needs details' }, { value: 'resolved', label: 'Resolved' }];
const actionLabels: Record<string, string> = { correct: 'Edit Complaint', resolve: 'Resolve complaint', comment: 'HB Feedback', 'verification-comment': 'JBL Verification Comment', reopen: 'Reopen complaint', 'complete-details': 'Complete missing details', 'retry-publication': 'Retry failed publication' };
const correctionLabels:Record<string,string>={customer_name:'Customer Name',customer_id:'National ID',customer_phone:'Primary Phone',secondary_phone:'Alternate Phone',branch_region:'Branch',county:'County',sub_county:'Constituency',village:'Village / Landmark',complaint_category:'Complaint Type',complaint_description:'Description',timestamp:'Reported Date / Time (EAT)',date_resolved:'Resolved Date / Time (EAT)'};
/** Align real wrapped ADS labels per row without shrinking type or reserving blank rows. */
function AlignedFields({children}:{children:React.ReactNode}) {
    const ref=useRef<HTMLDivElement>(null);
    useEffect(()=>{
        const node=ref.current;if(!node)return;
        const align=()=>{
            const children=Array.from(node.children).filter((item):item is HTMLElement=>item instanceof HTMLElement);
            children.forEach(child=>{child.style.paddingBlockStart='';const label=child.querySelector('label');if(label)label.style.minHeight='';});
            const columns=getComputedStyle(node).gridTemplateColumns.split(' ').length;
            for(let i=0;i<children.length;i+=columns){
                const row=children.slice(i,i+columns).map(child=>({child,label:child.querySelector('label')})).filter((item):item is {child:HTMLElement;label:HTMLLabelElement}=>item.label instanceof HTMLLabelElement);
                const labelTop=Math.max(...row.map(item=>item.label.getBoundingClientRect().top)),labelHeight=Math.max(...row.map(item=>item.label.getBoundingClientRect().height));
                row.forEach(({child,label})=>{const adjustment=labelTop-label.getBoundingClientRect().top;if(adjustment>0)child.style.paddingBlockStart=`${adjustment}px`;label.style.minHeight=`${labelHeight}px`;});
            }
        };
        const resize=new ResizeObserver(align),mutation=new MutationObserver(align);resize.observe(node);mutation.observe(node,{childList:true,subtree:true,characterData:true});align();
        return()=>{resize.disconnect();mutation.disconnect();};
    },[]);
    return <Grid ref={ref} xcss={styles.fields} gap="space.150">{children}</Grid>;
}
function labelStatus(item: Complaint) { return item.needs_details ? 'Needs details' : item.status === 'CLOSED' ? 'Closed' : item.status === 'REOPENED' ? 'Reopened' : 'Open'; }
function failure(error: unknown) { return error instanceof OperationError ? error.message : 'The request could not be confirmed. Your entries are retained. Check your connection and try again.'; }
function useRead<T>(group: string, path: string, refresh: number, body?: Record<string, unknown>, retain = false) {
    const [state, setState] = useState<{
        key?: string;
        context?: string;
        data?: T;
        error?: unknown;
    }>({});
    const bodyKey = JSON.stringify(body);
    const key = JSON.stringify([group, path, refresh, bodyKey]);
    const context = JSON.stringify([group, path, bodyKey]);
    useEffect(() => {

        if (!group || !path)
            return;
        const controller = new AbortController();
        let active = true;
        const timer = setTimeout(() => controller.abort(), 20000);
        void operation<T>(group, path, controller.signal, bodyKey ? JSON.parse(bodyKey) : undefined)
            .then(data => { if (active)
            setState({ key, context, data }); }).catch(error => { if (active)
            setState({ key, context, error }); }).finally(() => clearTimeout(timer));
        return () => { active = false; controller.abort(); clearTimeout(timer); };
    }, [group, path, refresh, bodyKey]);
    return {...(state.key === key || state.context === context ? state : {}), replace:(data:T)=>setState({key,context,data})};
}
function Feedback({ error, retry }: {
    error?: unknown;
    retry?:()=>void;
}) {
    const recheck = React.useContext(SessionRecheck);
    const message=error?failure(error):'';
    useEffect(()=>{if(!message)return;const id=notify(message,'error',{action:retry?{label:'Retry',run:retry}:undefined});return()=>dismissNotice(id);},[message]);
    return error ? <Box role="alert"><SectionMessage appearance="error" title="Action could not be completed" headingLevel="h2"><Text as="p">{failure(error)}</Text>{retry&&<Button onClick={retry}>Retry</Button>}{error instanceof OperationError && error.status === 401 && <Button onClick={recheck}>Sign in again</Button>}</SectionMessage></Box> : null;
}
function Choice({ id, label, value, options, onChange, error, required=false, isDisabled=false, hint }: {
    id: string;
    label: string;
    value: string;
    options: {
        value: string;
        label: string;
    }[];
    onChange: (value: string) => void;
    error?: string;
    required?: boolean;
    isDisabled?: boolean;
    hint?: string;
}) {
    const locked = React.useContext(LockedForm);
    return <Box><Label htmlFor={id}>{label}{required&&<Text as="span" color="color.text.danger"> *</Text>}</Label><Select isDisabled={locked||isDisabled} isRequired={required} validationState={error?'error':'default'} inputId={id} aria-required={required} aria-invalid={Boolean(error)} aria-describedby={error ? `${id}-error` : hint?`${id}-hint`:undefined} options={options} value={options.find(option => option.value === value) || null} onChange={option => onChange(option?.value || '')}/>{hint&&<Text id={`${id}-hint`} size="small" color="color.text.subtle">{hint}</Text>}{error && <Box id={`${id}-error`} role="alert"><Text color="color.text.danger">{error}</Text></Box>}</Box>;
}
function Input({ name, label, values, change, errors, required = false, type = 'text' }: {
    name: string;
    label: string;
    values: Record<string, string>;
    change: (name: string, value: string) => void;
    errors: Record<string, string>;
    required?: boolean;
    type?: string;
}) {
    const locked = React.useContext(LockedForm);
    if (name.includes('description') || name.includes('text') || name === 'reason') return <Field<string, HTMLTextAreaElement> name={name} label={label} isRequired={required} defaultValue={values[name] || ''}>{({ fieldProps }) => <><Box as="textarea" readOnly={locked} {...fieldProps} xcss={styles.textarea} rows={4} value={values[name] || ''} aria-invalid={Boolean(errors[name])} aria-describedby={errors[name] ? `${fieldProps.id}-server-error` : fieldProps['aria-describedby']} onChange={event => { fieldProps.onChange(event); change(name, event.currentTarget.value); }} /><MessageWrapper>{errors[name] && <Box id={`${fieldProps.id}-server-error`}><ErrorMessage>{errors[name]}</ErrorMessage></Box>}</MessageWrapper></>}</Field>;
    return <Field<string> name={name} label={label} isRequired={required} defaultValue={values[name] || ''}>{({ fieldProps }) => <><Textfield isReadOnly={locked} {...fieldProps} aria-describedby={errors[name] ? `${fieldProps.id}-server-error` : fieldProps['aria-describedby']} value={values[name] || ''} type={type} step={type==='datetime-local'?'1':undefined} isInvalid={Boolean(errors[name])} onChange={event => { fieldProps.onChange(event); change(name, event.currentTarget.value); }} autoComplete={name.includes('phone') ? 'tel' : name === 'client_name' ? 'name' : 'off'}/><MessageWrapper>{errors[name] && <Box id={`${fieldProps.id}-server-error`}><ErrorMessage>{errors[name]}</ErrorMessage></Box>}</MessageWrapper></>}</Field>;
}
function useSave(group: string, onSaved: (item: Complaint) => void, slot: RecoverySlot) {
    const [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(), [errors, setErrors] = useState<Record<string, string>>({});
    const [uncertain, setUncertain] = useState(Boolean(slot.read().submission));
    const pending = useRef(false), controller = useRef<AbortController | null>(null), active = useRef(true);
    const onSavedRef = useRef(onSaved); onSavedRef.current = onSaved;
    useEffect(() => {
        active.current = true;
        const confirmed = slot.read().confirmed as Complaint | undefined;
        if (confirmed) { slot.patch({ confirmed: undefined }); onSavedRef.current(confirmed); }
        return () => { active.current = false; controller.current?.abort(); };
    }, []);
    const execute = async (submission: Submission) => {
        if (pending.current) return;
        if (!navigator.onLine) { setError(new OperationError(0, 'You are offline. Your entries are still here. Reconnect before saving.')); return; }
        const previousAttempt = Boolean(slot.read().submission);
        pending.current = true; setBusy(true); setError(undefined); setErrors({});
        // Record before dispatch. Unmount/expiry can race a committed response.
        slot.patch({ submission });
        const body = new FormData();
        Object.entries({ ...submission.values, client_request_id: submission.key }).forEach(([key, value]) => body.set(key, String(value)));
        submission.files.forEach(file => body.append('evidence', file));
        const request = new AbortController();
        controller.current = request;
        const timer = setTimeout(() => request.abort(), submission.files.length?300000:30000);
        try {
            const result = await operation<{
                case: Complaint;
                publication_deferred?: boolean;
            }>(group, submission.path, request.signal, body);
            // Canonical save is successful even if the follow-up publication fails.
            // Do not replay creation after a failed external projection.
            slot.patch({ submission: undefined, confirmed: result.case });
            if (active.current) { slot.patch({confirmed:undefined}); setUncertain(false); onSaved(result.case); }
        }
        catch (issue) {
            const rejected = !previousAttempt && issue instanceof OperationError && [400, 401, 403, 409, 413, 422, 429].includes(issue.status);
            if (rejected) slot.patch({ submission: undefined });
            if (active.current) { setUncertain(!rejected); setError(issue); if (issue instanceof OperationError) setErrors(issue.fields); }
        }
        finally {
            clearTimeout(timer);
            pending.current = false;
            if (active.current) setBusy(false);
        }
    };
    const save = (path: string, values: Record<string, unknown>, files: File[] = []) => {
        if (slot.read().submission) return;
        return execute({ path, values: { ...values }, files: [...files], key: crypto.randomUUID() });
    };
    const retry = () => { const submission = slot.read().submission as Submission | undefined; if (submission) return execute(submission); };
    const abandon = () => { slot.patch({ submission: undefined }); setUncertain(false); setError(undefined); };
    return { save, retry, abandon, busy, uncertain, error, errors, setErrors };
}
function PreviousSave({ state, leave }: { state: ReturnType<typeof useSave>; leave: () => void }) {
    const recheck = React.useContext(SessionRecheck), message = useRef<HTMLDivElement>(null);
    useEffect(() => { if (state.uncertain) { message.current?.scrollIntoView({ block: 'nearest' }); message.current?.focus({ preventScroll: true }); } }, [state.uncertain]);
    return state.uncertain ? <Box ref={message} role="alert" tabIndex={-1}><SectionMessage appearance="warning" title="Check the previous save" headingLevel="h3"><Text as="p">It may already be saved. Retry the same update to confirm before making changes.</Text><Inline shouldWrap space="space.100">{state.error instanceof OperationError && state.error.status === 401 && <Button onClick={recheck}>Sign in again</Button>}<Button isLoading={state.busy} onClick={async () => { void state.retry(); }}>Retry previous save</Button><Button isDisabled={state.busy} appearance="subtle" onClick={async () => { if (await confirmAction('The previous save may already have completed. Leave this form and check the complaint list before submitting again?')) { state.abandon(); leave(); } }}>Leave without checking</Button></Inline></SectionMessage></Box> : null;
}
function CaseActions({ group, item, saved, voiceEnabled, markDirty, slot, categories, refresh, initialAction='', dismiss }: {
    group: string;
    item: Complaint & Pick<Detail,'actions'|'publication'>;
    initialAction?:string;
    dismiss?:()=>void;
    saved: (item: Complaint, next?:boolean) => void;
    voiceEnabled: boolean;
    markDirty: (value: boolean, pending?: boolean) => void;
    slot: RecoverySlot;
    categories: string[];
    refresh:()=>void;
}) {
    const formId=useId();
    const [action, setAction] = useRetainedValue(slot, 'action', initialAction), [values, setValues] = useRetainedValue<Record<string, string>>(slot, 'values', {}), [files, setFiles] = useRetainedValue<File[]>(slot, 'files', []);
    const [revision, setRevision] = useRetainedValue(slot, 'revision', item.revision), [latest, setLatest] = useState<Detail>();
    const [openNext,setOpenNext]=useRetainedValue(slot,'openNext',false);
    const completionValues: Record<string, string> = { customer_phone: item.customer_phone || '', customer_id: item.customer_id || '', complaint_category: categories.includes(item.category) ? item.category : '', ...values };
    const state = useSave(group, value=>{const next=action==='resolve'&&openNext;setAction('');setValues({});setFiles([]);markDirty(false);saved(value,next);}, slot);
    useEffect(() => { markDirty(Boolean(Object.keys(values).length || files.length || state.busy || state.uncertain), state.busy || state.uncertain); return () => markDirty(false); }, [values, files, state.busy, state.uncertain, markDirty]);
    useValidationFocus(formId,state.errors);
    const available = item.actions.filter(name => name in actionLabels && (name === 'correct' ? true : name === 'retry-publication' ? Boolean(item.publication?.needs_attention)||item.sync_status==='failed' : name === 'complete-details' ? item.needs_details : name === 'verification-comment' ? true : name === 'reopen' ? item.status === 'CLOSED' : item.status !== 'CLOSED' && !item.needs_details));
    const closeAction=async()=>{if(state.busy||state.uncertain)return;if((Object.keys(values).length||files.length)&&!await confirmAction('Discard this unfinished update?'))return;state.setErrors({});setAction('');setValues({});setFiles([]);dismiss?.();};
    const begin=(name:string)=>{setRevision(item.revision);setAction(name);setValues(name==='correct'?Object.fromEntries(Object.entries(item.correction_values||{}).map(([key,value])=>[key,['timestamp','date_resolved'].includes(key)?value.slice(0,19):value])):{});setFiles([]);setOpenNext(false);state.setErrors({});};
    const secondary:string[]=available.filter(name=>name==='retry-publication');
    return <Stack space="space.150">
    {!initialAction&&<Inline shouldWrap space="space.100" aria-label="Complaint actions">{available.filter(name=>!secondary.includes(name)).map(name=>name==='correct'?<IconButton key={name} icon={EditIcon} label="Edit complaint fields" isDisabled={state.busy||state.uncertain} onClick={()=>begin(name)}/>:<ActionButton tone={name==='resolve'||name==='complete-details'?'positive':'neutral'} key={name} iconBefore={name==='resolve'?SuccessIcon:undefined} isDisabled={state.busy||state.uncertain||(name==='reopen'&&item.status!=='CLOSED')} onClick={()=>begin(name)}>{actionLabels[name]}</ActionButton>)}<div className="stitch-case-overflow"><ActionMenu label="More complaint actions" icon={MoreIcon} items={[...secondary.map(name=>({label:actionLabels[name],disabled:state.busy||state.uncertain,run:()=>begin(name)})),{label:"Refresh complaint",disabled:state.busy||state.uncertain,run:refresh}]}/></div></Inline>}
    {action && <TaskDialog title={actionLabels[action]} compact hasStatus close={closeAction}>
    {['comment','verification-comment','resolve','reopen'].includes(action)&&<div className="complaint-action-tabs" role="tablist" aria-label="Complaint update" onKeyDown={event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;const tabs=Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));const index=tabs.indexOf(document.activeElement as HTMLButtonElement);const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length;event.preventDefault();tabs[next]?.focus();tabs[next]?.click();}}>{['comment','verification-comment','resolve','reopen'].filter(name=>available.includes(name)).map(name=><button type="button" role="tab" id={`${formId}-${name}`} aria-controls={`${formId}-panel`} tabIndex={action===name?0:-1} aria-selected={action===name} disabled={state.busy||state.uncertain||(name==='reopen'&&item.status!=='CLOSED')} key={name} onClick={async()=>{if(name===action)return;if((Object.keys(values).length||files.length)&&!await confirmAction('Discard this unfinished update before changing tabs?'))return;begin(name);}}>{name==='resolve'?'Resolve':name==='reopen'?'Reopen':name==='verification-comment'&&available.includes('comment')?'JBL Comment':name==='comment'&&available.includes('verification-comment')?'HB Comment':'Comment'}</button>)}</div>}
    <div role={['comment','verification-comment','resolve','reopen'].includes(action)?"tabpanel":undefined} id={`${formId}-panel`} aria-labelledby={['comment','verification-comment','resolve','reopen'].includes(action)?`${formId}-${action}`:undefined}>
    <Text weight="semibold">{item.reference} · {item.customer_name}</Text>
    <DialogStatus><DraftStatus state={state.busy?'saving':state.error?'error':!navigator.onLine?'offline':'draft'}/></DialogStatus>
    {action && <LockedForm.Provider value={state.busy || state.uncertain}><Form<Record<string, string>> key={action} onSubmit={() => {
                const fields = action === 'complete-details' ? completionValues : {...values};
                if(action==='correct') for(const name of ['timestamp','date_resolved']){const original=item.correction_values?.[name]||'';fields[name]=fields[name]?.replace(/:00$/,'')===original.slice(0,19).replace(/:00$/,'')?original:fields[name]?fields[name]+'+03:00':'';}
                const required = action === 'complete-details' ? ['customer_phone', 'customer_id', 'complaint_category'] : ['correct', 'retry-publication'].includes(action) ? [] : [['comment','verification-comment'].includes(action) ? 'comment_text' : action === 'reopen' ? 'reason' : 'resolution_text'];
                const missing = Object.fromEntries(required.filter(name => !fields[name]?.trim()).map(name => [name, 'Complete this field.']));
                if (Object.keys(missing).length) {
                    state.setErrors(missing);
                    return;
                }
                return state.save(`cases/${item.key}/${action}/`, { ...fields, expected_revision: revision }, files);
            }}>{({ formProps }) => <Box as="form" {...formProps} id={formId} noValidate><Stack space="space.150">
      <Feedback error={state.uncertain ? undefined : state.error}/><PreviousSave state={state} leave={() => { markDirty(false); setAction(''); setValues({}); setFiles([]); dismiss?.(); }}/>
      {state.error instanceof OperationError && state.error.status === 409 && <Button onClick={() => { void operation<{case: Detail}>(group, `cases/${item.key}/`, new AbortController().signal).then(result => { setRevision(result.case.revision); setLatest(result.case); }).catch(() => {}); }}>Review latest case</Button>}
      {latest && <Box role="status"><Text>Latest update: {latest.history[0]?.note || labelStatus(latest)}. Your entered text is retained. Review it before saving.</Text></Box>}
      {action === 'correct' ? <div className="complaint-correction-fields">{Object.entries(correctionLabels).filter(([name])=>name in (item.correction_values||{})).map(([name,label])=><div key={name} data-correction-field={name}><Input name={name} label={label} type={['timestamp','date_resolved'].includes(name)?'datetime-local':'text'} values={values} errors={state.errors} change={(key,value)=>setValues(previous=>({...previous,[key]:value}))}/></div>)}</div> : action === 'complete-details' ? <Grid xcss={styles.fields} gap="space.150">{[['customer_phone', 'Primary phone number'], ['customer_id', 'National ID']].map(([name, label]) => <Input key={name} name={name} label={label} values={completionValues} errors={state.errors} change={(key, value) => setValues(previous => ({ ...previous, [key]: value }))} required/>)}<Choice id="complete-category" label="Complaint type" value={completionValues.complaint_category} options={categories.map(value => ({value, label: value}))} onChange={value => setValues(previous => ({...previous, complaint_category: value}))} error={state.errors.complaint_category} required/></Grid> : action !== 'retry-publication' && <Input name={['comment','verification-comment'].includes(action) ? 'comment_text' : action === 'reopen' ? 'reason' : 'resolution_text'} label={action === 'verification-comment' ? 'JBL verification findings' : action === 'comment' ? 'HB feedback note' : action === 'reopen' ? 'Reason for reopening' : 'Resolution note'} values={values} errors={state.errors} change={(key, value) => { setValues(previous => ({ ...previous, [key]: value })); state.setErrors({}); }} required/>}
      {!state.busy && !state.uncertain && voiceEnabled && ['resolve', 'comment', 'verification-comment', 'reopen'].includes(action) && <VoiceInput group={group} caseKey={item.key} field={['comment','verification-comment'].includes(action) ? 'complaint_resolution_comment' : action === 'reopen' ? 'complaint_reopen_reason' : 'complaint_resolution_note'} accept={(text, id) => setValues(previous => ({ ...previous, [['comment','verification-comment'].includes(action) ? 'comment_text' : action === 'reopen' ? 'reason' : 'resolution_text']: text, voice_transcription_id: id }))} />}
      {['resolve','comment','verification-comment','reopen'].includes(action) && <Files files={files} setFiles={setFiles}/>}
      {action==='resolve'&&!initialAction&&<Button iconBefore={openNext?CheckedIcon:UncheckedIcon} role="checkbox" aria-checked={openNext} isSelected={openNext} isDisabled={state.busy||state.uncertain} onClick={()=>setOpenNext(value=>!value)}>Open next complaint after resolving</Button>}
      <DialogFooter><Button shouldFitContainer isDisabled={state.busy || state.uncertain} onClick={closeAction}>Cancel</Button><ActionButton tone={action==='resolve'||action==='complete-details'?'positive':'neutral'} shouldFitContainer type="submit" form={formId} isLoading={state.busy} isDisabled={state.uncertain}>{action==='correct'?'Save changes':action==='complete-details'?'Save details':action==='resolve'&&openNext?'Resolve and open next':actionLabels[action]}</ActionButton></DialogFooter>
    </Stack></Box>}</Form></LockedForm.Provider>}</div></TaskDialog>}
  </Stack>;
}
function Create({ group, bootstrap, onSaved, cancel, markDirty, slot }: {
    group: string;
    bootstrap: Bootstrap;
    onSaved: (item: Complaint) => void;
    cancel: () => void;
    markDirty: (value: boolean, pending?: boolean) => void;
    slot: RecoverySlot;
}) {
    const formId=useId();
    const hbIntake = bootstrap.actor.role === 'HB_STAFF';
    const [values, setValues] = useRetainedValue<Record<string, string>>(slot, 'values', {}), [files, setFiles] = useRetainedValue<File[]>(slot, 'files', []), [draftRevision, setDraftRevision] = useRetainedValue(slot, 'draftRevision', 0), [draftKey, setDraftKey] = useRetainedValue(slot, 'draftKey', ''), [draftMessage, setDraftMessage] = useState('');
    const [draft, setDraft] = useState<{
        key: string;
        fields: Record<string, string>;
        revision: number;
    } | null>(null);
    const state = useSave(group, onSaved, slot);
    const [capturing,setCapturing]=useState(false),geoActive=useRef(true);
    useEffect(()=>{geoActive.current=true;return()=>{geoActive.current=false;};},[]);
    const [draftBusy, setDraftBusy] = useState(false);
    const [draftError, setDraftError] = useState<unknown>();
    const [savedDraftValues, setSavedDraftValues] = useRetainedValue(slot, 'savedDraftValues', '{}');
    const draftPending = useRef(false);
    const draftRequest = useRef<AbortController | null>(null);
    useEffect(() => () => draftRequest.current?.abort(), []);
    const [draftReady, setDraftReady] = useState(false), [draftPaused, setDraftPaused] = useState(false);
    const draftTimer = useRef<ReturnType<typeof setTimeout>>(), draftWork = useRef<Promise<void>>(), submitting = useRef(false);
    const latestValues = useRef(values); latestValues.current = values;
    const locked = state.busy || state.uncertain;
    useEffect(() => { markDirty(Boolean(JSON.stringify(values) !== savedDraftValues || files.length || locked), locked); return () => markDirty(false); }, [values, files, locked, savedDraftValues, markDirty]);
    useEffect(() => () => { clearTimeout(draftTimer.current); submitting.current = true; }, []);
    const [locationRetry, setLocationRetry] = useState(0);
    const [locationChoices, setLocationChoices] = useState<{key: string; data?: Locations; error?: unknown}>({key: ''});
    const locationKey = JSON.stringify([group, values.branch_region || '', values.county || '', locationRetry]);
    const locations = locationChoices.key === locationKey && locationChoices.data ? locationChoices.data : {branches: bootstrap.location_options.branches, counties: [], sub_counties: []};
    const locationsLoading = locationChoices.key !== locationKey || (!locationChoices.data && !locationChoices.error);
    const locationError = locationChoices.key === locationKey ? locationChoices.error : undefined;
    useEffect(() => {
        const controller = new AbortController();
        void operation<{
            draft: {
                key: string;
                fields: Record<string, string>;
                revision: number;
            } | null;
        }>(group, 'draft/', controller.signal).then(result => { if(controller.signal.aborted)return; setDraft(result.draft); setDraftReady(true); if (!slot.read().draftKey) { setDraftRevision(result.draft?.revision || 0); setDraftKey(result.draft?.key || ''); } }).catch(() => {if(!controller.signal.aborted){setDraftPaused(true);setDraftMessage('Saved draft could not be checked. Your current entries are unaffected.');}});
        return () => controller.abort();
    }, [group]);
    useEffect(() => {
        const controller = new AbortController();
        let active = true;
        const timer = setTimeout(() => controller.abort(), 20000);
        setLocationChoices({key: locationKey});
        // POST is unnecessary for non-sensitive catalogue choices; names are sent as codes.
        const params = new URLSearchParams({ branch: values.branch_region || '', county: values.county || '' });
        void fetch(`/api/staff/complaints/operations/v1/groups/${group}/locations/?${params}`, { credentials: 'same-origin', mode: 'same-origin', cache: 'no-store', redirect: 'error', signal: controller.signal }).then(async (response) => { if (!response.ok)
            throw new OperationError(response.status, 'Location choices could not be loaded. Check your connection and retry.'); return response.json() as Promise<Locations>; }).then(data => {if(active)setLocationChoices({key: locationKey, data});}).catch(error => {if(active)setLocationChoices({key: locationKey, error});}).finally(() => clearTimeout(timer));
        return () => {active = false; controller.abort(); clearTimeout(timer);};
    }, [locationKey]);
    const change = (name: string, value: string) => { setValues(previous => ({ ...previous, [name]: value, ...(['client_name','customer_id','customer_phone'].includes(name)?{portal_source_key:'',portal_source_label:''}:{}), ...(name === 'branch_region' ? { county: '', sub_county: '' } : name === 'county' ? { sub_county: '' } : {}) })); state.setErrors({}); };
    const saveDraft = async (discard = false) => {
        if (draftPending.current || locked) return;
        const snapshot = {...latestValues.current};
        if (!navigator.onLine) { setDraftPaused(true);setDraftError(new OperationError(0, 'You are offline. Reconnect before saving your draft.')); return; }
        draftPending.current = true; setDraftBusy(true); setDraftError(undefined); setDraftMessage('');
        const request = new AbortController(); draftRequest.current = request;
        const timeout = setTimeout(() => request.abort(), 30000);
        try {
            const current = await operation<{draft: typeof draft}>(group, 'draft/', request.signal);
            if ((current.draft?.key || '') !== draftKey || (current.draft?.revision || 0) !== draftRevision) {
                setDraft(current.draft); setDraftRevision(current.draft?.revision || 0); setDraftKey(current.draft?.key || '');
                const fields = Object.fromEntries(Object.entries(snapshot).filter(([key]) => !['voice_transcription_id', 'category_inference_token'].includes(key)));
                const same = current.draft && JSON.stringify(Object.entries(current.draft.fields).sort()) === JSON.stringify(Object.entries(fields).sort());
                if (discard && !current.draft) setDraftMessage('Saved draft discarded.');
                else if (!discard && same) { setSavedDraftValues(JSON.stringify(snapshot)); setDraft(null); setDraftMessage('Saved'); }
                else {setDraftPaused(true);setDraftMessage('Your saved draft changed. Review it before saving again. Your current entries are still here.');}
                return;
            }
            const result = await operation<{
                draft: {
                    key: string;
                    fields: Record<string, string>;
                    revision: number;
                } | null;
            }>(group, 'draft/', request.signal, discard ? { action: 'discard', key: draftKey, revision: draftRevision } : { fields: snapshot, key: draftKey, revision: draftRevision });
            setDraft(null);
            setDraftRevision(result.draft?.revision || 0); setDraftKey(result.draft?.key || '');
            setDraftMessage(discard ? 'Saved draft discarded.' : 'Saved');
            setDraftPaused(false);
            if (!discard) setSavedDraftValues(JSON.stringify(snapshot));
            else notify('Saved draft discarded.');
        }
        catch (error) {
            setDraftError(error); setDraftPaused(true);
        }
        finally { clearTimeout(timeout); draftPending.current = false; setDraftBusy(false); }
    };
    const runDraft = (discard = false) => { const work = saveDraft(discard); draftWork.current = work; return work; };
    useEffect(() => {
        submitting.current = false;
        if (!draftReady || draft || draftPaused || draftBusy || locked || JSON.stringify(values) === savedDraftValues || !Object.keys(values).length) return;
        setDraftMessage(navigator.onLine ? 'Saving…' : 'Not saved — offline');
        draftTimer.current = setTimeout(() => { if (!submitting.current) void runDraft(); }, 700);
        return () => clearTimeout(draftTimer.current);
    }, [values, savedDraftValues, draftReady, draft, draftPaused, draftBusy, locked]);
    useValidationFocus(formId,state.errors);
    const draftStatus=!navigator.onLine?'offline':draftError||draftPaused?'error':draftBusy?'saving':JSON.stringify(values)===savedDraftValues&&Object.keys(values).length?'saved':'draft';
    return <LockedForm.Provider value={locked}><Box xcss={styles.form}><Stack space="space.200"><DialogStatus><DraftStatus state={draftStatus}/></DialogStatus>
    {draft && <Inline shouldWrap space="space.100" alignBlock="center"><Text>You have a saved draft.</Text><ActionButton isDisabled={locked || draftBusy} onClick={async () => { if (Object.keys(values).length && !await confirmAction('Replace the current entries with your saved draft?')) return; setValues(draft.fields); setSavedDraftValues(JSON.stringify(draft.fields)); setDraft(null); setDraftPaused(false); setDraftMessage('Draft restored.'); notify('Draft restored. Reselect files if needed.', 'information'); }}>Restore</ActionButton><Button appearance="danger" isDisabled={locked || draftBusy} onClick={async () => { if (await confirmAction('Discard the saved draft?')) void runDraft(true); }}>Discard</Button></Inline>}
    {draftPaused && draftMessage && <Box role="status"><Text color="color.text.subtle">{draftMessage}</Text></Box>}
    {draftPaused && !draft && <Button onClick={() => {setDraftPaused(false);setDraftReady(true);void runDraft();}}>Retry draft</Button>}
    <Feedback error={state.uncertain ? undefined : state.error || draftError}/><PreviousSave state={state} leave={() => { markDirty(false); cancel(); }}/>
    <Form<Record<string, string>> onSubmit={async () => {
            const required = ['client_name', 'customer_phone', 'customer_id', 'county', 'complaint_category', 'complaint_description', ...(hbIntake ? [] : ['branch_region', 'sub_county', 'village'])];
            const errors = Object.fromEntries(required.filter(name => !values[name]?.trim()).map(name => [name, 'Complete this field.']));
            if (values.customer_id && !/^\d+$/.test(values.customer_id))
                errors.customer_id = 'Use digits only.';
            if (values.customer_phone && !/^(?:\+?254|0)[17]\d{8}$/.test(values.customer_phone.replace(/[\s()-]/g, '')))
                errors.customer_phone = 'Enter a valid Kenyan mobile number.';
            if (Object.keys(errors).length) {
                state.setErrors(errors);
                return;
            }
            submitting.current = true; clearTimeout(draftTimer.current); await draftWork.current;
            return state.save('cases/create/', { ...values, browser_draft_revision: String(slot.read().draftRevision || 0), browser_draft_key: String(slot.read().draftKey || '') }, files);
        }}>{({ formProps }) => <Box as="form" {...formProps} id={formId} noValidate><Stack space="space.200">
      <Text size="small" color="color.text.subtle">Required fields are marked *.</Text><Section title="Customer details"><AlignedFields>{[['client_name', 'Customer name'], ['customer_id', 'National ID'], ['customer_phone', 'Primary phone number'], ['secondary_phone', 'Alternative phone number']].map(([name, label]) => <Input key={name} name={name} label={label} values={values} errors={state.errors} change={change} required={name !== 'secondary_phone'} type={name.includes('phone') ? 'tel' : 'text'}/>)}</AlignedFields></Section>
      <CustomerSuggestions group={group} values={values} locked={locked} select={(fields,issues,location)=>{setValues(previous=>({...previous,...fields,...(previous.location_source==='device'?{}:location?{...location,location_source:'master_data'}:{latitude:'',longitude:'',location_source:''})}));state.setErrors(issues||{});}}/>
      <Section title="Location">{locationsLoading && <Box role="status"><Text size="small">Loading location choices…</Text></Box>}<Feedback error={locationError} retry={() => setLocationRetry(value => value + 1)}/><AlignedFields>{[['branch_region', 'Branch', locations.branches], ['county', 'County', locations.counties], ['sub_county', 'Constituency', locations.sub_counties]].filter(([name]) => !hbIntake || name !== 'branch_region').map(([name, label, options]) => <Stack key={String(name)} space="space.050"><Choice id={`create-${name}`} label={String(label) + (hbIntake && name === 'sub_county' ? ' (optional)' : '')} value={values[String(name)] || ''} options={(options as Locations['branches']).map(item => ({ value: item.code, label: item.name }))} onChange={value => change(String(name), value)} error={state.errors[String(name)]} required={!hbIntake || name === 'county'} isDisabled={name==='county'?(!hbIntake&&!values.branch_region)||locationsLoading||Boolean(locationError):name==='sub_county'?!values.county||locationsLoading||Boolean(locationError):false} hint={name==='county'&&!hbIntake&&!values.branch_region?'Choose a branch first.':name==='sub_county'&&!values.county?'Choose a county first.':undefined}/></Stack>)}<Input name="village" label={'Village/Nearest Landmark' + (hbIntake ? ' (optional)' : '')} values={values} errors={state.errors} change={change} required={!hbIntake}/></AlignedFields></Section>
      <span className={"cmp-team-badge team-"+(hbIntake?'jbl':'hb')}>To {hbIntake?'JBL':'HB'}</span><Section title="Complaint"><Stack space="space.150"><Choice id="create-category" label="Complaint type" value={values.complaint_category || ''} options={bootstrap.categories.map(value => ({ value, label: value }))} onChange={value => change('complaint_category', value)} error={state.errors.complaint_category} required/>
      <Input name="complaint_description" label="Complaint description" values={values} errors={state.errors} change={change} required/></Stack></Section>
      <Section title="Map Location (Optional)"><Inline shouldWrap space="space.100" alignBlock="center"><Button isDisabled={locked||capturing} isLoading={capturing} onClick={()=>{
        if(!navigator.geolocation){notify('Location capture is unavailable. You can continue without a map pin.','information');return;}
        setCapturing(true);navigator.geolocation.getCurrentPosition(position=>{if(!geoActive.current)return;setCapturing(false);setValues(previous=>({...previous,latitude:position.coords.latitude.toFixed(6),longitude:position.coords.longitude.toFixed(6),location_source:'device'}));notify('Location captured.'+(Number.isFinite(position.coords.accuracy)?' Accuracy: +/- '+Math.round(position.coords.accuracy)+' m.':''));},()=>{if(!geoActive.current)return;setCapturing(false);notify('Location was not shared. You can continue without a map pin.','information');},{timeout:10000,maximumAge:0,enableHighAccuracy:true});
      }}>Use current location</Button>{values.latitude && <Text size="small">{values.location_source==='master_data'?'Location from Master Data':'Location captured on this device'}</Text>}</Inline>{values.latitude&&values.longitude&&<DetailMap showFacts={false} config={bootstrap.map} item={{key:'create-location',location:{latitude:values.latitude,longitude:values.longitude,url:'https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(values.latitude+','+values.longitude)},county:'',constituency:'',village:values.village||''}}/>}</Section>
      {!locked && bootstrap.voice_input?.enabled && <VoiceInput group={group} field="complaint_description" maxSeconds={bootstrap.voice_input.max_seconds} accept={(text, id) => { change('complaint_description', text); change('voice_transcription_id', id); }} />}
      <Files files={files} setFiles={setFiles}/>
      <DialogFooter><Button shouldFitContainer isDisabled={locked} onClick={cancel}>Cancel</Button><ActionButton shouldFitContainer type="submit" form={formId} isLoading={state.busy} isDisabled={state.uncertain || locationsLoading || Boolean(locationError)}>Submit complaint</ActionButton></DialogFooter>
    </Stack></Box>}</Form>
  </Stack></Box></LockedForm.Provider>;
}
export function ComplaintsOperationsWorkspace({ signOut, recheck, recovery }: { signOut: () => void; recheck: () => void; recovery: WorkspaceRecovery }) {
  const [route, setRoute] = useState<WorkspaceRoute>(readRoute), [groups, setGroups] = useState<Group[] | null>(null), [groupError, setGroupError] = useState<unknown>(), [refresh, setRefresh] = useState(0);
  const [queueDateValid,setQueueDateValid]=useState(true);
  const [county,setCounty]=useState(''),[queueDates,setQueueDates]=useState({range:'all',from:'',to:''});
  const [query, setQuery] = useState(''), [typedQuery, setTypedQuery] = useState(''), [branch, setBranch] = useState(''), [category, setCategory] = useState(''), [notice, setNotice] = useState('');
  useStitchFont();
  useEffect(()=>{document.body.classList.add('complaints-stitch-active');return()=>document.body.classList.remove('complaints-stitch-active');},[]);
  const [detailRefresh, setDetailRefresh] = useState(0);
  const [queueAction,setQueueAction]=useState<{item:QueueItem;action:string}|null>(null);
  const [ownerReady, setOwnerReady] = useState(''), [online, setOnline] = useState(navigator.onLine);
    const [publicationsOpen,setPublicationsOpen]=useState(false);
    const [syncOpen, setSyncOpen] = useState(false), [preferencesReady, setPreferencesReady] = useState(false), [filtersOpen, setFiltersOpen] = useState(false);

    const queuePagePosition = useRef(0);
    useEffect(()=>{queuePagePosition.current=0;if(!route.selected){const main=document.getElementById('complaints-workspace-main');if(main)main.scrollTop=0;}},[query,branch,category,route.status,route.page]);
  const entryUrl = useRef(window.location.href), appliedPreferences = useRef(false), detailPanel = useRef<HTMLDivElement>(null), dirty = useRef(false), pendingSave = useRef(false);
  const acceptedPosition = useRef(historyPosition()), undoPop = useRef(false);
  const routeRef = useRef(route); routeRef.current = route;
  const markDirty = React.useCallback((value: boolean, pending = false) => { dirty.current = value; pendingSave.current = pending; }, []);
  useEffect(() => { const update = () => setOnline(navigator.onLine); window.addEventListener('online', update); window.addEventListener('offline', update); return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update); }; }, []);
  const detailDirty=useRef<Record<string,{dirty:boolean;pending:boolean}>>({});
  const markDetailDirty=React.useCallback((name:string,value:boolean,pending=false)=>{detailDirty.current[name]={dirty:value,pending};markDirty(Object.values(detailDirty.current).some(row=>row.dirty),Object.values(detailDirty.current).some(row=>row.pending));},[markDirty]);
  const markActionDirty=React.useCallback((value:boolean,pending=false)=>markDetailDirty('action',value,pending),[markDetailDirty]);
  const markConversationDirty=React.useCallback((value:boolean,pending=false)=>markDetailDirty('conversation',value,pending),[markDetailDirty]);
  const navigationGeneration = useRef(0);
  const leaveDecision = useRef<Promise<boolean> | null>(null);
  const allowLeave = React.useCallback(async () => {
    if (pendingSave.current) { notify('Check the previous save before leaving this form.', 'warning'); return false; }
    if (!dirty.current) return true;
    if (!leaveDecision.current) leaveDecision.current=confirmAction('Your unfinished entries will be discarded.').finally(()=>{leaveDecision.current=null;});
    return leaveDecision.current;
  }, []);
  useEffect(() => { const warn = (event: BeforeUnloadEvent) => { if (dirty.current) { event.preventDefault(); event.returnValue = ''; } }; window.addEventListener('beforeunload', warn); return () => window.removeEventListener('beforeunload', warn); }, []);
  const navigate = async (next: WorkspaceRoute, replace = false) => { const generation=++navigationGeneration.current;if (!await allowLeave() || generation!==navigationGeneration.current) return; dirty.current = false; recovery.clear(); writeRoute(next, replace); acceptedPosition.current = historyPosition(); setRoute(next); };
  useEffect(() => {
    const listener = async () => {
      if (undoPop.current) { undoPop.current = false; return; }
      const position = historyPosition();
      if(routeRef.current.view==='queue'&&!routeRef.current.selected)queuePagePosition.current=document.getElementById('complaints-workspace-main')?.scrollTop||0;
      if (dirty.current || pendingSave.current) {
        const target=readRoute(), generation=++navigationGeneration.current;
        const delta = acceptedPosition.current - position;
        if (delta) { undoPop.current = true; window.history.go(delta); }
        else writeRoute(routeRef.current, true);
        if (await allowLeave() && generation===navigationGeneration.current) {
          dirty.current=false; recovery.clear();
          if (delta) window.history.go(-delta);
          else {writeRoute(target,true);setRoute(target);}
        }
        return;
      }
      acceptedPosition.current = position; dirty.current = false; recovery.clear(); setRoute(readRoute());
    };
    window.addEventListener('popstate', listener); return () => window.removeEventListener('popstate', listener);
  }, [allowLeave, recovery]);
  useEffect(() => { document.title = 'Complaints - JBL staff workspace'; setGroupError(undefined); const controller = new AbortController(); void loadGroups(controller.signal).then(result => { setGroups(result.groups); setRoute(previous => { const group = result.groups.some(item => item.key === previous.group) ? previous.group : result.groups[0]?.key || ''; const next = { ...previous, group }; if (appliedPreferences.current) writeRoute(next, true); return next; }); }).catch(error => { if (!controller.signal.aborted) setGroupError(error); }); return () => controller.abort(); }, [refresh]);
  const bootstrap = useRead<Bootstrap>(route.group, 'bootstrap/', refresh);
  useEffect(() => { if (bootstrap.data) { recovery.bind(bootstrap.data.continuity_key); setOwnerReady(bootstrap.data.continuity_key); } }, [bootstrap.data, recovery]);
  const slot = recovery.slot(`${route.group}:${route.view === 'queue' ? route.selected : route.view}`);
  const actionSlot:RecoverySlot={read:()=>Object.fromEntries(Object.entries(slot.read()).filter(([key])=>key.startsWith('action:')).map(([key,value])=>[key.slice(7),value])),patch:values=>slot.patch(Object.fromEntries(Object.entries(values).map(([key,value])=>['action:'+key,value])))};
  useEffect(() => { if (!bootstrap.data || appliedPreferences.current) return; appliedPreferences.current = true; const preferences = bootstrap.data.preferences || { default_filters: {} }; const next = initialQueuePreferences(routeRef.current, preferences, entryUrl.current); setBranch(preferences.default_filters.branch || ''); writeRoute(next, true); setRoute(next); setPreferencesReady(true); }, [bootstrap.data]);
  useEffect(() => { if (typedQuery.trim() === query) return; const timer = setTimeout(() => { setQuery(typedQuery.trim()); const next = { ...routeRef.current, page: 1, selected: '' }; writeRoute(next, true); setRoute(next); }, 350); return () => clearTimeout(timer); }, [typedQuery, query]);
  const order=route.order||(route.status==='pending'?'oldest':'newest');
  const queue = useRead<Queue>(preferencesReady && ['queue', 'new'].includes(route.view) ? route.group : '', 'cases/', refresh, { q: query, status: route.status, branch, category, county, date_from:queueDates.from,date_to:queueDates.to,page: route.page, order, selected:route.selected });
  const detail = useRead<{case: Detail}>(route.view === 'queue' && route.selected ? route.group : '', `cases/${route.selected}/`, refresh + detailRefresh, undefined, true);
  const sync = useRead<{counts:{total:number;pending:number;failed:number;suspended:number};issues: {key: string; reference: string; status: string; can_retry: boolean;status_updated_at?:string;last_synced_at?:string}[]}>(route.group, 'recovery/', refresh);
  useLayoutEffect(()=>{if(route.selected){const main=document.getElementById('complaints-workspace-main');if(main)main.scrollTop=0;}},[route.selected]);
  useLayoutEffect(()=>{if(route.view==='queue'&&!route.selected&&queue.data){const main=document.getElementById('complaints-workspace-main');if(main)main.scrollTop=queuePagePosition.current;}},[route.view,route.selected,queue.data]);
  const error = groupError || bootstrap.error || queue.error || detail.error;
  useEffect(() => { if (error instanceof OperationError && error.status === 401) recheck(); else if (error instanceof OperationError && error.status === 403) recovery.clear(); }, [error, recheck]);
  const saved = async (item: Complaint, openNext = false) => {
    if(detail.data?.case.key===item.key)detail.replace({case:{...detail.data.case,...item}});
    const following=openNext?queue.data?.navigation?.next:null, context=routeRef.current;
    if (item.key===context.selected && (!openNext || !following || detailDirty.current.conversation?.dirty)) {
      setNotice(openNext&&detailDirty.current.conversation?.dirty?`${item.reference}: changes saved. Your unfinished staff comment is retained; review it before opening another complaint.`:`${item.reference}: changes saved.`);
      setRefresh(value=>value+1);return;
    }
    dirty.current=false;pendingSave.current=false;recovery.clear();setNotice(`${item.reference}: changes saved.`);
    let target:WorkspaceRoute={...context,view:'queue',selected:item.key};
    if(following){
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),20000);
      try {
        const current=await operation<Queue>(context.group,'cases/',controller.signal,{q:query,status:context.status,branch,category,county,date_from:queueDates.from,date_to:queueDates.to,page:1,order,selected:following.key});
        if(current.navigation)target={...target,selected:following.key,page:Math.floor((current.navigation.position-1)/(current.pagination.page_size||10))+1};
        else notify('Changes saved. The next complaint is no longer in this queue.','information');
      }catch{notify('Changes saved. Refresh the queue before opening the next complaint.','warning');}
      finally{clearTimeout(timer);}
    }
    if(routeRef.current===context)void navigate(target);
    setRefresh(value=>value+1);
  };
  const capabilities = bootstrap.data?.actor.capabilities || [];
  const open = (key: string) => {if(route.view==='queue'&&!route.selected)queuePagePosition.current=document.getElementById('complaints-workspace-main')?.scrollTop||0;return navigate({ ...route, view: 'queue', selected: key });};
  const facet = (items: {label: string}[] | undefined, value: string) => [{value: '', label: 'All'}, ...Array.from(new Set([...(items || []).map(item => item.label), value].filter(Boolean))).map(label => ({value: label, label}))];
  useEffect(() => { if (notice && !route.selected) { notify(notice); setNotice(''); } }, [notice,route.selected]);
  const activeFilters = [branch,category,county==='__missing__'?'Not Recorded':county,queueDates.range!=='all'?'Selected dates':''].filter(Boolean);
  const workspaceLabel=groups?.find(item=>item.key===route.group)?.label||'Complaints';
  const focusSearch=async()=>{await navigate({...route,view:'queue',selected:''});requestAnimationFrame(()=>document.getElementById('complaints-queue-search')?.focus());};
  const profileItems=[{label:'Settings',run:()=>{void navigate({...route,view:'settings',selected:''});}},{label:'Sign out',run:async()=>{if(await allowLeave())signOut();}}];
  const filterDialog=filtersOpen&&<TaskDialog title="Filter complaints" size="medium" close={()=>setFiltersOpen(false)}><Grid xcss={styles.fields} gap="space.150"><Choice id="queue-order" label="Sort by" value={order} options={[{value:"oldest",label:"Oldest first"},{value:"newest",label:"Newest first"},{value:"priority",label:"Highest priority"},{value:"overdue",label:"Overdue first"}]} onChange={value=>{void navigate({...route,order:value,page:1,selected:''});}}/><Choice id="status" label="Status" value={route.status} options={statuses} onChange={status=>{void navigate({...route,status,page:1,selected:''});}}/><Choice id="branch" label="Branch" value={branch} options={facet(queue.data?.filter_options.branches,branch)} onChange={value=>{setBranch(value);void navigate({...route,page:1,selected:''});}}/><Choice id="county" label="County" value={county} options={[...facet(queue.data?.filter_options.counties?.filter(row=>row.label!=='Not provided'),county).filter(row=>row.value!=='__missing__'),{value:'__missing__',label:'Not Recorded'}]} onChange={value=>{setCounty(value);void navigate({...route,page:1,selected:''});}}/><Choice id="category" label="Complaint type" value={category} options={facet(queue.data?.filter_options.categories,category)} onChange={value=>{setCategory(value);void navigate({...route,page:1,selected:''});}}/><QueuePeriodFields validity={setQueueDateValid} value={queueDates} change={value=>{setQueueDates(value);void navigate({...route,page:1,selected:''});}}/></Grid><DialogFooter><Button shouldFitContainer onClick={()=>{setTypedQuery('');setQuery('');setBranch('');setCategory('');setCounty('');setQueueDates({range:'all',from:'',to:''});void navigate({...route,status:'all',page:1,selected:''});}}>Reset filters</Button><Button shouldFitContainer appearance="primary" isDisabled={!queueDateValid} onClick={()=>setFiltersOpen(false)}>Done</Button></DialogFooter></TaskDialog>;
  const queueView=route.selected?<>
      {route.selected&&<Box as="section" aria-label="Complaint detail" ref={detailPanel} tabIndex={-1}>{detail.data ? <ComplaintDetailPage key={detail.data.case.key} group={route.group} item={detail.data.case} bootstrap={bootstrap.data} back={()=>{void navigate({...route,selected:''});}} slot={slot} markDirty={markConversationDirty} changed={()=>setDetailRefresh(value=>value+1)} notice={notice.startsWith(detail.data.case.reference+':')?notice:''} dismissNotice={()=>setNotice('')}
        actions={ownerReady&&recovery.bound(bootstrap.data?.continuity_key||'')&&<CaseActions slot={actionSlot} key={`${detail.data.case.key}-${detail.data.case.revision}`} group={route.group} item={detail.data.case} categories={bootstrap.data?.categories||[]} refresh={()=>setDetailRefresh(value=>value+1)} saved={saved} voiceEnabled={Boolean(bootstrap.data?.voice_input?.enabled)} markDirty={markActionDirty}/>}
        navigation={queue.data?.navigation&&<Inline alignBlock="center" space="space.050"><IconButton appearance="subtle" label="Previous complaint" icon={PreviousIcon} isDisabled={!queue.data.navigation.previous} onClick={()=>{const item=queue.data!.navigation!.previous;if(item)navigate({...route,selected:item.key,page:item.page});}}/><Text size="small">{queue.data.navigation.position} of {queue.data.navigation.total}</Text><IconButton appearance="subtle" label="Next complaint" icon={NextIcon} isDisabled={!queue.data.navigation.next} onClick={()=>{const item=queue.data!.navigation!.next;if(item)navigate({...route,selected:item.key,page:item.page});}}/></Inline>}/>:detail.error?null:<LoadingSkeletons label="Loading complaint"/>}</Box>}
    </>:<ComplaintsQueuePage data={queue.data} counts={bootstrap.data?.counts||{}} status={route.status} order={order} query={typedQuery} filterLabels={activeFilters} workspace={workspaceLabel} workspaceKey={route.group} canCreate={capabilities.includes('complaint.case.create')} error={Boolean(queue.error)} search={setTypedQuery} filter={()=>setFiltersOpen(true)} sort={order=>{void navigate({...route,order,page:1,selected:''});}} changeStatus={status=>{void navigate({...route,status,page:1,selected:''});}} changePage={page=>{void navigate({...route,page,selected:''});}} create={()=>{void navigate({...route,view:'new'});}} open={open} act={(item,action)=>{recovery.slot(`${route.group}:queue-action:${item.key}`).patch({action,revision:item.revision});setQueueAction({item,action});}} refresh={()=>setRefresh(value=>value+1)} clear={()=>{setTypedQuery('');setQuery('');setBranch('');setCategory('');setCounty('');setQueueDates({range:'all',from:'',to:''});void navigate({...route,status:'all',page:1,selected:''});}}/>;
  return <SessionRecheck.Provider value={recheck}><div className={"complaints-stitch-shell"+(!route.selected?" complaints-main-shell":"")}><Root><TopNav height={56}><TopNavStart sideNavToggleButton={null}><HeaderGutter side="start"/><div className="stitch-shell-title">{route.selected&&<button type="button" aria-label="Back to complaint queue" onClick={()=>navigate({...route,selected:''})}><PreviousIcon label="" size="small"/></button>}<span className="stitch-brand">JBL</span>{route.selected?<span>Ticket Detail</span>:<label className="cmp-workspace-picker"><span>Workspace</span><select aria-label="Workspace" value={route.group} disabled={!groups||groups.length<2} onChange={event=>{setQueueAction(null);void navigate({...route,group:event.currentTarget.value,selected:'',page:1});}}>{groups?.map(item=><option key={item.key} value={item.key}>{item.label}</option>)}</select></label>}</div></TopNavStart><BrowserActions aligned>{!route.selected&&<IconButton label="Search complaints" icon={SearchIcon} appearance="subtle" onClick={()=>{void focusSearch();}}/>}<ActionMenu label="Workspace tools" icon={SettingsIcon} items={[{label:"Settings",run:()=>navigate({...route,view:"settings",selected:""})},...(bootstrap.data?.legacy_import_allowed?[{label:'Legacy import',run:async()=>{if(await allowLeave())window.location.assign('/staff/app/complaints/legacy-import/?group='+encodeURIComponent(route.group));}}]:[]),...(bootstrap.data?.actor.roles?.includes('IT')?[{label:'Publication needs attention',run:()=>setPublicationsOpen(true)}]:[]),{label:"Refresh workspace",run:()=>{if(!pendingSave.current)setRefresh(value=>value+1);}},{label:sync.error?"Sheet sync unavailable":`Sheet sync (${sync.data?.counts.total||0} waiting)`,run:()=>setSyncOpen(true)}]}/><ActionMenu label="Account" heading={bootstrap.data?.actor.name||'Staff account'} icon={PersonIcon} items={[{label:"Sign out",run:async()=>{if(await allowLeave())signOut();}}]}/></BrowserActions></TopNav>
    <Main id="complaints-workspace-main"><Box xcss={styles.canvas}><Box xcss={styles.page} testId="complaints-operations-content"><Stack space="space.200">
      {!route.selected&&route.view==='reports'&&<div className="cmp-other-page"><Heading as="h1" size="medium">Complaint reports</Heading></div>}
      {!online && <Box role="status"><SectionMessage title="You are offline" headingLevel="h2"><Text as="p">You can keep editing. Reconnect before saving; nothing will be submitted automatically.</Text></SectionMessage></Box>}
      {notice && !route.selected && <Box role="status"><Inline spread="space-between" alignBlock="center" space="space.150"><Text weight="medium">{notice}</Text><Button appearance="subtle" onClick={() => setNotice('')}>Dismiss</Button></Inline></Box>}<Feedback error={error} retry={()=>setRefresh(value=>value+1)}/>
      {!bootstrap.data && !error && <LoadingSkeletons label="Loading workspace"/>}
      {groups?.length === 0 && <SectionMessage title="No Complaints access" headingLevel="h2"><Text>Contact your administrator if you need access.</Text></SectionMessage>}
      {bootstrap.data && preferencesReady && (route.view === 'settings' ? <div className="cmp-other-page"><Stack space="space.250"><Inline><Button appearance="subtle" onClick={() => navigate({...route, view: 'queue'})}>← Back to complaints</Button></Inline><WorkspaceSettings slot={slot} markDirty={markDirty} group={route.group} branches={bootstrap.data.location_options.branches.map(row => row.name)} reports={capabilities.includes('complaint.reports.view')} legacyImport={bootstrap.data.legacy_import_allowed}/></Stack></div> :
        route.view === 'reports' && !capabilities.includes('complaint.reports.view') ? <SectionMessage title="Reports access required" appearance="warning" headingLevel="h2"><Text>Your current Complaints role does not include reports.</Text><Button onClick={() => navigate({...route, view: 'queue'})}>Back to complaints</Button></SectionMessage> :
        route.view==='reports'?<div className="cmp-other-page"><Reports owner={bootstrap.data.continuity_key} slot={slot} markDirty={markDirty} group={route.group} refresh={refresh} open={open} location={route.report} change={report=>{const next={...routeRef.current,report};writeRoute(next,true);setRoute(next);}}/></div>:queueView)}
      {filterDialog}
      {queueAction&&bootstrap.data&&ownerReady&&recovery.bound(bootstrap.data.continuity_key)&&<CaseActions key={queueAction.item.key+queueAction.action} initialAction={queueAction.action} dismiss={()=>{setQueueAction(null);markDirty(false);}} slot={recovery.slot(`${route.group}:queue-action:${queueAction.item.key}`)} group={route.group} item={queueAction.item} categories={bootstrap.data.categories} refresh={()=>setRefresh(value=>value+1)} voiceEnabled={Boolean(bootstrap.data.voice_input?.enabled)} markDirty={markDirty} saved={item=>{setQueueAction(null);markDirty(false);notify(`${item.reference}: changes saved.`);setRefresh(value=>value+1);}}/>}
      {bootstrap.data && ownerReady && recovery.bound(bootstrap.data.continuity_key) && route.view === 'new' && <TaskDialog title="Create complaint" placement="bottom" hasStatus close={() => navigate({...route, view: 'queue'})}><Create slot={slot} key={route.group} group={route.group} bootstrap={bootstrap.data} onSaved={saved} cancel={() => navigate({...route, view: 'queue'})} markDirty={markDirty}/></TaskDialog>}
      {publicationsOpen&&<TaskDialog title="Publication needs attention" close={()=>setPublicationsOpen(false)}><PublicationAttention group={route.group} open={key=>{setPublicationsOpen(false);void open(key);}}/></TaskDialog>}
      {syncOpen && <TaskDialog title="Google Sheets sync" size="medium" close={() => setSyncOpen(false)}><SheetRecovery group={route.group}/></TaskDialog>}
    </Stack></Box></Box></Main>

  </Root>
    {!route.selected&&bootstrap.data&&<nav className="cmp-bottom-nav" aria-label="Complaints navigation"><button type="button" aria-current={route.view==='queue'||route.view==='new'?'page':undefined} onClick={()=>{void navigate({...route,view:'queue',selected:''});}}><QueueIcon label=""/><span>Queue</span></button><button type="button" onClick={()=>{void focusSearch();}}><SearchIcon label=""/><span>Search</span></button>{capabilities.includes('complaint.reports.view')&&<button type="button" aria-current={route.view==='reports'?'page':undefined} onClick={()=>{void navigate({...route,view:'reports',selected:''});}}><ReportsIcon label=""/><span>Reports</span></button>}<ActionMenu label="Profile" text="Profile" icon={PersonIcon} heading={bootstrap.data.actor.name} items={profileItems}/></nav>}
  </div></SessionRecheck.Provider>;
}
