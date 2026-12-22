const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const out='output/playwright';
fs.mkdirSync(out,{recursive:true});
const as_of='2026-10-30T16:00:00+09:00';
function fixture(n=3,count=7){
  const profiles=Array.from({length:n},(_,i)=>({id:'demo'+i,label:['성장 투자','연금 저축','가족 적립'][i]||'예시 '+i,
    owner_label:i%2?'가족 A':'본인',relation:i%2?'family':'self',authorized:true,
    broker:i%2?'samsung':'kis',mode:i%2?'manual':'api',connection_state:i%2?'수동 등록':'조회 완료'}));
  const accounts=profiles.map(({id:profile_id,mode:source},i)=>{
    const positions=Array.from({length:count},(_,j)=>{
      const [symbol,name,price]=[['005930','삼성전자',76500],['AAPL','Apple',182],['000660','SK하이닉스',183500],['NVDA','NVIDIA',135],['035420','NAVER',198000],['MSFT','Microsoft',423],['069500','KODEX 200',36500]][j]||[String(j+100000),'가상 장기 투자 글로벌 테크 성장 인덱스 펀드 '+j,1234567890];
      const quantity=(i+1)*(j+3),currency=/^\d/.test(symbol)?'KRW':'USD',average_price=price*(j%3===1?1.06:.88);
      return {profile_id,source,as_of,symbol,name,currency,quantity,last_price:price,average_price,market_value:price*quantity,unrealized_pl:(price-average_price)*quantity};
    });
    const cash={KRW:{amount:1300000+i*500000,status:'reported'},USD:{amount:340,status:'reported'}};
    if(source==='manual')for(const item of Object.values(cash))Object.assign(item,{opening:item.amount,change:'0',as_of,status:'entered'});
    return {profile_id,source,as_of,cash,positions,status:'calculated',securities:{KRW:{status:'match'},USD:{status:'match'}}};
  });
  const positions=accounts.flatMap(a=>a.positions);
  const slices=positions.map(p=>({profile:p.profile_id,currency:p.currency,symbol:p.symbol,value:p.market_value*(p.currency==='USD'?1380:1)}));
  function totals(ids){
    const rows=accounts.filter(a=>ids.includes(a.profile_id));
    const equity_krw=rows.length?rows.reduce((s,a)=>s+a.cash.KRW.amount+1380*a.cash.USD.amount,0)+slices.reduce((s,x)=>s+(ids.includes(x.profile)?x.value:0),0):null;
    return {equity_krw,fx_rate:1380,status:rows.length?'calculated':'partial',cash:{},securities:{},unrealized_pl:{}};
  }
  const groups=profiles.map(p=>({key:p.id,level:'account',profile_ids:[p.id],totals:totals([p.id])}));
  for(const [level,field] of [['owner','owner_label'],['broker','broker']]){
    for(const key of new Set(profiles.map(p=>p[field]))){
      const ids=profiles.filter(p=>p[field]===key).map(p=>p.id);
      groups.push({key,scope:level+':'+key,level,profile_ids:ids,totals:totals(ids)});
    }
  }
  const all=totals(profiles.map(p=>p.id));
  const marks={at:'2026-10-29T09:00Z',rows:slices.map((s,i)=>({...s,change:Math.round(s.value*(i%3===1?-.008:.014)),basis:s.value}))};
  const day=Array.from({length:30},(_,i)=>{
    const assets={},costs={};
    for(const g of [...groups,{key:'all',totals:all}]){
      assets[g.scope||g.key]=g.totals.equity_krw*(.92+i*.0028+Math.sin(i*.8)*.014+Math.cos(i*2)*.007);
      costs[g.scope||g.key]=g.totals.equity_krw*.9;
    }
    return {end:'2026-10-'+String(i+1).padStart(2,'0'),assets,costs};
  });
  return {profiles:{profiles},'manual-holdings':{holdings:[],confirmed:{}},'manual-trades':{trades:[]},
    portfolio:{accounts,positions,groups,as_of,errors:[],totals:all,risk:{slices,basket:{overlap:{}},ranked:[]},marks},
    history:{charts:{day},history:[],periods:{},state:{},settings:{watch:[],notes:{}}},
    reconstruction:{selected:n,included:n,observed:0,restored:[],estimationNotes:[],points:[],stocks:{day:[],month:day.filter((_,i)=>i%3===2).map((p,i)=>({end:'2026-'+String(i+1).padStart(2,'0')+'-01',rate:Math.sin(i*2)*.04,change:Math.sin(i*2)*500000}))}},
    'trade-performance':{period:{reason:'history'},accounts:[]},dividends:{months:[],pending:{}},
    ledger:{overview:{reasons:[],gaps:0,failed:0,disappeared:0,candidates:0,archived:0},unknown:[],
      rows:['BUY','SELL','DIVIDEND','FEE'].map((kind,i)=>({kind,trade:'2026-10-2'+i,settlement:'2026-10-2'+(i+2),symbol:'AAPL',quantity:i<2?2:null,currency:'USD',amount:[320,340,8,1][i],state:'명세서 대조 완료',source:'CSV'}))}};
}
(async()=>{

  const browser=await chromium.launch({channel:process.env.CI?undefined:'chrome'});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    let data=fixture();
    const errors=[],requests=[];
    page.on('pageerror',e=>{errors.push(e.message);console.error(e)});
    await page.route('**/*',async route=>{
      const req=route.request(),path=new URL(req.url()).pathname;
      if(['/', '/app.js'].includes(path)){
        return route.fulfill({path:path==='/'?'index.html':'app.js'});
      }
      if(path==='/jia.svg')return route.fulfill({path:'jia.svg'});
      const key=path.split('/').at(-1);
      const body=req.postDataJSON();
      requests.push([key,body]);
      if(key==='company')return route.fulfill({json:{rows:[['일자','기업','분류','주가','FY EPS','FY1 EPS','FY2 EPS','','','','','','','','','P/E','선행 P/E','목표가','기대수익','R/R','판단'],
        ['2025-01-01','테스트기업','기술','500','4.00','5.00','4.50','','','','','','','','-3.2%','19.8','14.2','620','24.00%','1.7','관찰'],
        ['2025-01-01','비교기업','기술','500','-4','-2','2','','','','','','','','+7.5%'],
        ['2025-01-01','자료기업','기술','500','0','0','N.A.']]}});
      if(key==='profiles'&&body)return route.fulfill({json:{mode:'manual',id:'demo1'}});
      if(key==='journal'&&body.action==='save')return route.fulfill({json:{applied:body.profile==='demo1'}});
      if(key==='ledger'){
        const rows=data.ledger.rows.map((r,i)=>({...r,profile:body.action==='list_scope'?'demo'+(i%3):body.profile}));
        const result=body.action==='compare'?{observed_at:as_of,activity:{},positions:[],cash:{},excluded:{}}:null;
        return route.fulfill({json:{...data.ledger,rows,result}});
      }
      return route.fulfill({json:data[key]||{}});
    });
    const shot=name=>page.screenshot({animations:'disabled',path:out+'/'+name+'.png'});
    await page.goto('http://jia.test/');
    page.setDefaultTimeout(10000);
    const click=sel=>page.locator(sel).first().click();
    const go=key=>click('[data-go="'+key+'"]');
    const select=(id,v)=>page.selectOption('#'+id,v);
    const read=sel=>page.locator(sel).innerText();
    const ready=()=>page.waitForFunction(()=>document.querySelector('#fresh').textContent.includes('기준')&&!document.querySelector('#reload').disabled);
    const widths=[[390,844],[600,900],[768,1024],[1024,768],[1440,900],[1920,1080]];
    const resize=([width,height])=>page.setViewportSize({width,height});
    async function check(){
      const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      assert.equal(overflow,0,await read('#pageTitle')+' '+page.viewportSize().width+' overflow '+overflow);
      assert.deepEqual(errors,[]);
    }
    async function choose(label){
      await click('#choose');
      const level=label.startsWith('증권사')?'broker':label.startsWith('명의자')?'owner':'account';
      await click('#scopeTabs [data-level="'+level+'"]');
      await page.locator('#scopes button').filter({hasText:label}).first().click();
      assert((await read('#scopeName')).includes(label));
    }
    await ready();
    for(const mode of ['dark','light']){
      if(mode==='light')await click('#theme');
      for(const dims of widths){
        await resize(dims);
        for(const key of ['overview','positions','gain','tx','company','portfolioPage']){
          await go(key);
          if(key==='gain')await page.waitForFunction(()=>document.querySelector('#tradeOutput').textContent.includes('수익률 대기'));
          if(key==='tx')await page.waitForSelector('#txRows tr');
          await check();
          assert.equal(await page.getAttribute('[data-go="'+key+'"]','aria-pressed'),'true');
          if(key==='positions')assert(await page.isVisible('#holdings'));
          if(key==='overview')assert(await page.locator('#homeChart').evaluate(el=>el.width>0));
          if([390,1440].includes(dims[0]))await shot(mode+'-'+dims[0]+'-'+key);
        }
        console.log('PASS',mode,dims);
      }
    }
    await resize(widths[0]);await click('#choose');
    assert.equal(await page.locator('#scopes>div').count(),4);
    await shot('account-drawer');await click('#closeDrawer');
    await go('company');await click('#companies summary');await page.waitForSelector('.plotLine');
    const epsLines=page.locator('#companies>details[open] .plotLine small');
    assert.deepEqual(await epsLines.allTextContents(),['기준','▲ 25%','▼ 10%']);
    assert.match(await read('.epsRevision'),/하향 3.2%/);
    for(const theme of ['light','dark']){
      const colors=await page.locator('.plotLine').evaluateAll(lines=>lines.map(line=>{
        const pixel=line.querySelector('canvas').getContext('2d').getImageData(100,10,1,1).data;
        return 'rgb('+Array.from(pixel.slice(0,3)).join(', ')+')'===getComputedStyle(line.querySelector('small')).color;
      }));
      assert.deepEqual(colors,[true,true,true]);
      await shot(theme+'-eps');await click('#theme');
    }
    await shot('company-detail');await click('.forecast button:nth-child(2)');
    assert.match(await read('.forecast .plot'),/620/);
    await click('.forecast button:nth-child(3)');assert.match(await read('.forecast .plot'),/14.2/);
    await page.fill('#companyQuery','비교기업');await click('#companies summary');await page.waitForSelector('.plotLine');
    assert.deepEqual(await epsLines.allTextContents(),['기준','적자 축소','흑자 전환']);
    assert.match(await read('.epsRevision'),/상향 7.5%/);
    await page.fill('#companyQuery','자료기업');await click('#companies summary');await page.waitForSelector('.plotLine');
    assert.deepEqual(await epsLines.allTextContents(),['기준','보합','비교 불가']);
    assert.match(await read('.epsRevision'),/자료 없음/);
    await resize(widths[5]);
    await page.fill('#companyQuery','없음');assert.equal(await page.locator('#companies details').count(),0);
    await page.fill('#companyQuery','테스트');await click('#companies summary');
    await go('overview');
    await select('homePeriod','90');
    await go('positions');await click('#quotesView');await page.waitForSelector('#holdings .quoteRow');
    await click('#values');await go('overview');
    await page.press('#homeChart','ArrowLeft');
    await choose('명의자 · 본인');
    assert.equal(await page.locator('#byAccount button').count(),2);
    await go('positions');
    await select('currency','USD');await page.fill('#search','AAPL');
    await select('sort','name');await click('#order');
    await click('#composition summary');
    await click('#mixBy [data-key=account]');
    await click('#allocation button');await resize(widths[0]);await page.locator('#composition').scrollIntoViewIfNeeded();await shot('allocation');
    assert(await page.isVisible('#ring'));
    await click('#composition summary');
    await click('#holdings summary');
    assert.equal(await page.locator('#holdings .child:visible').count(),2);
    for(const dims of widths){
      await resize(dims);await check();
      assert.equal(await page.inputValue('#search'),'AAPL');
      assert.equal(await page.inputValue('#sort'),'name');
      assert.equal(await page.inputValue('#currency'),'USD');
      assert.equal(await page.inputValue('#homePeriod'),'90');
      assert.match(await read('#scopeName'),/본인/);
    }
    await choose('증권사 · 삼성증권');
    assert.equal(await page.locator('#holdings .rowInfo').count(),1);
    await go('gain');await click('#intervals [data-key=quarter]');await click('#chartMode [data-key=change]');
    await page.waitForFunction(()=>document.querySelector('#tradeOutput').textContent.includes('수익률 대기'));
    assert.equal(requests.filter(([key])=>key==='trade-performance').at(-1)[1].profile,'broker:samsung');
    await resize(widths[0]);assert.match(await read('#tableTitle'),/분기/);
    await go('tx');await page.waitForSelector('#txRows tr');
    assert.equal(requests.filter(([key])=>key==='ledger').at(-1)[1].profile,'broker:samsung');
    await choose('성장 투자');await page.waitForSelector('#txRows tr');
    await click('#journalBox summary');assert.match(await read('#journalPolicy'),/기록 전용/);await selectJournal('DEPOSIT','700');
    async function selectJournal(kind,amount){
      await page.selectOption('#journalForm [name=kind]',kind);
      await page.fill('#journalForm [name=amount]',amount);
      await click('#journalForm [type=submit]');await page.waitForSelector('#journalBox:not([open])');
      await page.waitForSelector('#txRows tr');
      assert(requests.some(([k,d])=>k==='journal'&&d.action==='save'&&d.profile==='demo0'&&d.kind===kind&&d.amount===amount));
    }
    await select('txKind','FEE');await page.fill('#txQuery','AAPL');
    await page.fill('#txStart','2026-10-01');await click('[data-action=list]');
    await page.waitForSelector('#txRows tr');
    assert.equal(await page.locator('#txRows tr').count(),1);
    await click('#ledgerTools>summary');
    await click('[data-action=compare]');await page.waitForSelector('#txReport:not(:empty)');
    assert.match(await read('#txReport'),/잠정 검산/);
    await page.getByText('CSV 가져오기',{exact:true}).click();
    await page.setInputFiles('#txFile',{name:'sample.csv',mimeType:'text/csv',buffer:Buffer.from('day,kind,currency,symbol,quantity,amount\n2026-10-01,FEE,KRW,,,20')});
    await click('[data-action=csv]');await page.waitForSelector('#txRows tr');
    assert(requests.some(([k,d])=>k==='ledger'&&d.action==='csv'&&d.csv.includes('FEE')));
    await go('portfolioPage');await click('#accountInfo button');await page.waitForSelector('#editProfiles');
    assert.equal(await page.inputValue('#editProfiles'),'demo0');
    await page.getByText('앱 잔고 대조',{exact:true}).click();
    assert.equal(await page.inputValue('#comparisonProfiles'),'demo0');
    assert.equal(await page.locator('#regTabs button').count(),3);
    await click('[data-reg=manual]');await page.fill('#profileForm [name=label]','가상 수동');
    await page.fill('#profileForm [name=account]','11112222');await click('#profileForm button[type=submit]');
    await page.waitForSelector('#stocksPanel');await ready();
    await go('tx');await page.waitForSelector('#txRows tr');await click('#ledgerTools>summary');
    await page.getByText('기초잔고 등록',{exact:true}).click();await page.fill('#txKrw','777');
    await choose('연금 저축');await page.waitForSelector('#txRows tr');
    assert.equal(await page.inputValue('#txKrw'),'');assert.equal(await page.isVisible('#txKrw'),false);
    await click('#editCash');assert.equal(await page.inputValue('#manualCashProfiles'),'demo1');
    await click('#backTx');await click('#editStock');assert.equal(await page.inputValue('#holdingProfiles'),'demo1');
    await click('#backTx');await click('#journalBox summary');
    assert.match(await read('#journalPolicy'),/거래일 순/);
    await page.fill('#journalForm [name=symbol]','ABC');
    await page.fill('#journalForm [name=quantity]','3');
    await page.fill('#journalForm [name=price]','15');
    assert.match(await read('#tradePreview'),/-45 USD/);
    await shot('trade-entry');
    await click('#journalForm [type=submit]');await page.waitForSelector('#journalBox:not([open])');
    await page.waitForSelector('#txRows tr');
    assert(requests.some(([k,d])=>k==='journal'&&d.action==='save'&&d.profile==='demo1'&&d.symbol==='ABC'));
    await click('#preferences');assert.equal(await page.isVisible('#download'),false);
    await go('overview');await choose('전체 계좌');await click('#mixOpen');await page.waitForSelector('#ring');
    await click('#views [data-key=assets]');await page.waitForSelector('#trendPlot');
    await go('overview');await click('#reload');await ready();
    await page.route('**/api/portfolio',r=>r.fulfill({status:503,json:{error:'가상 실패'}}),{times:1});
    await click('#reload');await page.waitForSelector('#fresh.error');
    assert.match(await read('#fresh'),/참고용/);
    await click('#theme');assert.match(await read('#fresh'),/참고용/);
    data=fixture(0,0);await page.reload();await ready();assert(await page.isVisible('#addFirst'));
    assert.match(await read('#overviewTotals'),/미확인/);
    data=fixture(1,1);
    data.profiles.profiles[0].broker='toss';data.portfolio.accounts[0].broker='toss';
    data.portfolio.accounts[0].cash={USD:{amount:null,status:'unavailable'},KRW:{amount:null,status:'unavailable'}};
    await page.reload();await ready();await choose('성장 투자');await go('tx');
    assert.match(await read('#bookCash'),/매수가능액/);
    assert(await page.isVisible('#editCash'));assert(!await page.isVisible('#editStock'));
    data=fixture(1,0);await page.reload();await ready();assert.match(await read('#topStocks'),/없습니다/);
    data=fixture(2);
    data.portfolio.accounts[0].stale=true;
    data.portfolio.positions.filter(p=>p.profile_id==='demo0').forEach(p=>p.stale=true);
    data.portfolio.risk.slices=data.portfolio.risk.slices.filter(s=>s.profile!=='demo0');
    data.portfolio.accounts[1].cash.USD={status:'needs_confirmation',reference_amount:800};
    data.portfolio.errors=[{profile_id:'demo0',message:'가상 조회 실패'}];
    for(const t of [data.portfolio.totals,...data.portfolio.groups.map(g=>g.totals)])t.equity_krw=null;
    await page.reload();await ready();assert.match(await read('#overviewTotals'),/소계/);
    assert.match(await read('#moneyRows'),/미확인/);
    await choose('성장 투자');assert.match(await read('#overviewTotals'),/미확인/);
    assert.match(await read('#byAccount'),/지난 잔고/);
    data=fixture(2,1);
    const manual=data.portfolio.accounts[1].positions[0];
    manual.input_as_of='2020-01-01T00:00:00Z';
    await page.reload();await ready();await choose('연금 저축');
    assert.equal(await page.isVisible('#reviewHoldings'),false);
    assert.match(await read('#topStocks'),/459,000/);
    await go('positions');assert.match(await read('#holdings'),/6주 · 수동/);
    await resize(widths[4]);assert.match(await read('#holdings'),/6주 · 수동/);
    await choose('전체 계좌');assert.match(await read('#holdings'),/수동 포함/);
    await resize(widths[0]);
    data.profiles.profiles[1].broker='toss';
    Object.assign(manual,{reference_market_value:manual.market_value,market_value:null,balance_status:'needs_confirmation',input_as_of:as_of});
    data['manual-holdings'].holdings=[manual];
    data.portfolio.risk.slices=data.portfolio.risk.slices.filter(s=>s.profile!=='demo1');
    data.portfolio.groups.forEach(g=>g.totals.equity_krw=null);
    await page.reload();await ready();await choose('연금 저축');
    assert.match(await read('#manualCount'),/등록 1건/);
    await click('#reviewHoldings summary');await shot('manual-review');
    await click('#reviewRows button');assert.equal(await page.inputValue('#holdingForm [name=symbol]'),'005930');
    await go('positions');assert.match(await read('#holdings'),/등록 6주/);
    await resize(widths[4]);assert.match(await read('#holdings'),/등록 6/);
    data=fixture(12,45);await page.reload();await ready();
    for(const dims of widths){
      await resize(dims);
      for(const key of ['overview','positions','portfolioPage']){await go(key);await check()}
    }
    assert.deepEqual(errors,[]);
    console.log('PASS scope, resize, ledger, registration, charts, empty, stale, partial, large');

  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});