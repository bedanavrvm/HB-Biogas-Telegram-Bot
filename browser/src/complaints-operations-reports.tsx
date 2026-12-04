import React, { useEffect, useRef, useState } from 'react';
import Button from '@atlaskit/button/default/button';
import { cssMap } from '@atlaskit/css';
import Form, { Label } from '@atlaskit/form';
import Heading from '@atlaskit/heading';
import { Box } from '@atlaskit/primitives/compiled/box';
import { Grid } from '@atlaskit/primitives/compiled/grid';
import { Inline } from '@atlaskit/primitives/compiled/inline';
import { Stack } from '@atlaskit/primitives/compiled/stack';
import { Text } from '@atlaskit/primitives/compiled/text';
import SectionMessage from '@atlaskit/section-message';
import { AdaptiveSelect as Select, ActionButton } from './complaints-ui';
import Textfield from '@atlaskit/textfield';
import { token } from '@atlaskit/tokens';
import { operation, OperationError, download, type Detail } from './complaints-operations-transport';
import { CaseFacts, CaseLocation } from './complaints-case-details';
import { Activity } from './complaints-operations-history';
import { ReportCharts, type ReportSummary, type ReportSelection } from './complaints-report-charts';
import { ReportTable, defaultReportColumns, type ReportRow } from './complaints-report-table';
import { ReportMetrics, type PreviousSummary } from './complaints-report-metrics';
import { ActionMenu, DialogFooter, DialogStatus, DraftStatus } from './complaints-ui';
import { TaskDialog, ComplaintStatus, Section, complaintCount, confirmAction, displayDate } from './complaints-ui';
import { reportLocation, type ReportLocation } from './workspace-navigation';
import { ReportFilters } from './complaints-report-filters';
import { notify } from './browser-interactions';
import { useRetainedValue, type RecoverySlot } from './workspace-recovery';
import { TaskRecovery, TaskSession, useWorkspaceTask } from './workspace-task';
const styles = cssMap({
    full: { width: '100%', minWidth: 0 },
  columns: { gridTemplateColumns: 'repeat(1, minmax(0, 1fr))', '@media (min-width: 48rem)': { gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }, alignItems: 'start' },
  table: { minWidth: 0 }, form: { width: '100%', minWidth:0 },
  narrative: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' },
  close: { gridColumn: '1 / -1', justifySelf: 'end' },
});
type Result = { summary: ReportSummary; previous: PreviousSummary | null; report_links: Record<string, string>; table: {results: ReportRow[]; count: number; page: number; page_size: number} };
type Schedule = { id: string; revision?: number; title: string; preset: string; frequency: string; send_time: string; active: boolean; skip_empty: boolean; recipients: string[]; group_configuration: number; branch: string };
type EmailSettings = { schedules: Schedule[]; preset_options: {value: string; label: string}[]; branches_by_group: Record<string, {value: string; label: string}[]> };
function errorText(error: unknown) { return error instanceof OperationError ? error.message : 'Check your connection and try again. Your entries are retained.'; }
function Selection({ id, label, value, options, change }: {id: string; label: string; value: string; options: {value: string; label: string}[]; change: (value: string) => void}) {
  const hint=id==='report-basis'?'Changes the totals and results table. Each chart explains its dates under About this chart.':'';
  return <Box><Label htmlFor={id}>{hint?<Box as="span" title={hint}>{label}</Box>:label}</Label><Select inputId={id} aria-describedby={hint?id+'-help':undefined} value={options.find(item=>item.value===value)||null} options={options} onChange={item=>change(item?.value||'')}/>{hint&&<Box as="span" hidden id={id+'-help'}>{hint}</Box>}</Box>;
}
function DateInput({ id, label, value, change, type = 'text' }: {id: string; label: string; value: string; change: (value: string)=>void; type?: string}) {
  return <Box><Label htmlFor={id}>{label}</Label><Textfield id={id} type={type} value={value} onChange={event=>change(event.currentTarget.value)}/></Box>;
}
const reportViews=['overview','turnaround','follow-up'];
function ReportCase({group, selected, close}: {group: string; selected: string; close: () => void}) {
  const [item, setItem] = useState<Detail>(), [error, setError] = useState<unknown>(), [retry, setRetry] = useState(0);
  const signIn = React.useContext(TaskSession);
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    const timer = setTimeout(() => controller.abort(), 20000);
    setItem(undefined); setError(undefined);
    void operation<{case: Detail}>(group, `reports/cases/${selected}/`, controller.signal).then(result => {if(active)setItem(result.case);}).catch(issue => {if(active)setError(issue);}).finally(() => clearTimeout(timer));
    return () => {active = false; controller.abort(); clearTimeout(timer);};
  }, [group, selected, retry]);
  return <TaskDialog title={item ? `${item.reference} · Complaint details` : 'Complaint details'} size="medium" close={close}>
    {Boolean(error) && <Box role="alert"><SectionMessage title="Complaint could not be loaded" appearance="error" headingLevel="h3"><Text>{errorText(error)}</Text><Button onClick={() => setRetry(value => value + 1)}>Retry complaint</Button>{error instanceof OperationError && error.status === 401 && <Button onClick={signIn}>Sign in again</Button>}</SectionMessage></Box>}
    {!item && !error && <Box role="status"><Text>Loading complaint…</Text></Box>}
    {item && <><Inline shouldWrap alignBlock="center" space="space.100"><Heading as="h3" size="small">{item.customer_name}</Heading><ComplaintStatus status={item.status} needs={item.needs_details}/></Inline><Text size="small" color="color.text.subtle">Read-only report view · {item.group_label}</Text><CaseFacts item={item}/><Section title="Description"><Box xcss={styles.narrative}><Text as="p">{item.description}</Text></Box></Section><CaseLocation item={item}/><Activity key={item.key} group={group} caseKey={item.key} initial={item.history} next={item.history_next_cursor} reported={item.recorded_at || ''} report/></>}
    <DialogFooter><Box xcss={styles.close}><Button onClick={close}>Close</Button></Box></DialogFooter>
  </TaskDialog>;
}
export function Reports({group,owner,refresh,location,change,open,slot,markDirty}:{group:string;owner:string;refresh:number;location:ReportLocation;change:(value:ReportLocation)=>void;open:(key:string)=>void;slot:RecoverySlot;markDirty:(dirty:boolean,pending?:boolean)=>void}) {
  const emailFormId=React.useId();
  const presentationKey=`complaints-report-presentation:${owner}:${group}`;
  const persisted=useRef<{selections?:Record<string,ReportSelection|undefined>;types?:Record<string,Record<string,string>>;visible?:string[];sort?:string}>((()=>{try{return JSON.parse(sessionStorage.getItem(presentationKey)||'{}')||{};}catch{return {};}})());
  const {view,grouping,status,from,to,branch,category,county,basis,page,range}=location;
  const latest=useRef(location); latest.current=location;
  const update=(values:Partial<ReportLocation>)=>{const next={...latest.current,...values};latest.current=next;change(next);};
  const [selections,setSelections]=useRetainedValue<Record<string,ReportSelection|undefined>>(slot,'reportSelections',persisted.current.selections||{});
  const [chartTypes,setChartTypes]=useRetainedValue<Record<string,Record<string,string>>>(slot,'chartTypes',persisted.current.types||{});
  const [visibleColumns,setVisibleColumns]=useRetainedValue<string[]>(slot,'reportColumns',persisted.current.visible||defaultReportColumns);
  const [result,setResult]=useState<Result>(),[error,setError]=useState<unknown>(),[loading,setLoading]=useState(true),[retry,setRetry]=useState(0);
  const [exportOpen,setExportOpen]=useRetainedValue(slot,'exportOpen',false),[emailOpen,setEmailOpen]=useRetainedValue(slot,'emailOpen',false),[address,setAddress]=useRetainedValue(slot,'emailAddress',''),[delivery,setDelivery]=useRetainedValue(slot,'delivery',''),[message,setMessage]=useRetainedValue(slot,'emailMessage',''),[busy,setBusy]=useState(false),[sort,setSort]=useRetainedValue(slot,'reportSort',persisted.current.sort||'-date_reported');
  const [emailKey,setEmailKey]=useRetainedValue(slot,'emailKey','');
  useEffect(()=>{try{sessionStorage.setItem(presentationKey,JSON.stringify({selections,types:chartTypes,visible:visibleColumns,sort}));}catch{/* Presentation stays in memory when storage is unavailable. */}},[presentationKey,selections,chartTypes,visibleColumns,sort]);
  const [emailCount,setEmailCount]=useRetainedValue(slot,'emailCount',0);
  const [emailFilters,setEmailFilters]=useRetainedValue<Record<string,unknown>|undefined>(slot,'emailFilters',undefined);
  const signIn=React.useContext(TaskSession);
  const emailTask=useWorkspaceTask<{delivery_id:string;status:string;issue:string}>(group,slot,'reportEmail',data=>{setDelivery(data.delivery_id);const text=data.issue||(data.status==='delivered'?'Report delivered.':data.status==='failed'?'Report delivery failed. Check delivery for details.':'Report queued for email delivery.');setMessage(text);notify(text,data.status==='failed'?'error':data.status==='delivered'?'success':'information');});
  useEffect(()=>markDirty(emailOpen&&Boolean(address)&&!delivery,busy||emailTask.busy||emailTask.uncertain),[emailOpen,address,delivery,busy,emailTask.busy,emailTask.uncertain]);
  const table=useRef<HTMLDivElement>(null), focusTable=useRef(false), sourceRef=useRef('');
  const [typedSearch,setTypedSearch]=useState(''),[search,setSearch]=useState(''),[actionError,setActionError]=useState<unknown>();
  useEffect(()=>{const timer=setTimeout(()=>setSearch(typedSearch.trim()),350);return()=>clearTimeout(timer);},[typedSearch]);
  const baseFilters={reporting_team:location.reportingTeam||'JBL',historical_scope:location.historical||'exclude',status,category,branch,date_from:from,date_to:to,county,date_basis:basis},source=JSON.stringify([group,baseFilters,grouping,view]),applied=selections[view];
  const filters={...baseFilters,...applied?.filters,reporting_team:baseFilters.reporting_team,...(search?{search}:{})},requestKey=JSON.stringify([source,applied,page,refresh,retry,sort,search]);
  useEffect(()=>{const controller=new AbortController();let active=true;const timer=setTimeout(()=>controller.abort(),20000);
    if(sourceRef.current!==source)setResult(undefined);setLoading(true);setError(undefined);
    void operation<Result>(group,'reports/',controller.signal,{...baseFilters,selection:applied?.filters||{},granularity:grouping,page,sort,table_search:search}).then(data=>{if(active){sourceRef.current=source;setResult(data);setLoading(false);if(focusTable.current){requestAnimationFrame(()=>{table.current?.focus({preventScroll:true});table.current?.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});});focusTable.current=false;}}}).catch(issue=>{if(active){setLoading(false);setError(issue);notify(errorText(issue),'error');}}).finally(()=>clearTimeout(timer));
    return()=>{active=false;controller.abort();clearTimeout(timer);};
  },[group,requestKey]);
  const exportFile=async(scope:string)=>{if(busy||emailTask.busy||emailTask.uncertain)return;setBusy(true);setActionError(undefined);try{await download(group,'reports/export/',{scope,filters,client_request_id:crypto.randomUUID()});setExportOpen(false);notify('Excel file ready. Your browser handles the download.','information');}catch(issue){setActionError(issue);notify(errorText(issue),'error');}finally{setBusy(false);}};
  const sendEmail=async(check=false)=>{if(busy||emailTask.busy||emailTask.uncertain)return;setActionError(undefined);
    if(!check){if(delivery)return;const key=emailKey||crypto.randomUUID(),scope=emailFilters||structuredClone(filters);setEmailKey(key);setEmailFilters(scope);await emailTask.save('reports/email/',{email:address,filters:scope,client_request_id:key});return;}
    setBusy(true);const control=new AbortController(),timer=setTimeout(()=>control.abort(),20000);
    try{const data=await operation<{delivery_id:string;status:string;issue:string}>(group,'reports/email/',control.signal,{action:'status',delivery_id:delivery});const text=data.issue||(data.status==='delivered'?'Report delivered.':data.status==='failed'?'Report delivery failed. Check delivery for details.':`Report ${data.status}.`);setMessage(text);notify(text,data.status==='failed'?'error':data.status==='delivered'?'success':'information');}catch(issue){setActionError(issue);notify(errorText(issue),'error');}finally{clearTimeout(timer);setBusy(false);}
  };
  const select=(value:ReportSelection)=>{setSelections({...selections,[view]:value});update({page:1});focusTable.current=true;};
  const reportKey=(event:React.KeyboardEvent)=>{
    const index=reportViews.indexOf(view),next=event.key==='ArrowRight'?(index+1)%3:event.key==='ArrowLeft'?(index+2)%3:event.key==='Home'?0:event.key==='End'?2:-1;
    if(next<0)return;event.preventDefault();update({view:reportViews[next],page:1});requestAnimationFrame(()=>document.getElementById('report-view-'+reportViews[next])?.focus());
  };
  const closeEmail=async()=>{if(busy||emailTask.busy||emailTask.uncertain)return;if(emailOpen&&address&&!delivery&&!await confirmAction('Close email report? Unsent entries will be discarded.'))return;setExportOpen(false);setEmailOpen(false);setAddress('');setEmailKey('');setEmailFilters(undefined);setDelivery('');setMessage('');};
  const emailScope:Record<string,unknown>=emailFilters||filters;
  const content = <Stack xcss={styles.full} space="space.300">
    {Boolean(error)&&<Box role="alert"><SectionMessage appearance="error" title="Report could not be loaded" headingLevel="h2"><Text>{errorText(error)}</Text><Button onClick={()=>setRetry(value=>value+1)}>Retry report</Button></SectionMessage></Box>}
    {loading&&<Box role="status"><Text>Loading report…</Text></Box>}
    {result&&sourceRef.current===source&&<>
      {location.historical==='include'&&<Text>Historical — may be inaccurate. App timing is shown separately.</Text>}
      <Text size="small">Timing performance below: app workflow only. Historical estimates, when included, are shown separately.</Text>
      <ReportMetrics summary={result.summary} previous={result.previous} basis={basis} select={select} view={view} from={from} to={to}/>
      <ReportCharts types={chartTypes[view]||{}} setType={(key,value)=>setChartTypes({...chartTypes,[view]:{...chartTypes[view],[key]:value}})} summary={result.summary} view={view} grouping={grouping} from={from} to={to} select={value=>select({...value,filters:{...value.filters,...(['resolution','on_time','late','hb_response'].includes(value.filters.metric)?{timing_origin:'native'}:{})}})}/>
      {result.summary.historical&&<Section title="Historical timing — may be inaccurate"><Text>Approximate recorded dates; current target estimates. {result.summary.historical.timing.resolution_count} timed resolutions; {result.summary.historical.timing.resolution_excluded} without timing. Historical SLA estimate: {result.summary.historical.timing.on_time_percent===null?'Not available':result.summary.historical.timing.on_time_percent+'% on time'}; {result.summary.historical.timing.on_time+result.summary.historical.timing.late} with a target, {result.summary.historical.timing.target_unavailable} without a target.</Text><ReportCharts types={chartTypes.historical||{}} setType={(key,value)=>setChartTypes({...chartTypes,historical:{...chartTypes.historical,[key]:value}})} summary={{...result.summary,...result.summary.historical}} view="turnaround" grouping={grouping} from={from} to={to} select={value=>select({...value,filters:{...value.filters,timing_origin:'historical'}})}/></Section>}
      <Box xcss={styles.table} ref={table} tabIndex={-1} aria-label="Filtered report complaints" aria-busy={loading}><Stack space="space.150"><Inline spread="space-between" alignBlock="center" space="space.100"><Heading as="h3" size="medium">{complaintCount(result.table.count)}</Heading>{applied&&<Button appearance="subtle" onClick={()=>{setSelections({...selections,[view]:undefined});update({page:1});}}>Clear chart selection</Button>}</Inline>{applied&&<Text weight="medium">{applied.label}</Text>}<ReportTable group={group} visible={visibleColumns} setVisible={setVisibleColumns} search={typedSearch} setSearch={value=>{setTypedSearch(value);if(page!==1)update({page:1});}} offset={(result.table.page-1)*result.table.page_size} rows={result.table.results} reportLinks={result.report_links} open={(key, reportKey) => {if(key)open(key);else if(reportKey)update({selected:reportKey});}} sort={sort} setSort={value=>{setSort(value);update({page:1});}}/>{result.table.count>result.table.page_size&&<Inline spread="space-between" shouldWrap space="space.100"><Text size="small">Page {result.table.page} of {Math.ceil(result.table.count/result.table.page_size)}</Text><Inline space="space.100"><Button isDisabled={page<=1} onClick={()=>update({page:page-1})}>Previous page</Button><Button isDisabled={page*result.table.page_size>=result.table.count} onClick={()=>update({page:page+1})}>Next page</Button></Inline></Inline>}</Stack></Box>
    </>}
  </Stack>;
  return <Stack xcss={styles.full} space="space.300">
    {location.selected && <ReportCase key={location.selected} group={group} selected={location.selected} close={() => update({selected: ''})}/>}
    <ReportFilters location={location} change={value=>{latest.current=value;change(value);}} options={result?.summary.filter_options} actions={<ActionMenu label="Export" items={[{label:'Download filtered Excel',run:()=>exportFile('filtered')},{label:'Download all complaints',run:()=>exportFile('all')},{label:'Email report',disabled:loading||Boolean(error)||!result,run:()=>{setExportOpen(true);setEmailOpen(true);setEmailCount(result?.table.count||0);if(!emailFilters)setEmailFilters(structuredClone(filters));}}]}/>}/>
    <Inline space="space.050" shouldWrap role="tablist" aria-label="Report view">{reportViews.map(value=><Button key={value} id={'report-view-'+value} onKeyDown={reportKey} appearance="subtle" role="tab" tabIndex={value===view?0:-1} aria-controls="complaint-report-content" aria-selected={value===view} isSelected={value===view} onClick={()=>update({view:value,page:1})}>{value==='overview'?'Overview':value==='turnaround'?'Turnaround':'Open follow-up'}</Button>)}</Inline><Box role="tabpanel" id="complaint-report-content" aria-labelledby={'report-view-'+view}>{content}</Box>
    {exportOpen&&<TaskDialog title="Email report" compact hasStatus close={closeEmail}><DialogStatus><DraftStatus state={busy||emailTask.busy?'saving':emailTask.error||actionError?'error':delivery?'saved':!navigator.onLine?'offline':'draft'}/></DialogStatus><Stack space="space.100"><Text weight="semibold">Filtered complaint register · {complaintCount(emailCount)}</Text><Text size="small">{emailScope.date_from?displayDate(String(emailScope.date_from)):'All dates'}{emailScope.date_to?' – '+displayDate(String(emailScope.date_to)):''} · {emailScope.date_basis==='resolved'?'Resolved dates':'Reported dates'}</Text><Text size="small">{String(emailScope.branch||'All branches')} · {String(emailScope.category||'All complaint types')} · {emailScope.status==='open'?'Not resolved':emailScope.status==='resolved'?'Resolved':emailScope.status==='reopened'?'Reopened':'All statuses'}</Text>{Boolean(emailScope.metric)&&<Text size="small">Selected group: {({on_time:'Resolved on time',resolution:'Resolution timing',hb_response:'First response',received:'Reported complaints',closures:'Resolved complaints',reopened:'Reopened complaints'} as Record<string,string>)[String(emailScope.metric)]||'Chart selection'}</Text>}{Boolean(emailScope.search)&&<Text size="small">Search: {String(emailScope.search)}</Text>}</Stack>{emailOpen&&<Form onSubmit={()=>sendEmail()}>{({formProps})=><Box as="form" {...formProps} id={emailFormId}><Stack space="space.150"><DateInput id="report-email" label="Email address" type="email" value={address} change={value=>{if(!emailTask.busy&&!emailTask.uncertain&&!delivery){setAddress(value);setEmailKey('');}}}/><DialogFooter><Button isDisabled={busy||emailTask.busy||emailTask.uncertain} onClick={closeEmail}>{delivery?'Close':'Cancel'}</Button><ActionButton shouldFitContainer type="submit" form={emailFormId} isDisabled={Boolean(delivery)||emailTask.uncertain} isLoading={emailTask.busy}>Send report</ActionButton>{delivery&&<><Button isLoading={busy} onClick={async()=>{void sendEmail(true);}}>Check delivery</Button><Button onClick={async()=>{setDelivery('');setMessage('');setEmailKey('');setEmailFilters(structuredClone(filters));setEmailCount(result?.table.count||0);}}>Email another report</Button></>}</DialogFooter>{message&&<Box role="status"><Text>{message}</Text></Box>}<TaskRecovery state={emailTask}/>{emailTask.uncertain&&<Button isDisabled={emailTask.busy} onClick={async()=>{if(await confirmAction('A report may already be queued. Close and check your email before sending another?')){emailTask.reset();setEmailOpen(false);setExportOpen(false);setAddress('');setEmailKey('');setEmailFilters(undefined);setDelivery('');setMessage('');}}}>Close and check email later</Button>}</Stack></Box>}</Form>}{Boolean(actionError)&&<Box role="alert"><Text color="color.text.danger">{errorText(actionError)}</Text>{actionError instanceof OperationError&&[401,403].includes(actionError.status)&&<Button onClick={signIn}>Sign in again</Button>}</Box>}</TaskDialog>}
  </Stack>;
}

export function EmailSchedules({ group, slot, markDirty }: { group: string; slot: RecoverySlot; markDirty: (dirty:boolean,pending?:boolean)=>void }) {
  const [data, setData] = useState<EmailSettings>(), [error, setError] = useState<unknown>(), [retry,setRetry]=useState(0);
  const [draft,setDraft]=useRetainedValue<Schedule|undefined>(slot,'schedule',undefined);
  const [initial,setInitial]=useRetainedValue<Schedule|undefined>(slot,'scheduleInitial',undefined);
  const scheduleFormId=React.useId();
  const [recipients,setRecipients]=useRetainedValue(slot,'scheduleRecipients','');
  const dirty=Boolean(draft&&(JSON.stringify(draft)!==JSON.stringify(initial)||recipients!==initial?.recipients.join(', ')));
  const state=useWorkspaceTask<{data:EmailSettings}>(group,slot,'scheduleSave',result=>{setData(result.data);setDraft(undefined);setRecipients('');notify('Email schedule saved.');});
  const locked=state.busy||state.uncertain;
  useEffect(()=>markDirty(dirty,locked),[dirty,locked]);
  useEffect(() => { let active=true;const controller = new AbortController(),timer=setTimeout(()=>controller.abort(),20000);
    void operation<{ data: EmailSettings }>(group, 'reports/email-settings/', controller.signal, { action: 'list' }).then(result => {if(active){setData(result.data);setError(undefined);}}).catch(issue=>{if(active)setError(issue);}).finally(()=>clearTimeout(timer));
    return () => {active=false;controller.abort();clearTimeout(timer);}; }, [group,retry]);
  const edit = async (schedule?: Schedule) => {
    if(locked||(dirty&&!await confirmAction('Discard the unfinished schedule?')))return;
    const value = schedule || { id: crypto.randomUUID(), title: '', preset: 'complaints', frequency: 'monthly', send_time: '08:00', active: true, skip_empty: true, recipients: [], group_configuration: Number(group), branch: '' };
    setInitial(value);setDraft(value); setRecipients(value.recipients.join(', '));
  };
  const submit = () => { if(draft&&!locked)return state.save('reports/email-settings/',{...draft,action:'save',recipients:recipients.split(/[,;\n]+/).map(value=>value.trim()).filter(Boolean)}); };
  const cancelSchedule=async()=>{if(locked)return;if(!dirty||await confirmAction('Discard the unfinished schedule?')){setDraft(undefined);setInitial(undefined);setRecipients('');}};
  const change=(values:Partial<Schedule>)=>{if(draft&&!locked)setDraft({...draft,...values});};
  return <Box xcss={styles.form}><Stack space="space.150">
    <Heading as="h3" size="small">Scheduled reports</Heading>
    {Boolean(error)&&<Box role="alert"><SectionMessage appearance="error" title="Schedules unavailable" headingLevel="h3"><Text>{errorText(error)}</Text><Button onClick={()=>setRetry(value=>value+1)}>Retry schedules</Button></SectionMessage></Box>}
    {data&&<><Inline><Button isDisabled={locked} onClick={()=>edit()}>New schedule</Button></Inline>{data.schedules.map(schedule=><Inline key={schedule.id} spread="space-between" shouldWrap space="space.100"><Stack space="space.050"><Text weight="medium">{schedule.title}</Text><Text size="small">{schedule.frequency} · {schedule.send_time} Nairobi · {schedule.active?'Active':'Paused'}</Text><Text size="small">{schedule.branch||'All branches'} · {schedule.recipients.length} recipients</Text></Stack><Button isDisabled={locked} onClick={()=>edit(schedule)}>Edit</Button></Inline>)}</>}
    {!draft&&<TaskRecovery state={state}/>}

    {data&&!data.schedules.length&&<Text color="color.text.subtle">No scheduled reports yet.</Text>}{draft&&<TaskDialog title={draft.revision?'Edit report schedule':'New report schedule'} size="medium" hasStatus close={cancelSchedule}><DialogStatus><DraftStatus state={state.busy?'saving':state.error?'error':!navigator.onLine?'offline':'draft'}/></DialogStatus><Text size="small">Send time uses Nairobi time. The chosen frequency determines the reporting period.</Text><TaskRecovery state={state}/>{draft&&Boolean(state.error)&&<Button isDisabled={state.busy} onClick={async()=>{if(!await confirmAction('Load the saved schedule? The previous save may already have completed; your unsaved edits will be discarded.'))return;const control=new AbortController();void operation<{data:EmailSettings}>(group,'reports/email-settings/',control.signal,{action:'list'}).then(result=>{setData(result.data);const current=result.data.schedules.find(item=>item.id===draft.id);state.reset();setDraft(current);setInitial(current);setRecipients(current?.recipients.join(', ')||'');notify(current?'Saved schedule loaded.':'No saved schedule was found. Start a new schedule when ready.','information');}).catch(setError);}}>Load saved schedule</Button>}<Form onSubmit={submit}>{({formProps})=><Box as="form" {...formProps} id={scheduleFormId}><Stack space="space.150">
      <Grid xcss={styles.columns} gap="space.150">
        <DateInput id="schedule-title" label="Schedule name" value={draft.title} change={title=>change({title})}/>
        <Selection id="schedule-preset" label="Scheduled report" value={draft.preset} options={data?.preset_options||[]} change={preset=>change({preset})}/>
        <Selection id="schedule-frequency" label="Frequency" value={draft.frequency} options={['daily','weekly','monthly','quarterly','yearly'].map(value=>({value,label:value[0].toUpperCase()+value.slice(1)}))} change={frequency=>change({frequency})}/>
        <DateInput id="schedule-time" label="Send time (Nairobi)" type="time" value={draft.send_time} change={send_time=>change({send_time})}/>
        <Selection id="schedule-active" label="Delivery" value={draft.active?'active':'paused'} options={[{value:'active',label:'Active'},{value:'paused',label:'Paused'}]} change={value=>change({active:value==='active'})}/>
        <Selection id="schedule-branch" label="Branch" value={draft.branch} options={data?.branches_by_group[String(draft.group_configuration)]||[]} change={branch=>change({branch})}/>
      </Grid>
      <DateInput id="schedule-recipients" label="Recipient email addresses (comma separated)" value={recipients} change={value=>{if(!locked)setRecipients(value);}}/>
      <DialogFooter><Button isDisabled={locked} onClick={cancelSchedule}>Cancel</Button><ActionButton shouldFitContainer type="submit" form={scheduleFormId} isLoading={state.busy} isDisabled={state.uncertain}>Save schedule</ActionButton></DialogFooter>
    </Stack></Box>}</Form></TaskDialog>}
  </Stack></Box>;
}
