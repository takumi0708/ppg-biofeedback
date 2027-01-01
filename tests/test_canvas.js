// ブラウザのCanvas APIを最小限模倣。DPRが1より大きい場合の高さ増殖を回帰検証。
// node tests/test_canvas.js
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const text=fs.readFileSync('web/app.js','utf8');
const sizeAndPlot=text.slice(text.indexOf('function sizeCanvas('),text.indexOf('function renderPlots('));
const sandbox={window:{devicePixelRatio:1.25},clock:x=>String(x)};
vm.createContext(sandbox);
vm.runInContext(sizeAndPlot,sandbox);
let maxY=0;
const ctx=new Proxy({clearRect(x,y,w,h){assert.equal(h,215)},moveTo(x,y){maxY=Math.max(y,maxY)},lineTo(x,y){maxY=Math.max(y,maxY)}},{get(o,k){return o[k]||(()=>{})}});
const canvas={clientWidth:911,width:300,height:150,dataset:{height:'215'},style:{},getContext:()=>ctx};
for(const dpr of [1,1.25,1.5,2,1.25]){
  sandbox.window.devicePixelRatio=dpr;
  for(let i=0;i<100;i++){
    sandbox.canvasPlot(canvas,[{data:[[0,505],[1,600],[2,510]]}],{xMin:0,xMax:10});
    assert.equal(canvas.style.height,'215px');
    assert.equal(canvas.height,Math.round(215*dpr));
    assert.equal(canvas.width,Math.round(911*dpr));
  }
}
canvas.clientWidth=480;
sandbox.canvasPlot(canvas,[{data:[[0,505],[1,600]]}],{xMin:0,xMax:10});
assert.equal(canvas.width,600);
assert.ok(maxY<=215);
console.log('Canvas: 501回描画、DPR 1 / 1.25 / 1.5 / 2、リサイズで高さが不変');
