#!/usr/bin/env node
/* 대시보드 전수 검사 — 모든 탭을 열어 차트·표·카드가 실제로 그려졌는지 확인한다.
   사용: node tools/audit.js [chart.umd.js 경로]
   - 페이지 오류·섹션 렌더 실패(SEC_ERR)·불러오지 못한 스냅샷
   - 모든 <canvas>: Chart 인스턴스가 있고, 데이터 점이 1개 이상, 라벨이 날짜면 오름차순
   - 모든 <tbody>: 행이 1개 이상 · 'undefined' / 'NaN' / '[object Object]' 글자 없음
   하나라도 실패하면 종료 코드 1. 자동 갱신은 이 검사를 통과해야 푸시한다. */
const path=require('path'), fs=require('fs');
let pw; for(const p of ['/opt/node22/lib/node_modules/playwright','playwright']){try{pw=require(p);break}catch(e){}}
const ROOT=path.resolve(__dirname,'..');
const CHART=process.argv[2]||path.join(process.env.HOME,'tools','chart.umd.js');
(async()=>{
  const b=await pw.chromium.launch({executablePath:fs.existsSync('/usr/bin/google-chrome')?'/usr/bin/google-chrome':undefined});
  const p=await b.newPage({viewport:{width:900,height:1200}});
  const errs=[];
  p.on('pageerror',e=>errs.push('페이지 오류: '+e.message));
  p.on('console',m=>{ if(m.type()==='error' && !/ERR_FILE_NOT_FOUND/.test(m.text())) errs.push('콘솔 오류: '+m.text()); });
  if(fs.existsSync(CHART)) await p.route('**/chart.umd.js',r=>r.fulfill({body:fs.readFileSync(CHART),contentType:'application/javascript'}));
  await p.goto('file://'+path.join(ROOT,'index.html')); await p.waitForTimeout(800);
  const tabs=await p.$$eval('.tab',t=>t.map(x=>x.dataset.t));
  for(const t of tabs){ await p.click(`.tab[data-t="${t}"]`); await p.waitForTimeout(900); }
  const r=await p.evaluate(()=>{
    const out={sec:(window.SEC_ERR||[]).map(e=>e.name+': '+e.msg), missing:window.MISSING_SNAPSHOTS||[], charts:[], tables:[]};
    const isDate=s=>/^\d{1,2}\/\d{1,2}$/.test(s);
    document.querySelectorAll('canvas').forEach(c=>{
      const ch=window.Chart&&Chart.getChart(c), tab=c.closest('.section')?.id;
      if(!ch){out.charts.push({id:c.id,tab,bad:'차트가 생성되지 않음'});return;}
      // 실제로 화면에 찍힌 점 수 (데이터가 있어도 라벨이 없으면 0) — 숨긴 범례는 제외
      const pts=ch.data.datasets.reduce((n,d,i)=>{ if(!ch.isDatasetVisible(i)) return n;
        const meta=ch.getDatasetMeta(i), a=ch.chartArea;
        return n+meta.data.filter(el=>!el.skip&&Number.isFinite(el.x)&&Number.isFinite(el.y)
          &&el.x>=a.left-1&&el.x<=a.right+1&&el.y>=a.top-1&&el.y<=a.bottom+1).length; },0);
      const labels=((ch.scales.x&&ch.scales.x.getLabels&&ch.scales.x.getLabels())||ch.data.labels||[]).map(String); let bad='';
      if(!ch.data.datasets.length) bad='데이터셋 없음'; else if(!pts) bad='데이터 점 0개(빈 차트)';
      else if(labels.length&&labels.every(isDate)){
        // 연도 경계(12월→1월)는 허용, 그 외 역행은 오류
        for(let i=1;i<labels.length;i++){const[a,b2]=[labels[i-1],labels[i]].map(s=>s.split('/').map(Number));
          if(b2[0]<a[0]&&!(a[0]===12&&b2[0]===1)||(b2[0]===a[0]&&b2[1]<a[1])){bad=`날짜 역행 ${labels[i-1]}→${labels[i]}`;break;}}
      }
      out.charts.push({id:c.id,tab,pts,bad});
    });
    document.querySelectorAll('tbody').forEach(tb=>{
      const tab=tb.closest('.section')?.id, txt=tb.innerText; let bad='';
      if(!tb.rows.length) bad='행 0개'; else if(/undefined|NaN|\[object Object\]/.test(txt)) bad='undefined/NaN 표시';
      out.tables.push({id:tb.id||'(id 없음)',tab,rows:tb.rows.length,bad});
    });
    return out;
  });
  await b.close();
  const fails=[...errs, ...r.sec.map(s=>'섹션 실패 '+s), ...r.missing.map(d=>'스냅샷 없음 '+d),
    ...r.charts.filter(c=>c.bad).map(c=>`차트 ${c.tab}/#${c.id}: ${c.bad}`),
    ...r.tables.filter(t=>t.bad).map(t=>`표 ${t.tab}/#${t.id}: ${t.bad}`)];
  console.log(`차트 ${r.charts.length}개 · 표 ${r.tables.length}개 검사`);
  r.charts.forEach(c=>console.log(`  ${c.bad?'✗':'✓'} 차트 ${c.tab}/#${c.id} ${c.bad||c.pts+'점'}`));
  r.tables.forEach(t=>console.log(`  ${t.bad?'✗':'✓'} 표 ${t.tab}/#${t.id} ${t.bad||t.rows+'행'}`));
  if(fails.length){ console.log('\n실패 '+fails.length+'건:\n- '+fails.join('\n- ')); process.exit(1); }
  console.log('\n전 항목 통과');
})();
