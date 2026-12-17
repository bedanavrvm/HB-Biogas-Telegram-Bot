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
  function render(summary, options) {
    const {categoryType = 'bar', onSelect, formatPeriod} = options;
    charts.forEach(chart => chart.destroy()); charts = [];
    if (!window.Chart) { state('Charts unavailable. Use the report table below.'); return; }
    const root = getComputedStyle(document.documentElement);
    const color = (token, fallback) => root.getPropertyValue(token).trim() || fallback;
    const text = color('--muted', '#667085'), grid = color('--line', '#e2e8f0');
    const green = '#168354', red = '#d14343', blue = '#2481cc';
    const activity = summary.activity || [], timing = summary.timing || {};
    const grouping = summary.time_granularity || 'month';
    const specifications = [
      {key:'activity', rows:activity, type:'line', datasets:[
        {label:'Reported',data:activity.map(row=>row.received),borderColor:blue},
        {label:'Closed',data:activity.map(row=>row.resolved),borderColor:green}],
        select:(row, dataset)=>({...period(row.label, grouping),date_basis:dataset ? 'closures':'reported',metric:dataset ? 'closures':'received'}),
        help:'Compare complaints reported and closed in each period. Closed complaints may have been reported earlier. Each complaint counts once per period.'},
      {key:'age',rows:summary.open_age || [],horizontal:true,
        select:row=>({date_basis:'reported',metric:'open_age',metric_value:row.key}),help:'How long unresolved complaints have been open, from their original reporting date. Includes reopened complaints reported in the selected dates.',note:timing.age_unavailable ? `${timing.age_unavailable} Complaint(s) without timing` : ''},
      {key:'resolution',rows:summary.resolution_trend || [],type:'line',hours:true,
        select:row=>({...period(row.label,grouping),date_basis:'resolved',metric:'resolution'}),help:'Typical time from reporting to final resolution. Uses the median of complaints currently closed, grouped by resolution date.',note:timing.resolution_excluded ? `${timing.resolution_excluded} Complaint(s) without timing` : ''},
      {key:'target',rows:[{label:'On time',count:timing.on_time || 0},{label:'Late',count:timing.late || 0}],colors:[green,red,blue,'#d69118'],
        select:row=>({date_basis:'resolved',metric:row.label==='On time'?'on_time':'late'}),help:'Complaints closed within their recorded time target versus those closed late. Uses resolution dates; complaints without a target are excluded.',note:timing.target_unavailable ? `${timing.target_unavailable} Complaint(s) without a target` : ''},
      {key:'category',rows:summary.by_category || [],horizontal:categoryType!=='pie',type:categoryType,
        select:row=>({category:row.label,date_basis:'reported'}),help:'Complaint(s) reported in the selected dates, grouped by type.'},
      {key:'category_time',rows:summary.resolution_by_category || [],hours:true,horizontal:true,
        select:row=>({category:row.label,date_basis:'resolved',metric:'resolution'}),help:'Compare typical resolution time across complaint types. Uses the median for complaints currently closed in the selected resolution dates.'},
      {key:'response',rows:summary.response_trend || [],hours:true,type:'line',
        select:row=>({...period(row.label,grouping),date_basis:'response',metric:'first_response'}),help:'Typical wait from reporting to the first recorded receiving-team comment or resolution. Grouped by that first response date; complaints with no recorded response are excluded.',note:timing.response_unavailable ? `${timing.response_unavailable} Complaint(s) without a recorded response` : ''},
      {key:'reopened',rows:summary.returns || [],type:'line',
        select:row=>({...period(row.label,grouping),date_basis:'returned',metric:'returned'}),help:'Distinct complaints returned for action in each period.'},
    ];
    for (const spec of specifications) {
      const h=summary.historical;
      const key={resolution:'resolution_trend',response:'response_trend',category_time:'resolution_by_category'}[spec.key];
      if(h&&(key||spec.key==='target')){
        const oldSelect=spec.select;spec.select=row=>({...oldSelect(row),timing_origin:row.historical?'historical':'native'});
        const historicalRows=key?h[key]:[{label:'On time',count:h.timing.on_time},{label:'Late',count:h.timing.late}];
        spec.rows=[...spec.rows.map(row=>({...row,displayLabel:row.label+' · App workflow'})),...historicalRows.map(row=>({...row,historical:true,displayLabel:row.label+' · Historical estimate'}))];
        spec.note=(spec.note||'')+' Historical estimate; timing may be incomplete. On-time estimates use the current target.';
      }
      const slide = document.querySelector(`[data-complaint-chart="${spec.key}"]`);
      if (!slide) continue;
      const canvas = slide.querySelector('canvas'), status = slide.querySelector('.chart-state');
      const dots = spec.key === 'resolution' && drillChoices.resolution?.dots;
      if (dots) {
        spec.rows = [...(summary.resolution_points || []),
          ...(h?.resolution_points || []).map(row=>({...row,historical:true}))]
          .sort((a,b)=>a.date.localeCompare(b.date))
          .map(row=>({...row,label:row.date,displayLabel:[row.reference, row.date.split('-').reverse().join('/'),
            row.historical ? 'Historical estimate' : 'App', row.target ? 'Target ' + hours(row.target) : 'No target'].join(' / ')}));
        spec.help = 'Each dot represents a closed complaint. Select a dot to open it.';
      }
      const temporal = spec.type === 'line';
      const presentation = window.MiniAppReportControls.chartPresentation({ id: spec.key, temporal,
        composition: spec.key === 'target', count: spec.rows.length });
      const types = spec.key === 'category' && spec.rows.length <= 8 ? ['bar', 'doughnut', 'pie'] : presentation.allowedTypes;
      const requested = chosenTypes[spec.key] || (spec.key === 'category' ? categoryType : presentation.defaultType);
      if (['bar','line','doughnut','pie','stacked_bar'].includes(chosenTypes[spec.key]) && !types.includes(chosenTypes[spec.key])) types.push(chosenTypes[spec.key]);
      spec.type = types.includes(requested) ? requested : presentation.defaultType;
      if (dots) spec.type = 'line';
      const pie = ['pie', 'doughnut'].includes(spec.type);
      spec.horizontal = !pie && (spec.horizontal || spec.key === 'category');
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
          drillChoices.resolution = {dots:!dots};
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
      menu.hidden = !!dots;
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
      const hasData = spec.rows.some(row => spec.hours ? row.hours != null : (row.count || row.received || row.resolved));
      canvas.hidden = !hasData; status.hidden = hasData;
      status.textContent = spec.hours ? 'Timing unavailable for this period.' : 'No matching complaints.';
      if (!hasData) continue;
      const rows = spec.horizontal ? spec.rows.slice(0,10) : spec.rows;
      const timeChart = temporal;
      const [axis, , scale] = durationUnit(rows.reduce((max,r)=>Math.max(max,r.hours || 0),0));
      const dates = dots ? [...new Set(rows.map(r=>r.date.split('-').reverse().join('/')))] : [];
      const dateIndex = new Map(dates.map((day,i)=>[day,i]));
      const datasets = spec.datasets || [{label:spec.hours?axis:'Complaint(s)',data:rows.map(row=>dots
        ? {x:dateIndex.get(row.date.split('-').reverse().join('/')), y:row.hours*scale}
        : spec.hours && row.hours!=null ? row.hours*scale : spec.hours ? null : row.count),
        backgroundColor:spec.colors || rows.map((_row,i)=>`hsl(${(i*137.508)%360} 60% 42%)`),borderColor:spec.type==='line'?blue:(spec.colors || rows.map((_row,i)=>`hsl(${(i*137.508)%360} 60% 42%)`)),borderWidth:spec.type==='line'?2:0,pointBackgroundColor:blue,pointRadius:2,tension:.2}];
      datasets.forEach(dataset => {
        dataset.borderWidth = spec.type === 'line' ? 2 : 0;
        if (!dataset.backgroundColor) dataset.backgroundColor = dataset.borderColor;
        if (!dataset.pointBackgroundColor) dataset.pointBackgroundColor = dataset.borderColor;
      });
      if (dots) Object.assign(datasets[0], {showLine:false,pointRadius:4,pointHitRadius:6,
        pointBackgroundColor:rows.map(row=>row.historical?'#d69118':blue)});
      const choices = document.createElement('div'); choices.className='chart-drill-controls';
      const select = document.createElement('select'); select.setAttribute('aria-label',`Select ${slide.querySelector('h3').textContent} cases`);
      const placeholder=document.createElement('option'); placeholder.textContent='Choose cases…'; placeholder.value=''; select.appendChild(placeholder);
      spec.rows.forEach((row,index)=>{
        const option=document.createElement('option'); option.value=String(index);
        option.textContent=`${timeChart ? row.displayLabel || formatPeriod(row.label,grouping) : row.displayLabel || row.label}${row.hours != null ? ` · ${readableHours(row.hours)} · ${row.count} Complaint(s)` : ''}`;
        if (dots) option.textContent = row.displayLabel + ' / ' + hours(row.hours);
        option.title = option.textContent;
        select.appendChild(option);
      });
      const applySelection = () => {
        if (select.value === '') return;
        if (dots) return options.onCase(rows[Number(select.value)].id);
        const series = choices.querySelector('[aria-label="Activity type"]');
        onSelect(spec.select(spec.rows[Number(select.value)],Number(series?.value || 0)),`${series?.selectedOptions[0].textContent || slide.querySelector('h3').textContent} · ${select.selectedOptions[0].textContent}`);
      };
      select.addEventListener('change', applySelection);
      select.value = drillChoices[spec.key]?.bucket || '';
      select.addEventListener('change', () => {drillChoices[spec.key] = {...drillChoices[spec.key],bucket:select.value}; options.onStateChange?.();});
      choices.append(select); slide.appendChild(choices);
      // Activity has two populations. Provide a keyboard-accessible selector.
      if(spec.key==='activity') {
        const series=document.createElement('select'); series.setAttribute('aria-label','Activity type');
        spec.datasets.forEach((dataset,index)=>{const option=document.createElement('option'); option.value=String(index);option.textContent=dataset.label;series.appendChild(option);});
        series.addEventListener('change', applySelection);
        series.value = drillChoices[spec.key]?.series || '0';
        series.addEventListener('change', () => {drillChoices[spec.key] = {...drillChoices[spec.key],series:series.value}; options.onStateChange?.();});
        choices.prepend(series);
      }
      const chartOptions = window.MiniAppReportControls.applyChartMeasurement({responsive:true,maintainAspectRatio:false,animation:false,indexAxis:spec.horizontal?'y':'x',
        onClick:(event,elements,chart)=>{
          const hit = chart.getElementsAtEventForMode(event, 'nearest', {intersect:true}, false)[0] || elements[0];
          if (!hit) return;
          select.value = String(hit.index);
          const series = choices.querySelector('[aria-label="Activity type"]');
          if (series) series.value = String(hit.datasetIndex);
          applySelection();
        },
        plugins:{legend:{display:!!spec.datasets || pie,position:'bottom',labels:{color:text,boxWidth:10}},
          tooltip:{callbacks:{title:items=>items.length?(rows[items[0].dataIndex].displayLabel||(timeChart?formatPeriod(rows[items[0].dataIndex].label,grouping):rows[items[0].dataIndex].label)):'',afterLabel:context=>spec.hours && !dots?`${rows[context.dataIndex].count} Complaint(s)`:''}}},
        scales:pie?{}:{x:{beginAtZero:true,ticks:{color:text,maxRotation:0,autoSkip:true,maxTicksLimit:innerWidth<480?4:8},grid:{color:grid}},y:{beginAtZero:true,ticks:{color:text,precision:spec.hours?undefined:0},grid:{color:grid}}},
      }, {unit:spec.hours?'hours':'complaints', label:spec.hours?axis:'Complaint(s)', horizontal:spec.horizontal, color:text});
      if (dots) chartOptions.scales.x.offset = true;
      chartOptions.plugins.tooltip.callbacks.label = context => spec.hours ? readableHours(rows[context.dataIndex].hours)
        : `${context.dataset.label}: ${new Intl.NumberFormat('en-KE').format(context.raw)} Complaint(s)`;
      chartOptions.plugins.legend.onClick = (_event,item,legend) => {
        const chart=legend.chart;
        if(pie)chart.toggleDataVisibility(item.index);else chart.setDatasetVisibility(item.datasetIndex,!chart.isDatasetVisible(item.datasetIndex));
        chart.update();
        hidden[spec.key]={series:datasets.filter((_d,i)=>!chart.isDatasetVisible(i)).map(d=>d.label),
          buckets:pie?rows.filter((_r,i)=>!chart.getDataVisibility(i)).map(r=>r.displayLabel||r.label):hidden[spec.key]?.buckets||[]};
        options.onStateChange?.();
      };
      const chart=new window.Chart(canvas,{
        type:spec.type || 'bar',data:{labels:dots ? dates : rows.map(row=>{
          if(row.displayLabel)return row.displayLabel;
          if(timeChart)return formatPeriod(row.label,grouping);
          const limit=innerWidth<480?20:32;
          return row.label.length>limit?row.label.slice(0,limit-1)+'…':row.label;
        }),datasets},
        options:chartOptions,
      });
      datasets.forEach((d,i)=>{if(hidden[spec.key]?.series?.includes(d.label))chart.setDatasetVisibility(i,false);});
      if(pie)rows.forEach((r,i)=>{if(hidden[spec.key]?.buckets?.includes(r.displayLabel||r.label))chart.toggleDataVisibility(i);});
      chart.update('none');charts.push(chart);
    }
  }
  window.ComplaintReportCharts = {render,state,hours,readableHours,
    snapshot:()=>({chosenTypes,hidden,drillChoices}),restore:value=>{Object.assign(chosenTypes,value?.chosenTypes);Object.assign(hidden,value?.hidden);Object.assign(drillChoices,value?.drillChoices);},
    resize:()=>charts.forEach(chart=>chart.resize())};
})();
