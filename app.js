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
  const list=document.getElementById('accountList');
  const previousEdit=edit.value;
  for(const element of [select,manual,cash,comparison,edit,holding,list])element.replaceChildren();
  profileNames={};profileRows={};
  for(const p of data.profiles){
    const brokerName=p.broker==='toss'?'토스증권':p.broker==='kis'?'한국투자증권':p.broker==='esop'?'우리사주조합':'삼성증권';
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
document.getElementById('editProfileForm').addEventListener('submit',async event=>{event.preventDefault();const f=event.target;const data=Object.fromEntries(new FormData(f));data.authorized=f.elements.authorized.checked;try{await api('/api/profiles/update',data);location.reload()}catch(error){status('editStatus',error.message,true)}});
document.getElementById('deleteProfile').addEventListener('click',async()=>{const id=document.getElementById('editProfiles').value;const p=profileRows[id];if(!p)return;const confirmation=prompt(`계좌와 로컬 데이터를 삭제합니다. 확인하려면 프로필 이름을 입력하세요: ${p.label}`);if(confirmation===null)return;try{await api('/api/profiles/delete',{id,confirm_label:confirmation});location.reload()}catch(error){status('editStatus',error.message,true)}});
function updateLabels(){const broker=form.elements.broker.value;const manual=broker==='esop'||broker==='samsung'||broker==='toss_ria';document.getElementById('accountLabel').textContent=broker==='esop'?'계좌번호 (선택)':manual?'계좌번호 (명의자가 직접 입력)':broker==='kis'?'한국투자증권 계좌번호 (8자리-2자리)':'토스증권 accountSeq (모르면 비워두세요)';document.getElementById('credentialGroup').hidden=manual;document.getElementById('environmentGroup').hidden=manual;form.elements.account.required=manual&&broker!=='esop';form.elements.owner_label.required=form.elements.relation.value==='family';form.elements.environment.disabled=broker!=='kis';if(broker!=='kis')form.elements.environment.value='real';if(manual){form.elements.key.value='';form.elements.secret.value=''}}
form.elements.broker.addEventListener('change',updateLabels);updateLabels();
form.elements.relation.addEventListener('change',updateLabels);
form.addEventListener('submit',async event=>{event.preventDefault();status('saveStatus','Mac Keychain에 저장 중…');const data=Object.fromEntries(new FormData(form));data.authorized=form.elements.authorized.checked;data.environment=form.elements.environment.value;try{await api('/api/profiles',data);form.reset();updateLabels();status('saveStatus','이 Mac에 저장했습니다.');await refresh();await loadPortfolio()}catch(error){status('saveStatus',error.message,true)}});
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
async function loadHoldings(){lotFields();const response=await fetch('/api/manual-holdings',{cache:'no-store'});const data=await response.json();const body=document.getElementById('holdingList');body.replaceChildren();for(const row of data.holdings){const tr=document.createElement('tr');for(const value of [profileNames[row.profile_id]||'수동 계좌',stockLabel(row.symbol,row.currency),row.currency,row.quantity,row.average_price,row.as_of]){const td=document.createElement('td');td.textContent=shown(value);tr.append(td)}const cell=document.createElement('td');for(const [label,handler] of [['수정',()=>{const f=document.getElementById('holdingForm');for(const key of ['profile_id','symbol','currency','quantity','average_price'])f.elements[key].value=row[key];lotFields(row.lots);f.elements.as_of.value=localNow();f.elements.as_of.dataset.touched='1';f.scrollIntoView({behavior:'smooth'})}],['삭제',async()=>{if(!confirm('이 보유종목을 삭제할까요?'))return;try{await api('/api/manual-holdings/delete',{profile_id:row.profile_id,symbol:row.symbol,currency:row.currency});status('holdingStatus','삭제했습니다. 계좌 입력 완료 상태가 해제되었습니다.');await loadHoldings();await loadPortfolio()}catch(error){status('holdingStatus',error.message,true)}}]]){const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=label;button.addEventListener('click',handler);cell.append(button)}tr.append(cell);body.append(tr);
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
  const displayedTotals=selected?(data.groups.find(group=>group.level==='account'&&group.key===selected)?.totals||null):data.totals;
  const accounts=data.accounts.filter(account=>!selected||account.profile_id===selected);
  // Keep observed subtotals separate from complete broker balances.
  const subset=(ids,kind,currency)=>{
    let sum=0,seen=false;
    for(const a of accounts){
      if(a.stale||!ids.includes(a.profile_id))continue;
      const values=kind==='cash'?[a.cash[currency]?.amount]:a.positions.filter(p=>p.currency===currency&&p.balance_status!=='needs_confirmation').map(p=>p.market_value);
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
    if(selected&&!group.profile_ids.includes(selected))continue;
    if(selected?group.level!=='account':group.level==='account')continue;
    const label=group.level==='account'?'계좌':group.level==='owner'?'명의자':'증권사';
    const key=group.level==='account'?profileNames[group.key]||'계좌':group.level==='broker'?({toss:'토스증권',kis:'한국투자증권',samsung:'삼성증권',esop:'우리사주조합'}[group.key]||group.key):group.key;
    const total=group.totals;
    addCells(groups,[label,key,balance(total,'securities','KRW',group.profile_ids),balance(total,'securities','USD',group.profile_ids),balance(total,'cash','KRW',group.profile_ids),balance(total,'cash','USD',group.profile_ids),total.equity_krw,total.status==='calculated'?'산출액':'부분 조회']);
  }
  const body=document.getElementById('positionList');body.replaceChildren();
  for(const row of data.positions.filter(row=>!selected||row.profile_id===selected)){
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
document.getElementById('portfolioFilter').addEventListener('change',()=>{if(portfolioCache)renderPortfolio(portfolioCache)});
let portfolioBusy=false;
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
    for(const account of data.accounts){const option=document.createElement('option');option.value=account.profile_id;option.textContent=profileNames[account.profile_id]||'계좌';filter.append(option)}
    filter.value=previous;drawOverview();renderPortfolio(data);drawRisk();
    try{await updateHistory()}catch{status('caption','일별 기록을 불러오지 못했습니다.',true)}
  }catch(error){status('portfolioStatus',error.message,true);status('fresh','갱신 실패 · 기존 표시값은 참고용',true)}
  finally{txEl('reload').disabled=false;portfolioBusy=false;if(portfolioQueued){portfolioQueued=false;loadPortfolio()}}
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
function openTransactions(){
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
  txEl('statement').hidden=profileRows[profile]?.mode!=='manual';
  txEl('statementResult').replaceChildren();
  txEl('approve').hidden=true;
  if(!profile) return status('txStatus','등록된 계좌를 선택하세요.');
  const controls=document.querySelectorAll('#tx input,#tx select,#tx button,#tx textarea,nav button');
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
    const value=await api('/api/ledger',data);
    if(value.statement){
      const {proof,confirmed,totals}=value.statement;
      txEl('approve').dataset.proof=proof;txEl('approve').hidden=confirmed;
      const labels={realized:'매매 실현손익',sold_cost:'매도원가',BUY:'매수',SELL:'매도',DIVIDEND:'배당',INTEREST:'이자',FEE:'수수료',TAX:'세금',DEPOSIT:'입금',WITHDRAWAL:'출금'};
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
    for(const r of value.rows) addCells(txEl('txRows'),[r.trade,r.settlement,r.kind,stockLabel(r.symbol,r.currency),r.quantity,r.currency,r.amount,r.repeated ? shown(r.state)+' · API 반복 확인' : r.duplicate ? shown(r.state)+' · 중복 후보' : r.state,r.source]);
    status('txStatus',value.rows.length+'건 · 명세서 확인 '+value.rows.filter(r=>r.state==='명세서 대조 완료').length+'건');
    if(value.result) {
      const r=value.result;
      const labels={BUY:'매수',SELL:'매도',DEPOSIT:'입금',WITHDRAWAL:'출금',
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
  finally {controls.forEach(el=>el.disabled=false)}
}

// Dashboard views share the same portfolio observation.
let book=null;
const won=v=>v==null?'미확인':Number(v).toLocaleString('ko-KR',{maximumFractionDigits:0})+'원';
const pct=v=>v==null?'—':(v*100).toFixed(2)+'%';
const kst=v=>v?new Date(v).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'}):'—';
function node(tag,value){
  const el=document.createElement(tag);el.textContent=value;return el;
}
function route(page){
  for(const button of document.querySelectorAll('nav button')){
    const active=button.dataset.page===page;
    txEl(button.dataset.page).hidden=!active;
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
  }
  if(page==='tx')openTransactions();else resetLedger();
  if(page==='market'&&book)loadQuotes();
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>route(b.dataset.page));
route('overview');
document.documentElement.classList.toggle('light',localStorage.theme==='light');
txEl('theme').onclick=()=>{localStorage.theme=document.documentElement.classList.toggle('light')?'light':'dark'};
txEl('reload').onclick=loadPortfolio;
function drawOverview(){
  const {risk,totals,as_of,errors,accounts,fx}=portfolioCache;
  const cards=txEl('overviewTotals');cards.replaceChildren();
  const full=totals.equity_krw!=null;
  const stock=totals.observed_securities_krw??risk.stock;
  for(const [label,value,note] of [
    [full?'등록 순자산':'확인된 자산 소계',won(full?totals.equity_krw:risk.subtotal),full?'증권사 앱 대조 전':'미확인 잔고 제외 · 순자산 미확정'],
    ['주식 평가액',won(stock),risk.ranked.length+'개 종목 · '+risk.excluded+'개 보유 행 제외'],
    ['확인된 예수금',won(risk.known_cash),full?'현금 비중 '+pct(risk.cash):'확인된 통화만 원화 환산'],
    ['보유 평가손익',won(risk.profit),risk.profit_count+'개 보유 행 기준 · 당일 손익 제외']
  ]){
    const card=node('div','');card.className='metric';
    card.append(node('small',label),node('strong',value),node('span',note));cards.append(card);
  }
  status('fresh',kst(as_of)+' · '+(full?'등록 계좌 산출액':'부분 조회 · 전체 순자산 미확정'));
  status('exchange','USD/KRW '+shown(totals.fx_rate)+' · '+shown(fx?.source)+' · '+kst(fx?.received_at||fx?.as_of));
  const leaders=txEl('leaders');leaders.replaceChildren();
  for(const row of risk.ranked){
    const line=node('div','');line.className='pair';
    line.append(node('strong',stockLabel(row.symbol,row.currency)),node('span',won(row.value)+' · '+pct(row.weight)));
    const bar=node('progress','');bar.max=1;bar.value=row.weight||0;bar.setAttribute('aria-label',stockLabel(row.symbol,row.currency));
    leaders.append(line,bar);
  }
  if(!risk.ranked.length)leaders.textContent='평가 가능한 보유종목 없음';
  const alerts=txEl('alerts');alerts.replaceChildren();
  const accountBars=txEl('accountBars');accountBars.replaceChildren();
  if(!accounts.length)alerts.append(node('p','Accounts에서 계좌를 등록하거나 연결 상태를 확인하세요.'));
  for(const a of accounts){
    const label=profileNames[a.profile_id]||'계좌';
    const parts=risk.slices.filter(x=>x.profile===a.profile_id);
    const value=parts.length?parts.reduce((sum,x)=>sum+Number(x.value),0):null;
    const line=node('button','');line.className='accountJump';
    line.append(node('strong',label),node('span',a.stale?'지난 잔고':won(value)));
    line.onclick=()=>{txEl('portfolioFilter').value=a.profile_id;renderPortfolio(portfolioCache);route('portfolio')};
    accountBars.append(line);
    const issues=missingLabels(a,true);
    if(issues.length)alerts.append(node('p',label+' · '+issues.join(' / ')));
  }
  for(const e of errors)alerts.append(node('p',e.message));
  if(!alerts.childNodes.length)alerts.append(node('p','누락된 잔고 없음 · 증권사 앱 대조 전'));
  status('overviewFx','USD/KRW '+shown(totals.fx_rate)+' · '+shown(fx?.source));
  const daily=book?.periods['1일'], latest=book?.periods['연속 확인 기간'];
  status('returnLine','최근 일 손익 '+(daily?won(daily.profit)+' ('+daily.end+')':'검산 대기')+
    ' · 누적 TWR '+(latest?pct(latest.twr)+' ('+latest.end+')':'검산 대기'));
}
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
function chart(history){
  const ctx=txEl('trend').getContext('2d');ctx.clearRect(0,0,800,260);
  const rows=history.slice(-90).map(row=>({...row}));
  const nav=rows.at(-1)?.nav!=null;
  for(const row of rows)if(row.stocks==null)row.stocks=row.partial_stock;
  const values=rows.map(r=>nav?r.nav:r.stocks).filter(v=>v!=null).map(Number);
  txEl('trend').hidden=values.length<2;
  if(!values.length){status('caption','평가 기록 대기');return}
  if(values.length===1){
    const first=rows.find(r=>(nav?r.nav:r.stocks)!=null);
    status('caption',first.day+' · '+(nav?'순자산':'확인된 주식')+' '+won(values[0])+' · 두 번째 기록부터 추이를 표시합니다.');
    return;
  }
  const hi=Math.max(...values),lo=Math.min(...values);
  ctx.fillStyle='#7593b2';ctx.font='23px system-ui';ctx.fillText(won(hi),8,26);
  if(hi!==lo)ctx.fillText(won(lo),8,252);
  ctx.strokeStyle=ctx.fillStyle='#30b893';ctx.lineWidth=4;
  let lastPoint=null;
  for(const [i,r] of rows.entries()){
    const v=nav?r.nav:r.stocks;
    if(v==null){lastPoint=null;continue}
    const x=rows.length===1?400:12+776*i/(rows.length-1),y=hi===lo?130:210-160*(v-lo)/(hi-lo);
    if(lastPoint&&Date.parse(r.day)-lastPoint.day===86400000){
      ctx.beginPath();ctx.moveTo(lastPoint.x,lastPoint.y);ctx.lineTo(x,y);ctx.stroke();
    }
    ctx.beginPath();ctx.arc(x,y,6,0,Math.PI*2);ctx.fill();lastPoint={x,y,day:Date.parse(r.day)};
  }
  status('caption',(nav?'순자산':'확인된 주식 · 현금 제외')+' · '+rows[0].day+' ~ '+rows.at(-1).day+' · '+values.length+'일');
}
async function updateHistory(result){
  const initial=!book;
  book=result||await api('/api/history',{});
  if(initial)txEl('watch').value=book.settings.watch.join(', ');
  drawOverview();chart(book.history);drawRisk();drawNotes();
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
