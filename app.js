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
    const action=document.createElement('td');const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=p.mode==='manual'?'편집':'연결 검사';button.addEventListener('click',()=>{if(p.mode==='manual'){txEl('editBox').open=true;edit.value=p.id;fillEdit();edit.scrollIntoView({behavior:'smooth'})}else{registration('auto');txEl('testBox').open=true;select.value=p.id;document.getElementById('check').value='auth';document.getElementById('live').click()}});action.append(button);row.append(action);list.append(row);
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
document.getElementById('portfolioFilter').addEventListener('change',changeScope);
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
    for(const p of Object.values(profileRows))filter.add(new Option(p.label,p.id));
    filter.value=profileRows[previous]?previous:'';drawOverview();renderPortfolio(data);drawRisk();
    if(view==='dividend')loadDividends();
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
  txEl('extras').open=false;
  for(const b of txEl('dock').children)b.setAttribute('aria-pressed',String(b.dataset.go===page));
  window.scrollTo(0,0);
  if(page==='overview'&&portfolioCache)drawOverview();
  if(page==='portfolioPage'&&scope()){
    const selected=txEl('holdingProfiles');
    if(profileRows[scope()]?.mode==='manual'&&selected.value!==scope()&&!txEl('holdingForm').elements.symbol.value){
      selected.value=scope();lotFields([]);
    }
  }
  if(page==='tx')openTransactions();else resetLedger();
  if(page==='market'&&book)loadQuotes();
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>route(b.dataset.page));
route('overview');
document.documentElement.classList.toggle('light',localStorage.theme==='light');
txEl('theme').onclick=()=>{localStorage.theme=document.documentElement.classList.toggle('light')?'light':'dark';if(portfolioCache)drawOverview()};
txEl('reload').onclick=loadPortfolio;
// The selected account is shared by the summary, chart, table and balance details.
const scope=()=>txEl('portfolioFilter').value;
let range='day',offset=0,currentRows=[];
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
  drawer.close();route('portfolioPage');registration(mode);
  if(id){txEl('editProfiles').value=id;fillEdit();txEl('editBox').open=true;txEl('editBox').scrollIntoView()}
}
txEl('choose').onclick=()=>{showReturns=false;if(portfolioCache)drawAccounts();drawer.showModal()};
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
  allTime=!allTime;status('gainMode',allTime?'총 수익':'일간 수익');
  txEl('gainMode').setAttribute('aria-pressed',String(allTime));drawTable();
};
txEl('order').onclick=()=>{ascending=!ascending;drawTable()};
txEl('clearSearch').onclick=()=>{txEl('search').value='';txEl('tools').hidden=true;drawTable()};
for(const b of txEl('dock').children)b.onclick=()=>{
  const page=b.dataset.go;
  if(page==='quickAdd')return txEl('quickAdd').click();
  if(page==='search'){
    route('overview');txEl('tools').hidden=false;txEl('search').focus();txEl('tools').scrollIntoView({block:'center'});return;
  }
  if(page==='overview'){switchView('home');txEl('clearSearch').click()}
  if(page==='portfolioPage')registration('accounts');
  route(page);
};
function cashAmounts(accounts,c){
  return accounts.filter(a=>!a.stale&&a.cash[c]?.amount!=null&&['reported','entered'].includes(a.cash[c].status)).map(a=>a.cash[c].amount);
}
function drawAccounts(){
  const data=portfolioCache,tabs=txEl('scopes'),scroll=tabs.scrollTop;
  tabs.replaceChildren();
  status('scopeName',profileRows[scope()]?.label||'총 자산');
  txEl('returns').setAttribute('aria-pressed',String(showReturns));
  for(const opt of txEl('portfolioFilter').options){
    const id=opt.value,p=profileRows[id],rows=groupPositions(data,id);
    const accounts=data.accounts.filter(a=>!id||a.profile_id===id);
    const nav=id?data.groups.find(g=>g.level==='account'&&g.key===id)?.totals.equity_krw:data.totals.equity_krw;
    const stock=data.risk.slices.filter(s=>!id||s.profile===id).map(s=>s.value);
    const cash=cashAmounts(accounts,'KRW');
    if(Number(data.totals.fx_rate)>0)cash.push(...cashAmounts(accounts,'USD').map(v=>v*data.totals.fx_rate));
    const amount=nav??total([...stock,...cash]);
    const row=node('div',''),b=node('button',''),title=node('span',id?opt.text:'총 자산');
    if(p?.mode==='manual')title.append(node('small','수동'));
    const icon=node('b',({toss:'토',kis:'한',samsung:'삼',esop:'우'})[p?.broker]||(id?'계':'↗'));
    icon.className='emblem '+(p?.broker||'jia');
    const base=total(rows.map(r=>r.invested)),gain=total(rows.map(r=>r.partial?null:r.profit));
    const result=node('strong',showReturns?(base>0&&gain!=null?'평가 '+pct(gain/base):'미확인'):
      won(amount)+(nav==null&&amount!=null?' · 소계':''));
    if(showReturns)result.className=tone(gain);
    b.append(icon,title,result);b.setAttribute('aria-pressed',String(scope()===id));
    b.onclick=()=>{drawer.close();txEl('portfolioFilter').value=id;changeScope();route('overview')};
    row.append(b);
    if(id){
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
  const partial=rows.length<currentRows.length||portfolioCache.errors.some(e=>!scope()||!e.profile_id||scope()===e.profile_id);
  const change=total(rows.map(r=>r.day)),base=total(rows.map(r=>r.dayBase));
  const result=node('strong',change==null?'비교 대기':gainText(change,base));result.className=tone(change);
  txEl('daySummary').replaceChildren(result,node('span',partial&&rows.length?'일간 수익 일부 ⓘ':'일간 수익 ⓘ'));
  status('method','일간 수익은 전일 마지막 기록('+kst(portfolioCache.marks?.at)+') 대비 수량이 같은 보유주식의 원화 평가 변동입니다. 환율 변동을 포함하며 매매·분할은 보정하지 않습니다. 총 수익은 보유분 평가손익입니다. — 표시는 비교 자료 부족입니다.');
  const money=txEl('moneyRows');money.replaceChildren();
  for(const c of ['KRW','USD']){
    const values=cashAmounts(selected,c),amount=total(values);
    const line=node('div',''),icon=node('b',c==='USD'?'$':'₩');icon.className='emblem '+c;
    line.append(icon,node('span',c==='USD'?'달러':'원화'),node('strong',amount==null?'미확인':
      (c==='USD'?'$'+amountText(amount):won(amount))+(values.length<selected.length?' · 일부':'')));
    money.append(line);
  }
}
function configureMeasure(){
  const assets=view==='assets',id=scope(),select=txEl('measure');
  for(const opt of select.options){
    opt.hidden=['stocks','nav'].includes(opt.value)!==assets;
    opt.disabled=!!id&&!['marks','stocks'].includes(opt.value);
  }
  if(!select.selectedOptions.length||select.selectedOptions[0].hidden||select.selectedOptions[0].disabled)
    select.value=assets?'stocks':'marks';
}
function switchView(v){
  view=v;offset=0;
  for(const btn of txEl('analysisTabs').children)btn.setAttribute('aria-pressed',String(btn.dataset.view===v));
  txEl('mix').hidden=v!=='mix';
  txEl('chartPanel').hidden=!['gain','assets'].includes(v);
  txEl('divPanel').hidden=v!=='dividend';
  if(v==='dividend')loadDividends();
  if(portfolioCache){configureMeasure();drawChart();drawMix()}
}
for(const b of txEl('analysisTabs').children)b.onclick=()=>switchView(view===b.dataset.view?"home":b.dataset.view);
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
  const rows=divData.months.filter(([pid,m,unit])=>(!id||pid===id)&&unit===c&&m.startsWith(year));
  for(const [pid,m,,v] of rows){
    const i=Number(m.slice(-2))-1;
    values[i]=(values[i]||0)+Number(v);
    const line=node('div','');line.className='pair';
    line.append(node('span',m+' · '+profileNames[pid]),node('strong',amountText(v)+' '+c));list.append(line);
  }
  const pending=Object.entries(divData.pending).filter(([pid])=>!id||pid===id).reduce((n,[,v])=>n+v,0);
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

function groupPositions(data,id){
  const groups=new Map();
  for(const row of data.positions){
    if(id&&row.profile_id!==id)continue;
    const key=row.currency+'-'+row.symbol;
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(row);
  }
  return [...groups.entries()].map(([key,rows])=>{
    const {symbol,currency}=rows[0];
    const valid=rows.filter(p=>!p.stale&&p.balance_status!=='needs_confirmation');
    const rate=currency==='KRW'?1:Number(data.totals.fx_rate)||null;
    const quantity=total(valid.map(p=>p.quantity));
    const cost=total(valid.map(p=>p.average_price==null?null:p.average_price*p.quantity));
    const priced=valid.filter(p=>p.market_value!=null&&rate);
    const value=total(priced.map(p=>p.market_value*rate));
    const profit=total(priced.map(p=>p.unrealized_pl==null?null:p.unrealized_pl*rate));
    const quote=valid.filter(p=>p.last_price!=null).sort((a,b)=>Date.parse(b.quote_received_at||b.as_of)-Date.parse(a.quote_received_at||a.as_of))[0];
    const price=quote?.last_price??null;
    const invested=total(priced.map(p=>p.cost!=null?Number(p.cost)*rate:
      p.average_price!=null&&p.quantity!=null?Number(p.average_price)*Number(p.quantity)*rate:null));
    const marks=rows.map(p=>data.marks?.rows.find(m=>m.profile===p.profile_id&&m.symbol===symbol&&m.currency===currency));
    const day=total(marks.map(m=>m?.change)),dayBase=total(marks.map(m=>m?.basis));
    const local=marks[rows.indexOf(quote)]?.local;
    return {key,rows,symbol,currency,day,dayBase,local,quoteProfile:quote?.profile_id,invested,return:invested>0&&profit!=null?profit/invested:null,name:stockLabel(symbol,currency,rows[0].name),quantity,price,value,profit,
      partial:priced.length!==rows.length,average:quantity&&cost!=null?cost/quantity:null};
  });
}
function drawOverview(){
  if(!portfolioCache)return;
  const {risk,totals,as_of,errors,accounts,fx}=portfolioCache;
  const id=scope(),selected=accounts.filter(a=>!id||a.profile_id===id);
  drawAccounts();
  currentRows=groupPositions(portfolioCache,id);
  const slices=risk.slices.filter(s=>!id||s.profile===id);
  const equity=id?portfolioCache.groups.find(g=>g.level==='account'&&g.key===id)?.totals.equity_krw:totals.equity_krw;
  const stock=total(slices.map(s=>s.value))??(id?null:totals.observed_securities_krw);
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
  const caption=hero.querySelector('small'),title=caption.textContent;
  caption.textContent=equity==null?'소계 · 미확인 잔고 제외':'';
  hero.append(caption);
  cards.classList.toggle('expanded',!panel.hidden);
  hero.onclick=()=>{panel.hidden=!panel.hidden;cards.classList.toggle("expanded",!panel.hidden);hero.setAttribute('aria-expanded',String(!panel.hidden))};
  hero.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();hero.click()}};
  status('fresh',kst(as_of)+' 기준');
  status('overviewFx','USD/KRW '+amountText(totals.fx_rate)+' · 원화 기준');
  status('exchange','USD/KRW '+shown(totals.fx_rate)+' · '+shown(fx?.source)+' · '+kst(fx?.received_at||fx?.as_of));
  const alerts=txEl('alerts');alerts.replaceChildren();
  for(const a of selected){
    const issues=missingLabels(a,true);
    if(issues.length)alerts.append(node('p',profileNames[a.profile_id]+' · '+issues.join(' / ')));
  }
  if(!selected.length)alerts.append(node('p',id?'해당 계좌 조회 실패 · 연결 확인 필요':'계좌·종목 등록에서 계좌를 추가하세요.'));
  for(const e of errors)if(!id||!e.profile_id||e.profile_id===id)alerts.append(node('p',e.message));
  txEl('caveats').hidden=!alerts.childNodes.length;
  txEl('addFirst').hidden=Object.keys(profileRows).length>0;
  status('reviewLabel','확인할 잔고 및 연결 상태 ('+alerts.childNodes.length+')');
  configureMeasure();
  if(view==='dividend')drawDividends();
  drawTable();drawMix();drawChart();
}
function changeScope(){
  offset=0;txEl('search').value='';
  renderPortfolio(portfolioCache);drawOverview();
}
function drawTable(){
  const body=txEl('holdings'),sort=txEl('sort').value;
  const expanded=new Set([...body.querySelectorAll('details[open]')].map(el=>el.dataset.key));
  body.replaceChildren();
  const query=txEl('search').value.trim().toLowerCase();
  const rows=currentRows.filter(r=>(r.symbol+' '+r.name+' '+r.currency).toLowerCase().includes(query));
  const key=!allTime&&!showPrices&&sort==='profit'?'day':sort;
  status('order',({value:'평가액',name:'이름',profit:key==='day'?'일간손익':'평가손익',return:'평가수익률'})[sort]+(ascending?' ↓':' ↑'));
  rows.sort((a,b)=>{
    if(a[key]==null||b[key]==null)return Number(a[key]==null)-Number(b[key]==null);
    return (ascending?-1:1)*(sort==='name'?a.name.localeCompare(b.name,'ko'):b[key]-a[key]);
  });
  status('assetCount',String(rows.length));
  const denominator=total(currentRows.map(r=>r.value).filter(v=>v!=null));
  function line(r,tag,label){
    const el=node(tag,'');el.className='position'+(label?' child':'');
    const money=n=>n==null?'—':(r.currency==='USD'?'$':'₩')+amountText(n,r.currency==='USD'?4:2);
    const first=node('span',''),name=node('span',label||r.name);
    const mark=node('b',r.name.slice(0,2).toUpperCase());mark.setAttribute('aria-hidden','true');
    mark.className='emblem dot'+([...r.symbol].reduce((n,c)=>n+c.charCodeAt(0),0)%5);
    first.title=label||r.name;
    const sub=r.partial?'일부 평가 제외':showPrices?money(r.average):amountText(r.quantity,6)+'주';
    first.append(mark,name,node('small',sub));
    if(showPrices){quoteLine(el,first,r,money);return el}
    const value=node('span',r.value==null?'—':won(r.value));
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
        '현재가 '+amountText(x.last_price,4)+' '+unit,'잔고 기준 '+kst(x.input_as_of||x.as_of)].join(' · '));
      info.className='rowInfo';d.append(info);
    }else for(const child of row.rows){
      const single=groupPositions({...portfolioCache,positions:[child]},'')[0];
      d.append(line(single,'div',profileNames[child.profile_id]));
    }
    body.append(d);
  }
  if(!rows.length)body.append(node('p',query?'일치하는 종목이 없습니다.':'보유종목이 없습니다. 계좌·종목 등록에서 추가하세요.'));
}
const swatches=['#108575','#5286dc','#f1af4b','#9b80dc','#eb8177','#8193a6'];
function drawMix(){
  const canvas=txEl('ring'),ctx=canvas.getContext('2d'),list=txEl('legend'),split=txEl('split').value;
  ctx.clearRect(0,0,360,360);list.replaceChildren();
  const parts=new Map();
  for(const x of portfolioCache.risk.slices){
    if(scope()&&x.profile!==scope())continue;
    const key=split==='account'?x.profile:split==='currency'?x.currency:x.symbol;
    parts.set(key,(parts.get(key)||0)+Number(x.value));
  }
  const sorted=[...parts].filter(([,v])=>v>0).sort((a,b)=>b[1]-a[1]),sum=total(sorted.map(x=>x[1]));
  if(!sum){list.textContent='평가액 확인 대기';return}
  const visible=sorted;
  let angle=-Math.PI/2;
  for(const [i,[key,value]] of visible.entries()){
    const label=key==null?'기타':split==='account'?profileNames[key]:split==='symbol'?currentRows.find(r=>r.symbol===key)?.name||key:key;
    const next=angle+Math.PI*2*value/sum;
    ctx.beginPath();ctx.arc(180,180,143,angle,next);ctx.lineWidth=54;ctx.strokeStyle=swatches[i%swatches.length];ctx.stroke();angle=next;
    const item=node('button','');item.className='key';
    item.onclick=()=>{
      if(split==='account'){txEl('portfolioFilter').value=key;changeScope()}
      else{txEl('search').value=key;drawTable()}
      txEl('assets').scrollIntoView({block:'start',behavior:'smooth'});
    };
    const dot=node('i','');dot.className='dot'+(i%swatches.length);
    const name=node('span',label);name.title=label;
    item.append(dot,name,node('b',pct(value/sum)),node('small',won(value)));list.append(item);
  }
  ctx.textAlign='center';ctx.fillStyle=getComputedStyle(canvas).color;ctx.font='bold 52px system-ui';ctx.fillText(sorted.length,180,184);
  ctx.font='26px system-ui';ctx.fillText({symbol:'종목',currency:'통화',account:'계좌'}[split],180,224);
}
function drawChart(){
  if(!portfolioCache||txEl('overview').hidden||txEl('chartPanel').hidden)return;
  const plot=txEl('plot'),metric=txEl('measure').value;
  plot.replaceChildren();
  const history=book?.charts?.[range]||[];
  const size=plot.clientWidth<440?6:10;
  const end=Math.max(0,history.length-offset);
  const points=history.slice(Math.max(0,end-size),end).map(p=>({
    stamp:p.end,
    label:range==='year'?p.end.slice(0,4):range==='month'?p.end.slice(2,7):p.end.slice(5),
    title:p.start===p.end?p.end:p.start+' ~ '+p.end,
    value:['stocks','marks'].includes(metric)?p[metric]?.[scope()||'all']:p[metric]
  }));
  txEl('paging').hidden=history.length<=size;
  txEl('older').disabled=end<=size;txEl('newer').disabled=!offset;
  const firstDay=metric==='marks'&&history.length<=1&&range==='day';
  const bars=firstDay?currentRows.filter(x=>x.profit!=null).sort((a,b)=>Math.abs(b.profit)-Math.abs(a.profit)).slice(0,size).map(x=>({label:x.name,title:x.name,value:x.profit})):points;
  const values=bars.filter(p=>p.value!=null).map(p=>Number(p.value));
  const periodName={day:'일간',week:'주간',month:'월간',year:'연간'}[range];
  const assetMode=view==='assets';
  const hint=assetMode?periodName+' · 마지막 '+(metric==='stocks'?'확인 주식 평가액 · 현금 제외':'전체 순자산 · 입출금 포함'):firstDay?'첫 기록 · 종목별 평가손익 (절댓값순)':metric==='marks'?periodName+' · 마지막 평가손익 · 미확인 제외':periodName+' · 순입출금 제외 · 빈칸은 미확인';
  status('caption',hint);
  if(!values.length){
    plot.append(node('p',assetMode?'확인된 자산 기록이 없습니다.':metric==='marks'?'평가손익 기록을 기다리고 있습니다.':'순자산과 입출금이 확인된 기간이 없습니다.'));
    if(!assetMode&&metric!=='marks')status('caption','더보기 → 성과 검산에서 외부 현금 흐름을 확인하세요.');
    return;
  }
  const canvas=node('canvas','');canvas.tabIndex=0;
  const w=plot.clientWidth,h=plot.clientHeight,scale=window.devicePixelRatio||1;
  if(!w)return;
  canvas.width=w*scale;canvas.height=h*scale;plot.append(canvas);
  const ctx=canvas.getContext('2d');ctx.scale(scale,scale);
  const hi=Math.max(0,...values),min=Math.min(...values);
  const lo=assetMode?min-Math.max(1,(hi-min)*.15):Math.min(0,min);
  const y=v=>20+(hi-v)/(hi-lo||1)*(h-60);
  const step=w/bars.length,bw=Math.min(38,step*.56);
  const style=getComputedStyle(plot);
  const format=v=>metric==='twr'?pct(v):assetMode?won(v):signed(v);
  const read=i=>bars[i].title+' · '+(bars[i].value==null?'미확인':format(Number(bars[i].value)));
  canvas.setAttribute('aria-label',bars.map((_,i)=>read(i)).join(', '));
  ctx.fillStyle=style.getPropertyValue('--edge');ctx.fillRect(0,y(assetMode?lo:0),w,1);
  if(assetMode){
    ctx.strokeStyle=style.getPropertyValue('--accent');ctx.lineWidth=2.5;
    ctx.beginPath();
    bars.forEach((p,i)=>{
      if(p.value==null)return;
      const prev=i?new Date(bars[i-1].stamp):null,now=new Date(p.stamp);
      const index=d=>range==='year'?d.getUTCFullYear():range==='month'?12*d.getUTCFullYear()+d.getUTCMonth():range==='week'?Math.floor((d.getTime()/86400000+3)/7):d.getTime()/86400000;
      if(!i||bars[i-1].value==null||index(now)-index(prev)!==1)ctx.moveTo((i+.5)*step,y(Number(p.value)));
      else ctx.lineTo((i+.5)*step,y(Number(p.value)));
    });
    ctx.stroke();
  }
  ctx.textAlign='center';ctx.font='11px system-ui';
  bars.forEach((p,i)=>{
    const x=(i+.5)*step,v=Number(p.value);
    ctx.fillStyle=style.getPropertyValue('--dim');ctx.fillText(p.label,x,h-8,step-4);
    if(p.value==null)return;
    if(assetMode){
      ctx.fillStyle=style.getPropertyValue('--accent');ctx.beginPath();ctx.arc(x,y(v),4,0,Math.PI*2);ctx.fill();
      ctx.fillText(Math.abs(v)>=10000?amountText(v/10000,1)+'만':amountText(v,0),x,y(v)-9,step-3);
      return;
    }
    ctx.fillStyle=style.getPropertyValue(v>0?'--plus':v<0?'--minus':'--dim');
    ctx.beginPath();ctx.roundRect(x-bw/2,Math.min(y(0),y(v)),bw,Math.max(1,Math.abs(y(v)-y(0))),3);ctx.fill();
    const short=metric==='twr'?pct(v):Math.abs(v)>=10000?amountText(v/10000,1)+'만':amountText(v,0);
    ctx.fillText(short,x,y(v)+(v<0?14:-6),step-3);
  });
  let selected=bars.length-1;
  function pick(i){selected=Math.max(0,Math.min(i,bars.length-1));status('caption',read(selected))}
  canvas.onpointermove=canvas.onclick=e=>pick(Math.floor(e.offsetX/step));
  canvas.onpointerleave=()=>status('caption',hint);
  canvas.onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();pick(selected+(e.key==='ArrowRight'?1:-1))}};
}
for(const button of document.querySelectorAll('#intervals button'))button.onclick=()=>{
  range=button.dataset.span;offset=0;
  for(const b of txEl('intervals').children)b.setAttribute('aria-pressed',String(b===button));
  drawChart();
};
txEl('measure').onchange=()=>{offset=0;drawChart()};
txEl('older').onclick=()=>{offset+=txEl('plot').clientWidth<440?6:10;drawChart()};
txEl('newer').onclick=()=>{offset=Math.max(0,offset-(txEl('plot').clientWidth<440?6:10));drawChart()};
txEl('sort').onchange=txEl('search').oninput=drawTable;
txEl('split').onchange=drawMix;
txEl('addFirst').onclick=()=>{route('portfolioPage');registration('auto')};
txEl('detailsLink').onclick=()=>route('portfolio');
new ResizeObserver(()=>{offset=0;drawChart()}).observe(txEl('plot'));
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
