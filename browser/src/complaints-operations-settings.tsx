import {SheetRecovery} from './complaints-publication';
import {TableLayoutSettings} from './table-layout-settings';
import React, { useEffect, useRef, useState } from 'react';
import Button from '@atlaskit/button/default/button';
import Form, { Label } from '@atlaskit/form';
import Heading from '@atlaskit/heading';
import { Box } from '@atlaskit/primitives/compiled/box';
import { Inline } from '@atlaskit/primitives/compiled/inline';
import { Stack } from '@atlaskit/primitives/compiled/stack';
import { Text } from '@atlaskit/primitives/compiled/text';
import { cssMap } from '@atlaskit/css';
import SectionMessage from '@atlaskit/section-message';
import { ActionButton } from './complaints-ui';
import { operation, OperationError } from './complaints-operations-transport';
import { EmailSchedules } from './complaints-operations-reports';
import { notify } from './browser-interactions';
import { useRetainedValue, type RecoverySlot } from './workspace-recovery';
import { TaskRecovery, useWorkspaceTask } from './workspace-task';
const styles = cssMap({ form: { width: '100%', maxWidth: '32rem' } });
type Preferences = { default_screen: string; default_filters: Record<string, string>; compact_cards: boolean; alert_mode: string };
export function WorkspaceSettings({ group, branches, reports, legacyImport, slot, markDirty }: { group: string; branches: string[]; reports: boolean; legacyImport?: boolean; slot: RecoverySlot; markDirty: (dirty: boolean, pending?: boolean) => void }) {
  const [retry, setRetry] = useState(0), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const [preferences, setPreferences] = useRetainedValue<Preferences | undefined>(slot, 'preferences', undefined);
  const [saved, setSaved] = useRetainedValue<Preferences | undefined>(slot, 'savedPreferences', undefined);
  const scheduleState = useRef({dirty:false,pending:false});
  const state = useWorkspaceTask<Preferences>(group, slot, 'preferencesSave', value=>{setPreferences(value);setSaved(value);setNotice('Preferences saved.');});
  const busy=state.busy||state.uncertain;
  const preferenceDirty=Boolean(preferences && JSON.stringify(preferences)!==JSON.stringify(saved));
  const updateDirty=()=>markDirty(preferenceDirty||scheduleState.current.dirty,state.busy||state.uncertain||scheduleState.current.pending);
  useEffect(updateDirty,[preferenceDirty,state.busy,state.uncertain]);
  useEffect(()=>{if(notice){notify(notice);setNotice('');}},[notice]);
  useEffect(()=>{if(error)notify(error,'error');},[error]);
  useEffect(() => { let active = true; const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 20000);
    setError(''); void operation<Preferences>(group, 'preferences/', controller.signal).then(value => { if (active && !slot.read().preferences) {setPreferences(value);setSaved(value);} }).catch(() => { if (active) setError('Preferences could not be loaded. Try again.'); }).finally(() => clearTimeout(timer));
    return () => { active = false; controller.abort(); clearTimeout(timer); };
  }, [group, retry]);
  const save = () => { if (preferences && !busy) return state.save('preferences/', {preferences: {
    default_screen:preferences.default_screen, default_filters:preferences.default_filters,
    compact_cards:preferences.compact_cards, alert_mode:preferences.alert_mode,
  }, expected: saved}); };
  return <div className="cmp-settings-page"><Heading as="h1" size="large">Complaint Settings</Heading><nav className="cmp-settings-nav" aria-label="Settings categories"><a href="#settings-preferences">Personal Preferences</a><a href="#settings-table-layouts">Table Layouts</a><a href="#settings-recovery">Recovery</a>{reports&&<a href="#settings-report-delivery">Report Delivery</a>}{legacyImport&&<a href="#settings-legacy">Legacy Import</a>}</nav><div className="cmp-settings-sections"><section id="settings-preferences"><Box xcss={styles.form}><Stack space="space.200"><Heading as="h2" size="medium">Your preferences</Heading><Text color="color.text.subtle">Saved to your account for this app.</Text>
    {error && <Box role="alert"><SectionMessage appearance="error" title="Preferences unavailable" headingLevel="h3"><Text>{error}</Text><Button onClick={() => setRetry(value => value + 1)}>Retry settings</Button></SectionMessage></Box>}
    {notice && <Box role="status"><SectionMessage appearance="success"><Text>{notice}</Text></SectionMessage></Box>}
    {!preferences && !error && <Text>Loading preferences…</Text>}

    <TaskRecovery state={state}/>
    {state.error instanceof OperationError&&state.error.status===409&&<Button onClick={()=>{void operation<Preferences>(group,'preferences/',new AbortController().signal).then(value=>{setSaved(value);state.reset();notify('Saved preferences reloaded. Your edits are retained; review them before saving.','information');}).catch(()=>setError('Saved preferences could not be loaded. Try again.'));}}>Reload saved preferences</Button>}
    {preferences && <Form onSubmit={save}>{({formProps}) => <Box as="form" {...formProps}><Stack space="space.250"><Box><Label htmlFor="default-status">Default status</Label><select id="default-status" className="cmp-settings-select" disabled={busy} value={preferences.default_filters.status||'pending'} onChange={event=>setPreferences({...preferences,default_filters:{...preferences.default_filters,status:event.currentTarget.value}})}><option value="pending">Open + Reopened</option><option value="resolved">Closed</option><option value="all">All Complaints</option></select></Box>
    <Box><Label htmlFor="default-branch">Default branch</Label><select id="default-branch" className="cmp-settings-select" disabled={busy} value={preferences.default_filters.branch||''} onChange={event=>setPreferences({...preferences,default_filters:{...preferences.default_filters,branch:event.currentTarget.value}})}><option value="">All Branches</option>{Array.from(new Set([...branches,preferences.default_filters.branch||''])).filter(Boolean).map(branch=><option key={branch} value={branch}>{branch}</option>)}</select></Box><Text size="small" color="color.text.subtle">Defaults apply when you open Complaints. Links keep their selected status.</Text><Inline><ActionButton type="submit" isDisabled={state.uncertain} isLoading={state.busy}>Save preferences</ActionButton></Inline></Stack></Box>}</Form>}
  </Stack></Box></section><section id="settings-table-layouts"><TableLayoutSettings key={group} group={group}/></section><section id="settings-recovery"><Heading as="h2" size="medium">Recovery</Heading><SheetRecovery group={group}/></section>{reports&&<section id="settings-report-delivery"><EmailSchedules group={group} slot={slot} markDirty={(dirty,pending=false)=>{scheduleState.current={dirty,pending};updateDirty();}}/></section>}{legacyImport&&<section id="settings-legacy"><Heading as="h2" size="medium">Legacy Import</Heading><a href={'/staff/app/complaints/legacy-import/?group='+encodeURIComponent(group)}>Open Legacy Import</a></section>}</div></div>;
}
