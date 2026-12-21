/* Read-only report charts. All drill-downs use the same server filters as XLSX. */
(function () {
  'use strict';
  let charts = [];
  const chosenTypes = {};
  const hidden = {};
  const drillChoices = {};
  function durationUnit(value) {
    if (value >= 24) return ['Days', 'd', 1/24];
    if (value >= 1) return ['Hours', 'h', 1];
    if (value >= 1/60) return ['Minutes', 'min', 60];
    return ['Seconds', 's', 3600];
  }
  function hours(value) {
    if (value == null) return '\u2014';
    const [, unit, scale] = durationUnit(value);
    return Number((value * scale).toFixed(1)) + unit;
  }
  const readableHours = value => value == null ? 'Unavailable' : hours(value);
  function period(label, grouping) {
    const start = new Date(`${label.length === 4 ? label + '-01-01' : label.length === 7 ? label + '-01' : label}T00:00:00Z`);
    const end = new Date(start);
    if (grouping === 'year') end.setUTCFullYear(end.getUTCFullYear() + 1);
    else if (grouping === 'month') end.setUTCMonth(end.getUTCMonth() + 1);
    else end.setUTCDate(end.getUTCDate() + (grouping === 'week' ? 7 : 1));
    end.setUTCDate(end.getUTCDate() - 1);
    return {date_from: start.toISOString().slice(0, 10), date_to: end.toISOString().slice(0, 10)};
  }
  function state(message) {
    document.querySelectorAll('[data-complaint-chart-slide]').forEach(slide => {
      slide.querySelector('canvas').hidden = !!message;
      const note = slide.querySelector('.chart-state'); note.textContent = message; note.hidden = !message;
      slide.querySelector('.chart-drill-controls')?.remove();
    });
  }
  function renderInsights(data,metric,pct,onSelect,options){
    const c=data.counts;
    function button(text,click){
      const node=document.createElement('button');
      node.type='button';node.textContent=text;node.onclick=click;return node;
    }
    function container(key,help,note){
      const slide=document.querySelector('[data-complaint-chart="'+key+'"]');
      const toggle=slide.querySelector('.chart-toggle');
      if(toggle){
        toggle.hidden=data.categories.length>8;
        toggle.querySelectorAll('button').forEach(b=>{
          const active=b.dataset.categoryChart===chosenTypes.category;
          b.classList.toggle('active',active);
          b.setAttribute('aria-pressed',String(active));
        });
      }
      slide.querySelector('.report-chart-body').hidden=true;
      slide.querySelector('.overview-content')?.remove();
      const box=document.createElement('div');box.className='overview-content';
      slide.append(box);
      window.MiniAppReportControls.setChartHelp(slide.querySelector('.chart-context'),help,note);
      return box;
    }
    for(const key of ['category','category_time','repeat']){
      const repeat=key==='repeat', timed=key==='category_time';
      const box=container(key,timed?'Median action time by complaint type. Late share uses assessed cases.':
        repeat?'Explicit repeat links only. Interval runs from prior closure to the next report.':'Share of all selected cases. Select a type for its complaints.',
        repeat?(c.repeat||0)+' repeats | '+pct(c.repeat,c.all)+' of cases | Median interval '+hours(data.times.interval?.[0]):
          timed?'Median | Cases | Late':'Count | Share');
      const rows=data.categories.filter(r=>timed?r.samples:repeat?r.repeat:true);
      const value=r=>timed?r.hours:repeat?r.repeat:r.all;
      rows.sort((a,b)=>value(b)-value(a));
      if(!rows.length)box.textContent=timed?'Timing unavailable for this period.':'No matching complaints.';
      if(key==='category' && chosenTypes.category==='pie' && rows.length && rows.length<=8){
        const body=box.parentNode.querySelector('.report-chart-body');
        body.hidden=false;
        const canvas=body.querySelector('canvas');
        canvas.hidden=false;body.querySelector('.chart-state').hidden=true;
        const pie=new Chart(canvas,{type:'pie',data:{labels:rows.map(r=>r.label),datasets:[{
          data:rows.map(value),backgroundColor:rows.map((_,i)=>'hsl('+i*137.508+' 60% 42%)'),borderWidth:0}]},
          options:{animation:false,maintainAspectRatio:false,plugins:{legend:{display:false}},
            onClick:(_e,hits)=>{if(hits.length){const r=rows[hits[0].index];onSelect({...metric('all'),category:r.label},r.label);}}}});
        charts.push(pie);
      }
      const expanded=drillChoices[key]?.expanded;
      for(const r of rows.slice(0,expanded?rows.length:8)){
        const stats=timed?[hours(r.hours),r.samples,pct(r.missed,r.eligible)]:[value(r),pct(value(r),c.all)];
        const b=button(r.label,()=>onSelect({...metric(timed?'action':repeat?'repeat':'all'),category:r.label},r.label));
        const strong=document.createElement('strong');strong.textContent=stats.join(' | ');b.append(strong);
        const bar=document.createElement('span');bar.style.width=(value(r)/(value(rows[0])||1)*100)+'%';b.append(bar);
        box.append(b);
      }
      if(rows.length>8)box.append(button(expanded?'Show fewer':'Show '+(rows.length-8)+' more',()=>{
        drillChoices[key]={expanded:!expanded};render(options.summary,options);options.onStateChange();
      }));
    }
    const box=container('branch','Sort by column. Select a value to see its cases. Verify counts actioned complaints awaiting JBL.','');
    if(options.hb)return;
    box.classList.add('branch-matrix');
    const sort=drillChoices.branch||{key:'overdue',direction:-1};
    const score=r=>sort.key==='rate'?(r.eligible?(r.met||0)/r.eligible:-1):r[sort.key]||0;
    const fields={label:'Branch',active:'Active',overdue:'Late',verification:'Verify',rate:'On time'};
    for(const [key,title] of Object.entries(fields)){
      const b=button(title+(sort.key===key?(sort.direction===1?' \u2191':' \u2193'):''),()=>{
        drillChoices.branch={key,direction:sort.key===key?-sort.direction:key==='label'?1:-1};
        render(options.summary,options);options.onStateChange();
      });
      box.append(b);
    }
    for(const row of [...data.branches].sort((a,b)=>sort.direction*(sort.key==='label'?a.label.localeCompare(b.label):score(a)-score(b)))){
      for(const [key,title] of Object.entries(fields)){
        const value=key==='rate'?pct(row.met,row.eligible):row[key]||0;
        const b=button(value,()=>onSelect({...metric(key==='label'?'all':key==='rate'?'eligible':key),branch:row.label},row.label+' | '+title));
        b.setAttribute('aria-label',row.label+' '+title+' '+value);
        if(key==='overdue'&&value)b.className='branch-late';
        box.append(b);
      }
    }
    if(!data.branches.length)box.textContent='No matching complaints.';
  }
  function render(summary, options) {
    const {categoryType = 'bar', onSelect, formatPeriod} = options;
    charts.forEach(chart => chart.destroy()); charts = [];
    if (!window.Chart) { state('Charts unavailable. Use the report table below.'); return; }
    const root = getComputedStyle(document.documentElement);
    const color = (token, fallback) => root.getPropertyValue(token).trim() || fallback;
    const text = color('--muted', '#667085'), grid = color('--line', '#e2e8f0');
    const green = '#168354', red = '#d14343', blue = '#2481cc';
    chosenTypes.category ||= categoryType;
    const data = summary.overview;
    if (!data) { state('Timing unavailable for this period.'); return; }
    const {counts:c,periods,points,basis,times} = data;
    const grouping = summary.time_granularity || 'month';
    const metric = metric_value => ({metric:'overview',metric_value,date_basis:basis});
    const pct = (n,d) => d ? Number(((n||0)*100/d).toFixed(1))+'%' : '\u2014';
    const receiver=options.hb?'JBL':'HB', verifier=options.hb?'HB':'JBL';
    const amber='#c2820a', purple='#9461c3';
    const positions=['waiting','acknowledged','returned','verification'];
    const bands=['within','soon','late3','late7','critical','unknown'];
    const buckets=(keys,labels)=>keys.map((key,i)=>({label:labels[i],key,count:c[key]||0}));
    const cohort=basis==='resolved'?'Closed':'Reported';
    const trend=(key,label,color)=>({key,label,color,values:periods.map(p=>p.values[key]?.[0]??null)});
    const response=[trend('response_time','First response',blue)];
    const clocks=[trend('action','Action',blue),trend('verification_time','Verification',purple),trend('total_time','Total',green)];
    if(times.historical_response_time)response.push(trend('historical_response_time','Historical estimate',amber));
    if(times.historical_total_time)clocks.push(trend('historical_total_time','Historical estimate',amber));
    const activity=[{label:'Reported',data:periods.map(p=>p.received),borderColor:blue},
      {label:'Closed',data:periods.map(p=>p.resolved),borderColor:green}];
    if(periods.some(p=>p.backlog!=null))activity.push({label:'Backlog',type:'line',data:periods.map(p=>p.backlog),borderColor:amber});
    const specifications = [
      {key:'position',horizontal:true,stacked:true,
        rows:buckets([...positions,'closed'],['Opened','Acknowledged','Returned','Actioned','Closed']),
        datasets:[{label:'Other active',borderColor:blue,data:[...positions.map(k=>(c[k]||0)-(c[k+'_overdue']||0)),null]},
          {label:'Overdue',borderColor:red,data:[...positions.map(k=>c[k+'_overdue']||0),null]},
          {label:'Closed',borderColor:green,data:[...positions.map(()=>null),c.closed||0]}],
        select:(row,j)=>metric(row.key==='closed'?'closed':row.key+(j?'_overdue':'_other')),
        note:(c.active||0)+' active \u00b7 '+(c.overdue||0)+' overdue',
        help:receiver+' handles opened, acknowledged and returned cases. '+verifier+' verifies actioned cases. Only active cases can be overdue. Other active includes unknown deadlines.'},
      {key:'age',horizontal:true,rows:buckets(bands.map(k=>'band_'+k),['Within target','Due in 24h','Late up to 3d','Late >3 to 7d','Late >7d','No deadline']),
        colors:[green,amber,red,'#a32438',purple,'#8190a1'],select:r=>metric(r.key),
        help:'Time remaining or overdue against the original deadline. Unknown deadlines are separate.'},
      {key:'activity',rows:periods,type:'line',datasets:activity,
        select:(row,j)=>({...period(row.label,grouping),...(j===2?metric('backlog'):{metric:j?'closures':'received'}),date_basis:j===1?'closures':'reported'}),
        note:activity.length===3?'By event date \u00b7 backlog at period end':'By event date \u00b7 backlog unavailable',
        help:'Distinct reports and closures per period. Backlog includes earlier cases and reopens when history is complete.'},
      {key:'resolution',type:'line',hours:true,series:clocks,rows:periods,
        note:cohort+' period \u00b7 median duration',
        help:'Action excludes verification. Verification and total use closed cases. Each return resumes the action clock.'},
      {key:'response',type:'line',hours:true,series:response,rows:periods,
        note:cohort+' period \u00b7 '+receiver+' responded to '+(times.response_time?.[1]||0)+' of '+(c.response_eligible||0)+' \u00b7 '+(c.unanswered||0)+' unrecorded',
        help:'Median wait for the receiving team to comment or take action. Missing responses are excluded. Historical estimates are separate.'},
      {key:'target',rows:buckets(['met','missed'],['On time','Late']),colors:[green,red],select:r=>metric(r.key),
        note:pct(c.met,c.eligible)+' on time \u00b7 '+(c.eligible||0)+' assessed \u00b7 '+(c.overdue||0)+' active overdue',
        help:'Actioned and closed cases with a captured target. Returned cases count again after action. Overall overdue includes verification.'},
      {key:'reopened',rows:buckets(['accepted','rejected'],['Accepted','Returned']),colors:[green,red],select:r=>metric(r.key),
        note:pct(c.accepted,(c.accepted||0)+(c.rejected||0))+' first pass \u00b7 '+(c.return_events||0)+' returns \u00b7 '+(c.multiple||0)+' multiple',
        help:'First verification decision per complaint. The event total includes subsequent returns.'},
    ];
    renderInsights(data,metric,pct,onSelect,{...options,summary});
    for (const spec of specifications) {
      const slide=document.querySelector('[data-complaint-chart="'+spec.key+'"]');
      const canvas=slide.querySelector('canvas'), status=slide.querySelector('.chart-state');
      const dots=spec.key==='resolution' && drillChoices.resolution?.dots;
      slide.querySelector('.dot-metric')?.remove();
      if(dots){
        const selector=document.createElement('select');
        selector.className='dot-metric';
        selector.setAttribute('aria-label','Duration per complaint');
        for(const s of clocks)if(times[s.key])selector.add(new Option(s.label,s.key));
        if(times[drillChoices.resolution.clock])selector.value=drillChoices.resolution.clock;
        selector.onchange=()=>{
          drillChoices.resolution.clock=selector.value;
          render(summary,options);options.onStateChange?.();
        };
        if(selector.length>1)slide.querySelector('.report-chart-body').before(selector);
        spec.rows=points.filter(p=>p.metric===selector.value).map(p=>({...p,label:p.date,displayLabel:[p.reference,p.date.split('-').reverse().join('/'),
          clocks.find(s=>s.key===p.metric).label,p.metric==='action'&&p.target?'Target '+hours(p.target):''].filter(Boolean).join(' / ')}));
        spec.note=selector.value==='action'?'Green on time, red late, blue unknown target.':cohort+' date | '+selector.selectedOptions[0]?.textContent;
      }
      const temporal=spec.type==='line';
      const types=temporal?['bar','line']:spec.horizontal?['bar']:['doughnut','bar'];
      spec.type=types.includes(chosenTypes[spec.key])?chosenTypes[spec.key]:
        temporal&&spec.key!=='activity'&&periods.length>1?'line':types[0];
      if(dots)spec.type='line';
      const pie=spec.type==='doughnut';
      const head = slide.querySelector('.report-chart-head');
      if (spec.key === 'resolution') {
        let toggle = head.querySelector('.case-dots');
        if (!toggle) {
          toggle = document.createElement('button');
          toggle.type = 'button'; toggle.className = 'case-dots secondary';
          head.append(toggle);
        }
        toggle.textContent = dots ? 'Median' : 'All cases';
        toggle.onclick = () => {
          drillChoices.resolution = {...drillChoices.resolution,dots:!dots};
          render(summary, options); options.onStateChange?.();
        };
      }
      let menu = head.querySelector('.miniapp-chart-options');
      if (!menu) {
        menu = document.createElement('details'); menu.className = 'miniapp-chart-options';
        const toggle = document.createElement('summary'); toggle.innerHTML = window.MiniAppReportControls.chartOptionsIcon; toggle.setAttribute('aria-label', 'Chart options');
        menu.appendChild(toggle); head.appendChild(menu);
        head.querySelector('.chart-toggle')?.remove();
        const grouping = head.querySelector('.chart-granularity'); if (grouping) menu.appendChild(grouping);
      }
      menu.hidden = !!dots || (types.length===1 && !temporal);
      menu.querySelector('.miniapp-chart-types')?.remove();
      const typeGroup = document.createElement('div'); typeGroup.className = 'miniapp-chart-types';
      types.forEach(type => {
        const choice = document.createElement('button'); choice.type = 'button';
        const label = type[0].toUpperCase() + type.slice(1) + ' chart';
        choice.innerHTML = window.MiniAppReportControls.chartTypeIcon(type);
        choice.setAttribute('aria-label', label); choice.title = label;
        choice.setAttribute('aria-pressed', String(type === spec.type));
        choice.addEventListener('click', () => { chosenTypes[spec.key] = type; menu.open = false; render(summary, options); options.onStateChange?.(); });
        typeGroup.appendChild(choice);
      });
      menu.appendChild(typeGroup);
      window.MiniAppReportControls.prepareChartMenu(menu);
      window.MiniAppReportControls.setChartHelp(slide.querySelector('.chart-context'),
        `${spec.help || (spec.key === 'age' ? 'Current age of open Complaint(s), grouped by reporting date.' : 'Closed Complaint(s) compared with their recorded resolution target.')}${dots ? '' : ' Select to filter cases.'}`, spec.note || '');
      canvas.setAttribute('role','img'); canvas.setAttribute('aria-label',slide.querySelector('h3').textContent);
      slide.querySelector('.chart-drill-controls')?.remove();
      const rows=spec.rows, timeChart=temporal;
      const values=spec.series&&!dots?spec.series.flatMap(s=>s.values):rows.map(r=>r.hours);
      const hasData=spec.hours?values.some(v=>v!=null):spec.datasets?spec.datasets.some(d=>d.data.some(Boolean)):rows.some(r=>r.count);
      canvas.hidden=!hasData; status.hidden=hasData;
      status.textContent=spec.hours?'Timing unavailable for this period.':'No matching complaints.';
      if(!hasData)continue;
      const [axis,,scale]=durationUnit(values.reduce((m,v)=>Math.max(m,v||0),0));
      if(spec.series&&!dots){
        spec.datasets=spec.series.map(s=>({label:s.label,borderColor:s.color,
          data:s.values.map(v=>v==null?null:v*scale)}));
        spec.select=(r,j)=>{
          const key=spec.series[j].key;
          return {...metric(key.replace('historical_','')),...period(r.label,grouping),
            timing_origin:key.startsWith('historical_')?'historical':'native'};
        };
      }
      const pointColor=r=>r.metric==='action'&&r.met!=null?r.met?green:red:clocks.find(s=>s.key===r.metric).color;
      const datasets=spec.datasets||[{label:spec.hours?axis:'Complaints',
        data:rows.map(r=>dots?{x:Date.parse(r.date)/86400000,y:r.hours*scale}:r.count),
        backgroundColor:spec.colors||blue,borderWidth:0}];
      datasets.forEach(d=>{
        d.borderWidth=d.type==='line'||spec.type==='line'?2:0;
        d.backgroundColor ||= d.borderColor;
        d.pointBackgroundColor ||= d.borderColor;
      });
      if(dots){
        const frequencies=new Map();
        for(const r of rows){
          const key=r.date+'|'+r.hours;
          frequencies.set(key,(frequencies.get(key)||0)+1);
        }
        for(const r of rows){
          const total=frequencies.get(r.date+'|'+r.hours);
          if(total>1)r.displayLabel+=' | '+total+' overlapping';
        }
        Object.assign(datasets[0],{showLine:false,pointHitRadius:6,
          pointRadius:rows.map(r=>frequencies.get(r.date+'|'+r.hours)>1?7:4),
          pointBackgroundColor:rows.map(pointColor)});
      }
      const choices=document.createElement('div'); choices.className='chart-drill-controls';
      const select=document.createElement('select'); select.setAttribute('aria-label','Select '+slide.querySelector('h3').textContent+' cases');
      select.add(new Option('Choose cases...',''));
      const describe=(i,j)=>{
        const row=rows[i], series=spec.series?.[j];
        if(dots)return row.displayLabel+' / '+hours(row.hours);
        if(series){
          const pair=row.values[series.key];
          return pair?hours(pair[0])+' | '+pair[1]+' cases':'';
        }
        return datasets[j].data[i]+' complaints';
      };
      const label=r=>r.displayLabel||(timeChart?formatPeriod(r.label,grouping):r.label);
      datasets.forEach((d,j)=>rows.forEach((r,i)=>{
        if(d.data[i]==null)return;
        select.add(new Option((datasets.length>1&&d.label!==label(r)?d.label+' | ':'')+(dots?'':label(r)+' | ')+describe(i,j),j+'-'+i));
      }));
      const applySelection=(j,i)=>{
        if(dots)return options.onCase(rows[i].id);
        onSelect(spec.select(rows[i],j),(datasets.length>1&&datasets[j].label!==label(rows[i])?datasets[j].label:head.querySelector('h3').textContent)+' | '+label(rows[i]));
      };
      select.onchange=()=>{if(select.value)applySelection(...select.value.split('-').map(Number));};
      choices.append(select); slide.appendChild(choices);
      const chartOptions = window.MiniAppReportControls.applyChartMeasurement({responsive:true,maintainAspectRatio:false,animation:false,indexAxis:spec.horizontal?'y':'x',
        onClick:(event,elements,chart)=>{
          const hit = chart.getElementsAtEventForMode(event, 'nearest', {intersect:true}, false)[0] || elements[0];
          if (!hit) return;
          applySelection(hit.datasetIndex,hit.index);
        },
        plugins:{legend:{display:!!spec.datasets || pie,position:'bottom',labels:{color:text,boxWidth:10}},
          tooltip:{callbacks:{title:items=>items.length?label(rows[items[0].dataIndex]):''}}},
        scales:pie?{}:{x:{beginAtZero:true,ticks:{color:text,maxRotation:0,autoSkip:true,maxTicksLimit:innerWidth<480?4:8},grid:{color:grid}},y:{beginAtZero:true,ticks:{color:text,precision:spec.hours?undefined:0},grid:{color:grid}}},
      }, {unit:spec.hours?'hours':'complaints', label:spec.hours?axis:'Complaint(s)', horizontal:spec.horizontal, color:text});
      if (spec.stacked)chartOptions.scales.x.stacked=chartOptions.scales.y.stacked=true;
      if (spec.horizontal) {
        chartOptions.scales.y.ticks.autoSkip=false;
        chartOptions.scales.x.ticks.precision=0;
      }
      if (dots) {
        const days=[...new Set(datasets[0].data.map(p=>p.x))].sort((a,b)=>a-b);
        const single=days.length===1;
        chartOptions.scales.x={type:'linear',min:days[0]-(single?1:0),max:days.at(-1)+(single?1:0),
          grid:{color:grid},afterBuildTicks:axis=>{
            const ticks=days.length<=3?days:[days[0],days.at(-1)];
            axis.ticks=ticks.map(value=>({value}));
          },ticks:{color:text,autoSkip:false,maxRotation:0,
            callback:v=>new Date(v*86400000).toISOString().slice(0,10).split('-').reverse().join('/')}};
      }
      chartOptions.plugins.tooltip.callbacks.label=ctx=>ctx.dataset.label+' | '+describe(ctx.dataIndex,ctx.datasetIndex||0);
      chartOptions.plugins.legend.onClick = (_event,item,legend) => {
        const chart=legend.chart;
        if(pie)chart.toggleDataVisibility(item.index);else chart.setDatasetVisibility(item.datasetIndex,!chart.isDatasetVisible(item.datasetIndex));
        chart.update();
        hidden[spec.key]={series:datasets.filter((_d,i)=>!chart.isDatasetVisible(i)).map(d=>d.label),
          buckets:pie?rows.filter((_r,i)=>!chart.getDataVisibility(i)).map(r=>r.displayLabel||r.label):hidden[spec.key]?.buckets||[]};
        options.onStateChange?.();
      };
      const chart=new window.Chart(canvas,{
        type:spec.type,data:{labels:rows.map(label),datasets},
        options:chartOptions,
      });
      datasets.forEach((d,i)=>{if(hidden[spec.key]?.series?.includes(d.label))chart.setDatasetVisibility(i,false);});
      if(pie)rows.forEach((r,i)=>{if(hidden[spec.key]?.buckets?.includes(r.displayLabel||r.label))chart.toggleDataVisibility(i);});
      chart.update('none');charts.push(chart);
    }
  }
  window.ComplaintReportCharts = {render,state,hours,readableHours,
    categoryType:type=>{chosenTypes.category=type;},
    snapshot:()=>({chosenTypes,hidden,drillChoices}),restore:value=>{Object.assign(chosenTypes,value?.chosenTypes);Object.assign(hidden,value?.hidden);Object.assign(drillChoices,value?.drillChoices);},
    resize:()=>charts.forEach(chart=>chart.resize())};
})();
