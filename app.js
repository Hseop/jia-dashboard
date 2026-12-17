const form=document.getElementById('profileForm');
const status=(id,message,error=false)=>{const el=document.getElementById(id);el.textContent=message;el.classList.toggle('error',error)};
async function api(path,data){const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),cache:'no-store'});const value=await response.json();if(!response.ok)throw Error(value.error||'요청 실패');return value}
let profileNames={};
let profileRows={};
let portfolioCache=null;
const shown=value=>value===null||value===undefined||value===''?'—':String(value);
const addCells=(body,values)=>{const tr=document.createElement('tr');for(const value of values){const td=document.createElement('td');td.textContent=shown(value);tr.append(td)}body.append(tr)};
async function refresh(){
  const response=await fetch('/api/profiles',{cache:'no-store'});
  const data=await response.json();
  const select=document.getElementById('profiles');
  const manual=document.getElementById('manualProfiles');
  const cash=document.getElementById('manualCashProfiles');
  const comparison=document.getElementById('comparisonProfiles');
  const edit=document.getElementById('editProfiles');
  const holding=document.getElementById('holdingProfiles');
  const list=document.getElementById('accountList');
  const previousEdit=edit.value;
  for(const element of [select,manual,cash,comparison,edit,holding,list])element.replaceChildren();
  profileNames={};profileRows={};
  for(const p of data.profiles){
    const brokerName=p.broker==='toss'?'토스증권':p.broker==='kis'?'한국투자증권':'삼성증권';
    profileNames[p.id]=p.label;
    profileRows[p.id]=p;
    const display=`${p.label} · ${brokerName} · ${p.owner_label||(p.relation==='family'?'가족':'본인')}`;
    for(const target of [select,comparison,edit,...(p.mode==='manual'?[manual,holding,cash]:[]),...(p.mode==='api'&&p.broker==='toss'?[cash]:[])]){
      const option=document.createElement('option');option.value=p.id;option.textContent=display;target.append(option);
    }
    const row=document.createElement('tr');for(const value of [p.label,brokerName+(p.account_type?` ${p.account_type}`:''),p.owner_label||(p.relation==='family'?'가족':'본인'),p.account_masked,p.connection_state+(p.last_checked_at?` · ${p.last_checked_at}`:'')]){const cell=document.createElement('td');cell.textContent=shown(value);row.append(cell)}
    const action=document.createElement('td');const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=p.mode==='manual'?'편집':'연결 검사';button.addEventListener('click',()=>{if(p.mode==='manual'){edit.value=p.id;fillEdit();edit.scrollIntoView({behavior:'smooth'})}else{select.value=p.id;document.getElementById('check').value='auth';document.getElementById('live').click()}});action.append(button);row.append(action);list.append(row);
  }
  if(!data.profiles.length){const option=document.createElement('option');option.textContent='저장된 프로필이 없습니다';select.append(option)}
  if(!manual.options.length){const option=document.createElement('option');option.textContent='수동 계좌를 먼저 등록하세요';manual.append(option)}
  edit.value=previousEdit&&profileRows[previousEdit]?previousEdit:edit.options[0]?.value||'';fillEdit();
  await loadTrades();
  await loadHoldings();
}
function fillEdit(){const p=profileRows[document.getElementById('editProfiles').value];const f=document.getElementById('editProfileForm');if(!p)return;f.elements.label.value=p.label;f.elements.owner_label.value=p.owner_label||'';f.elements.relation.value=p.relation;f.elements.authorized.checked=!!p.authorized;for(const key of ['account','key','secret'])f.elements[key].value=''}
document.getElementById('editProfiles').addEventListener('change',fillEdit);
document.getElementById('editProfileForm').addEventListener('submit',async event=>{event.preventDefault();const f=event.target;const data=Object.fromEntries(new FormData(f));data.authorized=f.elements.authorized.checked;try{await api('/api/profiles/update',data);status('editStatus','이 Mac에 수정 내용을 저장했습니다.');await refresh()}catch(error){status('editStatus',error.message,true)}});
document.getElementById('deleteProfile').addEventListener('click',async()=>{const id=document.getElementById('editProfiles').value;const p=profileRows[id];if(!p)return;const confirmation=prompt(`계좌와 로컬 데이터를 삭제합니다. 확인하려면 프로필 이름을 입력하세요: ${p.label}`);if(confirmation===null)return;try{await api('/api/profiles/delete',{id,confirm_label:confirmation});status('editStatus','계좌를 삭제했습니다.');await refresh()}catch(error){status('editStatus',error.message,true)}});
function updateLabels(){const broker=form.elements.broker.value;const manual=broker==='samsung'||broker==='toss_ria';document.getElementById('accountLabel').textContent=manual?'계좌번호 (명의자가 직접 입력)':broker==='kis'?'한국투자증권 계좌번호 (8자리-2자리)':'토스증권 accountSeq (모르면 비워두세요)';document.getElementById('credentialGroup').hidden=manual;document.getElementById('environmentGroup').hidden=manual;form.elements.account.required=manual;form.elements.owner_label.required=form.elements.relation.value==='family';form.elements.environment.disabled=broker!=='kis';if(broker!=='kis')form.elements.environment.value='real';if(manual){form.elements.key.value='';form.elements.secret.value=''}}
form.elements.broker.addEventListener('change',updateLabels);updateLabels();
form.elements.relation.addEventListener('change',updateLabels);
form.addEventListener('submit',async event=>{event.preventDefault();status('saveStatus','Mac Keychain에 저장 중…');const data=Object.fromEntries(new FormData(form));data.authorized=form.elements.authorized.checked;data.environment=form.elements.environment.value;try{await api('/api/profiles',data);form.reset();updateLabels();status('saveStatus','이 Mac에 저장했습니다.');await refresh()}catch(error){status('saveStatus',error.message,true)}});
function show(result){const meta=document.getElementById('resultMeta');const names={live_verified:'실제 API 응답 확인',mock_only:'모의 응답',live_pending:'실제 호출 대기',manual_only:'수동 등록 · API 미검증'};meta.textContent=`${names[result.state]||result.state} · ${result.endpoint||''} · ${result.pages||0}페이지. ${result.note||result.message||''}`;const body=document.getElementById('fields');body.replaceChildren();for(const row of result.fields||[]){const tr=document.createElement('tr');for(const key of ['field','type','unit','masked']){const td=document.createElement('td');td.textContent=row[key]||'';tr.append(td)}body.append(tr)}}
document.getElementById('live').addEventListener('click',async()=>{status('checkStatus','증권사 응답 확인 중…');try{const result=await api('/api/check',{id:document.getElementById('profiles').value,check:document.getElementById('check').value,symbol:document.getElementById('symbol').value.trim(),pages:Number(document.getElementById('pages').value)});show(result);status('checkStatus',result.state==='live_verified'?'실제 응답 확인 완료':result.state==='manual_only'?'수동 등록 계좌 · API 호출 없음':'실제 호출 대기')}catch(error){status('checkStatus',error.message,true)}});
refresh().then(()=>loadPortfolio()).catch(error=>status('portfolioStatus',error.message,true));
document.getElementById('loadTossAccounts').addEventListener('click',async()=>{const id=document.getElementById('profiles').value;status('tossAccountStatus','계좌 목록 조회 중…');const box=document.getElementById('tossAccounts');box.replaceChildren();try{const result=await api('/api/toss-accounts',{id});status('tossAccountStatus',`API에서 ${result.accounts.length}개 계좌를 반환했습니다.`);for(const account of result.accounts){const row=document.createElement('p');row.textContent=`${account.accountNoMasked} · ${account.accountType} · accountSeq ${account.accountSeq} `;const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent='이 계좌 선택';button.addEventListener('click',async()=>{try{await api('/api/toss-select',{id,accountSeq:account.accountSeq});status('tossAccountStatus','선택한 계좌를 이 Mac의 Keychain에 저장했습니다.')}catch(error){status('tossAccountStatus',error.message,true)}});row.append(button);box.append(row)}}catch(error){status('tossAccountStatus',error.message,true)}});
async function loadTrades(){const response=await fetch('/api/manual-trades',{cache:'no-store'});const data=await response.json();const body=document.getElementById('tradeList');body.replaceChildren();for(const trade of data.trades){const tr=document.createElement('tr');for(const value of [profileNames[trade.profile_id]||'수동 계좌',trade.trade_date,trade.symbol,trade.side==='BUY'?'매수':'매도',trade.quantity,trade.price,trade.currency]){const td=document.createElement('td');td.textContent=value;tr.append(td)}const td=document.createElement('td');const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent='삭제';button.addEventListener('click',async()=>{if(!confirm('이 수동 매매내역을 삭제할까요?'))return;try{await api('/api/manual-trades/delete',{id:trade.id});status('tradeStatus','삭제했습니다.');await loadTrades()}catch(error){status('tradeStatus',error.message,true)}});td.append(button);tr.append(td);body.append(tr)}}
async function loadHoldings(){const response=await fetch('/api/manual-holdings',{cache:'no-store'});const data=await response.json();const body=document.getElementById('holdingList');body.replaceChildren();for(const row of data.holdings){const tr=document.createElement('tr');for(const value of [profileNames[row.profile_id]||'수동 계좌',row.symbol,row.currency,row.quantity,row.average_price,row.as_of]){const td=document.createElement('td');td.textContent=shown(value);tr.append(td)}const cell=document.createElement('td');for(const [label,handler] of [['수정',()=>{const f=document.getElementById('holdingForm');for(const key of ['profile_id','symbol','currency','quantity','average_price'])f.elements[key].value=row[key];f.elements.as_of.value=localNow();f.elements.as_of.dataset.touched='1';f.scrollIntoView({behavior:'smooth'})}],['삭제',async()=>{if(!confirm('이 보유종목을 삭제할까요?'))return;try{await api('/api/manual-holdings/delete',{profile_id:row.profile_id,symbol:row.symbol,currency:row.currency});status('holdingStatus','삭제했습니다. 계좌 입력 완료 상태가 해제되었습니다.');await loadHoldings()}catch(error){status('holdingStatus',error.message,true)}}]]){const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=label;button.addEventListener('click',handler);cell.append(button)}tr.append(cell);body.append(tr)}const id=document.getElementById('holdingProfiles').value;if(id&&data.confirmed[id])status('holdingStatus',`입력 완료 · ${data.confirmed[id]}`)}
document.getElementById('holdingForm').addEventListener('submit',async event=>{event.preventDefault();const f=event.target;if(!f.elements.as_of.dataset.touched)f.elements.as_of.value=localNow();try{await api('/api/manual-holdings',Object.fromEntries(new FormData(f)));status('holdingStatus','보유종목을 저장했습니다. 계좌 입력 완료 상태가 해제되었습니다.');await loadHoldings()}catch(error){status('holdingStatus',error.message,true)}});
document.getElementById('confirmManual').addEventListener('click',async()=>{try{await api('/api/manual-confirm',{profile_id:document.getElementById('holdingProfiles').value});status('holdingStatus','이 계좌의 입력 완료 상태를 저장했습니다.');await loadHoldings()}catch(error){status('holdingStatus',error.message,true)}});
const tradeForm=document.getElementById('tradeForm');tradeForm.addEventListener('submit',async event=>{event.preventDefault();status('tradeStatus','저장 중…');try{await api('/api/manual-trades',Object.fromEntries(new FormData(tradeForm)));status('tradeStatus','매매내역을 이 Mac에 저장했습니다.');tradeForm.elements.quantity.value='';tradeForm.elements.price.value='';await loadTrades()}catch(error){status('tradeStatus',error.message,true)}});
const localNow=()=>{const now=new Date();return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,16)};
for(const id of ['cashForm','holdingForm','comparisonForm']){
  const input=document.getElementById(id).elements.as_of;
  input.value=localNow();input.addEventListener('input',()=>{input.dataset.touched='1'});
}
document.getElementById('cashForm').addEventListener('submit',async event=>{
  event.preventDefault();status('cashStatus','저장 중…');
  if(!event.target.elements.as_of.dataset.touched)event.target.elements.as_of.value=localNow();
  try{await api('/api/manual-cash',Object.fromEntries(new FormData(event.target)));status('cashStatus','이 Mac에 저장했습니다. 최신 거래 내역과 대조합니다.');await loadPortfolio()}catch(error){status('cashStatus',error.message,true)}
});
document.getElementById('comparisonForm').addEventListener('submit',async event=>{
  event.preventDefault();status('comparisonStatus','저장 중…');
  if(!event.target.elements.as_of.dataset.touched)event.target.elements.as_of.value=localNow();
  try{await api('/api/broker-app-check',Object.fromEntries(new FormData(event.target)));status('comparisonStatus','이 Mac에 저장했습니다. 포트폴리오를 새로고침해 대조하세요.')}catch(error){status('comparisonStatus',error.message,true)}
});

function renderPortfolio(data){
  const selected=document.getElementById('portfolioFilter').value;
  const displayedTotals=selected?(data.groups.find(group=>group.level==='account'&&group.key===selected)?.totals||null):data.totals;
  const accounts=data.accounts.filter(account=>!selected||account.profile_id===selected);
  const accountBody=document.getElementById('portfolioAccounts');accountBody.replaceChildren();
  for(const account of accounts){
    const reconcile=['KRW','USD'].map(currency=>{
      const result=account.securities[currency];
      return `${currency}: ${shown(result.observed)} / 증권사 ${shown(result.broker_reported)} (${result.status==='match'?'일치':result.status==='mismatch'?'불일치':'미검증'})`;
    }).join(' · ');
    const cash=['KRW','USD'].map(currency=>{const item=account.cash[currency]||{};const value=item.status==='needs_confirmation'&&item.reference_amount!=null?`참고 ${item.reference_amount} · 합계 제외`:shown(item.amount);return `${currency} ${value} (${item.status==='entered'?'수동 입력':item.status==='reported'?'API 조회':item.status==='needs_confirmation'?'재확인 필요':'미확인'} · ${shown(item.as_of)})`}).join(' · ');
    const equityCheck=['KRW','USD'].map(currency=>{const check=account.account_reconciliation?.[currency];const basis=check?.basis?' · 정산 기준':'';return `${currency}: ${shown(check?.observed)} / 증권사 ${shown(check?.broker_reported)} (${check?.status==='match'?'일치':check?.status==='mismatch'?'불일치':'미검증'}${basis})`}).join(' · ');
    const appChecks=(account.app_checks||[]).map(check=>`${check.metric==='securities'?'종목':'계좌 총액'} ${check.currency}: ${check.status==='match'?'일치':check.status==='mismatch'?'불일치':check.status==='time_gap'?'시각 차이':check.status==='unavailable'?'비교 불가':'지난 결과'}`).join(' · ');
    addCells(accountBody,[profileNames[account.profile_id]||'계좌',account.stale?'지난 결과':account.status==='calculated'?'산출액 · 앱 대조 전':account.source==='manual'?'수동 · 미확인':'API · 부분 확인',account.as_of,reconcile,cash,equityCheck,appChecks||'대조 전',account.missing.join(', ')]);
  }
  const groups=document.getElementById('portfolioGroups');groups.replaceChildren();
  for(const group of data.groups||[]){
    if(selected&&!group.profile_ids.includes(selected))continue;
    if(selected?group.level!=='account':group.level==='account')continue;
    const label=group.level==='account'?'계좌':group.level==='owner'?'명의자':'증권사';
    const key=group.level==='account'?profileNames[group.key]||'계좌':group.level==='broker'?({toss:'토스증권',kis:'한국투자증권',samsung:'삼성증권'}[group.key]||group.key):group.key;
    const total=group.totals;
    addCells(groups,[label,key,total.securities.KRW,total.securities.USD,total.cash.KRW,total.cash.USD,total.equity_krw,total.status==='calculated'?'산출액':'부분 조회']);
  }
  const body=document.getElementById('positionList');body.replaceChildren();
  for(const row of data.positions.filter(row=>!selected||row.profile_id===selected)){
    const denominator=Number(displayedTotals?.securities[row.currency]);const value=Number(row.market_value);const weight=!row.stale&&Number.isFinite(denominator)&&denominator>0&&Number.isFinite(value)?`${(value/denominator*100).toFixed(2)}%`:'—';
    addCells(body,[profileNames[row.profile_id]||'계좌',row.stale?'지난 결과':row.balance_status==='needs_confirmation'?'수동 · 재확인 필요':row.source==='api'?'API 자동 조회':'수동 입력',row.symbol+(row.name?` · ${row.name}`:''),row.quantity,row.average_price,`${shown(row.last_price)} · ${row.source==='api'?'API 잔고':row.quote_source||'미확인'}`,row.reference_market_value!=null?`참고 ${row.reference_market_value} · 합계 제외`:row.market_value,row.unrealized_pl,weight,row.currency,row.source==='manual'?`${shown(row.input_as_of)} / 시세 ${shown(row.quote_as_of||row.quote_received_at)}`:shown(row.as_of)]);
  }
  const totals=displayedTotals;
  const summary=document.getElementById('portfolioTotals');summary.replaceChildren();
  if(!totals){summary.textContent='계좌 결과가 없습니다.';return}
  for(const [label,value] of [
    ['집계 상태',totals.status==='calculated'?'등록 계좌 산출액 · 앱 대조 전':'부분 조회 · 전체액 미확인'],
    ['전체 순자산 · KRW',totals.status==='calculated'?shown(totals.equity_krw):'미확인'],
    ['주식 평가액',`KRW ${shown(totals.securities.KRW)} · USD ${shown(totals.securities.USD)}`],
    ['현금',`KRW ${shown(totals.cash.KRW)} · USD ${shown(totals.cash.USD)}`],
    ['평가손익',`KRW ${shown(totals.unrealized_pl.KRW)} · USD ${shown(totals.unrealized_pl.USD)}`],
    ['USD/KRW 환율',`${shown(totals.fx_rate)} · ${data.fx?.source||'미확인'}`],
    ['환율 기준·조회',`${shown(data.fx?.valid_from||data.fx?.as_of)} / ${shown(data.fx?.received_at||data.fx?.as_of)}`],
  ]){const card=document.createElement('div');card.className='metric';const caption=document.createElement('small');caption.textContent=label;const detail=document.createElement('strong');detail.textContent=value;card.append(caption,detail);summary.append(card)}
  status('portfolioStatus',data.errors.length?`일부 조회 미완료: ${data.errors.map(x=>(profileNames[x.profile_id]||'시세')+' '+x.message).join('; ')}`:`조회 완료 · ${data.as_of}`);
}
document.getElementById('portfolioFilter').addEventListener('change',()=>{if(portfolioCache)renderPortfolio(portfolioCache)});
let portfolioBusy=false;
let lastPortfolioRefresh=0;
async function loadPortfolio(){
  if(portfolioBusy)return;
  portfolioBusy=true;
  lastPortfolioRefresh=Date.now();
  status('portfolioStatus','API 잔고와 수동 내역을 불러오는 중…');
  try{
    const data=await api('/api/portfolio',{});portfolioCache=data;
    const filter=document.getElementById('portfolioFilter');const previous=filter.value;filter.replaceChildren();
    const all=document.createElement('option');all.value='';all.textContent='전체 계좌';filter.append(all);
    for(const account of data.accounts){const option=document.createElement('option');option.value=account.profile_id;option.textContent=profileNames[account.profile_id]||'계좌';filter.append(option)}
    filter.value=previous;renderPortfolio(data);
  }catch(error){status('portfolioStatus',error.message,true)}
  finally{portfolioBusy=false}
}
document.getElementById('loadPortfolio').addEventListener('click',loadPortfolio);
setInterval(()=>{if(!document.hidden&&Date.now()-lastPortfolioRefresh>=10*60*1000)loadPortfolio()},60*1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-lastPortfolioRefresh>=10*60*1000)loadPortfolio()});

const txEl = id => document.getElementById(id);
function resetLedger() {
  txEl('txOverview').hidden=true;
  for (const id of ['txAt','txKrw','txUsd','txPositions','txFile']) txEl(id).value='';
  txEl('txComplete').checked=false;
  for (const id of ['txRows','txReport','txStatus','txInfo']) txEl(id).replaceChildren();
}
txEl('showPortfolio').onclick=()=>{
  txEl('tx').hidden=true;
  txEl('portfolioPage').hidden=false;
  resetLedger();
};
txEl('showTx').onclick=()=>{
  txEl('portfolioPage').hidden=true;
  txEl('tx').hidden=false;
  const select=txEl('txAccount');
  select.replaceChildren();
  for(const p of Object.values(profileRows)) {
    if(p.authorized) select.add(new Option([p.label,p.owner_label,p.broker].filter(Boolean).join(' · '),p.id));
  }
  resetLedger();
  ledgerAction('list');
};
txEl('txAccount').onchange=()=>{resetLedger();ledgerAction('list')};
for(const button of document.querySelectorAll('#tx button')) button.onclick=()=>ledgerAction(button.dataset.action);
async function ledgerAction(action) {
  const profile=txEl('txAccount').value;
  const toss=profileRows[profile]?.broker==='toss' && profileRows[profile]?.mode==='api';
  txEl('txExec').hidden=!toss;
  txEl('txSnapshot').hidden=profileRows[profile]?.mode!=='api'||profileRows[profile]?.environment!=='real';
  if(action==='snapshot'&&!confirm('현재 API 잔고를 새 검산 시작점으로 저장할까요? 이전 거래와 기초잔고는 보존됩니다.')) return;
  txEl('txAudit').hidden=!toss;
  txEl('txOverview').hidden=true;
  txEl('txBasis').textContent=action==='executions'
    ? '주문일 필터 · 기본 최근 7일 · 종료 주문별 체결 요약(KST) · 원장 합산 제외'
    : toss ? '결제일 필터 · 미결제는 예정일 기준 · 매매일은 토스 체결 조회에서 확인하세요.'
    : '한투는 주문일 기준 누적 체결량, CSV와 수동 거래는 입력일 기준입니다.';
  if(!profile) return status('txStatus','등록된 계좌를 선택하세요.');
  const controls=document.querySelectorAll('#tx input,#tx select,#tx button,#tx textarea,nav button');
  controls.forEach(el=>el.disabled=true);
  status('txStatus','처리 중…');
  txEl('txReport').replaceChildren();
  txEl('txRows').replaceChildren();
  try {
    const data={action,profile,start:txEl('txStart').value,end:txEl('txEnd').value};
    if(action==='csv') {
      const file=txEl('txFile').files[0];
      if(!file || file.size>5000000) throw Error('5MB 이하 CSV를 선택하세요.');
      const bytes=await file.arrayBuffer();
      try {data.csv=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}
      catch {data.csv=new TextDecoder('euc-kr',{fatal:true}).decode(bytes)}
    }
    if(action==='opening') {
      data.at=txEl('txAt').value+':00+09:00';
      data.KRW=txEl('txKrw').value;
      data.USD=txEl('txUsd').value;
      data.complete=txEl('txComplete').checked;
      data.positions=txEl('txPositions').value.split('\n').filter(line=>line.trim()).map(line=>{
        const parts=line.split(',').map(v=>v.trim());
        if(parts.length!==4) throw Error('보유종목 입력 형식을 확인하세요.');
        const [symbol,currency,quantity,cost]=parts;
        return {symbol,currency,quantity,cost};
      });
    }
    const value=await api('/api/ledger',data);
    const o=value.overview;
    const basis=profileRows[profile].mode==='manual'?'입력일':toss?'결제일':'주문일';
    txEl('txDates').textContent='최초·최종 '+basis+'  '+shown(o.first)+' ~ '+shown(o.last);
    txEl('txSpan').textContent='동기화 범위  '+shown(o.start)+' ~ '+shown(o.end);
    txEl('txGaps').textContent='미수집 '+o.gaps+'일 · 실패·검토 '+o.failed+'일 · 누락·변경 후보 '+o.disappeared+'행 · 중복 후보 '+o.candidates+'그룹';
    txEl('txDuplicates').textContent='재수집 제외 '+o.archived+'행'+(toss?' · API 반복 확인 '+o.repeated+'그룹 (보존)':'');
    txEl('txWaiting').textContent='검산 대기 · '+o.reasons.join(' · ');
    txEl('txOverview').hidden=false;
    txEl('txInfo').textContent=(value.automatic?'API 기초잔고 · 오늘까지 동기화 시 자동 검산 · ':'기초잔고 기준 시각 · ')+
      (value.baseline||'등록 대기')+(value.unknown.length?' · 예수금 미확인 '+value.unknown.join(', '):'');
    for(const r of value.rows) addCells(txEl('txRows'),[r.trade,r.settlement,r.kind,r.symbol,r.quantity,r.currency,r.amount,r.repeated ? shown(r.state)+' · API 반복 확인' : r.duplicate ? shown(r.state)+' · 중복 후보' : r.state,r.source]);
    status('txStatus',value.rows.length+'건 · 검증 대기');
    if(value.result) {
      const r=value.result;
      const labels={BUY:'매수',SELL:'매도',DEPOSIT:'입금',WITHDRAWAL:'출금',
        EXCHANGE_IN:'환전 입금',EXCHANGE_OUT:'환전 출금',TRANSFER_IN:'이체 입금',TRANSFER_OUT:'이체 출금',
        DIVIDEND:'배당',INTEREST:'이자',FEE:'수수료',TAX:'세금'};
      const activity=Object.entries(r.activity).map(([kind,n])=>[
        labels[kind]||kind,n+'건'].join(' ')).join(' · ');
      const lines=['잠정 검산 · '+r.observed_at,activity?'기준 이후 관측 · '+activity:'기준 이후 새로 관측된 거래 없음',
        '기초 / 예상 / 증권사 / 차이(예상 − 증권사)'];
      const checks=[...Object.entries(r.cash),...r.positions.map(p=>[p.symbol+' '+p.currency,p])];
      const order={mismatch:0,unknown:1,equal:2};
      checks.sort((a,b)=>order[a[1].state]-order[b[1].state]);
      for(const [key,v] of checks) {
        const state={mismatch:'불일치',unknown:'미확인',equal:'차이 없음'}[v.state];
        lines.push('',state+' · '+key+'  '+[v.opening,v.expected,v.observed,v.difference]
          .map(x=>x==null?'미확인':shown(x)).join(' / '));
        const changes=Object.entries(v.changes).map(([k,n])=>(labels[k]||k)+' '+n);
        if(changes.length) lines.push('  반영 · '+changes.join(' · '));
        for(const note of v.notes) lines.push('  '+note);
      }
      lines.push('');
      const reasons={
        opening_activity_changed:'기준 시점 거래 변경',cash_unavailable:'예수금 미제공 통화',
        missing_days:'수집 누락 일수',failed_days:'수집 실패 일수',unverified_days:'수집 기준 시각 미충족 일수',
        kis_cash_and_overseas_unverified:'한투 현금·해외 거래',pending_scan_unverified:'미결제 조회',
        trade_date_unverified:'매매일 미확인 수량',boundary_day_unverified:'기준일 내 거래 시각',
        possible_import_overlap:'중복 후보',overlapping_csv_periods:'CSV 기간 중복',
        partial_or_correction_unverified:'부분 체결·정정',transfer_pair_unverified:'환전·이체 연결',
        pending_or_canceled:'미결제·취소',ambiguous_cumulative_order:'누적 주문 중복',
        order_amount_not_settled_cash:'주문별 결제 금액',unknown_settlement:'결제 상태'
      };
      for(const [key,count] of Object.entries(r.excluded)) lines.push('미확인 · '+(reasons[key]||key)+' '+count);
      txEl('txReport').textContent=lines.join('\n');
    }
  } catch(error) {status('txStatus',error.message,true)}
  finally {controls.forEach(el=>el.disabled=false)}
}
