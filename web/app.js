'use strict';
const $=id=>document.getElementById(id);
let config,features,state={},page='monitor',waveMode='raw',selectedSession=null,detailData=null,busy=false,lastError='',socket=null;
const colors={HR:'#a75d65',PWA:'#b78146',RMSSD:'#277c77',SDNN:'#597da8',LF:'#507fa5',HF:'#16816d','LF/HF':'#8264a3',RR:'#85753a',pNN50:'#808b60',SD1:'#448d9b',SD2:'#6775a5'};
const pageNames={monitor:['LIVE MONITOR','脈波モニター'],settings:['FEATURE SETTINGS','指標設定'],baseline:['PERSONAL BASELINE','個人基準'],history:['SESSION HISTORY','セッション履歴'],sync:['DATA SYNC','データ同期']};
const safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=(v,d=1)=>v==null||!Number.isFinite(Number(v))?'—':Number(v).toFixed(d);
const clock=s=>{const n=Math.max(0,Math.floor(s||0));return [Math.floor(n/3600),Math.floor(n%3600/60),n%60].map((x,i)=>i===0&&x===0?null:String(x).padStart(2,'0')).filter(x=>x!==null).join(':')};
function notice(msg,ok=false){$('notice').textContent=msg;$('notice').classList.toggle('ok',ok)}
async function api(url,data){const r=await fetch(url,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const v=await r.json();if(!r.ok)throw Error(v.detail||'リクエスト失敗');return v}
async function action(fn){if(busy)return;busy=true;try{await fn()}catch(e){notice(e.message)}finally{busy=false}}
function navigate(p){page=p;document.querySelectorAll('.nav').forEach(x=>x.classList.toggle('active',x.dataset.page===p));document.querySelectorAll('.page').forEach(x=>x.classList.toggle('active',x.id==='page-'+p));[$('pageKicker').textContent,$('pageTitle').textContent]=pageNames[p];if(p==='history')loadHistory();if(p==='baseline')renderBaseline();if(p==='monitor')render();if(p==='history'&&detailData)renderDetailPlot()}
document.querySelectorAll('.nav').forEach(b=>b.onclick=()=>navigate(b.dataset.page));
document.querySelectorAll('[data-wave]').forEach(b=>b.onclick=()=>{waveMode=b.dataset.wave;document.querySelectorAll('[data-wave]').forEach(x=>x.classList.toggle('active',x===b));renderPlots()});
$('source').onchange=()=>{$('portField').style.display=$('source').value==='serial'?'grid':'none';if($('source').value==='serial')refreshPorts()};
async function refreshPorts(){try{const ports=await api('/api/ports');const previous=$('port').value;$('port').innerHTML='<option value="">ポートを選択</option>'+ports.map(p=>'<option value="'+safe(p.port)+'">'+safe(p.port+' — '+p.description)+'</option>').join('');if(ports.some(p=>p.port===previous))$('port').value=previous;else if(ports.filter(p=>p.preferred).length===1)$('port').value=ports.find(p=>p.preferred).port;else if(ports.length===1)$('port').value=ports[0].port}catch(e){notice(e.message)}}
$('refreshPorts').onclick=refreshPorts;
$('measureBtn').onclick=()=>action(async()=>{if(state.running){if(state.recording&&!confirm('計測を停止し、現在の記録を確定しますか？'))return;await api('/api/stop',{});notice('計測を停止しました。',true)}else{await api('/api/start',{source:$('source').value,port:$('port').value});notice('計測開始。保存開始を押すまでデータは保存されません。',true)}});
$('recordBtn').onclick=()=>action(async()=>{if(state.recording){const v=await api('/api/record/stop',{});notice('記録を保存しました：'+clock(v.duration_sec)+' / '+v.samples+' サンプル',true)}else{await api('/api/record/start',{});notice('ここからローカルに記録します。練習区間は含めません。',true)}});
function openSocket(){const protocol=location.protocol==='https:'?'wss:':'ws:';socket=new WebSocket(protocol+'//'+location.host+'/ws');socket.onopen=()=>{$('connectionDot').classList.add('connected');$('connectionText').textContent='ローカル接続済み'};socket.onmessage=e=>{state=JSON.parse(e.data);if(state.error&&state.error!==lastError){lastError=state.error;notice(state.error)}render()};socket.onclose=()=>{$('connectionDot').classList.remove('connected');$('connectionText').textContent='再接続中…';setTimeout(openSocket,1500)}}
function makeMetrics(){let ks=Object.keys(features).filter(k=>config.features[k].show);let html='<div class="metric"><span class="metric-title">HR（1拍）</span><span class="metric-label">心拍数</span><strong id="instantHR">—</strong><b>bpm</b><div class="compare" id="instantPPI">PPI — ms</div></div><div class="metric"><span class="metric-title">PWA（1拍）</span><span class="metric-label">脈波振幅</span><strong id="instantPWA">—</strong><b>ADC</b><div class="compare">フィルタ後</div></div>';
for(const k of ks)html+='<div class="metric"><span class="metric-title">'+safe(k)+'</span><span class="metric-label">'+safe(features[k].label)+'</span><strong id="value-'+safe(k)+'">—</strong><b>'+safe(features[k].unit)+'</b><div class="compare" id="comparison-'+safe(k)+'">'+config.features[k].window+'秒窓</div></div>';
$('metricGrid').innerHTML=html;
$('featurePlots').innerHTML=ks.map(k=>'<article class="panel"><div class="panel-title"><div><h2>'+safe(k)+' <span class="muted">'+safe(features[k].unit)+'</span></h2><p class="muted">'+config.features[k].window+'秒窓 · '+config.update+'秒更新</p></div></div><canvas class="plot" id="plot-'+safe(k)+'" data-height="140"></canvas></article>').join('');
$('psdPanel').hidden=!['LF','HF','LF/HF'].some(k=>config.features[k].show)
}
function render(){if(!config)return;const running=state.running, rec=state.recording;
$('sourcePill').textContent=(running?state.source:$('source').value)==='serial'?'Arduino実測':'デモ';
$('statePill').textContent=rec?'● 保存中':running?'計測中':'待機中';$('statePill').className='pill '+(rec?'red':running?'good':'');
$('measureBtn').textContent=running?'■ 計測停止':'▶ 計測開始';$('recordBtn').innerHTML='<span class="record-dot"></span>'+(rec?'保存終了':'保存開始');$('recordBtn').disabled=!running;$('recordBtn').classList.toggle('recording',!!rec);$('source').disabled=!!running;$('port').disabled=!!running;$('refreshPorts').disabled=!!running;
$('measureTime').textContent='計測 '+clock(state.t);$('recordTime').textContent='記録 '+clock(state.record_time);$('storageStatus').textContent=rec?'ローカル保存 ON':running?'保存なし · 練習モード':'保存なし';
$('quality').textContent='信号品質：'+(running?state.quality:'停止');$('quality').className='muted '+(state.quality==='良好'&&running?'quality-good':state.quality==='要確認'&&running?'quality-bad':'');$('loss').textContent='欠損: '+(state.missing||0);
document.querySelectorAll('.apply-settings').forEach(b=>b.disabled=!!rec);
const score=running?state.score:null;const raw=config.transform==='raw';$('scoreValue').textContent=fmt(score,raw?2:0);$('scoreUnit').textContent=raw?' R':'/ 100';$('scoreMode').textContent=raw?'統合値 R':'個人基準比';
const position=score==null?0:raw?100/(1+Math.exp(-score)):score;
$('gaugeArc').setAttribute('stroke-dasharray',position+' 100');$('gaugeArc').setAttribute('stroke',score==null?'#e5ebe8':position<34?'#bd796b':position<67?'#ba9b51':'#16816d');
$('scoreLabel').textContent=score==null?(running?'算出待ち':'計測待機'):position>=67?'リラックス方向':position<34?'緊張方向':'基準付近';
$('scoreReason').textContent=running?state.reason||'':'計測開始で波形を表示します';
const latest=running&&state.latest&&state.latest.valid&&state.t-state.latest.t<3&&state.quality==='良好'?state.latest:null;
$('instantHR').textContent=fmt(latest?.hr,0);$('instantPWA').textContent=fmt(latest?.pwa,1);$('instantPPI').textContent='PPI '+fmt(latest?.ppi,0)+' ms';
for(const k of Object.keys(features)){
  const el=$('value-'+k);if(!el)continue;
  const v=running?state.values?.[k]:null;
  el.textContent=fmt(v,k==='LF/HF'?2:1);
  const base=state.baseline?.[k], comparison=$('comparison-'+k), f=config.features[k];
  const status=featureStatus(k);
  const included=f.include&&f.weight!==0;
  el.title=included?'統合スコアに使用（重み '+f.weight+'）':'特徴量のみ・スコア対象外';
  comparison.classList.toggle('waiting',running&&v==null);
  comparison.textContent=v==null?status:v!=null&&base?(v>=base.mean?'↑ +':'↓ ')+fmt(v-base.mean,1)+' 基準差':f.window+'秒窓 · '+(included?'基準待ち':'スコア対象外');
}
document.querySelectorAll('.trash-btn,.restore-btn,#trashSession').forEach(b=>b.disabled=!!rec);
if(page==='monitor')renderPlots();if(page==='baseline')renderBaseline();
}
function featureStatus(k){
  const f=config.features[k];
  if(!state.running)return f.window+'秒窓';
  const elapsed=state.recording?(state.record_time||0):(state.t||0);
  if(elapsed<f.window)return f.window+'秒窓 · 残り約'+Math.ceil(f.window-elapsed)+'秒';
  if(state.quality!=='良好')return '信号品質を確認';
  return '有効データ・次回更新待ち';
}
function sizeCanvas(canvas){
  // CSS pxの高さを不変にし、DPRに応じた内部ピクセル数だけを更新する。
  // canvas.height はHTML属性を書き換えるので、描画寸法として読み戻さない。
  if(!canvas||!canvas.clientWidth)return null;
  const w=canvas.clientWidth;
  const h=Number(canvas.dataset.height)||180;
  const dpr=Math.min(2,window.devicePixelRatio||1);
  const pw=Math.round(w*dpr),ph=Math.round(h*dpr);
  canvas.style.height=h+'px';
  if(canvas.width!==pw)canvas.width=pw;
  if(canvas.height!==ph)canvas.height=ph;
  return {w,h,dpr};
}
function canvasPlot(canvas,series,opt={}){
const size=sizeCanvas(canvas);if(!size)return;
const {w,h,dpr}=size;
const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
const l=48,r=w-12,a=13,b=h-25;
const points=series.flatMap(s=>s.data.filter(p=>p[1]!=null&&Number.isFinite(p[1])));
const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);let xMin=opt.xMin??(xs.length?Math.min(...xs):0),xMax=opt.xMax??(xs.length?Math.max(...xs):10);
if(xMax<=xMin)xMax=xMin+1;let min=opt.min??(ys.length?Math.min(...ys):0),max=opt.max??(ys.length?Math.max(...ys):1);
if(max<=min){max=min+1;min-=1}if(opt.min==null){let pad=(max-min)*.08;min-=pad;max+=pad}
const x=v=>l+(v-xMin)/(xMax-xMin)*(r-l), y=v=>b-(v-min)/(max-min)*(b-a);
ctx.font='10px Segoe UI,sans-serif';ctx.fillStyle='#718078';ctx.textAlign='right';ctx.textBaseline='middle';
if(opt.bands){for(const band of opt.bands){ctx.fillStyle=band[2];ctx.fillRect(x(band[0]),a,x(band[1])-x(band[0]),b-a)}}
for(let i=0;i<=4;i++){let v=min+(max-min)*i/4;let yy=y(v);ctx.strokeStyle='#e5ebe6';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(l,yy);ctx.lineTo(r,yy);ctx.stroke();ctx.fillStyle='#718078';ctx.fillText(Math.abs(v)>=100?Math.round(v):v.toFixed(max-min<10?1:0),l-6,yy)}
ctx.textAlign='center';ctx.textBaseline='top';for(let i=0;i<=4;i++){const v=xMin+(xMax-xMin)*i/4;ctx.fillText(opt.xFmt?opt.xFmt(v):clock(v),x(v),b+7)}
ctx.save();ctx.beginPath();ctx.rect(l,a,r-l,b-a);ctx.clip();
if(opt.reference!=null&&opt.reference>=min&&opt.reference<=max){ctx.setLineDash([4,4]);ctx.strokeStyle='#9ca8a0';ctx.beginPath();ctx.moveTo(l,y(opt.reference));ctx.lineTo(r,y(opt.reference));ctx.stroke();ctx.setLineDash([])}
for(const s of series){ctx.strokeStyle=s.color||'#16816d';ctx.lineWidth=1.7;ctx.lineJoin='round';ctx.beginPath();let started=false;for(const [tx,v] of s.data){if(v==null||!Number.isFinite(v)){started=false;continue}if(!started){ctx.moveTo(x(tx),y(v));started=true}else ctx.lineTo(x(tx),y(v))}ctx.stroke();if(points.length===1){ctx.fillStyle=s.color;ctx.beginPath();ctx.arc(x(points[0][0]),y(points[0][1]),3,0,2*Math.PI);ctx.fill()}}
if(opt.markers&&series[0]?.data.length){for(const m of opt.markers){const p=series[0].data.reduce((best,v)=>Math.abs(v[0]-m.t)<Math.abs(best[0]-m.t)?v:best,series[0].data[0]);ctx.fillStyle=m.valid?'#b87943':'#c34c51';ctx.beginPath();ctx.arc(x(p[0]),y(p[1]),2.8,0,Math.PI*2);ctx.fill()}}
ctx.restore();
if(!points.length){ctx.fillStyle='#8b9990';ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='12px Segoe UI';ctx.fillText(opt.empty||'データ待ち',(l+r)/2,(a+b)/2)}
}
function renderPlots(){if(!config)return;const t=state.t||0;const data=state[waveMode]||[];
canvasPlot($('wave'),[{data,color:'#16816d'}],{xMin:Math.max(0,t-10),xMax:Math.max(10,t),xFmt:x=>x.toFixed(1)+'s',markers:state.peaks,empty:'計測を開始してください'});
const h=state.history||[],raw=config.transform==='raw';
canvasPlot($('scorePlot'),[{data:h.map(v=>[v.t,v.score]),color:'#16816d'}],{min:raw?undefined:0,max:raw?undefined:100,xMin:h.length?h[0].t:0,xMax:Math.max(10,t),reference:raw?0:50,empty:'基準値と有効な区間データが必要です'});
for(const k of Object.keys(features)){const b=state.baseline?.[k];canvasPlot($('plot-'+k),[{data:h.map(v=>[v.t,v[k]]),color:colors[k]}],{xMin:h.length?h[0].t:0,xMax:Math.max(10,t),reference:b?.mean,empty:featureStatus(k)})}
const psd=state.psd;canvasPlot($('psd'),[{data:psd?psd.f.map((f,i)=>[f,psd.power[i]]).filter(p=>p[0]<=.5):[],color:'#16816d'}],{min:0,xMin:0,xMax:.5,xFmt:x=>x.toFixed(2),bands:[[.04,.15,'#e1e9f4'],[.15,.4,'#e1f0e9']],empty:featureStatus(['LF','HF','LF/HF'].filter(k=>config.features[k].show).sort((a,b)=>config.features[a].window-config.features[b].window)[0]||'LF')});
}
function buildSettings(){const keys=Object.keys(features);$('featureTable').innerHTML=keys.map(k=>{const v=config.features[k];return '<tr><td><strong>'+safe(k)+'</strong><small>'+safe(features[k].label)+' · '+safe(features[k].unit)+'</small></td><td><input type="checkbox" id="show-'+safe(k)+'" '+(v.show?'checked':'')+'></td><td><input type="checkbox" id="include-'+safe(k)+'" '+(v.include?'checked':'')+'></td><td><input type="number" step="0.1" min="-100" max="100" id="weight-'+safe(k)+'" value="'+v.weight+'"></td><td><input type="number" min="10" max="600" id="window-'+safe(k)+'" value="'+v.window+'"></td></tr>'}).join('');
for(const k of ['update','normalization','transform','polarity','baseline_period','fixed_from','fixed_to'])$(k).value=config[k];
for(const k of ['spreadsheet_id','worksheet','credentials'])$(k).value=config.sheets[k]||'';$('auto').checked=config.sheets.auto;
$('featureTable').oninput=updateFormula;$('normalization').onchange=updateFormula;$('transform').onchange=updateFormula;updateFormula()}
function readConfig(){const c=structuredClone(config);for(const k of Object.keys(features)){c.features[k]={show:$('show-'+k).checked,include:$('include-'+k).checked,weight:Number($('weight-'+k).value),window:Number($('window-'+k).value)}}for(const k of ['normalization','transform','polarity','baseline_period','fixed_from','fixed_to'])c[k]=$(k).value;c.update=Number($('update').value);for(const k of ['spreadsheet_id','worksheet','credentials'])c.sheets[k]=$(k).value;c.sheets.auto=$('auto').checked;return c}
function updateFormula(){const c=readConfig();const ks=Object.keys(features).filter(k=>c.features[k].include&&c.features[k].weight!==0);let denominator=ks.reduce((a,k)=>a+Math.abs(c.features[k].weight),0);$('formula').textContent=ks.length?'R = ('+ks.map(k=>c.features[k].weight+' × '+(c.normalization==='zscore'?'z':'r')+'('+k+')').join(' + ')+') / '+denominator+(c.transform==='sigmoid'?'  →  Score = 100 / (1 + exp(−R))':''):'使用する指標がありません'}
document.querySelectorAll('.apply-settings').forEach(b=>b.onclick=()=>action(async()=>{const v=await api('/api/config',readConfig());config=v.config;buildSettings();makeMetrics();notice('設定を保存しました。基準値を再計算しました。',true);render()}));
$('resetSetting').onclick=()=>{for(const k of Object.keys(features)){const f=features[k];$('show-'+k).checked=['HR','RMSSD','PWA','SDNN','LF','HF'].includes(k);$('include-'+k).checked=['HR','RMSSD','PWA'].includes(k);$('weight-'+k).value=f.weight;$('window-'+k).value=f.window}$('update').value=5;$('normalization').value='zscore';$('transform').value='sigmoid';$('polarity').value='positive';updateFormula();notice('初期値を入力しました。設定を保存すると反映します。',true)};
function renderBaseline(){$('baselineSource').textContent=(state.source==='serial'?'Arduino実測':'デモ')+' の記録を使用';$('baselineTable').innerHTML=Object.keys(features).filter(k=>config.features[k].include&&config.features[k].weight).map(k=>{const b=state.baseline?.[k];return '<tr><td>'+safe(k)+'</td><td>'+fmt(b?.mean,2)+'</td><td>'+fmt(b?.sd,2)+'</td><td>'+(b?.n||0)+'</td><td>'+(b?.sessions||0)+'</td></tr>'}).join('')}
function sessionDate(s){return safe(s.started_at.slice(0,16).replace('T',' '))}
function sessionSource(s){return s.source==='demo'?'デモ':'実測'}
async function loadHistory(){
  try{
    const [list,trash]=await Promise.all([api('/api/sessions'),api('/api/trash')]);
    $('sessionTable').innerHTML=list.length?list.map(s=>'<tr><td>'+sessionDate(s)+'</td><td>'+sessionSource(s)+'</td><td>'+clock(s.duration_sec)+'</td><td>'+fmt(s.stats?.Score?.mean)+'</td><td>'+safe({synced:'同期済み',not_synced:'未同期',error:'同期失敗'}[s.sync_status]||s.sync_status)+'</td><td><div class="history-actions"><button class="secondary detail-btn" data-id="'+safe(s.id)+'">詳細</button><button class="danger-soft trash-btn" data-id="'+safe(s.id)+'" '+(state.recording?'disabled':'')+'>削除</button></div></td></tr>').join(''):'<tr><td colspan="6">記録はまだありません。</td></tr>';
    $('trashCount').textContent='（'+trash.length+'件）';
    $('trashTable').innerHTML=trash.length?trash.map(s=>'<tr><td>'+sessionDate(s)+'</td><td>'+sessionSource(s)+'</td><td>'+clock(s.duration_sec)+'</td><td><button class="secondary restore-btn" data-id="'+safe(s.id)+'" '+(state.recording?'disabled':'')+'>復元</button></td></tr>').join(''):'<tr><td colspan="4">ゴミ箱は空です。</td></tr>';
    document.querySelectorAll('.detail-btn').forEach(b=>b.onclick=()=>showDetail(b.dataset.id));
    document.querySelectorAll('.trash-btn').forEach(b=>b.onclick=()=>trashRecord(list.find(s=>s.id===b.dataset.id)));
    document.querySelectorAll('.restore-btn').forEach(b=>b.onclick=()=>restoreRecord(b.dataset.id));
    if(selectedSession&&!list.some(s=>s.id===selectedSession))clearDetail();
  }catch(e){notice(e.message)}
}
function clearDetail(){selectedSession=null;detailData=null;$('sessionDetail').hidden=true}
function trashRecord(s){
  if(!s)return;
  return action(async()=>{
    if(state.recording)throw Error('保存を終了してから削除してください。');
    const cloud=s.sync_status==='synced'?'\n同期済みGoogle Sheetsの行は残ります。必要に応じて手動削除してください。':'';
    if(!confirm(s.started_at.slice(0,16).replace('T',' ')+' の記録をゴミ箱へ移しますか？\n個人基準から除外します。後から復元できます。'+cloud))return;
    await api('/api/sessions/'+encodeURIComponent(s.id)+'/trash',{});
    if(selectedSession===s.id)clearDetail();
    notice('ゴミ箱に移動し、個人基準を再計算しました。',true);
    await loadHistory();
  })
}
function restoreRecord(id){
  return action(async()=>{
    if(state.recording)throw Error('保存を終了してから復元してください。');
    if(!confirm('記録を復元し、個人基準の対象に戻しますか？'))return;
    await api('/api/trash/'+encodeURIComponent(id)+'/restore',{});
    notice('記録を復元し、個人基準を再計算しました。',true);
    await loadHistory();
  })
}
$('reloadHistory').onclick=loadHistory;
$('trashSession').onclick=()=>trashRecord(detailData?.summary);
async function showDetail(sid){try{detailData=await api('/api/sessions/'+encodeURIComponent(sid));selectedSession=sid;const d=detailData.summary;$('sessionDetail').hidden=false;$('detailTitle').textContent=d.started_at.slice(0,16).replace('T',' ')+' の記録';$('syncSession').disabled=d.source==='demo';$('detailStats').innerHTML='<div class="metric"><span class="metric-title">記録時間</span><strong>'+clock(d.duration_sec)+'</strong><div class="compare">有効拍 '+d.valid_beats+' / '+d.beats+'</div></div>'+Object.entries(d.stats).map(([k,v])=>'<div class="metric"><span class="metric-title">'+safe(k)+'</span><strong>'+fmt(v.mean)+'</strong><div class="compare">SD '+fmt(v.sd)+' · n='+v.n+'</div></div>').join('');$('detailConfig').textContent=JSON.stringify(detailData.settings,null,2);renderDetailPlot()}catch(e){notice(e.message)}}
function renderDetailPlot(){if(!detailData)return;const raw=detailData.settings.config.transform==='raw';canvasPlot($('detailPlot'),[{data:detailData.history.map(v=>[v.t,v.score]),color:'#16816d'}],{min:raw?undefined:0,max:raw?undefined:100,reference:raw?0:50,xMin:0,xMax:Math.max(10,detailData.summary.duration_sec)})}
$('downloadSession').onclick=()=>{if(selectedSession)location.href='/api/sessions/'+encodeURIComponent(selectedSession)+'/zip'};
$('syncSession').onclick=()=>action(async()=>{if(!selectedSession)return;await api('/api/sessions/'+encodeURIComponent(selectedSession)+'/sync',{});notice('Google Sheetsと同期しました。',true);loadHistory();showDetail(selectedSession)});
window.addEventListener('resize',()=>{if(page==='monitor')renderPlots();if(page==='history')renderDetailPlot()});
async function init(){try{const d=await api('/api/config');config=d.config;features=d.features;$('dataDir').textContent=d.data_dir;$('buildCommit').textContent=d.build_commit&&d.build_commit!=='bundled'?'Git '+d.build_commit.slice(0,8):'ローカル同梱版';buildSettings();makeMetrics();$('portField').style.display='none';render();openSocket()}catch(e){notice('起動エラー: '+e.message)}}init();
