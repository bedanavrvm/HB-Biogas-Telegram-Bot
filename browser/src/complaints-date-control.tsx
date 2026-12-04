import React, {useEffect, useState} from 'react';
import {IconButton} from '@atlaskit/button/new';
import CalendarIcon from '@atlaskit/icon/core/calendar';
import PreviousIcon from '@atlaskit/icon/core/chevron-left';
import NextIcon from '@atlaskit/icon/core/chevron-right';
import {Label} from '@atlaskit/form';
import Textfield from '@atlaskit/textfield';
import {Box} from '@atlaskit/primitives/compiled/box';
import {Grid} from '@atlaskit/primitives/compiled/grid';
import {Inline} from '@atlaskit/primitives/compiled/inline';
import {Text} from '@atlaskit/primitives/compiled/text';
import {Pressable} from '@atlaskit/primitives/compiled/pressable';
import {token} from '@atlaskit/tokens';
import {cssMap, cx} from '@atlaskit/css';
import {AdaptiveSelect, TaskDialog, displayDate} from './complaints-ui';
const styles=cssMap({calendar:{gridTemplateColumns:'repeat(7, minmax(2ch, 1fr))',overflowX:'auto'},field:{minWidth:0,flexGrow:1},day:{textAlign:'center'},dayControl:{minWidth:0,minHeight:'2rem',padding:0,textAlign:'center',font:token('font.body'),border:`${token('border.width')} solid ${token('color.border')}`,borderRadius:token('radius.small'),backgroundColor:token('elevation.surface'),color:token('color.text'),'&:hover':{backgroundColor:token('color.background.neutral.hovered')}},selectedDay:{backgroundColor:token('color.background.selected'),color:token('color.text.selected'),borderColor:token('color.border.selected')}});
const months=Array.from({length:12},(_,index)=>({value:String(index),label:new Intl.DateTimeFormat('en-GB',{month:'long',timeZone:'UTC'}).format(new Date(Date.UTC(2026,index,1)))}));
function parse(value:string) {
  const human=/^(\d{2})\/(\d{2})\/(\d{4})$/.exec(value);
  const iso=human?`${human[3]}-${human[2]}-${human[1]}`:/^\d{4}-\d{2}-\d{2}$/.test(value)?value:'';
  const match=/^(\d{1,2}) ([A-Za-z]{3}) (\d{4})$/.exec(value.trim());
  const month=match?months.findIndex(item=>item.label.slice(0,3).toLowerCase()===match[2].toLowerCase()):-1;
  const result=iso||(match&&month>=0?`${match[3]}-${String(month+1).padStart(2,'0')}-${match[1].padStart(2,'0')}`:'');
  const date=new Date(result+'T12:00:00Z');
  return result&&Number(result.slice(0,4))>=1900&&Number(result.slice(0,4))<=9998&&!Number.isNaN(date.valueOf())&&date.toISOString().slice(0,10)===result?result:'';
}
/** Product calendar and text entry; no native date-picker UI. */
export function DateControl({id,label,value,change,validity}:{id:string;label:string;value:string;change:(value:string)=>void;validity?:(valid:boolean)=>void}) {
  const [text,setText]=useState(value?displayDate(value):''),[error,setError]=useState(''),[open,setOpen]=useState(false);
  const initial=(value||new Intl.DateTimeFormat('en-CA',{timeZone:'Africa/Nairobi',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())).split('-').map(Number);
  const [year,setYear]=useState(initial[0]),[yearText,setYearText]=useState(String(initial[0])),[month,setMonth]=useState(initial[1]-1);
  useEffect(()=>{setText(value?displayDate(value):'');setError('');if(value){setYear(Number(value.slice(0,4)));setYearText(value.slice(0,4));setMonth(Number(value.slice(5,7))-1);}},[value]);
  const accept=(day:number)=>{const next=`${year}-${String(month+1).padStart(2,'0')}-${String(day).padStart(2,'0')}`;change(next);validity?.(true);setOpen(false);};
  const move=(delta:number)=>{const date=new Date(Date.UTC(year,month+delta,1));if(date.getUTCFullYear()>=1900&&date.getUTCFullYear()<=9998){setYear(date.getUTCFullYear());setYearText(String(date.getUTCFullYear()));setMonth(date.getUTCMonth());}};
  const validYear=/^\d{4}$/.test(yearText)&&Number(yearText)>=1900&&Number(yearText)<=9998;
  const first=(new Date(Date.UTC(year,month,1)).getUTCDay()+6)%7,days=new Date(Date.UTC(year,month+1,0)).getUTCDate();
  return <Box><Label htmlFor={id}>{label}</Label><Inline alignBlock="center" space="space.050"><Box xcss={styles.field}><Textfield id={id} placeholder="dd/mm/yyyy" value={text} isInvalid={Boolean(error)} aria-invalid={Boolean(error)} aria-describedby={id+'-format'+(error?' '+id+'-error':'')} onChange={event=>{setText(event.currentTarget.value);validity?.(Boolean(parse(event.currentTarget.value)));}} onBlur={()=>{const next=parse(text);validity?.(Boolean(next));if(next){change(next);setText(displayDate(next));setError('');}else setError('Use dd/mm/yyyy, for example 23/11/2026.');}}/></Box><IconButton label={`Choose ${label.toLowerCase()}`} icon={CalendarIcon} onClick={()=>{setYearText(String(year));setOpen(true);}}/></Inline><Text id={id+'-format'} size="small" color="color.text.subtle">dd/mm/yyyy</Text>{error&&<Text id={id+'-error'} size="small" color="color.text.danger">{error}</Text>}
    {open&&<TaskDialog title={`Choose ${label.toLowerCase()}`} compact close={()=>setOpen(false)}><Inline spread="space-between" alignBlock="center"><IconButton label="Previous month" icon={PreviousIcon} onClick={()=>move(-1)}/><Text weight="semibold">{months[month].label} {year}</Text><IconButton label="Next month" icon={NextIcon} onClick={()=>move(1)}/></Inline><Grid xcss={styles.calendar} gap="space.050">{['M','T','W','T','F','S','S'].map((name,index)=><Box key={index} xcss={styles.day}><Text size="small" color="color.text.subtle">{name}</Text></Box>)}{Array.from({length:first},(_,index)=><Box key={'blank'+index}/>)}{Array.from({length:days},(_,index)=><Pressable key={index} isDisabled={!validYear} xcss={cx(styles.dayControl,value===`${year}-${String(month+1).padStart(2,'0')}-${String(index+1).padStart(2,'0')}`&&styles.selectedDay)} aria-pressed={value===`${year}-${String(month+1).padStart(2,'0')}-${String(index+1).padStart(2,'0')}`} aria-label={`${index+1} ${months[month].label} ${year}`} onClick={()=>accept(index+1)}>{index+1}</Pressable>)}</Grid><Inline space="space.100"><Box xcss={styles.field}><Label htmlFor={id+'-month'}>Month</Label><AdaptiveSelect inputId={id+'-month'} options={months} value={months[month]} onChange={item=>{if(item)setMonth(Number(item.value));}}/></Box><Box xcss={styles.field}><Label htmlFor={id+'-year'}>Year</Label><Textfield id={id+'-year'} type="number" min={1900} max={9998} value={yearText} isInvalid={!validYear} aria-invalid={!validYear} onChange={event=>{const next=event.currentTarget.value;setYearText(next);if(/^\d{4}$/.test(next)&&Number(next)>=1900&&Number(next)<=9998)setYear(Number(next));}}/></Box></Inline>{!validYear&&<Text color="color.text.danger">Enter a year from 1900 to 9998.</Text>}</TaskDialog>}
  </Box>;
}
