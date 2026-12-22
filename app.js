const form=document.getElementById('profileForm');
const status=(id,message,error=false)=>{const el=document.getElementById(id);el.textContent=message;el.classList.toggle('error',error)};
async function api(path,data){const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),cache:'no-store'});const value=await response.json();if(!response.ok)throw Error(value.error||'요청 실패');return value}
let profileNames={};
let profileRows={};
let portfolioCache=null;
let domesticNames={};
function stockLabel(code,currency,name){
  if(!code)return code;
  if(currency==='KRW'||(!currency&&/^\d{6}$/.test(code)))
    return domesticNames[code]||name||code;
  return code;
}
function missingLabels(account,compact=false){
  const labels={'manual holdings completeness':'보유 내역 확인 필요','manual holdings refresh':'수량 갱신 필요',
    'account equity':'계좌 총액 미제공','quote timestamps':'시세 기준 시각 미제공','US securities summary':'미국 주식 합계 미제공'};
  const issues=new Set();
  if(account.stale)issues.add('지난 잔고 · 합계 제외');
  for(const text of account.missing||[]){
    if(['USD cash','KRW cash'].includes(text)||compact&&['account equity','quote timestamps','US securities summary'].includes(text))continue;
    issues.add(labels[text]||text);
  }
  for(const c of ['KRW','USD'])if(account.cash[c]?.amount==null)issues.add(c+(account.cash[c]?.status==='needs_confirmation'?' 예수금 갱신 필요':' 예수금 미확인'));
  if(account.positions.some(x=>x.market_value==null))issues.add('평가액 미확인 종목 있음');
  return [...issues];
}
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
  const previousEdit=edit.value;
  for(const element of [select,manual,cash,comparison,edit,holding])element.replaceChildren();
  profileNames={};profileRows={};
  for(const p of data.profiles){
    const brokerName=p.broker==='toss'?'토스증권':p.broker==='kis'?'한국투자증권':p.broker==='esop'?'우리사주조합':'삼성증권';
    profileNames[p.id]=p.label;
    profileRows[p.id]=p;
    const display=`${p.label} · ${brokerName} · ${p.owner_label||(p.relation==='family'?'가족':'본인')}`;
    for(const target of [select,comparison,edit,...(p.mode==='manual'?[manual,holding,cash]:[]),...(p.mode==='api'&&p.broker==='toss'?[cash]:[])]){
      const option=document.createElement('option');option.value=p.id;option.textContent=display;target.append(option);
    }

  }
  if(!data.profiles.length){const option=document.createElement('option');option.textContent='저장된 프로필이 없습니다';select.append(option)}
  if(!manual.options.length){const option=document.createElement('option');option.textContent='수동 계좌를 먼저 등록하세요';manual.append(option)}
  edit.value=previousEdit&&profileRows[previousEdit]?previousEdit:edit.options[0]?.value||'';fillEdit();
  await loadTrades();
  await loadHoldings();
}
function fillEdit(){const p=profileRows[document.getElementById('editProfiles').value];const f=document.getElementById('editProfileForm');if(!p)return;f.elements.label.value=p.label;f.elements.owner_label.value=p.owner_label||'';f.elements.relation.value=p.relation;f.elements.authorized.checked=!!p.authorized;for(const key of ['account','key','secret'])f.elements[key].value=''}
document.getElementById('editProfiles').addEventListener('change',fillEdit);
document.getElementById('editProfileForm').addEventListener('submit',async event=>{event.preventDefault();const f=event.target;const data=Object.fromEntries(new FormData(f));data.authorized=f.elements.authorized.checked;try{await api('/api/profiles/update',data);location.reload()}catch(error){status('editStatus',error.message,true)}});
document.getElementById('deleteProfile').addEventListener('click',async()=>{const id=document.getElementById('editProfiles').value;const p=profileRows[id];if(!p)return;const confirmation=prompt(`계좌와 로컬 데이터를 삭제합니다. 확인하려면 프로필 이름을 입력하세요: ${p.label}`);if(confirmation===null)return;try{await api('/api/profiles/delete',{id,confirm_label:confirmation});location.reload()}catch(error){status('editStatus',error.message,true)}});
function updateLabels(){const broker=form.elements.broker.value;const manual=broker==='esop'||broker==='samsung'||broker==='toss_ria';document.getElementById('accountLabel').textContent=broker==='esop'?'계좌번호 (선택)':manual?'계좌번호 (명의자가 직접 입력)':broker==='kis'?'한국투자증권 계좌번호 (8자리-2자리)':'토스증권 accountSeq (모르면 비워두세요)';document.getElementById('credentialGroup').hidden=manual;document.getElementById('environmentGroup').hidden=manual;form.elements.account.required=manual&&broker!=='esop';form.elements.owner_label.required=form.elements.relation.value==='family';form.elements.environment.disabled=broker!=='kis';if(broker!=='kis')form.elements.environment.value='real';if(manual){form.elements.key.value='';form.elements.secret.value=''}}
form.elements.broker.addEventListener('change',updateLabels);updateLabels();
form.elements.relation.addEventListener('change',updateLabels);
form.addEventListener('submit',async event=>{event.preventDefault();status('saveStatus','Mac Keychain에 저장 중…');const data=Object.fromEntries(new FormData(form));data.authorized=form.elements.authorized.checked;data.environment=form.elements.environment.value;try{const created=await api('/api/profiles',data);form.reset();await refresh();
if(created.mode==='manual'){registration('stocks');txEl('holdingProfiles').value=created.id;lotFields([]);status('holdingStatus','계좌를 추가했습니다. 종목과 잔고를 입력하세요.')}
else{registration('auto');txEl('profiles').value=created.id;status('saveStatus','API 계좌 저장 완료 · 잔고 조회 중')}
await loadPortfolio();
if(created.mode==='api')status('saveStatus',portfolioCache?.accounts.some(a=>a.profile_id===created.id&&!a.stale)?'계좌 연결 및 잔고 조회 완료':'계좌 저장 완료 · 아래에서 연결을 확인하세요.')}catch(error){status('saveStatus',error.message,true)}});
function show(result){const meta=document.getElementById('resultMeta');const names={live_verified:'실제 API 응답 확인',mock_only:'모의 응답',live_pending:'실제 호출 대기',manual_only:'수동 등록 · API 미검증'};meta.textContent=`${names[result.state]||result.state} · ${result.endpoint||''} · ${result.pages||0}페이지. ${result.note||result.message||''}`;const body=document.getElementById('fields');body.replaceChildren();for(const row of result.fields||[]){const tr=document.createElement('tr');for(const key of ['field','type','unit','masked']){const td=document.createElement('td');td.textContent=row[key]||'';tr.append(td)}body.append(tr)}}
document.getElementById('live').addEventListener('click',async()=>{status('checkStatus','증권사 응답 확인 중…');try{const result=await api('/api/check',{id:document.getElementById('profiles').value,check:document.getElementById('check').value,symbol:document.getElementById('symbol').value.trim(),pages:Number(document.getElementById('pages').value)});show(result);status('checkStatus',result.state==='live_verified'?'실제 응답 확인 완료':result.state==='manual_only'?'수동 등록 계좌 · API 호출 없음':'실제 호출 대기')}catch(error){status('checkStatus',error.message,true)}});
const nameRequest=api('/api/domestic-names',{}).then(names=>{domesticNames=names}).catch(()=>{});
refresh().then(()=>loadPortfolio()).catch(error=>status('fresh',error.message,true));
nameRequest.then(()=>{
  if(portfolioCache){renderPortfolio(portfolioCache);drawOverview();drawRisk()}
  if(Object.keys(profileRows).length){loadHoldings();loadTrades()}
});
document.getElementById('loadTossAccounts').addEventListener('click',async()=>{const id=document.getElementById('profiles').value;status('tossAccountStatus','계좌 목록 조회 중…');const box=document.getElementById('tossAccounts');box.replaceChildren();try{const result=await api('/api/toss-accounts',{id});status('tossAccountStatus',`API에서 ${result.accounts.length}개 계좌를 반환했습니다.`);for(const account of result.accounts){const row=document.createElement('p');row.textContent=`${account.accountNoMasked} · ${account.accountType} · accountSeq ${account.accountSeq} `;const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent='이 계좌 선택';button.addEventListener('click',async()=>{try{await api('/api/toss-select',{id,accountSeq:account.accountSeq});status('tossAccountStatus','선택한 계좌를 이 Mac의 Keychain에 저장했습니다.')}catch(error){status('tossAccountStatus',error.message,true)}});row.append(button);box.append(row)}}catch(error){status('tossAccountStatus',error.message,true)}});
async function loadTrades(){const response=await fetch('/api/manual-trades',{cache:'no-store'});const data=await response.json();const body=document.getElementById('tradeList');body.replaceChildren();for(const trade of data.trades){const tr=document.createElement('tr');for(const value of [profileNames[trade.profile_id]||'수동 계좌',trade.trade_date,stockLabel(trade.symbol,trade.currency),trade.side==='BUY'?'매수':'매도',trade.quantity,trade.price,trade.currency]){const td=document.createElement('td');td.textContent=value;tr.append(td)}const td=document.createElement('td');const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent='삭제';button.addEventListener('click',async()=>{if(!confirm('이 수동 매매내역을 삭제할까요?'))return;try{await api('/api/manual-trades/delete',{id:trade.id});status('tradeStatus','삭제했습니다.');await loadTrades();await loadPortfolio()}catch(error){status('tradeStatus',error.message,true)}});td.append(button);tr.append(td);body.append(tr)}}
function lotFields(rows){
  const f=document.getElementById('holdingForm');
  const active=profileRows[f.elements.profile_id.value]?.broker==='esop';
  document.getElementById('lotBox').hidden=!active;
  const field=f.elements.lots;
  if(rows)field.value=rows.map(r=>[r.deposited,r.maturity,r.quantity,r.restricted,r.unit_cost,r.taxable].join(',')).join('\n');
  field.disabled=!active;
  for(const key of ['quantity','average_price'])f.elements[key].disabled=active&&!!field.value.trim();
}
document.getElementById('holdingProfiles').addEventListener('change',()=>lotFields([]));
document.getElementById('holdingForm').elements.lots.oninput=()=>lotFields();
async function loadHoldings(){lotFields();const response=await fetch('/api/manual-holdings',{cache:'no-store'});const data=await response.json();const body=document.getElementById('holdingList');body.replaceChildren();for(const row of data.holdings){const tr=document.createElement('tr');Object.assign(tr.dataset,{account:row.profile_id,symbol:row.symbol,unit:row.currency});for(const value of [profileNames[row.profile_id]||'수동 계좌',stockLabel(row.symbol,row.currency),row.currency,row.quantity,row.average_price,row.as_of]){const td=document.createElement('td');td.textContent=shown(value);tr.append(td)}const cell=document.createElement('td');for(const [label,handler] of [['수정',()=>{const f=document.getElementById('holdingForm');for(const key of ['profile_id','symbol','currency','quantity','average_price'])f.elements[key].value=row[key];lotFields(row.lots);f.elements.as_of.value=localNow();f.elements.as_of.dataset.touched='1';f.scrollIntoView({behavior:'smooth'})}],['삭제',async()=>{if(!confirm('이 보유종목을 삭제할까요?'))return;try{await api('/api/manual-holdings/delete',{profile_id:row.profile_id,symbol:row.symbol,currency:row.currency});status('holdingStatus','삭제했습니다. 계좌 입력 완료 상태가 해제되었습니다.');await loadHoldings();await loadPortfolio()}catch(error){status('holdingStatus',error.message,true)}}]]){const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=label;button.addEventListener('click',handler);cell.append(button)}tr.append(cell);body.append(tr);
  for(const lot of row.lots||[]){
    const line=body.insertRow(),td=line.insertCell();td.colSpan=7;
    td.textContent='예탁 '+lot.deposited+' · '+lot.quantity+'주 × '+lot.unit_cost.toLocaleString('ko-KR')+'원 · 담보·인출제한 '+lot.restricted+'주 · 과세대상 '+lot.taxable+'주 · 만기 '+lot.maturity;
  }
}const id=document.getElementById('holdingProfiles').value;if(id&&data.confirmed[id])status('holdingStatus',`입력 완료 · ${data.confirmed[id]}`)}
document.getElementById('holdingForm').addEventListener('submit',async event=>{event.preventDefault();const f=event.target;if(!f.elements.as_of.dataset.touched)f.elements.as_of.value=localNow();try{await api('/api/manual-holdings',Object.fromEntries(new FormData(f)));status('holdingStatus','보유종목을 저장했습니다. 계좌 입력 완료 상태가 해제되었습니다.');await loadHoldings();await loadPortfolio()}catch(error){status('holdingStatus',error.message,true)}});
document.getElementById('confirmManual').addEventListener('click',async()=>{try{await api('/api/manual-confirm',{profile_id:document.getElementById('holdingProfiles').value});status('holdingStatus','이 계좌의 입력 완료 상태를 저장했습니다.');await loadHoldings();await loadPortfolio()}catch(error){status('holdingStatus',error.message,true)}});
const tradeForm=document.getElementById('tradeForm');tradeForm.addEventListener('submit',async event=>{event.preventDefault();status('tradeStatus','저장 중…');try{await api('/api/manual-trades',Object.fromEntries(new FormData(tradeForm)));status('tradeStatus','매매내역을 이 Mac에 저장했습니다.');tradeForm.elements.quantity.value='';tradeForm.elements.price.value='';await loadTrades();await loadPortfolio()}catch(error){status('tradeStatus',error.message,true)}});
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
  const displayedTotals=scopeTotals(selected);
  const accounts=data.accounts.filter(account=>inScope(account.profile_id,selected));
  // Keep observed subtotals separate from complete broker balances.
  const subset=(ids,kind,currency)=>{
    let sum=0,seen=false;
    for(const a of accounts){
      if(a.stale||!ids.includes(a.profile_id))continue;
      const values=kind==='cash'?cashAmounts([a],currency):a.positions.filter(p=>p.currency===currency&&p.balance_status!=='needs_confirmation').map(p=>p.market_value);
      for(const value of values)if(value!=null&&Number.isFinite(Number(value))){sum+=Number(value);seen=true}
    }
    return seen?sum:null;
  };
  const ids=accounts.map(a=>a.profile_id);
  const balance=(total,kind,currency,scope=ids)=>{
    const exact=total[kind][currency];
    const value=exact??subset(scope,kind,currency);
    if(value==null)return '—';
    return Number(value).toLocaleString('ko-KR',{maximumFractionDigits:currency==='USD'?2:0})+(exact==null?' (부분)':'');
  };
  const accountBody=document.getElementById('portfolioAccounts');accountBody.replaceChildren();
  for(const account of accounts){
    const reconcile=['KRW','USD'].map(currency=>{
      const result=account.securities[currency];
      return `${currency}: ${shown(result.observed)} / 증권사 ${shown(result.broker_reported)} (${result.status==='match'?'일치':result.status==='mismatch'?'불일치':'미검증'})`;
    }).join(' · ');
    const cash=['KRW','USD'].map(currency=>{const item=account.cash[currency]||{};const value=item.status==='needs_confirmation'&&item.reference_amount!=null?`참고 ${item.reference_amount} · 합계 제외`:shown(item.amount);return `${currency} ${value} (${item.status==='entered'?'수동 입력':item.status==='reported'?'API 조회':item.status==='needs_confirmation'?'재확인 필요':'미확인'} · ${shown(item.as_of)})`}).join(' · ');
    const equityCheck=['KRW','USD'].map(currency=>{const check=account.account_reconciliation?.[currency];const basis=check?.basis?' · 정산 기준':'';return `${currency}: ${shown(check?.observed)} / 증권사 ${shown(check?.broker_reported)} (${check?.status==='match'?'일치':check?.status==='mismatch'?'불일치':'미검증'}${basis})`}).join(' · ');
    const appChecks=(account.app_checks||[]).map(check=>`${check.metric==='securities'?'종목':'계좌 총액'} ${check.currency}: ${check.status==='match'?'일치':check.status==='mismatch'?'불일치':check.status==='time_gap'?'시각 차이':check.status==='unavailable'?'비교 불가':'지난 결과'}`).join(' · ');
    addCells(accountBody,[profileNames[account.profile_id]||'계좌',account.stale?'지난 결과':account.status==='calculated'?'산출액 · 앱 대조 전':account.source==='manual'?'수동 · 미확인':'API · 부분 확인',account.as_of,reconcile,cash,equityCheck,appChecks||'대조 전',missingLabels(account).join(', ')]);
  }
  const groups=document.getElementById('portfolioGroups');groups.replaceChildren();
  for(const group of data.groups||[]){
    if(selected&&!group.profile_ids.some(pid=>inScope(pid,selected)))continue;
    if(selected?group.level!=='account':group.level==='account')continue;
    const label=group.level==='account'?'계좌':group.level==='owner'?'명의자':'증권사';
    const key=group.level==='account'?profileNames[group.key]||'계좌':group.level==='broker'?({toss:'토스증권',kis:'한국투자증권',samsung:'삼성증권',esop:'우리사주조합'}[group.key]||group.key):group.key;
    const total=group.totals;
    addCells(groups,[label,key,balance(total,'securities','KRW',group.profile_ids),balance(total,'securities','USD',group.profile_ids),balance(total,'cash','KRW',group.profile_ids),balance(total,'cash','USD',group.profile_ids),total.equity_krw,total.status==='calculated'?'산출액':'부분 조회']);
  }
  const body=document.getElementById('positionList');body.replaceChildren();
  for(const row of data.positions.filter(row=>inScope(row.profile_id,selected))){
    const denominator=Number(displayedTotals?.securities[row.currency]??subset(ids,'securities',row.currency));const value=Number(row.market_value);const weight=row.market_value!=null&&!row.stale&&Number.isFinite(denominator)&&denominator>0&&Number.isFinite(value)?`${(value/denominator*100).toFixed(2)}%`:'—';
    addCells(body,[profileNames[row.profile_id]||'계좌',row.stale?'지난 결과':row.balance_status==='needs_confirmation'?'수동 · 재확인 필요':row.source==='api'?'API 자동 조회':'수동 입력',(row.currency==='KRW'?stockLabel(row.symbol,row.currency,row.name):row.symbol+(row.name?` · ${row.name}`:'')),row.quantity,row.average_price,`${shown(row.last_price)} · ${row.source==='api'?'API 잔고':row.quote_source||'미확인'}`,row.reference_market_value!=null?`참고 ${row.reference_market_value} · 합계 제외`:row.market_value,row.unrealized_pl,weight,row.currency,row.source==='manual'?`${shown(row.input_as_of)} / 시세 ${shown(row.quote_as_of||row.quote_received_at)}`:shown(row.as_of)]);
  }
  const totals=displayedTotals;
  const summary=document.getElementById('portfolioTotals');summary.replaceChildren();
  if(!totals){summary.textContent='계좌 결과가 없습니다.';return}
  for(const [label,value] of [
    ['집계 상태',totals.status==='calculated'?'등록 계좌 산출액 · 앱 대조 전':'부분 조회 · 전체액 미확인'],
    ['전체 순자산 · KRW',totals.status==='calculated'?shown(totals.equity_krw):'미확인'],
    ['주식 평가액',`KRW ${balance(totals,'securities','KRW')} · USD ${balance(totals,'securities','USD')}`],
    ['현금',`KRW ${balance(totals,'cash','KRW')} · USD ${balance(totals,'cash','USD')}`],
    ['평가손익',`KRW ${shown(totals.unrealized_pl.KRW)} · USD ${shown(totals.unrealized_pl.USD)}`],
    ['USD/KRW 환율',`${shown(totals.fx_rate)} · ${data.fx?.source||'미확인'}`],
    ['환율 기준·조회',`${shown(data.fx?.valid_from||data.fx?.as_of)} / ${shown(data.fx?.received_at||data.fx?.as_of)}`],
  ]){const card=document.createElement('div');card.className='metric';const caption=document.createElement('small');caption.textContent=label;const detail=document.createElement('strong');detail.textContent=value;card.append(caption,detail);summary.append(card)}
  status('portfolioStatus',data.errors.length?`일부 조회 미완료: ${data.errors.map(x=>(profileNames[x.profile_id]||'시세')+' '+x.message).join('; ')}`:`조회 완료 · ${data.as_of}`);
}
document.getElementById('portfolioFilter').addEventListener('change',changeScope);
let portfolioBusy=false,analysisFailure='';
let lastPortfolioRefresh=0;
let portfolioQueued=false;
async function loadPortfolio(){
  if(portfolioBusy){portfolioQueued=true;return}
  portfolioBusy=true;txEl('reload').disabled=true;status('fresh','계좌와 시세 갱신 중…');
  lastPortfolioRefresh=Date.now();
  status('portfolioStatus','API 잔고와 수동 내역을 불러오는 중…');
  try{
    const data=await api('/api/portfolio',{});portfolioCache=data;
    for(const row of data.positions)if(row.currency==='KRW'&&row.name&&!domesticNames[row.symbol])domesticNames[row.symbol]=row.name;
    const filter=document.getElementById('portfolioFilter');const previous=filter.value;filter.replaceChildren();
    const all=document.createElement('option');all.value='';all.textContent='전체 계좌';filter.append(all);
    for(const p of Object.values(profileRows))filter.add(new Option(p.label,p.id));
    for(const group of data.groups)if(group.level!=='account'){
      const label=group.level==='broker'?'증권사 · '+brokerLabel(group.key):'명의자 · '+group.key;
      filter.add(new Option(label,group.scope));
    }
    filter.value=previous;
    if(filter.selectedIndex<0)filter.value='';
    analysisFailure='';
    drawOverview();renderPortfolio(data);drawRisk();
    if(!txEl('tx').hidden&&previous!==filter.value)openTransactions();
    if(view==='gain')loadDividends();
    analysisFailure='';
    try{await updateHistory()}catch{
      analysisFailure='기록 갱신 실패 · 이전 차트는 참고용입니다.';
      status('fresh',analysisFailure,true);
    }
  }catch(error){analysisFailure='갱신 실패 · 기존 표시값은 참고용';status('portfolioStatus',error.message,true);status('fresh',analysisFailure,true)}
  finally{txEl('reload').disabled=false;portfolioBusy=false;if(!analysisFailure)status('fresh',kst(portfolioCache?.as_of)+' 기준');drawAnalysis();if(portfolioQueued){portfolioQueued=false;loadPortfolio()}}
}
document.getElementById('loadPortfolio').addEventListener('click',loadPortfolio);
setInterval(()=>{if(!document.hidden&&Date.now()-lastPortfolioRefresh>=10*60*1000)loadPortfolio()},60*1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-lastPortfolioRefresh>=10*60*1000)loadPortfolio()});

const txEl = id => document.getElementById(id);
function resetLedger() {
  transactions=[];
  txEl('ledgerTools').open=false;
  txEl('txOverview').hidden=true;
  for (const id of ['txAt','txKrw','txUsd','txPositions','txFile']) txEl(id).value='';
  txEl('txComplete').checked=false;
  for (const id of ['txRows','txReport','txStatus','txInfo']) txEl(id).replaceChildren();
}
const kinds={BUY:'매수',SELL:'매도',DEPOSIT:'예수금 입금',WITHDRAWAL:'예수금 출금',EXCHANGE_IN:'환전 입금',
  EXCHANGE_OUT:'환전 출금',TRANSFER_IN:'이체 입금',TRANSFER_OUT:'이체 출금',DIVIDEND:'배당',INTEREST:'이자',FEE:'수수료',TAX:'세금'};
for(const [key,name] of Object.entries(kinds))txEl('txKind').add(new Option(name,key));
const journalForm=txEl('journalForm'),journalBox=txEl('journalBox');
for(const [key,label] of Object.entries(kinds))journalForm.elements.kind.add(new Option(label,key));
function journalFields(){
  const stock=['BUY','SELL'].includes(journalForm.elements.kind.value);
  journalForm.elements.symbol.required=stock;
  for(const key of ['quantity','price','fee','amount']){
    const field=journalForm.elements[key];
    field.disabled=field.parentNode.hidden=key==='amount'?stock:!stock;
  }
}
function standingAccount(p){
  return p?.mode==='manual'&&['samsung','esop'].includes(p.broker);
}
function previewTrade(){
  const f=journalForm.elements,kind=f.kind.value,unit=f.currency.value;
  const stock=['BUY','SELL'].includes(kind);
  const out=['BUY','WITHDRAWAL','EXCHANGE_OUT','FEE','TAX','TRANSFER_OUT'].includes(kind);
  const gross=stock?Number(f.quantity.value)*Number(f.price.value):Number(f.amount.value);
  const delta=(out?-gross:gross)-(stock?Number(f.fee.value):0);
  status('tradePreview',gross>0&&Number.isFinite(delta)?'거래 순액   '+(delta>0?'+':'')+amountText(delta,8)+' '+unit:'');
}
journalForm.oninput=previewTrade;
journalForm.elements.kind.onchange=()=>{journalFields();previewTrade()};
function drawBookCash(){
  const box=txEl('bookCash'),p=profileRows[scope()];
  box.replaceChildren();
  if(!p?.authorized)return;
  const a=portfolioCache?.accounts.find(a=>a.profile_id===scope());
  if(!a||a.stale){box.append(node('p','최신 잔고 조회 대기'));return}
  const manual=standingAccount(p);
  for(const c of ['KRW','USD']){
    const item=a.cash[c],line=node('div',''),value=total(cashAmounts([a],c));
    const source=manual?'수동':item?.status==='entered'?'앱 대조':'API';
    line.className='pair';
    line.append(node('span',c+' 예수금'),node('strong',value==null?'미확인':amountText(value,8)+' · '+source));
    box.append(line);
    if(manual){
      const delta=Number(item?.change||0);
      const start=item?.opening==null?'시작 잔액 미입력':'시작 '+amountText(item.opening,8)+' ('+
        new Date(item.as_of).toLocaleDateString('sv-SE',{timeZone:'Asia/Seoul'})+')';
      box.append(node('small',start+'  ·  거래 증감 '+(delta>0?'+':'')+amountText(delta,8)));
    }
  }
  if(p.mode==='api'&&p.broker==='toss')box.append(node('p','토스 API는 매수가능액만 제공합니다. 예수금은 증권사 앱에서 확인한 뒤 아래에서 입력하세요.'));
}

function editJournal(row){
  journalForm.reset();
  journalForm.dataset.key=row?.journal_id||'';
  const p=profileRows[scope()],applies=standingAccount(p)&&(!row||row.applied);
  if(p?.broker==='esop')journalForm.elements.currency.value='KRW';
  status('journalPolicy',applies?'거래일 순으로 보유량과 예수금에 반영합니다. 같은 날은 입력 순서이며 매수 수수료는 평단에 포함됩니다. 시작 잔고에 포함된 거래는 제외하세요.':'기록 전용 · 잔고와 검산 성과에 합산하지 않습니다.');
  journalForm.elements.trade.value=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Seoul'});
  if(row)for(const field of journalForm.elements){
    if(row[field.name]!=null)field.value=field.name==='amount'?String(row.amount).replace(/^-/,''):row[field.name];
  }
  journalFields();previewTrade();
  status('journalMessage','');
  journalBox.open=!!row;
  journalBox.querySelector('summary').textContent=(row?'거래 수정':'＋ 수동 거래 등록')+' · '+scopeLabel();
  if(row)journalBox.scrollIntoView({block:'center'});
}
txEl('journalCancel').onclick=()=>editJournal(null);
async function submitJournal(payload){
  const submit=journalForm.querySelector('[type=submit]');
  if(submit.disabled)return;
  submit.disabled=true;
  const profile=scope();
  try{
    const result=await api('/api/journal',{...payload,profile});
    if(result.applied){
      status('txStatus','잔고 갱신 중…');
      loadPortfolio();
    }
    if(profile!==scope())return;
    editJournal(null);
    await ledgerAction('list');
    if(profile===scope())status('txStatus',(payload.action==='delete'?'삭제':'저장')+' 완료 · '+txEl('txStatus').textContent);
  }catch(e){status('txStatus',e.message,true);status('journalMessage',e.message,true)}
  finally{submit.disabled=false}
}
journalForm.onsubmit=e=>{
  e.preventDefault();
  submitJournal({...Object.fromEntries(new FormData(journalForm)),action:'save',journal_id:journalForm.dataset.key});
};
let skipped=0,ledgerFailed=false;
function renderTransactions(){
  const body=txEl('txRows'),q=txEl('txQuery').value.trim().toUpperCase(),kind=txEl('txKind').value;
  body.replaceChildren();
  const rows=transactions.filter(r=>(!kind||r.kind===kind||r.kind===kinds[kind])&&
    [r.symbol,stockLabel(r.symbol,r.currency)].join(' ').toUpperCase().includes(q));
  for(const r of rows){
    const name=stockLabel(r.symbol,r.currency);
    addCells(body,[profileNames[r.profile||scope()],r.trade,r.settlement,kinds[r.kind]||r.kind,
      !r.symbol||name===r.symbol?name:name+' '+r.symbol,r.quantity,r.currency,r.amount,
      shown(r.state)+(r.repeated?' · API 반복 확인':r.duplicate?' · 중복 후보':''),r.source]);
    if(r.journal_id&&r.profile===scope()){
      const cell=body.lastElementChild.lastElementChild;
      const edit=node('button','수정'),remove=node('button','삭제');
      edit.onclick=()=>editJournal(r);
      remove.className='secondary';
      remove.onclick=()=>{if(confirm(r.applied?'거래를 삭제하고 보유잔고와 예수금을 다시 계산할까요?':'선택한 수동 거래 기록을 삭제할까요?'))submitJournal({action:'delete',journal_id:r.journal_id})};
      cell.append(node('br',''),edit,remove);
    }
  }
  status('txStatus',(ledgerFailed?'원장 조회 실패 · 수동 기록만 표시 · ':'')+rows.length+'건 · 명세서 확인 '+rows.filter(r=>r.state==='명세서 대조 완료').length+'건'+
    (skipped?' · 권한 미확인 '+skipped+'계좌 제외':''));
}
txEl('txQuery').oninput=txEl('txKind').onchange=renderTransactions;
txEl('pickJournal').onclick=()=>{
  txEl('choose').click();txEl('scopeTabs').firstElementChild.click();
  drawer.addEventListener('close',()=>{
    if(!txEl('tx').hidden&&!journalBox.hidden)journalBox.open=true;
  },{once:true});
};
txEl('backTx').onclick=()=>route('tx');
for(const [button,panel,field] of [['editStock','stocks','holdingProfiles'],['editCash','cash','manualCashProfiles']]){
  txEl(button).onclick=()=>{
    if(txEl(field).value!==scope())txEl(field).form.reset();
    route('portfolioPage');
    registration(panel);
    const select=txEl(field);
    if(select.value!==scope()){
      select.value=scope();
      select.dispatchEvent(new Event('change'));
    }
  };
}
function openTransactions(){
  resetLedger();
  const account=profileRows[scope()];
  drawBookCash();
  status('editStock',standingAccount(account)?'시작 보유잔고':'보유잔고 수정');
  status('editCash',standingAccount(account)?'시작 예수금':'예수금 잔액 수정');
  journalBox.hidden=!account?.authorized;
  txEl('pickJournal').hidden=!journalBox.hidden;
  txEl('editStock').hidden=account?.mode!=='manual';
  txEl('adjustBalance').hidden=journalBox.hidden||(account.mode!=='manual'&&account.broker!=='toss');
  editJournal(null);
  ledgerAction('list');
}
for(const button of document.querySelectorAll('#tx button[data-action]'))button.onclick=()=>ledgerAction(button.dataset.action);
async function ledgerAction(action) {
  const profile=scope(),single=!!profileRows[profile]?.authorized;
  txEl('ledgerTools').hidden=!single;
  if(!single&&action!=='list')return;
  if(!single)action='list_scope';
  transactions=[];skipped=0;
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
  txEl('statement').hidden=profileRows[profile]?.mode!=='manual';
  txEl('statementResult').replaceChildren();
  txEl('approve').hidden=true;
  if(!single)status('txBasis','토스는 결제일, 한투는 주문일, 수동은 입력일 기준입니다. 수동 거래 등록·동기화·CSV·검산은 상단에서 권한이 확인된 개별 계좌를 선택하세요.');
  const controls=document.querySelectorAll('#tx input,#tx select,#tx button,#tx textarea,#dock button,header button:not(:disabled)');
  controls.forEach(el=>el.disabled=true);
  status('txStatus','처리 중…');
  txEl('txReport').replaceChildren();
  txEl('txRows').replaceChildren();
  try {
    const data={action,profile,start:txEl('txStart').value,end:txEl('txEnd').value};
    if(action==='approve'){
      if(!confirm('해당 구간의 명세서 전체, 체결 순서, 비용, 결제 완료 및 누락 없음을 직접 대조했습니까?'))throw Error('확정 취소');
      data.proof=txEl('approve').dataset.proof;
    }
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
    let value;
    ledgerFailed=false;
    try{value=await api('/api/ledger',data)}
    catch(error){
      if(!['list','list_scope'].includes(action))throw error;
      ledgerFailed=true;
      value={rows:[]};
    }
    ledgerKey='';historyKey='';
    const manual=action==='executions'?[]:(portfolioCache?.trades||[]).filter(t=>
      profileRows[t.profile_id]?.authorized&&inScope(t.profile_id,profile)&&
      (!data.start||t.trade_date>=data.start)&&(!data.end||t.trade_date<=data.end)
    ).map(t=>({profile:t.profile_id,trade:t.trade_date,kind:t.side,symbol:t.symbol,quantity:t.quantity,
      currency:t.currency,amount:null,state:'미검증 · 단가 '+t.price+' · 비용 '+t.fee,source:'수동 입력'}));
    const journal=action==='executions'?[]:(await api('/api/journal',{action:'list',profile})).rows||[];
    const entries=journal.filter(r=>(!data.start||r.trade>=data.start)&&(!data.end||r.trade<=data.end))
      .map(r=>({...r,source:'수동 기록',state:(r.applied?'잔고 반영 · 미검산':'잔고 반영 제외')+(r.price!=null?' · 단가 '+r.price+' · 비용 '+r.fee:'')}));
    transactions=value.rows.concat(manual,entries).sort((a,b)=>(b.trade||b.settlement||'').localeCompare(a.trade||a.settlement||''));
    skipped=value.skipped||0;
    renderTransactions();
    if(ledgerFailed)return;
    if(!single)return;
    if(value.statement){
      const {proof,confirmed,totals}=value.statement;
      txEl('approve').dataset.proof=proof;txEl('approve').hidden=confirmed;
      const labels={realized:'매매 실현손익',sold_cost:'매도원가',BUY:'매수',SELL:'매도',DIVIDEND:'배당',INTEREST:'이자',FEE:'수수료',TAX:'세금',DEPOSIT:'예수금 입금',WITHDRAWAL:'예수금 출금'};
      txEl('statementResult').textContent=[confirmed?'사용자 확인 완료':'잠정 · 직접 확인 필요','투자 분석용 · 별도 비용 차감 전 · 세무용 제외',...Object.entries(totals).map(([c,t])=>c+' '+Object.entries(t).map(([k,v])=>labels[k]+' '+v).join(' · '))].join('\n');
    }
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
    if(value.result) {
      const r=value.result;
      const labels={BUY:'매수',SELL:'매도',DEPOSIT:'예수금 입금',WITHDRAWAL:'예수금 출금',
        EXCHANGE_IN:'환전 입금',EXCHANGE_OUT:'환전 출금',TRANSFER_IN:'이체 입금',TRANSFER_OUT:'이체 출금',
        DIVIDEND:'배당',INTEREST:'이자',FEE:'수수료',TAX:'세금'};
      const activity=Object.entries(r.activity).map(([kind,n])=>[
        labels[kind]||kind,n+'건'].join(' ')).join(' · ');
      const lines=['잠정 검산 · '+r.observed_at,activity?'기준 이후 관측 · '+activity:'기준 이후 새로 관측된 거래 없음',
        '기초 / 예상 / 증권사 / 차이(예상 − 증권사)'];
      const checks=[...Object.entries(r.cash),...r.positions.map(p=>[stockLabel(p.symbol,p.currency)+' '+p.currency,p])];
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
  finally {controls.forEach(el=>el.disabled=false);journalFields()}
}

// Dashboard views share the same portfolio observation.
let book=null;
const won=v=>v==null?'미확인':Number(v).toLocaleString('ko-KR',{maximumFractionDigits:0})+'원';
const pct=v=>v==null?'—':(v*100).toFixed(2)+'%';
const kst=v=>v?new Date(v).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'}):'—';
function node(tag,value){
  const el=document.createElement(tag);el.textContent=value;return el;
}
function route(page,pop=false){
  if(!analysis.hidden){
    ledgerKey='';
    if(!pop)history.replaceState(null,'',location.pathname);
    view='home';analysis.hidden=true;
  }
  for(const button of document.querySelectorAll('nav button')){
    const active=button.dataset.page===page;
    txEl(button.dataset.page).hidden=!active;
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
  }
  txEl('extras').open=false;
  pageHeading(page);
  window.scrollTo(0,0);
  if(page==='overview'&&portfolioCache)drawOverview();
  if(page==='portfolioPage'&&scope()){
    const selected=txEl('holdingProfiles');
    if(profileRows[scope()]?.mode==='manual'&&selected.value!==scope()&&!txEl('holdingForm').elements.symbol.value){
      selected.value=scope();lotFields([]);
    }
  }
  if(page==='tx')openTransactions();else resetLedger();
  if(page==='company')loadCompanies();
  if(page==='positions'){
    txEl('composition').append(txEl('mixPage'));
    txEl('mixPage').hidden=false;
    drawTable();drawAnalysis();
  }
  if(page==='market'&&book)loadQuotes();
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>route(b.dataset.page));
document.documentElement.classList.toggle('light',localStorage.theme==='light');
txEl('theme').onclick=()=>{localStorage.theme=document.documentElement.classList.toggle('light')?'light':'dark';
  document.querySelectorAll('.forecast [aria-pressed=true]').forEach(b=>b.click());
  if(portfolioCache)drawOverview()};
txEl('reload').onclick=async()=>{if(!txEl('company').hidden)return loadCompanies();await loadPortfolio();if(!txEl('tx').hidden)await ledgerAction('list')};
// The selected account is shared by the summary, chart, table and balance details.
const scope=()=>txEl('portfolioFilter').value;
const brokerLabel=key=>({kis:'한국투자증권',toss:'토스증권',samsung:'삼성증권',esop:'우리사주조합'})[key]||key;
const scopeLabel=()=>txEl('portfolioFilter').selectedOptions[0]?.text||'전체 계좌';
const scopeGroup=id=>portfolioCache?.groups.find(g=>(g.scope||g.key)===id);
const scopeTotals=id=>id?scopeGroup(id)?.totals:portfolioCache?.totals;
const inScope=(pid,id=scope())=>!id||pid===id||!!scopeGroup(id)?.profile_ids.includes(pid);
let selectedAccount='',transactions=[];
function chooseScope(id){
  drawer.close();
  txEl('portfolioFilter').value=id;
  changeScope();
}
let currentRows=[];
const amountText=(n,digits=2)=>n==null?'—':Number(n).toLocaleString('ko-KR',{maximumFractionDigits:digits});
const signed=n=>n==null?'—':(n>0?'+':'')+won(n);
const tone=n=>n>0?'up':n<0?'down':'';
function total(values){
  return values.length&&values.every(v=>v!=null&&Number.isFinite(Number(v)))?values.reduce((a,v)=>a+Number(v),0):null;
}
const priceSeries=new Map();
let view='home',showPrices=false,divData=null,divRequest=0;
let allTime=false,ascending=false,showReturns=false;
const drawer=txEl('drawer');
function manageAccount(mode,id){
  drawer.close();
  if(id){selectedAccount=id;chooseScope(id)}
  route('portfolioPage');registration(mode);
  if(id){txEl('editProfiles').value=id;fillEdit();txEl('editBox').open=true;txEl('editBox').scrollIntoView()}
}
let drawerLevel='account';
for(const b of txEl('scopeTabs').children)b.onclick=()=>{
  drawerLevel=b.dataset.level;drawAccounts();txEl('scopes').scrollTop=0;
};
txEl('choose').onclick=()=>{
  drawerLevel=scopeGroup(scope())?.level||'account';showReturns=false;if(portfolioCache)drawAccounts();drawer.showModal()};
drawer.onclick=e=>{if(e.clientX>=drawer.getBoundingClientRect().right)drawer.close()};
txEl('closeDrawer').onclick=()=>drawer.close();
txEl('manage').onclick=()=>manageAccount('accounts');
txEl('createAccount').onclick=()=>manageAccount('auto');
txEl('returns').onclick=()=>{showReturns=!showReturns;if(portfolioCache)drawAccounts()};
txEl('daySummary').onclick=()=>{
  const m=txEl('method');m.hidden=!m.hidden;
  txEl('daySummary').setAttribute('aria-expanded',String(!m.hidden));
};
txEl('gainMode').onclick=()=>{
  allTime=!allTime;status('gainMode',allTime?'평가손익':'일간 변동');
  txEl('gainMode').setAttribute('aria-pressed',String(allTime));drawTable();
};
txEl('order').onclick=()=>{ascending=!ascending;drawTable()};
txEl('clearSearch').onclick=()=>{txEl('search').value='';drawTable()};
for(const b of txEl('dock').children)b.onclick=()=>{
  const page=b.dataset.go;
  if(page==='gain'){route('overview');openAnalysis('gain');return}
  if(page==='portfolioPage')registration('accounts');
  route(page);
};
txEl('preferences').onclick=()=>route('settings');
txEl('mixOpen').onclick=()=>openAnalysis('mix');
txEl('seeAll').onclick=()=>route('positions');
txEl('currency').onchange=drawTable;
txEl('homePeriod').onchange=homeTrend;
function pageHeading(page){
  const titles={company:'기업분석',overview:'자산',positions:'포트폴리오',gain:'성과',portfolioPage:'계좌',tx:'거래내역',
    performance:'전체 계좌 성과 검산',portfolio:'잔고 상세',settings:'환경설정',assets:'자산 추이',mix:'자산 구성'};
  status('pageTitle',titles[page]||'JIA');
  const current=({mix:'overview',assets:'overview',performance:'gain',portfolio:'overview'})[page]||page;
  for(const b of txEl('dock').children)b.setAttribute('aria-pressed',String(b.dataset.go===current));
}
function cashAmounts(accounts,c){
  return accounts.filter(a=>!a.stale&&a.cash[c]?.amount!=null&&['reported','entered'].includes(a.cash[c].status)).map(a=>a.cash[c].amount);
}
function drawAccounts(){
  const data=portfolioCache,tabs=txEl('scopes'),scroll=tabs.scrollTop;
  tabs.replaceChildren();
  for(const b of txEl('scopeTabs').children)b.setAttribute('aria-pressed',String(b.dataset.level===drawerLevel));
  status('scopeName',scopeLabel());
  txEl('returns').setAttribute('aria-pressed',String(showReturns));
  for(const opt of txEl('portfolioFilter').options){
    const id=opt.value,p=profileRows[id],rows=showReturns?groupPositions(data,id):[];
    if(id&&(scopeGroup(id)?.level||'account')!==drawerLevel)continue;
    const accounts=data.accounts.filter(a=>inScope(a.profile_id,id));
    const nav=scopeTotals(id)?.equity_krw;
    const stock=data.risk.slices.filter(s=>inScope(s.profile,id)).map(s=>s.value);
    const cash=cashAmounts(accounts,'KRW');
    if(Number(data.totals.fx_rate)>0)cash.push(...cashAmounts(accounts,'USD').map(v=>v*data.totals.fx_rate));
    const amount=nav??total([...stock,...cash]);
    const row=node('div',''),b=node('button',''),title=node('span',opt.text);
    if(p){
      if(Object.values(profileRows).some(other=>other.id!==id&&other.label===p.label))
        title.append(node('small',[brokerLabel(p.broker),p.account_masked].filter(Boolean).join(' ')));
      title.append(node('small',p.mode==='manual'?'수동':'API'));
    }
    else if(id)title.append(node('small',scopeGroup(id).profile_ids.length+'계좌'));
    const icon=node('b',({toss:'토',kis:'한',samsung:'삼',esop:'우'})[p?.broker]||(id?'계':'↗'));
    icon.className='emblem '+(p?.broker||'jia');
    const base=total(rows.map(r=>r.invested)),gain=total(rows.map(r=>r.partial?null:r.profit));
    const result=node('strong',showReturns?(base>0&&gain!=null?'평가 '+pct(gain/base):'미확인'):
      won(amount)+(nav==null&&amount!=null?' · 소계':''));
    if(showReturns)result.className=tone(gain);
    b.append(icon,title,result);b.setAttribute('aria-pressed',String(scope()===id));
    b.onclick=()=>chooseScope(id);
    row.append(b);
    if(p){
      const edit=node('button','•••');edit.setAttribute('aria-label',opt.text+' 편집');
      edit.onclick=()=>manageAccount('accounts',id);row.append(edit);
    }
    tabs.append(row);
  }
  tabs.scrollTop=scroll;
}
function gainText(change,base){
  return change==null?'—':signed(change)+(base>0?' ('+(change>0?'+':'')+pct(change/base)+')':'');
}
function drawSummary(selected){
  const rows=currentRows.filter(r=>r.day!=null);
  const partial=rows.length<currentRows.length||portfolioCache.errors.some(e=>!e.profile_id||inScope(e.profile_id));
  const change=total(rows.map(r=>r.day)),base=total(rows.map(r=>r.dayBase));
  const result=node('strong',change==null?'비교 대기':gainText(change,base));result.className=tone(change);
  txEl('daySummary').replaceChildren(result,node('span',partial&&rows.length?'일간 평가 변동 일부 ⓘ':'일간 평가 변동 ⓘ'));
  status('method','일간 평가 변동은 전일 마지막 기록('+kst(portfolioCache.marks?.at)+') 대비 수량이 같은 보유주식의 원화 평가 변동입니다. 환율 변동을 포함하며 매매·분할은 보정하지 않습니다. 평가손익은 보유분 평가손익입니다. — 표시는 비교 자료 부족입니다.');
  const money=txEl('moneyRows');money.replaceChildren();
  for(const c of ['KRW','USD']){
    const values=cashAmounts(selected,c),amount=total(values);
    const line=node('div',''),icon=node('b',c==='USD'?'$':'₩');icon.className='emblem '+c;
    line.append(icon,node('span',c==='USD'?'달러':'원화'),node('strong',amount==null?'미확인':
      (c==='USD'?'$'+amountText(amount):won(amount))+(values.length<Object.keys(profileRows).filter(pid=>inScope(pid)).length?' · 일부':'')));
    money.append(line);
  }
}
function priceMode(yes){
  showPrices=yes;
  txEl('values').setAttribute('aria-pressed',String(!yes));txEl('quotesView').setAttribute('aria-pressed',String(yes));
  txEl('priceNote').hidden=!yes;
  txEl('gainMode').hidden=yes;
  drawTable();
}
txEl('values').onclick=()=>priceMode(false);
txEl('quotesView').onclick=()=>priceMode(true);
txEl('quickAdd').onclick=()=>{
  const id=scope(),manual=profileRows[id]?.mode==='manual';
  route('portfolioPage');
  registration(manual?'stocks':'auto');
  if(manual&&txEl('holdingProfiles').value!==id){
    txEl('holdingForm').reset();txEl('holdingProfiles').value=id;lotFields([]);
    txEl('holdingForm').elements.as_of.value=localNow();
  }
};
function cashPanel(selected){
  const panel=txEl('cashBreakdown');panel.replaceChildren();
  for(const a of selected){
    const line=node('div','');line.className='pair';
    line.append(node('strong',profileNames[a.profile_id]));
    for(const c of ['KRW','USD']){
      const item=a.cash[c],ok=!a.stale&&['entered','reported'].includes(item?.status)&&item.amount!=null;
      line.append(node('span',c+' '+(ok?amountText(item.amount)+(item.status==='entered'?' · 수동':' · API'):'미확인')));
    }
    panel.append(line);
    if(a.broker==='toss'&&a.source==='api'&&['KRW','USD'].some(c=>a.cash[c]?.amount==null))
      panel.append(node('small','토스 API는 예수금 미제공 · 거래내역에서 앱 잔액 입력'));
  }
  panel.append(node('small','예수금 기준 · 매수가능액과 미결제금은 별도입니다.'));
}
function quoteLine(el,first,r,money){
  el.classList.add('quoteRow');
  const points=priceSeries.get([r.quoteProfile,r.currency,r.symbol].join(':'))||[];
  const diff=r.local;
  const graph=node('span',''),price=node('span',money(r.price)),delta=node('small',(diff>0?'+':'')+pct(diff));
  delta.className=tone(diff);
  if(points.length>=2&&Number(points.at(-1)[4])===Number(r.price)){
    const canvas=node('canvas','');canvas.width=300;canvas.height=64;
    const ctx=canvas.getContext('2d'),series=points.map(p=>Number(p[4]));
    const hi=Math.max(...series),lo=Math.min(...series);
    ctx.strokeStyle=getComputedStyle(document.documentElement).getPropertyValue(diff>0?'--plus':diff<0?'--minus':'--dim');
    ctx.lineWidth=5;ctx.beginPath();
    const start=Date.parse(points[0][3]),end=Date.parse(points.at(-1)[3]);
    series.forEach((v,i)=>{
      const x=3+294*(Date.parse(points[i][3])-start)/(end-start||1);
      const y=hi===lo?32:5+54*(hi-v)/(hi-lo);
      if(i===0||Date.parse(points[i][3])-Date.parse(points[i-1][3])>1800000)ctx.moveTo(x,y);
      else ctx.lineTo(x,y);
      ctx.fillRect(x-2,y-2,4,4);
    });
    ctx.stroke();graph.append(canvas);
    graph.title=kst(points[0][3])+' ~ '+kst(points.at(-1)[3]);
    canvas.setAttribute('aria-label',graph.title);
  }else graph.textContent='기록 대기';
  price.append(delta);el.append(first,graph,price);
}
async function loadDividends(){
  const request=++divRequest;
  divData=null;txEl('divRows').replaceChildren();txEl('divChart').replaceChildren();
  status('divSum','조회 중…');status('divHint','');
  try{
    const data=await api('/api/dividends',{});
    if(request!==divRequest)return;
    divData=data;
    const year=txEl('divYear'),previous=year.value;
    const years=new Set([new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Seoul'}).slice(0,4),...data.months.map(x=>x[1].slice(0,4))]);
    year.replaceChildren(...[...years].sort().reverse().map(y=>new Option(y+'년',y)));
    if(years.has(previous))year.value=previous;
    drawDividends();
  }catch{if(request===divRequest)status('divSum','원장 조회 실패',true)}
}
function drawDividends(){
  if(!divData)return;
  const c=txEl('divCurrency').value,id=scope(),year=txEl('divYear').value;
  const values=Array(12).fill(null);
  const list=txEl('divRows'),chart=txEl('divChart');list.replaceChildren();chart.replaceChildren();
  const rows=divData.months.filter(([pid,m,unit])=>inScope(pid,id)&&unit===c&&m.startsWith(year));
  for(const [pid,m,,v] of rows){
    const i=Number(m.slice(-2))-1;
    values[i]=(values[i]||0)+Number(v);
    const line=node('div','');line.className='pair';
    line.append(node('span',m+' · '+profileNames[pid]),node('strong',amountText(v)+' '+c));list.append(line);
  }
  const pending=Object.entries(divData.pending).filter(([pid])=>inScope(pid,id)).reduce((n,[,v])=>n+v,0);
  status('divSum',rows.length?amountText(total(values.filter(x=>x!=null)))+' '+c:'이 기간에 확정된 배당 기록이 없습니다.');
  status('divHint','전체 기간 검토 대기 '+pending+'건 · 원장에 확정된 입금만 표시합니다. 누락된 월은 0으로 계산하지 않습니다.');
  chart.hidden=!rows.length;
  if(!rows.length)return;
  const max=Math.max(...values);
  values.forEach((v,i)=>{
    const col=node('span',''),bar=node('canvas','');bar.width=60;bar.height=116;
    const ctx=bar.getContext('2d');
    if(v!=null){
      ctx.fillStyle=getComputedStyle(chart).getPropertyValue('--accent');
      ctx.fillRect(8,116-v/max*116,44,v/max*116);
    }
    col.title=v==null?'미확인':amountText(v)+' '+c;
    col.append(bar,node('span',(i+1)+'월'));chart.append(col);
  });
}
txEl('divCurrency').onchange=txEl('divYear').onchange=drawDividends;

function manualLabel(rows){
  const count=rows.filter(p=>p.source==='manual').length;
  return count===0?'':count===rows.length?' · 수동':' · 수동 포함';
}
function groupPositions(data,id){
  const groups=new Map();
  const byProfile=new Map((data.marks?.rows||[]).map(m=>[[m.profile,m.currency,m.symbol].join(':'),m]));
  for(const row of data.positions){
    if(!inScope(row.profile_id,id))continue;
    const key=row.currency+'-'+row.symbol;
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(row);
  }
  return [...groups.entries()].map(([key,rows])=>{
    const {symbol,currency}=rows[0];
    const valid=rows.filter(p=>!p.stale&&p.balance_status!=='needs_confirmation');
    const rate=currency==='KRW'?1:Number(data.totals.fx_rate)||null;
    const quantity=total(valid.map(p=>p.quantity));
    const cost=total(valid.map(p=>p.average_price==null||p.quantity==null?null:p.average_price*p.quantity));
    const priced=valid.filter(p=>p.market_value!=null&&rate);
    const value=total(priced.map(p=>p.market_value*rate));
    const profit=total(priced.map(p=>p.unrealized_pl==null?null:p.unrealized_pl*rate));
    const quote=valid.filter(p=>p.last_price!=null).sort((a,b)=>Date.parse(b.quote_received_at||b.as_of)-Date.parse(a.quote_received_at||a.as_of))[0];
    const price=quote?.last_price??null;
    const invested=total(priced.map(p=>p.cost!=null?Number(p.cost)*rate:
      p.average_price!=null&&p.quantity!=null?Number(p.average_price)*Number(p.quantity)*rate:null));
    const marks=rows.map(p=>valid.includes(p)&&byProfile.get([p.profile_id,currency,symbol].join(':')));
    const day=total(marks.map(m=>m?.change)),dayBase=total(marks.map(m=>m?.basis));
    const local=marks[rows.indexOf(quote)]?.local;
    return {key,rows,symbol,currency,day,dayBase,local,quoteProfile:quote?.profile_id,invested,return:invested>0&&profit!=null?profit/invested:null,name:stockLabel(symbol,currency,rows[0].name),quantity,price,value,profit,
      partial:priced.length!==rows.length,average:quantity&&cost!=null?cost/quantity:null};
  });
}
function drawOverview(){
  if(!portfolioCache)return;
  const {risk,totals,as_of,errors,accounts,fx}=portfolioCache;
  const id=scope(),selected=accounts.filter(a=>inScope(a.profile_id,id));
  drawAccounts();
  currentRows=groupPositions(portfolioCache,id);
  const slices=risk.slices.filter(s=>inScope(s.profile,id));
  const equity=scopeTotals(id)?.equity_krw;
  const stock=total(slices.map(s=>s.value))??(scopeTotals(id)?.observed_securities_krw);
  const money=[];
  for(const a of selected.filter(a=>!a.stale)){
    for(const [c,cash] of Object.entries(a.cash)){
      const rate=c==='KRW'?1:c==='USD'?Number(totals.fx_rate):null;
      if(rate&&cash.amount!=null&&['entered','reported'].includes(cash.status))money.push(rate*cash.amount);
    }
  }
  const cash=total(money),profit=total(currentRows.map(x=>x.profit).filter(v=>v!=null));
  const subtotal=total([stock,cash].filter(v=>v!=null));
  const profitable=currentRows.filter(r=>r.profit!=null&&r.value!=null);
  const basis=total(profitable.map(r=>r.invested));
  const gainRate=basis>0?profit/basis:null;
  cashPanel(selected);drawSummary(selected);
  if(!txEl('tx').hidden)drawBookCash();
  const cards=txEl('overviewTotals');cards.replaceChildren();
  for(const [label,value,note,color] of [
    [equity==null?'확인 자산 소계':'순자산',won(equity??subtotal),equity==null?'미확인 잔고 제외':'증권사 대조 전'],
    ['주식 평가액',won(stock),currentRows.filter(x=>x.value!=null).length+'개 종목 · 원화 환산'],
    ['예수금',won(cash),equity>0&&cash!=null?'현금 비중 '+pct(cash/equity):'확인된 통화만 합산'],
    ['평가손익',signed(profit),gainRate==null?'평가수익률 미확인':'평가수익률 '+pct(gainRate),tone(profit)]
  ]){
    const card=node('div','');card.className='metric';
    const strong=node('strong',value);strong.className=color||'';
    card.append(node('small',label),strong,node('span',note));cards.append(card);
  }
  const hero=cards.firstElementChild,panel=txEl('cashBreakdown');
  hero.tabIndex=0;hero.setAttribute('role','button');hero.setAttribute('aria-controls','cashBreakdown');
  hero.setAttribute('aria-expanded',String(!panel.hidden));
  const caption=hero.querySelector('small');
  caption.textContent=equity==null?'확인 자산 소계 · 미확인 제외':'순자산 · 앱 대조 전';
  hero.append(caption);
  cards.classList.toggle('expanded',!panel.hidden);
  hero.onclick=()=>{panel.hidden=!panel.hidden;cards.classList.toggle("expanded",!panel.hidden);hero.setAttribute('aria-expanded',String(!panel.hidden))};
  hero.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();hero.click()}};
  status('fresh',analysisFailure||(portfolioBusy?'계좌와 기록 갱신 중…':kst(as_of)+' 기준'),!!analysisFailure);
  status('overviewFx','USD/KRW '+amountText(totals.fx_rate)+' · 원화 기준');
  status('exchange','USD/KRW '+shown(totals.fx_rate)+' · '+shown(fx?.source)+' · '+kst(fx?.received_at||fx?.as_of));
  const alerts=txEl('alerts');alerts.replaceChildren();
  for(const a of selected){
    const issues=missingLabels(a,true);
    if(issues.length)alerts.append(node('p',profileNames[a.profile_id]+' · '+issues.join(' / ')));
  }
  if(!selected.length)alerts.append(node('p',Object.keys(profileRows).length?'잔고 조회 실패 · 연결 확인 필요':'계좌 메뉴에서 계좌를 추가하세요.'));
  for(const e of errors)if(!e.profile_id||inScope(e.profile_id,id))alerts.append(node('p',e.message));
  txEl('caveats').hidden=!alerts.childNodes.length;
  txEl('addFirst').hidden=Object.keys(profileRows).length>0;
  status('reviewLabel','확인할 잔고 및 연결 상태 ('+alerts.childNodes.length+')');
  reviewManual();drawWorkspace(stock,cash,selected);
  drawTable();drawAnalysis();
}
function changeScope(){
  allocationKey=null;
  if(!portfolioCache)return;
  if(!txEl('tx').hidden)openTransactions();
  if(!txEl('portfolioPage').hidden)registration('accounts');
  if(scope()&&!txEl('performance').hidden){route('overview');openAnalysis('gain')}
  renderPortfolio(portfolioCache);drawOverview();
}
function drawTable(){
  const body=txEl('holdings'),sort=txEl('sort').value;
  const expanded=new Set([...body.querySelectorAll('details[open]')].map(el=>el.dataset.key));
  body.replaceChildren();
  const query=txEl('search').value.trim().toLowerCase();
  const rows=currentRows.filter(r=>(!txEl('currency').value||r.currency===txEl('currency').value)&&(r.symbol+' '+r.name+' '+(r.rows[0].name||'')+' '+r.currency).toLowerCase().includes(query));
  status('order',({value:'평가액',name:'이름',profit:'평가손익',day:'일간 변동',return:'평가수익률'})[sort]+(ascending?' ↑':' ↓'));
  rows.sort((a,b)=>{
    if(a[sort]==null||b[sort]==null)return Number(a[sort]==null)-Number(b[sort]==null);
    return (ascending?-1:1)*(sort==='name'?b.name.localeCompare(a.name,'ko'):b[sort]-a[sort]);
  });
  status('assetCount',rows.length+'개');
  const pending=pendingRows(rows.flatMap(r=>r.rows));
  txEl('positionHint').hidden=!pending.length;
  status('positionHint','수동 등록 '+pending.length+'건 · 재확인 수량은 평가액과 비중에서 제외됩니다. 종목을 펼쳐 계좌별로 확인하세요.');
  const denominator=total(currentRows.map(r=>r.value).filter(v=>v!=null));

  function line(r,tag,label){
    const el=node(tag,'');el.className='position'+(label?' child':'');
    const money=n=>n==null?'—':(r.currency==='USD'?'$':'₩')+amountText(n,r.currency==='USD'?4:2);
    const first=node('span',''),name=node('span',label||r.name);
    const mark=node('b',r.name.slice(0,2).toUpperCase());mark.setAttribute('aria-hidden','true');
    mark.className='emblem dot'+([...r.symbol].reduce((n,c)=>n+c.charCodeAt(0),0)%5);
    first.title=label||r.name;
    const pending=pendingRows(r.rows),only=pending.length===r.rows.length;
    const sub=only?'등록 '+amountText(total(pending.map(p=>p.quantity)),8)+'주':r.partial?(r.rows.every(x=>x.stale)?'지난 잔고 · 제외':'일부 평가 제외'):showPrices?money(r.average):amountText(r.quantity,6)+'주';
    first.append(mark,name,node('small',sub+manualLabel(r.rows)));
    if(showPrices){quoteLine(el,first,r,money);return el}
    const value=node('span',r.value==null?'—':won(r.value));
    if(only){
      value.textContent='재확인 필요';
      value.append(node('small',pending.length===1?'참고 '+referenceText(pending[0]):'합계 제외'));
      el.append(first,value);return el;
    }
    const gain=allTime?r.profit:r.day;
    const result=node('small',gainText(gain,allTime?r.invested:r.dayBase));result.className=tone(gain);
    value.append(result);el.append(first,value);
    return el;
  }
  for(const row of rows){

    const d=node('details','');d.dataset.key=row.key;d.open=expanded.has(row.key);d.append(line(row,'summary'));
    if(row.rows.length===1){
      const x=row.rows[0],unit=x.currency==='USD'?'USD':'KRW';
      const info=node('p',[profileNames[x.profile_id],x.source==='manual'?'수동':'API',
        '수량 '+amountText(x.quantity,8)+'주','주식 비중 '+(denominator>0&&row.value!=null?pct(row.value/denominator):'—'),'평균단가 '+amountText(x.average_price,4)+' '+unit,
        (x.stale?'과거 가격 ':'현재가 ')+amountText(x.last_price,4)+' '+unit,'잔고 기준 '+kst(x.input_as_of||x.as_of)].join(' · '));
      info.className='rowInfo';d.append(info);
    }else for(const child of row.rows){
      const single=groupPositions({...portfolioCache,positions:[child]},'')[0];
      d.append(line(single,'div',profileNames[child.profile_id]));
    }
    body.append(d);
  }
  if(!rows.length)body.append(node('p',query?'일치하는 종목이 없습니다.':'보유종목이 없습니다. 계좌 연결 또는 거래내역의 보유잔고 수정을 확인하세요.'));
}
// Analysis has one browser history entry. Moving between tabs replaces that entry.
const analysis=txEl('analysis');
const panels={gain:'gainPage',assets:'trendPage',mix:'mixPage'};
const selections={returnSource:'stocks',gainPeriods:'day',intervals:'month',chartMode:'rate',windows:'30',mixBy:'symbol'};
let calendarCursor=null,allocationKey=null;
history.scrollRestoration='manual';
function pressed(id,key){
  for(const b of txEl(id).children)b.setAttribute('aria-pressed',String(b.dataset.key===key));
}
function openAnalysis(tab,pop=false){
  if(!Object.hasOwn(panels,tab))return;
  if(!pop){
    if(analysis.hidden){
      history.replaceState({scroll:scrollY},'',location.pathname);
      history.pushState({analysis:true},'','#analysis/'+tab);
    }else history.replaceState(history.state,'','#analysis/'+tab);
  }
  analysis.append(txEl('mixPage'));
  pageHeading(tab);
  view=tab;
  if(tab==='gain')loadDividends();
  txEl('overview').hidden=true;analysis.hidden=false;
  for(const [key,id] of Object.entries(panels))txEl(id).hidden=key!==view;
  pressed('views',tab);drawAnalysis();
  analysis.querySelector('h1').focus({preventScroll:true});window.scrollTo(0,0);
}
function closeAnalysis(){
  if(history.state?.analysis)history.back();
  else route('overview');
}
function restorePage(){
  const tab=location.hash.split('/')[1];
  if(location.hash.startsWith('#analysis/')&&Object.hasOwn(panels,tab)){
    route('overview',true);openAnalysis(tab,true);
  }else{
    const y=history.state?.scroll||0;
    route('overview',true);window.scrollTo(0,y);
  }
}
window.addEventListener('popstate',restorePage);
txEl('analysisBack').onclick=closeAnalysis;
txEl('analysisScope').onclick=()=>txEl('choose').click();
txEl('explain').onclick=()=>{
  const el=txEl('analysisInfo');el.hidden=!el.hidden;
  txEl('explain').setAttribute('aria-expanded',String(!el.hidden));
};
txEl('verifyReturns').onclick=()=>route('performance');
for(const b of txEl('analysisTabs').children)b.onclick=()=>openAnalysis(b.dataset.view);
for(const b of txEl('views').children)b.onclick=()=>openAnalysis(b.dataset.key);
for(const id of Object.keys(selections)){
  pressed(id,selections[id]);
  for(const b of txEl(id).children)b.onclick=()=>{
    selections[id]=b.dataset.key;pressed(id,selections[id]);
    if(id==='intervals'||id==='returnSource')calendarCursor=null;
    if(id==='gainPeriods')ledgerKey='';
    if(id==='mixBy')allocationKey=null;
    drawAnalysis();
  };
}
txEl('gainDetails').onclick=()=>{
  const rows=txEl('gainRows');rows.hidden=!rows.hidden;
  txEl('gainDetails').setAttribute('aria-expanded',String(!rows.hidden));
};
txEl('assetMode').onchange=drawAnalysis;
let rebuilt=null,historyKey='',rebuildVersion=0,rebuildMsg='';
async function requestHistory(){
  const profile=scope(),key=JSON.stringify([profile,portfolioCache.as_of]);
  if(key===historyKey)return;
  historyKey=key;rebuilt=null;rebuildMsg='시세와 거래 기록을 대조하고 있습니다.';
  const version=++rebuildVersion;
  try{
    const result=await api('/api/reconstruction',{profile});
    if(version!==rebuildVersion||profile!==scope())return;
    rebuilt=result;rebuildMsg='';drawStockPeriod();
  }catch{
    if(version!==rebuildVersion)return;
    rebuildMsg='복원 기록 조회 실패 · 잔고를 새로고침하세요.';
  }
  if(view==='gain')drawReturns();
  if(view==='assets')drawTrend();
}
function historyBasis(source){
  if(source==='marks')return '동일 수량 보유분의 평가 변동입니다. 매매는 제외합니다.';
  if(!rebuilt)return rebuildMsg;
  if(source==='estimate')return '추정 · 선택 계좌 전체가 겹치는 날만 표시합니다. '+rebuilt.estimationNotes.join(' · ')+' · 입출금 시각 가중, 대체입출고 당일 수익률 제외. 미확인 거래로 오차가 있을 수 있습니다.';
  if(source==='nav')return '순자산 관측 '+rebuilt.observed+'일 · 현금 대조 복원 '+rebuilt.restored.length+'일. 미확인 잔고나 외부 흐름이 있는 구간은 수익률을 표시하지 않습니다.';
  return '선택 '+rebuilt.selected+'개 중 복원 대상 API 계좌 '+rebuilt.included+'개 · 토스 결제일, 한투 국내 주문일 기준(대조된 비용만 반영). 일봉과 원·달러 환율로 계산한 주식 평가액이며 현금은 제외합니다.';
}
txEl('composition').ontoggle=()=>{if(txEl('composition').open)drawAnalysis()};
function drawAnalysis(){
  if(analysis.hidden){
    if(portfolioCache&&!txEl('positions').hidden&&txEl('composition').open)drawAllocation();
    return;
  }
  status('analysisScope',(scopeLabel())+' ⌄');
  const warning=txEl('analysisStatus');
  const incomplete=portfolioCache?.errors.some(e=>!e.profile_id||inScope(e.profile_id));
  warning.hidden=!!portfolioCache&&!!book&&!incomplete&&!analysisFailure;
  warning.textContent=analysisFailure||(incomplete?'일부 계좌 조회 실패 · 확인된 항목만 표시':portfolioBusy?'기록 조회 중…':'기록 확인 대기');
  if(!portfolioCache)return;
  if(['gain','assets'].includes(view))requestHistory();
  txEl('verifyReturns').hidden=!!scope();
  if(view==='gain'){drawGains();drawReturns();drawDividends()}
  if(view==='assets')drawTrend();
  if(view==='mix')drawAllocation();
}
function resultText(change,basis){
  const el=node('span',signed(change));el.className='number '+tone(change);
  if(basis>0&&change!=null)el.append(node('small','('+(change>0?'+':'')+pct(change/basis)+')'));
  return el;
}
// Realized sales use the whole preceding cost history, even for a one-day filter.
let ledgerRequest=0,ledgerKey='',ledgerTimer;
const tradeProblems={
  history:'기간 직전일과 종료일까지의 연속 자산 기록이 필요합니다.',
  time:'현금 흐름 시각 또는 거래 경계 확인이 필요합니다.',
  nav:'시작·종료 잔고 또는 예수금 미확인',coverage:'현금 거래 또는 수집 범위 확인 필요',
  fx:'환율 미확인',review:'거래 중복·미결제 또는 명세서 확인 필요',exchange:'환전 양쪽 내역 미확인',
  mismatch:'기대 수량·예수금과 실제 잔고 불일치',capital:'투자 기준액 확인 필요',
  opening:'기초원가 미확인 · 최초 잔고 0 가정',gross:'한투 국내 누적 체결액 · 비용 차감 전',
  split:'수량·시세 대조 후 원가 승계',corrected:'미체결 원주문 대조 후 복원',order:'정정·취소 주문 제외',settlementDate:'토스 결제일 · 순액 기준',statement:'미승인 명세 포함',
  duplicate:'중복 후보 제외',settlement:'미결제·취소 제외',transfer:'주식 대체 원가 미확인',
  identity:'종목·수량 미확인',basis:'취득원가·거래 순서 미확인',unsupported:'미지원 거래',amount:'금액 확인 필요',boundary:'기초 기록 변경'
};
function ledgerPeriod(){
  const end=todayKey(),d=asDay(end),year=end.slice(0,4);
  const start={day:end,week:slotKey('week',end),month:end.slice(0,7)+'-01',year:year+'-01-01',
    quarter:year+'-'+String(Math.floor(d.getUTCMonth()/3)*3+1).padStart(2,'0')+'-01',total:''}[selections.gainPeriods];
  return {start,end};
}
function tradeLine(text,value,toneValue){
  const row=node('div','');row.className='line tradeLine';
  const n=node('strong',value);n.className=tone(toneValue);
  row.append(node('span',text),n);return row;
}
function tradeCurrency(v,c){
  return (Number(v)>0?'+':'')+amountText(v,c==='USD'?2:0)+(c==='USD'?' USD':'원');
}
function tradeResults(data){
  const output=txEl('tradeOutput'),period=data.period;
  output.replaceChildren();
  if(period.reason)output.append(node('p','기간 수익률 대기 · '+tradeProblems[period.reason]));
  else{
    output.append(tradeLine('입출금 조정 수익률',pct(Number(period.rate)),period.rate),tradeLine('기간 누적 투자손익',signed(period.profit),period.profit),
      tradeLine('외부 순입금',signed(period.flow)),node('p',period.method==='attested'?'검산된 종료 시점 외부 흐름 기준':'일별 수정 디츠 수익률 연결 · 거래 시각 가중'));
  }
  let any=false;
  for(const account of data.accounts){
    const currencies=Object.entries(account.totals);
    if(!currencies.length&&!['basis','duplicate','identity','order','boundary','transfer','settlement'].some(k=>account.issues[k]))continue;
    any=true;
    const section=node('div','');section.className='divider';
    const reasons=Object.entries(account.issues).map(([key,count])=>(tradeProblems[key]||'검토 필요')+
      (['corrected','split','transfer','identity','order','basis','duplicate','settlement'].includes(key)?' '+count+'건':''));
    if(account.official)reasons.unshift('한투 국내 매매손익 · 날짜별 종목 합계와 주문 금액·수량 대조 완료');
    section.append(node('strong',profileNames[account.profile]||'계좌'),node('p',reasons.join(' · ')||(account.verified?'명세서 대조 완료':'검산 대기')));
    if(account.check)section.append(node('p','과거 수량과 기초 스냅샷 대조 · '+account.check.checked+'개 중 '+account.check.mismatch+'개 미확인'));
    for(const [c,t] of currencies){
      const exact=account.verified;
      if(t.realized!=null){
        const official=account.official&&c==='KRW';
        section.append(tradeLine((official?'한투 실현손익':exact?'실현손익':'잠정 실현손익')+' · '+t.count+'건',tradeCurrency(t.realized,c),t.realized));
        if(!official)section.append(tradeLine('매도 원가 대비',t.rate==null?'—':pct(Number(t.rate)),t.rate));
        if(t.pooled)section.append(node('p',t.pooled+'건은 전량 매도 구간 단위로 합산했습니다.'));
      }else if(t.SELL!=null)section.append(tradeLine(c+' 실현손익','검산 대기'));
      const flows=account.flows[c];
      if(flows?.external!=null)section.append(tradeLine('순입출금·이체',tradeCurrency(flows.external,c)));
      if(flows?.exchange!=null)section.append(tradeLine('환전 순변동',tradeCurrency(flows.exchange,c)));
      const more=node('details','');
      more.append(node('summary',c+' 거래 합계 및 종목별 손익'));
      for(const [k,label] of Object.entries({BUY:'매수',SELL:'매도',DEPOSIT:'예수금 입금',WITHDRAWAL:'예수금 출금',TRANSFER_IN:'이체 입금',TRANSFER_OUT:'이체 출금',EXCHANGE_IN:'환전 입금',EXCHANGE_OUT:'환전 출금',FEE:'별도 수수료',TAX:'별도 세금',DIVIDEND:'배당',INTEREST:'이자',expenses:'한투 비용 합계(참고)'})){
        if(t[k]!=null)more.append(tradeLine(label,tradeCurrency(t[k],c)));
      }
      for(const [currency,symbol,row] of account.sales)if(currency===c)
        more.append(tradeLine(stockLabel(symbol,c),tradeCurrency(row.realized,c),row.realized));
      section.append(more);
      const days=account.days.filter(row=>row[1]===c);
      if(days.length){
        const list=node('details','');list.append(node('summary',c+' 날짜별 실현손익 · 구간 합산 제외'));
        for(const [day,,row] of days)list.append(tradeLine(day,tradeCurrency(row.realized,c),row.realized));
        section.append(list);
      }
    }
    output.append(section);
  }
  if(!any)output.append(node('p','기간 내 계산 가능한 거래가 없습니다. 전체 내역이나 다른 기간을 선택하세요.'));
}
let selectedTradeRange=null;
function drawStockPeriod(){
  const box=txEl('stockPeriod');
  box.replaceChildren();
  if(!rebuilt?.included||!selectedTradeRange||selectedTradeRange.profile!==scope())return;
  const rows=rebuilt.stocks.day;
  const start=selectedTradeRange.start||rebuilt.points[0]?.[0];
  const last=rebuilt.points.at(-1)?.[0];
  const end=selectedTradeRange.end<last?selectedTradeRange.end:last;
  if(!start||!end||start>end)return;
  const days=rows.filter(r=>r.end>=start&&r.end<=end);
  if(days.length!==(asDay(end)-asDay(start))/86400000+1){
    box.append(node('p','복원 주식 · '+days.length+'일 계산 가능 · 빠진 날짜가 있어 기간 수익률은 보류합니다.'));
    return;
  }
  const rate=days.reduce((f,r)=>f*(1+Number(r.rate)),1)-1;
  const profit=days.reduce((n,r)=>n+Number(r.change),0);
  box.append(tradeLine(rebuilt.included<rebuilt.selected?'일부 API 주식 수익률':'복원 주식 수익률',pct(rate),rate),tradeLine('주식 손익',signed(profit),profit),
    node('p',start+' ~ '+end+' · API 계좌 '+rebuilt.included+'개 · 현금 제외 · 일별 수익률 연결'));
}
function requestTrades(force=false){
  const {start,end}=ledgerPeriod(),profile=scope();
  const key=JSON.stringify([profile,start,end,portfolioCache.as_of]);
  if(!force&&key===ledgerKey)return;
  ledgerKey=key;
  const version=++ledgerRequest;
  clearTimeout(ledgerTimer);
  selectedTradeRange=null;drawStockPeriod();
  if(!force){txEl('tradeStart').value=start;txEl('tradeEnd').value=end}
  const query={profile,start:txEl('tradeStart').value,end:txEl('tradeEnd').value};
  const output=txEl('tradeOutput');output.replaceChildren(node('p','원장 검산 중…'));
  if(!query.end||query.start>query.end||query.end>end){output.textContent='기간을 확인하세요.';return}
  selectedTradeRange=query;drawStockPeriod();
  ledgerTimer=setTimeout(async()=>{
    try{
      const data=await api('/api/trade-performance',query);
      if(version===ledgerRequest)tradeResults(data);
    }catch{
      if(version===ledgerRequest){ledgerKey='';output.textContent='원장 조회 실패 · 조회를 다시 눌러 주세요.'}
    }
  },120);
}
txEl('tradeRange').onsubmit=e=>{e.preventDefault();requestTrades(true)};
txEl('tradeAll').onclick=()=>{txEl('tradeStart').value='';txEl('tradeEnd').value=todayKey();requestTrades(true)};

function drawGains(){
  requestTrades();
  const period=selections.gainPeriods,overall=period==='total';
  const marks=period==='day'?portfolioCache.marks:portfolioCache.comparisons?.[period];
  const rows=overall||period==='day'?currentRows:groupPositions({...portfolioCache,marks},scope());
  const list=txEl('gainRows');list.replaceChildren();
  const changes=[],bases=[];
  for(const r of [...rows].sort((a,b)=>b.value-a.value)){
    const change=overall?(r.partial?null:r.profit):r.day;
    const basis=overall?r.invested:r.dayBase;
    if(change!=null){changes.push(change);bases.push(basis)}
    const line=node('div','');line.className='line gainLine';
    const icon=node('b',r.name.slice(0,2));icon.className='emblem dot'+([...r.symbol].reduce((n,c)=>n+c.charCodeAt(0),0)%5);
    const name=node('span',r.name);name.className='name';name.title=r.name;
    line.append(icon,name,resultText(change,basis));list.append(line);
  }
  const partial=changes.length!==rows.length||portfolioCache.errors.some(e=>!e.profile_id||inScope(e.profile_id));
  txEl('gainTotal').replaceChildren(node('span',partial&&changes.length?'평가수익 · 일부':'평가수익'),
    changes.length?resultText(total(changes),total(bases)):node('span','비교 대기'));
  status('gainHint',overall?'확인된 보유분의 취득원가 대비 평가손익입니다.':
    (marks?kst(marks.at)+' 대비 · 원화 환산':'기간 시작 직전 기록이 없습니다.')+
    (partial?' · 수량 변경 또는 자료 부족 종목 제외':''));
}
function dayKey(date){return date.toISOString().slice(0,10)}
function asDay(stamp){return new Date(stamp+'T00:00:00Z')}
function todayKey(){return dayKey(new Date(Date.parse(portfolioCache.as_of)+9*3600000))}
function shifted(stamp,days){return dayKey(new Date(+asDay(stamp)+days*86400000))}
function calendar(range,anchor){
  const year=Number(anchor.slice(0,4)),month=Number(anchor.slice(5,7));
  const start=range==='day'?anchor.slice(0,7)+'-01':year+'-01-01';
  const next=range==='day'?dayKey(new Date(Date.UTC(year,month,1))):(year+1)+'-01-01';
  const slots=[];
  if(range==='year'){
    for(let i=year-9;i<=year;i++)slots.push({key:String(i),label:String(i)});
  }else if(range==='quarter'){
    for(let i=1;i<=4;i++)slots.push({key:year+'Q'+i,label:i+'분기'});
  }else if(range==='month'){
    for(let i=1;i<=12;i++)slots.push({key:year+'-'+String(i).padStart(2,'0'),label:i+'월'});
  }else{
    const week=range==='week';
    const first=week?shifted(start,(8-asDay(start).getUTCDay())%7):start;
    for(let d=first;d<next;d=shifted(d,week?7:1))slots.push({key:d,label:week?d.slice(5):Number(d.slice(8))+'일'});
  }
  return {slots,label:range==='day'?year+'년 '+month+'월':range==='year'?(year-9)+' – '+year+'년':year+'년'};
}
function slotKey(range,stamp){
  if(range==='quarter')return stamp.slice(0,4)+'Q'+Math.ceil(Number(stamp.slice(5,7))/3);
  if(range==='week')return shifted(stamp,-((asDay(stamp).getUTCDay()+6)%7));
  return stamp.slice(0,{month:7,year:4,day:10}[range]);
}
function drawReturns(){
  const range=selections.intervals,mode=selections.chartMode,latest=todayKey();
  const source=selections.returnSource;
  const detail=txEl('transferDetail'),items=rebuilt?.transferCosts||[];
  detail.hidden=source!=='estimate'||!items.length;
  const target=txEl('transferRows');
  target.replaceChildren();
  if(!detail.hidden){
    const count=method=>items.filter(item=>item.method===method).length;
    detail.querySelector('summary').textContent='대체입고 · 역산 '+count('reverse')+' · 잔여 원가 묶음 '+count('pool')+' · 동일 수량 입출고 '+count('carry')+' · 시가 참고 '+count('close')+' · 미확인 '+count('unknown');
    for(const item of [...items].sort((a,b)=>b.day.localeCompare(a.day))){
      const value=item.cost==null?'—':Number(item.cost).toLocaleString('ko-KR',{maximumFractionDigits:2})+' '+item.currency;
      target.append(node('p',item.day+' · '+item.symbol+' '+item.quantity+'주 · '+({pool:'잔여 원가 합계 추정(개별 시가와 합산 금지)',carry:'원가 유지 가정',reverse:'역산 추정',close:'참고 시가',unknown:'미확인'})[item.method]+' '+value));
    }
  }
  const data=(source==='marks'?book?.charts?.[range]:rebuilt?.[source]?.[range])||[];
  status('historyBasis',historyBasis(source)+(source==='stocks'?' 기초 평가액과 매수액 합계 대비 일별 손익률을 연결했습니다. 대체입출고·누락 구간은 제외합니다.':''));
  const cursor=calendarCursor||(range==='week'?slotKey(range,latest):latest);
  const {slots,label}=calendar(range,cursor);
  const id=scope()||'all';
  const values=new Map(data.map(p=>[slotKey(range,p.end),source==='marks'?p.comparison?.[id]:p]));
  for(const slot of slots){
    const v=values.get(slot.key);
    if(v?.rate!=null)Object.assign(slot,{rate:Number(v.rate),change:Number(v.change)});
    else if(v&&Number(v.basis)>0)Object.assign(slot,{rate:v.change/v.basis,change:Number(v.change),partial:v.partial});
  }
  status('calendarLabel',label);
  const step=range==='day'?1:range==='year'?120:12;
  for(const [id,dir] of [['older',-1],['newer',1]]){
    const b=txEl(id);
    b.disabled=!data.length||(dir<0?slots[0].key<=slotKey(range,data[0].end):slots.at(-1).key>=slotKey(range,latest));
    b.onclick=()=>{calendarCursor=dayKey(new Date(Date.UTC(+cursor.slice(0,4),+cursor.slice(5,7)-1+dir*step,1)));drawReturns()};
  }
  const title={day:'일별',week:'주별',month:'월별',quarter:'분기별',year:'연별'}[range]+' '+({estimate:'추정 순자산 손익',stocks:'주식 손익',nav:'순자산 손익',marks:'평가수익'})[source];
  status('tableTitle',title);
  const list=txEl('returnList');list.replaceChildren();
  const available=slots.filter(p=>p.change!=null);
  function row(a,b,c,v){
    const el=node('div','');el.className='historyRow';
    const rate=node('span',b),amount=node('span',c);
    rate.className=amount.className=tone(v);el.append(node('span',a),rate,amount);list.append(el);
  }
  row(range==='week'?'시작일':'기간','수익률','수익');
  for(const p of available.reverse())row(p.label+(p.partial?' *':''),pct(p.rate),signed(p.change),p.change);
  const hint=available.length?(source==='marks'?'기간 직전 기록 대비':'전일까지 · 원화 기준')+' · 빈칸은 비교 대기'+(available.some(x=>x.partial)?' · * 일부 종목만 포함':''):'비교 가능한 기간 기록이 없습니다.';
  status('returnPoint',hint);
  drawGraph('returnPlot',slots,mode,mode==='rate'?'change':'rate',p=>status('returnPoint',
    p.key+' · '+(p.change==null?'비교 대기':signed(p.change)+' ('+pct(p.rate)+')'+(p.partial?' · 일부':''))));
}
function drawTrend(){
  const select=txEl('assetMode'),id=scope()||'all',windowKey=selections.windows;

  const mode=select.value,end=todayKey();
  const estimated=mode==='estimate';
  const series=(estimated?rebuilt?.estimatedPoints:rebuilt?.points)||[];
  const historical=new Map(series.map(p=>[p[0],p]));
  const start=windowKey==='all'?(estimated||mode==='backfill'||mode==='nav'?series[0]?.[0]||end:book?.charts?.day?.[0]?.end||end):windowKey==='ytd'?end.slice(0,4)+'-01-01':windowKey==='mtd'?end.slice(0,7)+'-01':shifted(end,1-Number(windowKey));
  const records=new Map((book?.charts?.day||[]).map(r=>[r.end,r]));
  const points=[];
  for(let key=start;key<=end;key=shifted(key,1)){
    const row=records.get(key);
    const value=estimated?historical.get(key)?.[2]:mode==='backfill'?historical.get(key)?.[1]:mode==='nav'?(historical.get(key)?.[2]??(!scope()?row?.nav:null)):row?.[mode]?.[id];
    const base=mode==='assets'?row?.costs?.[id]:null;
    points.push({key,label:windowKey==='all'?key.slice(2,7):key.slice(5).replace('-','.'),value:value==null?null:Number(value),base:base==null?null:Number(base)});
  }
  const valid=points.filter(p=>p.value!=null);
  const first=valid[0],last=valid.at(-1);
  status('trendValue',won(last?.value));
  const delta=txEl('trendDelta');
  if(valid.length>=2){
    const diff=last.value-first.value;
    const change=node('strong',signed(diff));change.className=tone(diff);
    delta.replaceChildren(node('span',first.label+' → '+last.label+'  '),change);
    if(last.key!==end)delta.append(node('span',' · '+last.key+' 기준'));
  }else delta.textContent=last?last.key+' 기준 · 비교 기록 대기':'확인된 기록이 없습니다.';
  txEl('costKey').hidden=txEl('trendCost').hidden=mode!=='assets';
  status('trendCost','주식 취득원가와 현금 합계  '+won(last?.base));
  status('trendPoint','그래프를 누르면 날짜별 자산을 확인할 수 있습니다.');
  const dailyRows=txEl('dailyRebuild');
  const restored=new Set(rebuilt?.restored||[]);
  txEl('historicalDays').hidden=!series.length;
  txEl('historicalDays').ontoggle=renderDaily;
  function renderDaily(){
    dailyRows.replaceChildren();
    if(!txEl('historicalDays').open)return;
    function append(day,stock,nav){
      const line=node('div','');line.className='historyRow';
      line.append(node('span',day),node('span',stock),node('span',nav));dailyRows.append(line);
    }
    if(estimated){
      append('날짜','추정 원화','추정 달러');
      for(const [d,v,n,k,u] of [...series].reverse())if(d>=start){
        append(d.slice(2),k==null?'—':won(k),u==null?'—':'$'+Number(u).toLocaleString('en-US',{maximumFractionDigits:2}));
        append('주식 / 순자산',v==null?'—':won(v),n==null?'—':won(n));
      }
      return;
    }
    append('날짜','복원 주식','순자산');
    for(const [d,v,n] of [...series].reverse())if(d>=start)append(d.slice(2),v==null?'—':won(v),n==null?'—':won(n)+(restored.has(d)?' *':''));
  }
  renderDaily();
  status('trendHint',({estimate:historyBasis('estimate'),backfill:historyBasis('stocks'),assets:'확인된 주식과 예수금 합계입니다. 취득원가는 보유 주식의 원화 환산 원가로, 차트에는 현금을 더했습니다.',stocks:'확인된 주식 평가액만 포함합니다.',nav:historyBasis('nav')+' * 현금 대조 복원값.'})[mode]+' 입출금과 계좌 구성 변화가 포함된 자산 증감입니다.');
  drawGraph('trendPlot',points,'value','base',p=>status('trendPoint',p.key+' · 자산 '+won(p.value)+(p.base!=null?' · 원가와 현금 '+won(p.base):'')));
}

// Missing calendar slots break the line. Never interpolate an unobserved return.
function drawGraph(id,points,metric,overlay,read){
  const canvas=txEl(id),w=canvas.clientWidth,h=canvas.clientHeight;
  if(!w||!h)return;
  const scale=window.devicePixelRatio||1,ctx=canvas.getContext('2d');
  canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);ctx.scale(scale,scale);
  const css=getComputedStyle(canvas),color=k=>css.getPropertyValue('--'+k).trim();
  const trend=metric==='value',left=22,right=w-23,top=20,bottom=h-30;
  const vals=points.map(p=>p[metric]).filter(v=>v!=null);
  const others=points.map(p=>p[overlay]).filter(v=>v!=null);
  const max=Math.max(1e-8,...vals.map(Math.abs)),otherMax=Math.max(1e-8,...others.map(Math.abs));
  const high=trend?Math.max(...vals,...others,0):max;
  const low=trend?Math.min(...vals,...others,high):-max;
  const pad=trend?Math.max(1,(high-low)*.12):0;
  const x=i=>left+i*(right-left)/Math.max(1,points.length-1);
  const y=v=>top+(high+pad-v)*(bottom-top)/(high-low+2*pad);
  const axis=v=>metric==='rate'?amountText(v*100,2)+'%':Math.abs(v)>=1e8?amountText(v/1e8,2)+'억':Math.abs(v)>=1e4?amountText(v/1e4,1)+'만':amountText(v,0);
  let selected=-1;
  function paint(){
    ctx.clearRect(0,0,w,h);ctx.font='11px system-ui';ctx.textAlign='center';
    ctx.fillStyle=color('dim');
    const n=Math.min(points.length,Math.max(2,Math.floor(w/(trend?61:46))));
    for(let j=0;j<n;j++){
      const i=Math.round(j*(points.length-1)/Math.max(n-1,1));
      ctx.fillText(points[i].label,x(i),h-6);
    }
    if(!vals.length){ctx.fillText('기록 대기',w/2,h/2);return}
    ctx.textAlign=trend?'right':'left';
    for(const v of trend?[high+pad,low-pad]:[high,0,low]){
      ctx.beginPath();ctx.setLineDash([3,4]);ctx.strokeStyle=color('edge');ctx.lineWidth=1;
      ctx.moveTo(0,y(v));ctx.lineTo(w,y(v));ctx.stroke();ctx.setLineDash([]);
      ctx.fillText(axis(v),trend?w-2:1,y(v)-4);
    }
    if(trend){
      ctx.fillStyle=color('dim');ctx.globalAlpha=.24;
      points.forEach((p,i)=>{
        if(p.base==null)return;
        const width=(right-left)/Math.max(1,points.length-1);
        ctx.fillRect(x(i)-width/2,y(p.base),width+.3,bottom-y(p.base));
      });
      ctx.globalAlpha=1;
    }
    const stroke=color(vals.at(-1)<0?'minus':'plus');
    const bars=(key,limit,primary)=>{
      ctx.globalAlpha=primary ? .9 : .18;
      points.forEach((p,i)=>{
        if(p[key]==null)return;
        ctx.fillStyle=primary?color(p[key]<0?'minus':'plus'):color('dim');
        const width=Math.min(26,(right-left)/points.length*.68);
        ctx.fillRect(x(i)-width/2,y(0),width,-p[key]/limit*(bottom-top)/2);
      });
      ctx.globalAlpha=1;
    };
    if(!trend)bars('change',metric==='rate'?otherMax:max,metric==='change');
    ctx.strokeStyle=ctx.fillStyle=trend?color('blue'):stroke;
    ctx.globalAlpha=metric==='change' ? .25 : 1;
    ctx.lineWidth=2;ctx.lineJoin='round';
    const field=trend?'value':'rate';
    const lineY=p=>trend?y(p.value):y(0)-p.rate/(metric==='rate'?max:otherMax)*(bottom-top)/2;
    ctx.beginPath();
    points.forEach((p,i)=>{
      if(p[field]==null)return;
      if(points[i-1]?.[field]==null)ctx.moveTo(x(i),lineY(p));else ctx.lineTo(x(i),lineY(p));
    });
    ctx.stroke();
    points.forEach((p,i)=>{
      if(p[field]!=null&&(i===selected||points[i+1]?.[field]==null||points[i-1]?.[field]==null)){
        ctx.beginPath();ctx.arc(x(i),lineY(p),i===selected?5:3,0,2*Math.PI);ctx.fill();
      }
    });
    ctx.globalAlpha=1;
    if(selected>=0){ctx.fillStyle=color('dim');ctx.fillRect(x(selected),top,1,bottom-top)}
  }
  function pick(i){selected=Math.max(0,Math.min(points.length-1,i));paint();read(points[selected])}
  canvas.onpointerdown=canvas.onpointermove=e=>{
    if(e.type==='pointermove'&&e.pointerType==='touch'&&!e.buttons)return;
    pick(Math.round((e.offsetX-left)/(right-left)*(points.length-1)));
  };
  canvas.onkeydown=e=>{
    if(['ArrowRight','ArrowLeft'].includes(e.key)){
      e.preventDefault();pick(selected<0?points.length-1:selected+(e.key==='ArrowRight'?1:-1));
    }
  };
  paint();
}
function drawAllocation(){
  const key=selections.mixBy,data=portfolioCache,parts=new Map();
  const colors=['#7379ee','#50bdb6','#efac62','#c487e5','#639ee8','#ef8298','#87b770','#d6bf75','#8897b8','#cb8659'];
  function add(pid,c,asset,name,value,cash=false){
    if(!inScope(pid))return;
    const type=cash?'현금':c==='KRW'?'국내 주식':'해외 주식';
    const code={symbol:asset,account:pid,currency:c,type}[key];
    const title={symbol:name,account:profileNames[pid],currency:c,type}[key];
    if(!parts.has(code))parts.set(code,{code,title,value:0});
    parts.get(code).value+=Number(value);
  }
  const names=new Map(currentRows.map(r=>[r.key,r.name]));
  for(const x of data.risk.slices)add(x.profile,x.currency,x.currency+':'+x.symbol,names.get(x.currency+'-'+x.symbol)||stockLabel(x.symbol,x.currency),x.value);
  let partial=data.positions.some(p=>inScope(p.profile_id)&&
    (p.stale||p.balance_status==='needs_confirmation'||p.market_value==null||(p.currency==='USD'&&!Number(data.totals.fx_rate))));
  for(const a of data.accounts){
    if(!inScope(a.profile_id))continue;
    for(const c of ['KRW','USD']){
      const rate=c==='KRW'?1:Number(data.totals.fx_rate);
      const amount=total(cashAmounts([a],c));
      if(amount==null||!rate){partial=true;continue}
      add(a.profile_id,c,'cash:'+c,c==='KRW'?'원화':'달러',amount*rate,true);
    }
  }
  const list=txEl('allocation'),summary=txEl('mixSummary'),canvas=txEl('ring');
  const ctx=canvas.getContext('2d');
  const items=[...parts.values()].sort((a,b)=>b.value-a.value);
  const sum=total(items.map(i=>i.value));
  list.replaceChildren();summary.replaceChildren();canvas.hidden=true;
  status('mixHint',partial?'확인된 평가액과 예수금 기준 · 미확인 항목 제외':'원화 환산 평가액과 예수금 기준');
  if(!sum||items.some(i=>i.value<0)){
    summary.textContent=!sum?'평가액 확인 대기':'음수 잔고가 있어 비중 계산을 보류합니다.';return;
  }
  canvas.hidden=false;
  let angle=0;
  for(const [i,item] of items.entries()){
    item.start=angle;angle+=item.value/sum*Math.PI*2;item.end=angle;
    item.color=colors[i]||('hsl('+i*137.5+' 65% 60%)');
    const dot=node('canvas','');dot.width=dot.height=28;dot.setAttribute('aria-hidden','true');
    const pen=dot.getContext('2d');pen.fillStyle=item.color;pen.beginPath();pen.arc(14,14,13,0,2*Math.PI);pen.fill();
    const name=node('span',item.title);name.className='name';
    const b=node('button','');b.className='line';b.append(dot,name,node('span',pct(item.value/sum)));
    b.onclick=()=>select(item);list.append(b);
  }
  function select(active){
    allocationKey=active.code;
    summary.replaceChildren(node('span',active.title),node('strong',pct(active.value/sum)),node('p','평가액 '+won(active.value)));
    summary.querySelector('strong').className='figure';
    ctx.clearRect(0,0,540,540);
    ctx.fillStyle=getComputedStyle(document.documentElement).getPropertyValue('--fg').trim();
    ctx.font='650 54px system-ui';
    ctx.textAlign='center';
    ctx.textBaseline='middle';
    ctx.fillText(pct(active.value/sum),270,270,266);
    items.forEach((item,i)=>{
      const chosen=item===active;
      list.children[i].setAttribute('aria-pressed',String(chosen));
      if(!item.value)return;
      ctx.beginPath();ctx.strokeStyle=item.color;ctx.lineWidth=chosen?104:86;
      ctx.arc(270,270,chosen?208:199,item.start-Math.PI/2,item.end-Math.PI/2-Math.min(.009,(item.end-item.start)*.1));ctx.stroke();
    });
  }
  canvas.onclick=e=>{
    const x=e.offsetX-canvas.clientWidth/2,y=e.offsetY-canvas.clientHeight/2;
    const r=Math.hypot(x,y)/canvas.clientWidth;
    if(r<.28||r>.49)return;
    const a=(Math.atan2(y,x)+Math.PI*2.5)%(Math.PI*2);
    select(items.find(i=>a>=i.start&&a<i.end)||items[0]);
  };
  select(items.find(i=>i.code===allocationKey)||items[0]);
}
let analysisWidth=0;
new ResizeObserver(([entry])=>{
  if(analysis.hidden||!portfolioCache||entry.contentRect.width===analysisWidth)return;
  analysisWidth=entry.contentRect.width;
  if(view==='gain')drawReturns();
  if(view==='assets')drawTrend();
}).observe(analysis);
restorePage();
txEl('sort').onchange=txEl('search').oninput=drawTable;

txEl('addFirst').onclick=()=>{route('portfolioPage');registration('auto')};
txEl('detailsLink').onclick=()=>route('portfolio');

function drawRisk(){
  if(!portfolioCache)return;
  const r=portfolioCache.risk;
  const basket=r.basket;
  status('gross','분류된 자산의 추정 총노출 '+won(basket.gross)+' · 미분류 평가액 '+won(basket.unclassified));
  const overlap=txEl('overlap');overlap.replaceChildren();
  for(const [symbol,parts] of Object.entries(basket.overlap))
    overlap.append(node('p',symbol+' · '+Object.entries(parts).map(([name,value])=>name+' '+won(value)).join(' / ')));
  for(const x of r.ranked){
    const item=book?.settings.notes[x.symbol];
    if(item?.basket)overlap.append(node('p',[stockLabel(x.symbol,x.currency),item.multiple+'배',item.as_of,item.source].join(' · ')));
  }
  const group=txEl('groupRisk').value;
  const groups=new Map(),bars=txEl('groupBars');bars.replaceChildren();
  for(const x of r.slices){
    const profile=profileRows[x.profile];
    const name=group==='profile'?profileNames[x.profile]:group==='owner'?(profile?.owner_label||(profile?.relation==='self'?'본인':null)):group==='currency'?x.currency:book?.settings.notes[x.symbol]?.[group];
    const key=name||'미확인';
    groups.set(key,(groups.get(key)||0)+Number(x.value));
  }
  for(const [name,v] of [...groups].sort((a,b)=>b[1]-a[1])){
    const weight=Number(r.stock)>0?v/r.stock:null;
    bars.append(node('span',name+' · '+pct(weight)+' · '+won(v)));
    const bar=node('progress','');bar.value=weight||0;bar.max=1;bars.append(bar);
  }
  const weights=txEl('weights');weights.replaceChildren();
  const rows=r.ranked.filter(x=>(x.symbol+' '+stockLabel(x.symbol,x.currency)).toUpperCase().includes(txEl('findStock').value.trim().toUpperCase()));
  if(txEl('sortStock').selectedIndex)rows.sort((a,b)=>stockLabel(a.symbol,a.currency).localeCompare(stockLabel(b.symbol,b.currency),'ko'));
  for(const x of rows)addCells(weights,[stockLabel(x.symbol,x.currency),x.currency,won(x.value),pct(x.weight),book?.settings.notes[x.symbol]?.sector]);
  status('concentration','USD 비중 '+pct(r.usd_share)+' · 제외된 보유 행 '+r.excluded+'개 · 현금 제외');
  const [a,b,t]=['shock','usdShock','target'].map(id=>txEl(id).validity.valid?txEl(id).valueAsNumber/100:NaN);
  const delta=r.stock!=null&&Number.isFinite(a+b)?r.stock*a+r.usd*b*(1+a):null;
  status('impact','예상 평가액 변화 '+won(delta)+' · 가격과 환율의 복합 효과 포함');
  status('targetGap',r.cash==null?'순자산 확인 대기':Number.isFinite(t)?'현재 − 목표 '+((r.cash-t)*100).toFixed(2)+'%p':'목표 비중 미설정');
}
for(const id of ['shock','usdShock','target','findStock','sortStock','groupRisk'])txEl(id).oninput=drawRisk;
txEl('target').value=localStorage.targetCash||'';
txEl('target').onchange=()=>{localStorage.targetCash=txEl('target').value};
async function updateHistory(result){
  const initial=!book;
  book=result||await api('/api/history',{});
  priceSeries.clear();
  for(const entry of book.prices||[]){
    const key=entry.slice(0,3).join(':');
    if(!priceSeries.has(key))priceSeries.set(key,[]);
    priceSeries.get(key).push(entry);
  }
  if(initial)txEl('watch').value=book.settings.watch.join(', ');
  drawOverview();drawRisk();drawNotes();
  const effects=txEl('effects');effects.replaceChildren();
  const attr=book.attribution;
  status('basis',attr?attr.start+' ~ '+attr.end+' · 양일 가격이 확인된 종목의 전일 수량 고정 시나리오입니다. 매매·배당·분할을 조정하지 않아 실제 손익과 다를 수 있습니다.':'연속된 두 날짜의 동일 계좌 기록 대기');
  for(const x of attr?.rows||[])addCells(effects,[profileNames[x.profile],stockLabel(x.symbol,x.currency),pct(x.local),pct(x.krw),won(x.price),won(x.fx)]);
  status('scheduler','일별 기록 '+book.state.history+' · 원장 '+book.state.ledger);
  const days=txEl('days'),periods=txEl('periods'),select=txEl('flowDay');
  const selected=select.value;
  days.replaceChildren();periods.replaceChildren();select.replaceChildren();
  for(let i=book.history.length-1;i>=0;i--){
    const r=book.history[i],prior=book.history[i-1];
    addCells(days,[kst(r.at),won(r.nav),r.partial_stock!=null?won(r.partial_stock)+' (부분)':won(r.stocks),r.fx,r.flow]);
    if(prior?.nav!=null&&r.nav!=null&&Date.parse(r.day)-Date.parse(prior.day)===86400000&&Date.parse(r.day)+15*3600000<Date.now())
      select.add(new Option(kst(prior.at)+' → '+kst(r.at),String(i)));
  }
  if(selected)select.value=selected;
  for(const [label,r] of Object.entries(book.periods))
    addCells(periods,r?[label,r.end,won(r.net),won(r.profit),pct(r.twr),pct(r.annual),pct(r.xirr),pct(r.mdd),pct(r.daily_vol)]:[label,'검산 대기']);
}
txEl('flows').onsubmit=async e=>{
  e.preventDefault();
  const i=Number(txEl('flowDay').value),r=book.history[i];
  try{
    await updateHistory(await api('/api/flow',{day:r.day,at:r.at,prior:book.history[i-1].at,checked:txEl('verified').checked,flow:txEl('flowValue').value}));
    e.target.reset();status('flowMsg','사용자 확인값을 저장했습니다.');
  }catch{status('flowMsg','두 기록의 계좌 구성과 입력값을 확인하세요.',true)}
};
async function loadQuotes(){
  const body=txEl('prices');body.replaceChildren();status('quoteMsg','조회 중…');
  try{
    const quotes=await api('/api/market',{});body.replaceChildren();
    for(const [symbol,q] of Object.entries(quotes))addCells(body,[stockLabel(symbol,q?.currency),q?q.price+' '+q.currency:'미확인',pct(q?.change),q?.at,kst(q?.received)]);
    status('quoteMsg','가격 변화는 전일 종가 기준이 아닙니다.');
  }catch{status('quoteMsg','시세 조회 실패 · 토스 연결을 확인하세요.',true)}
}
txEl('quotes').onclick=loadQuotes;
function drawNotes(){
  const panel=txEl('research');panel.replaceChildren();
  const codes=new Set([...book.settings.watch,...portfolioCache.risk.ranked.map(x=>x.symbol)]);
  for(const code of codes){
    const item=book.settings.notes[code];
    if(item)panel.append(node('h3',stockLabel(code)),node('p',[item.thesis,item.risk,item.event].filter(Boolean).join(' · ')));
  }
  if(!panel.childNodes.length)panel.textContent='연결된 메모 없음 · Settings에서 가져오기';
}
async function saveSettings(watch,notes){
  const data={watch,notes};
  if(new TextEncoder().encode(JSON.stringify(data)).length>9900)throw Error();
  book.settings=await api('/api/settings',data);drawNotes();drawRisk();
}
txEl('watchForm').onsubmit=async e=>{
  e.preventDefault();
  try{
    await saveSettings(txEl('watch').value.toUpperCase().split(/[,\s]+/).filter(Boolean),book.settings.notes);
    await loadQuotes();
  }catch{status('quoteMsg','종목코드와 개수를 확인하세요. 최대 40개입니다.',true)}
};
txEl('download').onclick=()=>{
  if(!book)return;
  const {as_of,risk}=portfolioCache;
  const data={schema:'jia.summary.v1',as_of,scope:'observed securities only',excluded:risk.excluded,
    holdings:risk.ranked.map(({symbol,currency,weight})=>({symbol,currency,weight})),usd_share:risk.usd_share,watch:book.settings.watch};
  const a=node('a','');a.href=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:'application/json'}));
  a.download='jia-summary.local.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
};
txEl('importNotes').onclick=async()=>{
  try{
    const file=txEl('notes').files[0];if(file.size>10000)throw Error();
    const data=JSON.parse(await file.text());if(data.schema!=='jia.research.v1')throw Error();
    await saveSettings(book.settings.watch,data.notes);status('notesMsg','리서치 저장 완료');await loadPortfolio();
  }catch{status('notesMsg','JSON 형식과 크기(10 KB 이하)를 확인하세요.',true)}
};
txEl('macroLoad').onclick=async()=>{
  const names={DGS2:'미 국채 2년 (%)',DGS10:'미 국채 10년 (%)',VIXCLS:'VIX',BAMLH0A0HYM2:'미 하이일드 OAS (%p)',WALCL:'연준 총자산 (백만 USD)'};
  const panel=txEl('macroList');panel.replaceChildren();status('macroState','공개 데이터 조회 중…');
  try{
    const r=await api('/api/macro',{});
    for(const [key,name] of Object.entries(names)){
      const data=r.values?.[key],item=node('div','');item.className='metric';
      item.append(node('small',name),node('strong',data?.value||'미확인'),node('p',key+' · '+shown(data?.day)));panel.append(item);
    }
    status('macroState',(r.failed?'갱신 실패 · 마지막 수신 ':'수신 ')+kst(r.at),r.failed);
  }catch{status('macroState','조회 실패',true)}
};

function registration(which){
  const balance=['cash','stocks'].includes(which);
  txEl('regTabs').hidden=balance;
  txEl('backTx').hidden=!balance;
  if(balance)pageHeading('tx');
  const auto=which==='auto',create=auto||which==='manual';
  if(!create){form.elements.key.value='';form.elements.secret.value='';form.elements.account.value=''}
  for(const button of txEl('regTabs').children)button.setAttribute('aria-pressed',String(button.dataset.reg===which));
  for(const name of ['accounts','stocks','cash','create'])txEl(name+'Panel').hidden=(create?'create':which)!==name;
  if(create){
    const select=form.elements.broker;
    const changed=(['toss','kis'].includes(select.value)!==auto);
    if(changed){form.reset();status('saveStatus','')}
    for(const opt of select.options)opt.disabled=opt.hidden=auto!==['toss','kis'].includes(opt.value);
    if(changed||select.selectedOptions[0]?.disabled||!select.value){
      select.value=auto?'toss':'samsung';
      for(const k of ['key','secret','account'])form.elements[k].value='';
      status('saveStatus','');
    }
    txEl('createPanel').querySelector('h2').textContent=auto?'증권사 API 연결':'수동 계좌 추가';
    txEl('testBox').hidden=!auto;
    updateLabels();
  }
}
for(const b of txEl('regTabs').children)b.onclick=()=>registration(b.dataset.reg);
registration('accounts');
document.addEventListener('click',e=>{if(!txEl('extras').contains(e.target))txEl('extras').open=false});
document.addEventListener('keydown',e=>{if(e.key==='Escape')txEl('extras').open=false});

// The overview is a projection of the same observation and daily series as the details.
function homeTrend(){
  if(!portfolioCache||txEl('overview').hidden)return;
  const end=todayKey(),days=Number(txEl('homePeriod').value);
  const records=new Map((book?.charts?.day||[]).map(row=>[row.end,row.assets?.[scope()||'all']]));
  const points=Array.from({length:days},(_,i)=>{
    const key=shifted(end,1-days+i),v=records.get(key);
    return {key,label:key.slice(5).replace('-','.'),value:v==null?null:Number(v)};
  });
  const read=p=>status('homePoint',p.key+' · '+won(p.value)+' · 입출금 포함');
  const last=points.filter(p=>p.value!=null).at(-1);
  if(last)read(last);else status('homePoint','확인 자산 기록 대기 · 입출금 포함');
  drawGraph('homeChart',points,'value','base',read);
}
new ResizeObserver(homeTrend).observe(txEl('homeChart'));
function pair(label,value,change){
  const row=node('div',''),amount=node('strong',value);
  amount.className=tone(change);row.className='pair';
  row.append(node('span',label),amount);
  return row;
}
function drawWorkspace(stock,cash,accounts){
  homeTrend();
  const split=txEl('split'),sum=total([stock,cash]);
  split.replaceChildren();
  if(sum>0&&stock>=0&&cash>=0){
    const bar=node('progress','');
    bar.max=sum;bar.value=stock;bar.setAttribute('aria-label','확인 자산 중 주식 비중');
    split.append(bar,pair('주식 · '+pct(stock/sum),won(stock)),pair('현금 · '+pct(cash/sum),won(cash)));
  }else split.append(node('p','구성비 확인 대기'));
  const parts=txEl('byAccount'),top=txEl('topStocks');
  parts.replaceChildren(node('small','계좌별 확인 자산 · 연결 상태'));
  const profiles=Object.values(profileRows).filter(p=>inScope(p.id));
  for(const p of profiles){
    const account=accounts.find(a=>a.profile_id===p.id);
    const complete=scopeTotals(p.id)?.equity_krw;
    const partial=total([...portfolioCache.risk.slices.filter(s=>s.profile===p.id).map(s=>s.value),
      ...cashAmounts(account?[account]:[],'KRW'),
      ...(portfolioCache.totals.fx_rate&&account?cashAmounts([account],'USD').map(x=>x*portfolioCache.totals.fx_rate):[])]);
    const state=!account?'조회 실패':account.stale?'지난 잔고':pendingRows(account.positions).length?'등록 '+account.positions.length+'종목':p.mode==='manual'?'수동':complete==null?'일부':'API';
    const row=node('button','');
    const amount=complete??partial;
    row.append(node('span',p.label+' · '+state),node('strong',amount==null&&account&&pendingRows(account.positions).length?'재확인 필요':won(amount)));
    row.onclick=()=>chooseScope(p.id);parts.append(row);
  }
  top.replaceChildren();
  const leaders=currentRows.filter(r=>r.value!=null).sort((a,b)=>b.value-a.value).slice(0,5);
  for(const r of leaders){
    const button=node('button',''),name=node('span',r.name),value=node('strong',won(r.value));
    const delta=node('small',signed(r.day));delta.className=tone(r.day);
    name.append(node('small',r.currency+' · '+amountText(r.quantity,6)+'주'+manualLabel(r.rows)+(r.partial?' · 일부':'')));
    value.append(delta);
    const mark=node('b',r.name.slice(0,2));mark.setAttribute('aria-hidden','true');mark.className='emblem '+(r.currency==='USD'?'USD':'samsung');
    button.append(mark,name,value);
    button.onclick=()=>{txEl('search').value=r.symbol;txEl('currency').value='';route('positions')};
    top.append(button);
  }
  if(!leaders.length)top.append(node('p',currentRows.length?'등록 종목이 있습니다. 수량 또는 시세 확인이 필요합니다.':'확인된 보유종목이 없습니다.'));
  drawManagement(profiles,accounts);
}
function drawManagement(profiles,accounts){
  const picker=txEl('accountPicker'),info=txEl('accountInfo');
  picker.replaceChildren(node('h2','등록 계좌 · '+profiles.length));
  info.replaceChildren();
  const selected=profiles.find(p=>p.id===selectedAccount)||profiles[0];
  for(const p of profiles){
    const b=node('button',p.label);
    b.append(node('small',[p.owner_label||'본인',brokerLabel(p.broker),p.mode==='manual'?'수동':'API'].join(' · ')));
    b.setAttribute('aria-pressed',String(p===selected));
    b.onclick=()=>{selectedAccount=p.id;drawManagement(profiles,accounts);txEl('accountInfo').focus()};
    picker.append(b);
  }
  if(!selected){info.append(node('p','API 연결 또는 수동 계좌를 선택해 등록하세요.'));return}
  const p=selected,id=p.id,a=accounts.find(x=>x.profile_id===id),rows=groupPositions(portfolioCache,id);
  info.tabIndex=-1;
  if(info.dataset.profile!==id){
    info.dataset.profile=id;
    for(const details of txEl('accountsPanel').querySelectorAll('details'))details.open=false;
    txEl('editProfiles').value=id;fillEdit();
    txEl('comparisonForm').reset();txEl('comparisonProfiles').value=id;
    const stamp=txEl('comparisonForm').elements.as_of;
    delete stamp.dataset.touched;stamp.value=localNow();
    status('comparisonStatus','');status('editStatus','');
  }
  const state=!a?'잔고 조회 실패':a.stale?'지난 잔고 · 합계 제외':p.connection_state;
  const valid=rows.filter(r=>!r.partial);
  const amount=c=>total(cashAmounts(a?[a]:[],c));
  info.append(node('h2',p.label+' · '+shown(p.account_masked)),node('p',state+' · '+kst(a?.as_of||p.last_checked_at)),
    pair('순자산 · 앱 대조 전',won(scopeTotals(id)?.equity_krw)),
    pair('확인 주식',won(total(valid.map(r=>r.value)))),
    pair('원화 예수금',won(amount('KRW'))),pair('달러 예수금',amount('USD')==null?'미확인':'$'+amountText(amount('USD'))),
    pair('평가손익',won(total(rows.map(r=>r.partial?null:r.profit)))));
  if(a){
    const issues=missingLabels(a);
    if(p.broker==='toss'&&p.mode==='api'&&['KRW','USD'].some(c=>a.cash[c]?.amount==null))
      issues.unshift('예수금 API 미제공 · 거래·검산에서 앱 잔액 입력');
    for(const check of a.app_checks||[])issues.push(check.currency+' '+(check.metric==='securities'?'주식':'총액')+' 대조 '+(({match:'일치',mismatch:'불일치',time_gap:'시각 차이'})[check.status]||'미확인'));
    info.append(node('p',issues.join(' · ')||'증권사 앱 잔고 대조 필요'));
  }
  function action(label,fn){
    const b=node('button',label);b.onclick=fn;info.append(b);
  }
  const pending=pendingRows(a?.positions||[]);
  if(pending.length){
    info.append(node('h3','등록 '+pending.length+'종목 · 참고액은 합계 제외'));
    const list=node('div','');list.className='manualList';reviewList(list,pending);info.append(list);
  }
  action('수정·삭제',()=>manageAccount('accounts',id));
  action('앱 잔고 대조',()=>{
    const target=txEl('comparisonProfiles'),details=target.closest('details');
    if(target.value!==id)txEl('comparisonForm').reset();
    target.value=id;details.open=true;details.scrollIntoView();
  });
  action('거래·검산',()=>{chooseScope(id);route('tx')});
  if(p.mode==='api')action('연결 검사',()=>{
    registration('auto');txEl('testBox').open=true;txEl('profiles').value=id;
    txEl('check').value='auth';txEl('live').click();txEl('testBox').scrollIntoView();
  });
}
txEl('brand').onclick=()=>route('overview');
function pendingRows(rows){
  return rows.filter(p=>!p.stale&&p.source==='manual'&&p.balance_status==='needs_confirmation');
}
function referenceText(p){
  return p.reference_market_value==null?'시세 미확인':amountText(p.reference_market_value)+' '+p.currency;
}
function reviewList(target,rows){
  target.replaceChildren();
  for(const p of rows){
    const b=node('button',''),name=node('span',stockLabel(p.symbol,p.currency,p.name)+' · '+amountText(p.quantity,8)+'주');
    name.append(node('small',profileNames[p.profile_id]+' · '+kst(p.input_as_of)));
    b.append(name,node('strong',referenceText(p)));
    b.onclick=()=>{
      chooseScope(p.profile_id);
      route('portfolioPage');registration('stocks');
      const f=txEl('holdingForm');
      if(f.elements.symbol.value&&f.elements.symbol.value!==p.symbol){
        status('holdingStatus','입력 중인 내용을 먼저 확인하세요.');return;
      }
      const row=[...txEl('holdingList').rows].find(t=>t.dataset.account===p.profile_id&&t.dataset.symbol===p.symbol&&t.dataset.unit===p.currency);
      if(row)row.querySelector('button').click();
      status('holdingStatus',row?'증권사 앱과 수량·단가를 대조한 뒤 확인 시각을 입력하고 저장하세요.':'매매내역과 보유 수량을 확인하세요.');
    };
    target.append(b);
  }
}
function reviewManual(){
  const rows=pendingRows(currentRows.flatMap(r=>r.rows));
  const box=txEl('reviewHoldings');
  box.hidden=!rows.length;
  if(box.hidden)return;
  const fx=Number(portfolioCache.totals.fx_rate);
  const ref=total(rows.map(p=>p.reference_market_value==null?null:p.currency==='KRW'?Number(p.reference_market_value):fx>0?p.reference_market_value*fx:null));
  status('manualCount','수동 등록 '+rows.length+'건 · 수량 재확인');
  status('referenceTotal',ref==null?'참고액 미확인':'참고 '+won(ref)+' · 합계 제외');
  reviewList(txEl('reviewRows'),rows);
}

function sheetNumber(value){
  const n=String(value??'').trim().replaceAll(',','').replace(/%$/,'').replace('−','-');
  return n&&Number.isFinite(Number(n))?Number(n):null;
}
function epsChange(previous,value){
  if(previous==null||value==null)return '비교 불가';
  if(value===previous)return '보합';
  if(previous<0&&value>0)return '흑자 전환';
  if(previous>=0&&value<0)return '적자 전환';
  if(previous<0)return value>previous?'적자 축소':'적자 확대';
  if(previous===0)return '흑자 전환';
  const rate=Math.abs((value-previous)/previous*100);
  return (value>previous?'▲ ':'▼ ')+(rate<0.1?'<0.1':amountText(rate,1))+'%';
}
function revisionPlot(panel,revision,scale){
  const box=node('div',''),head=node('div',''),bar=node('canvas','');
  box.className='epsRevision';head.className='pair';
  const label=revision==null?'자료 없음':revision===0?'변동 없음':
    (revision>0?'▲ 상향 ':'▼ 하향 ')+amountText(Math.abs(revision),2)+'%';
  const change=node('strong',label);change.className=tone(revision);
  head.append(node('span','90일 EPS 추정치 수정'),change);
  box.append(head);
  if(revision!=null){
    bar.width=600;bar.height=18;bar.setAttribute('aria-hidden','true');
    const ctx=bar.getContext('2d'),styles=getComputedStyle(panel);
    ctx.fillStyle=styles.getPropertyValue(revision>0?'--plus':'--minus').trim();
    ctx.fillRect(300,0,300*revision/scale,18);
    ctx.fillStyle=styles.getPropertyValue('--dim').trim();ctx.fillRect(299,0,2,18);
    box.append(bar);
    const ticks=node('div','');ticks.className='revisionScale';
    for(const v of ['−'+scale+'%','0','+'+scale+'%'])ticks.append(node('span',v));
    box.append(ticks);
  }
  return box;
}
function companyPlot(item,row,revisionScale){
  const sets=[
    ['EPS 전망',[[4,'FY'],[5,'FY+1'],[6,'FY+2']]],
    ['목표가',[[3,'분석일 주가'],[17,'목표가']]],
    ['P/E',[[15,'P/E'],[16,'선행 P/E']]]
  ].filter(([,fields])=>fields.filter(([i])=>sheetNumber(row[i])!=null).length>=2);
  if(!sets.length)return;
  const panel=node('div',''),tabs=node('div',''),plot=node('div','');
  panel.className='forecast';tabs.className='switcher';plot.className='plot';
  tabs.setAttribute('role','group');tabs.setAttribute('aria-label','비교 지표');
  function show(index){
    [...tabs.children].forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    const fields=sets[index][1],values=fields.map(([i])=>sheetNumber(row[i]));
    const min=Math.min(0,...values),max=Math.max(0,...values);
    const length=max-min||1;
    plot.replaceChildren();
    const eps=fields[0][0]===4;
    plot.classList.toggle('epsPlot',eps);
    if(eps)plot.append(node('small','회계연도별 EPS · 직전 연도 대비'));
    for(const [j,[i,label]] of fields.entries()){
      const v=values[j],line=node('div',''),bar=node('canvas','');
      const prior=values[j-1];
      const direction=prior==null||v==null?'':tone(v-prior);
      line.className='plotLine';
      bar.width=500;bar.height=30;bar.setAttribute('aria-hidden','true');
      const ctx=bar.getContext('2d'),styles=getComputedStyle(panel);
      const base=-min/length*500;
      if(v!=null){
        const color=eps?({up:'--plus',down:'--minus'}[direction]||'--dim'):
          (v<0?'--minus':j===0?'--dim':'--accent');
        ctx.fillStyle=styles.getPropertyValue(color).trim();
        ctx.fillRect(base,0,500*v/length,30);
      }
      if(min<0&&max>0){ctx.fillStyle=styles.getPropertyValue('--fg');ctx.fillRect(base-1,0,2,30)}
      line.append(node('span',label),bar,node('strong',v==null?'—':row[i]));
      if(eps){
        const badge=node('small',j===0?(v==null?'자료 없음':'기준'):epsChange(prior,v));
        badge.className=direction;line.append(badge);
      }
      plot.append(line);
    }
    if(eps)plot.append(revisionPlot(panel,sheetNumber(row[14]),revisionScale));
  }
  for(const [i,[name]] of sets.entries()){
    const b=node('button',name);b.onclick=()=>show(i);tabs.append(b);
  }
  panel.append(tabs,plot);item.append(panel);show(0);
}

async function loadCompanies(){
  const list=txEl('companies'),query=txEl('companyQuery'),sector=txEl('sector'),link=txEl('sheetLink');
  list.replaceChildren();link.hidden=true;
  query.oninput=sector.onchange=null;
  status('researchStatus','분석 자료 조회 중…');
  try{
    const response=await fetch('/api/company',{cache:'no-store'});
    const {rows,url}=await response.json();
    if(!response.ok)throw Error();
    if(!rows?.length){status('researchStatus','저장된 기업분석이 없습니다.');return}
    if(typeof url==='string'&&url.startsWith('https://docs.google.com/spreadsheets/d/')){
      link.href=url;link.hidden=false;
    }
    const [headers,...records]=rows;
    // Same symmetric scale for every company, even after filtering.
    const revisionScale=5*Math.ceil(records.reduce((max,r)=>Math.max(max,Math.abs(sheetNumber(r[14])??0)),5)/5);
    const previous=sector.value;
    const categories=[...new Set(records.map(r=>r[2]).filter(Boolean))];
    sector.replaceChildren(new Option('전체 분류',''),...categories.map(c=>new Option(c,c)));
    if(categories.includes(previous))sector.value=previous;
    function render(){
      list.replaceChildren();
      for(const row of records){
        if(!row[1]||!String(row[1]).toLowerCase().includes(query.value.trim().toLowerCase())||
          (sector.value&&sector.value!==row[2]))continue;
        const item=node('details',''),heading=node('summary','');
        heading.append(node('b',row[1]),node('b',row[18]??'—'),node('small',[row[2],row[0]].filter(Boolean).join(' · ')),node('small','기대수익'));
        item.name='companyDetail';
        heading.children[1].className=tone(sheetNumber(row[18]));
        item.append(heading);list.append(item);
        item.ontoggle=()=>{
          if(!item.open)return;
          if(!item.querySelector('.forecast')){
            companyPlot(item,row,revisionScale);
            const graph=item.querySelector('.forecast');
            if(graph)heading.after(graph);
          }
          if(item.getBoundingClientRect().top>innerHeight*.5)item.scrollIntoView({block:'start'});
        };
        for(const [title,fields] of [['분석일 기준',[3,17,18,19,20]],['이익 전망',[4,5,6,7,8,9,10,14]],['수익성 · 밸류에이션',[11,12,13,15,16]],['시장 지표',[21,22,23,24]]]){
          const section=node('details','');section.className='indicatorGroup';
          section.open=fields[0]===3;
          section.append(node('summary',title));
          item.append(section);
          for(const i of fields){
            if(!headers[i])continue;
            const line=node('div','');line.className='pair';
            line.append(node('span',headers[i].replace(/\s+/g,' ')),node('b',row[i]??'—'));
            section.append(line);
          }
        }
      }
      status('researchStatus',list.childElementCount+'개 · 시트 저장본 · 실시간 아님');
    }
    query.oninput=sector.onchange=render;render();
  }catch{status('researchStatus','기업분석 저장본을 읽을 수 없습니다.',true)}
}
