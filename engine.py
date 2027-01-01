"""受信スレッド、リングバッファ、因果フィルタ、拍検出、記録制御。"""
import copy,threading,time
from collections import deque,defaultdict
import numpy as np
from scipy.signal import butter,sosfilt,sosfilt_zi,find_peaks
from acquisition import FS,DemoSource,SerialSource
from features import FEATURES,calculate_window,calc_relaxation_index,calc_pwa,calc_hr
from storage import Recorder,historical_baseline,load_config,save_config,sync_session,move_session

def tail_rows(rows, since, time_index=1):
    """新しい方から必要な範囲だけ抽出（数十分の測定でも毎回全バッファを走査しない）。"""
    out=[]
    for r in reversed(rows):
        if r[time_index]<since:break
        out.append(r)
    return out[::-1]

class Engine:
    def __init__(self):
        self.lock=threading.RLock();self.cfg=load_config();self.source="demo"
        self.running=False;self.recorder=None;self.thread=None;self.error="";self.last_session=None
        self.baseline={};self.reset()
    def reset(self):
        self.raw=deque(maxlen=FS*620);self.filtered=deque(maxlen=FS*15);self.beats=deque(maxlen=6000);self.history=deque(maxlen=7200)
        self.t=0.;self.origin=None;self.last_seq=None;self.missing=0;self.latest=None;self.prev_peak=None
        self.sos=butter(2,[.45,8],btype="bandpass",fs=FS,output="sos");self.zi=None
        self.next_window=self.cfg["update"];self.values={k:None for k in FEATURES};self.score=None;self.r=None;self.z={};self.psd=None
        self.reason="データ蓄積待ち";self.quality="待機";self.last_detect=-1.;self.last_quality=-1.
    def refresh_baseline(self):
        self.baseline=historical_baseline(self.source,self.cfg)
    def start(self,source,port):
        with self.lock:
            if self.running:raise ValueError("計測中です")
            if self.thread and self.thread.is_alive():raise ValueError("停止処理中です")
            self.source=source;self.reset();self.error=""
            self.refresh_baseline()
            device=DemoSource() if source=="demo" else SerialSource(port)
            self.running=True;self.thread=threading.Thread(target=self.loop,args=(device,),daemon=True);self.thread.start()
    def stop(self):
        with self.lock:
            if self.recorder:self.finish_record()
            self.running=False
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=2)
    def loop(self,device):
        try:
            while self.running:
                rows=device.read()
                if rows:
                    with self.lock:
                        if not self.running:break
                        self.ingest(rows)
        except Exception as e:
            with self.lock:
                self.error=str(e);self.running=False
                if self.recorder:
                    try:self.finish_record()
                    except Exception as e2:self.error+=" / 保存処理: "+str(e2)
        finally:device.close()
    def ingest(self,rows):
        if self.origin is None:self.origin=rows[0][1]
        rows=[(n,t-self.origin,y) for n,t,y in rows]
        for n,t,y in rows:
            if self.last_seq is not None:self.missing+=max(0,n-self.last_seq-1)
            self.last_seq=n
        self.t=rows[-1][1];self.raw.extend(rows)
        if self.recorder:self.recorder.append_raw(rows)
        yy=np.array([r[2] for r in rows],dtype=float)
        if self.zi is None:self.zi=sosfilt_zi(self.sos)*yy[0]
        filt,self.zi=sosfilt(self.sos,yy,zi=self.zi)
        if self.cfg["polarity"]=="negative":filt=-filt
        self.filtered.extend((n,t,float(v)) for (n,t,_),v in zip(rows,filt))
        if self.t-self.last_quality>=.5:self.update_quality();self.last_quality=self.t
        if self.t-self.last_detect>=.12:self.detect();self.last_detect=self.t
        if self.t>=self.next_window:
            # 1回の更新で必要な窓長ごとに特徴量を共有計算
            self.compute()
            while self.next_window<=self.t:self.next_window+=self.cfg["update"]
    def update_quality(self):
        r=tail_rows(self.raw,self.t-5)
        if len(r)<FS*2:self.quality="蓄積中";return
        y=np.array([v[2] for v in r])
        coverage=len(y)/max(1,(r[-1][1]-r[0][1])*FS+1)
        dynamic=np.percentile(y,95)-np.percentile(y,5)
        clip=np.mean((y<=2)|(y>=1021))
        self.quality="良好" if coverage>.97 and dynamic>=8 and clip<.02 else "要確認"
    def detect(self):
        rows=np.asarray(list(self.filtered))
        if len(rows)<FS*2:return
        t=rows[:,1];y=rows[:,2];n=rows[:,0]
        y_recent=y[t>=self.t-5]
        prominence=max(2.5,(np.percentile(y_recent,95)-np.percentile(y_recent,5))*.28)
        peaks,_=find_peaks(y,distance=int(.30*FS),prominence=prominence)
        for i in peaks:
            tp=float(t[i])
            if tp>self.t-.22 or tp<1 or (self.prev_peak is not None and tp<=self.prev_peak[0]+.15):continue
            previous=self.prev_peak
            self.prev_peak=(tp,int(n[i]))
            if previous is None:continue
            ppi=(tp-previous[0])*1000
            if ppi<=0:continue
            prev_index=np.searchsorted(t,previous[0])
            if prev_index==0 and t[0]>previous[0]+.01:continue
            if i<=prev_index:continue
            valley=float(np.min(y[prev_index:i]))
            pwa=calc_pwa(float(y[i]),valley)
            # PWA にフィルタ済み波形を利用。欠損、クリップ、異常な間隔を除外。
            expected=round(ppi*FS/1000)
            rr=[r[2] for r in tail_rows(self.raw,previous[0]) if r[1]<=tp]
            normal=300<=ppi<=2000 and pwa>=3 and (n[i]-previous[1]==expected) and i-prev_index>=expected-1 and len(rr)>=expected and not any(v<=2 or v>=1021 for v in rr)
            recent=[b["ppi"] for b in list(self.beats)[-8:] if b["valid"]]
            if len(recent)>=4 and abs(ppi-np.median(recent))/np.median(recent)>.30:normal=False
            b={"t":tp,"ppi":ppi,"hr":calc_hr(ppi),"pwa":pwa,"valid":bool(normal)}
            self.beats.append(b)
            self.latest=b
            if self.recorder:self.recorder.append_beat(b)
    def compute(self):
        start=self.recorder.start_t if self.recorder else 0
        groups=defaultdict(list)
        for k,v in self.cfg["features"].items():groups[v["window"]].append(k)
        values={k:None for k in FEATURES};psd=None
        beats=list(self.beats)
        for w,keys in groups.items():
            if self.t-start<w:continue
            v,p=calculate_window(beats,self.t-w,self.t,keys)
            values.update(v)
            if p is not None and any(k in keys for k in ("LF","HF","LF/HF")):psd={"f":p[0].tolist(),"power":p[1].tolist()}
        if self.quality!="良好":
            values={k:None for k in FEATURES};psd=None
        self.values=values;self.psd=psd
        self.score,self.r,self.z,self.reason=calc_relaxation_index(values,self.baseline,self.cfg)
        if self.quality!="良好": self.score=None;self.r=None;self.reason="信号品質を確認してください"
        self.history.append({"t":self.t,**values,"score":self.score})
        if self.recorder:self.recorder.append_window(self.t,values,self.score,self.r,self.z)
    def start_record(self):
        with self.lock:
            if not self.running:raise ValueError("先に計測を開始してください")
            if self.recorder:raise ValueError("記録中です")
            if self.last_seq is None:raise ValueError("データ受信を待ってください")
            # 次の標本から記録。練習分のバッファは書き戻さない。
            start=self.t+1/FS
            self.recorder=Recorder(start,self.source,copy.deepcopy(self.cfg),copy.deepcopy(self.baseline))
            self.next_window=start+self.cfg["update"]
            self.history.clear();self.values={k:None for k in FEATURES};self.score=None;self.r=None;self.z={};self.psd=None;self.reason="記録区間のデータ蓄積待ち"
    def finish_record(self):
        with self.lock:
            if not self.recorder:raise ValueError("保存中ではありません")
            rec=self.recorder;self.recorder=None
            meta=rec.finish(self.t);self.last_session=meta
            self.refresh_baseline();self.next_window=self.t+self.cfg["update"]
            if rec.source=="serial" and rec.config["sheets"]["auto"]:
                def sync():
                    try:sync_session(meta["id"],rec.config["sheets"])
                    except Exception as e:
                        with self.lock:self.error="自動同期失敗: "+str(e)
                threading.Thread(target=sync,daemon=True).start()
            return meta
    def set_config(self,new):
        with self.lock:
            if self.recorder:raise ValueError("記録を終了してから設定を変更してください")
            if self.running and new["polarity"]!=self.cfg["polarity"]:raise ValueError("極性の変更は計測停止中に行ってください")
            self.cfg=copy.deepcopy(new);save_config(self.cfg)
            self.refresh_baseline();self.history.clear();self.values={k:None for k in FEATURES};self.score=None;self.r=None;self.z={};self.psd=None
            self.next_window=self.t+self.cfg["update"]
    def change_session(self,sid,restore=False):
        with self.lock:
            if self.recorder:raise ValueError("保存を終了してから記録を削除・復元してください")
            meta=move_session(sid,restore)
            self.refresh_baseline()
            # 変更前の基準で算出したスコアを新しい基準と混在させない。
            self.history.clear();self.score=None;self.r=None;self.z={}
            self.reason="基準値更新・次回の算出待ち"
            self.next_window=self.t+self.cfg["update"]
            if not restore and self.last_session and self.last_session["id"]==sid:self.last_session=None
            return meta
    def snapshot(self):
        with self.lock:
            # 直近10秒だけ送信。長時間記録のメモリ・描画負荷を抑える。
            raw=tail_rows(self.raw,self.t-10)
            filt=tail_rows(self.filtered,self.t-10)
            return {"running":self.running,"recording":bool(self.recorder),"source":self.source,"t":self.t,"record_time":max(0,self.t-self.recorder.start_t) if self.recorder else 0,
                "quality":self.quality,"missing":self.missing,"error":self.error,"latest":self.latest,"values":self.values,"score":self.score,"r":self.r,"z":self.z,"reason":self.reason,
                "baseline":self.baseline,"raw":[[r[1],r[2]] for r in raw],"filtered":[[r[1],r[2]] for r in filt],
                "peaks":[{"t":b["t"],"valid":b["valid"]} for b in self.beats if b["t"]>=self.t-10],
                "history":list(self.history),"psd":self.psd,"last_session":self.last_session}
