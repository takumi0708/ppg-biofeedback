"""ローカル記録・過去セッションの基準値・Google Sheets同期。"""
import csv,json,os,uuid,threading
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import defaultdict,deque
import numpy as np
from features import FEATURES,ALGORITHM_VERSION,calculate_window

ROOT=Path(os.environ.get("PPG_DATA_DIR",Path(__file__).parent/"data")).resolve()
CONFIG_PATH=ROOT/"config.json"
JST=timezone(timedelta(hours=9))
def now():return datetime.now(JST).isoformat(timespec="seconds")
def atomic_json(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    tmp.replace(path)
def read_json(path,default=None):
    try:return json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):return default
def default_config():
    return {"features":{k:{"include":k in ("HR","RMSSD","PWA"),"show":k in ("HR","RMSSD","PWA","SDNN","LF","HF"),"weight":v["weight"],"window":v["window"]} for k,v in FEATURES.items()},
        "update":5,"normalization":"zscore","transform":"sigmoid","baseline_period":"all","fixed_from":"","fixed_to":"",
        "polarity":"positive","sheets":{"spreadsheet_id":"","worksheet":"PPGセッション","credentials":"", "auto":False}}
def load_config():
    d=default_config(); saved=read_json(CONFIG_PATH,{})
    for k,v in saved.items():
        if k in d and k!="features" and k!="sheets":d[k]=v
    for k,v in saved.get("features",{}).items():
        if k in FEATURES:d["features"][k].update(v)
    d["sheets"].update(saved.get("sheets",{}))
    return d
def save_config(d):atomic_json(CONFIG_PATH,d)
def session_paths(source=None, trashed=False):
    parent=ROOT/("trash" if trashed else "sessions")
    for folder in sorted(parent.glob("*"),reverse=True):
        meta=read_json(folder/"summary.json")
        if meta and (source is None or meta["source"]==source):yield folder,meta
def get_session(sid, trashed=False):
    # Windows / POSIX双方でパス traversal を拒否。旧版のID形式を維持する。
    import re
    if not isinstance(sid,str) or not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[a-f0-9]{6}",sid):
        raise ValueError("不正なセッションID")
    parent=ROOT/("trash" if trashed else "sessions")
    folder=parent/sid
    if folder.is_symlink() or not (folder/"summary.json").is_file():
        raise ValueError("セッションが見つかりません")
    meta=read_json(folder/"summary.json")
    if not meta or meta.get("id")!=sid:raise ValueError("セッション情報が不正です")
    return folder,meta

def move_session(sid, restore=False):
    """記録フォルダを移動。復元可能で、ゴミ箱は基準計算に含まれない。
    Google Sheetsを同期中の場合は移動と競合しないように同じロックを使う。
    """
    with SYNC_LOCK:
        folder,meta=get_session(sid,trashed=restore)
        destination=ROOT/("sessions" if restore else "trash")/sid
        destination.parent.mkdir(parents=True,exist_ok=True)
        if destination.exists():raise ValueError("移動先に同じIDの記録が存在します")
        folder.rename(destination)
        return meta

def read_csv(path):
    if not path.exists():return []
    with path.open(encoding="utf-8",newline="") as f:return list(csv.DictReader(f))
def load_beats(path):
    out=[]
    for r in read_csv(path):
        try:out.append({"t":float(r["time_sec"]),"ppi":float(r["PPI_ms"]),"hr":float(r["HR_bpm"]),"pwa":float(r["PWA"]),"valid":r["valid"]=="1"})
        except (ValueError,KeyError):pass
    return out
def valid_date(meta,cfg):
    day=meta["started_at"][:10]
    period=cfg["baseline_period"]
    if period in ("7","30"):return day>=(datetime.now(JST).date()-timedelta(days=int(period)-1)).isoformat()
    if period=="fixed":return (not cfg["fixed_from"] or day>=cfg["fixed_from"]) and (not cfg["fixed_to"] or day<=cfg["fixed_to"])
    return True

def historical_baseline(source,cfg):
    # 旧設定と一致する区間値は再利用。窓・更新幅変更時は記録済みの拍特徴量から再算出する。
    collected=defaultdict(list); counts=defaultdict(int)
    active=[k for k,v in cfg["features"].items() if v["include"] and v["weight"]]
    for folder,meta in session_paths(source):
        if not valid_date(meta,cfg):continue
        history=read_json(folder/"settings.json",{})
        old=history.get("config",{})
        if old.get("polarity")!=cfg["polarity"] or history.get("algorithm")!=ALGORITHM_VERSION:continue
        oldfeatures=old.get("features",{})
        def same(k):return old.get("update")==cfg["update"] and oldfeatures.get(k,{}).get("window")==cfg["features"][k]["window"]
        rows=read_csv(folder/"window_features.csv")
        vals=defaultdict(list)
        recompute=[]
        for k in active:
            if same(k) and oldfeatures.get(k) is not None:
                for r in rows:
                    try:
                        v=float(r.get(k,""))
                        if np.isfinite(v):vals[k].append(v)
                    except (ValueError,TypeError):pass
                # 非表示だった指標、または算出できなかった指標も必要時に再分析
                if not vals[k]:recompute.append(k)
            else:recompute.append(k)
        if recompute:
            beats=load_beats(folder/"beat_features.csv")
            groups=defaultdict(list)
            for k in recompute:groups[cfg["features"][k]["window"]].append(k)
            for w,keys in groups.items():
                q=deque();j=0
                for end in np.arange(np.ceil(w/cfg["update"])*cfg["update"],meta["duration_sec"]+.001,cfg["update"]):
                    while j<len(beats) and beats[j]["t"]<=end:q.append(beats[j]); j+=1
                    while q and q[0]["t"]<end-w:q.popleft()
                    v,_=calculate_window(list(q),end-w,end,keys)
                    for k,x in v.items():
                        if x is not None:vals[k].append(x)
        for k,arr in vals.items():
            if arr:collected[k].extend(arr);counts[k]+=1
    return {k:{"mean":float(np.mean(a)),"sd":float(np.std(a,ddof=1)) if len(a)>1 else 0.0,"n":len(a),"sessions":counts[k]} for k,a in collected.items() if a}

class Recorder:
    def __init__(self,start_t,source,config,baseline):
        self.id=datetime.now(JST).strftime("%Y%m%d_%H%M%S")+"_"+uuid.uuid4().hex[:6]
        self.folder=ROOT/"sessions"/self.id;self.folder.mkdir(parents=True)
        self.start_t=start_t;self.source=source;self.started_at=now();self.config=config;self.baseline=baseline
        self.files=[];self.raw=self.writer("raw_ppg.csv",["time_sec","sample_index","ppg"])
        self.beats=self.writer("beat_features.csv",["time_sec","PPI_ms","HR_bpm","PWA","valid"])
        self.windows=self.writer("window_features.csv",["time_sec",*FEATURES.keys()])
        self.relax=self.writer("relaxation.csv",["time_sec","R","Score",*["normalized_"+k for k in FEATURES]])
        self.raw_count=0;self.beat_count=0;self.valid_beats=0;self.last_flush=0.;self.values=defaultdict(list)
        atomic_json(self.folder/"settings.json",{"algorithm":ALGORITHM_VERSION,"sampling_hz":200,"source":source,"config":{**config,"sheets":{k:v for k,v in config["sheets"].items() if k!="credentials"}},"baseline":baseline,"started_at":self.started_at})
    def writer(self,name,cols):
        f=(self.folder/name).open("w",newline="",encoding="utf-8")
        self.files.append(f);w=csv.DictWriter(f,fieldnames=cols);w.writeheader();return w
    def append_raw(self,rows):
        out=[{"time_sec":round(t-self.start_t,6),"sample_index":n,"ppg":x} for n,t,x in rows if t>=self.start_t]
        self.raw.writerows(out);self.raw_count+=len(out)
        if rows and rows[-1][1]-self.last_flush>=1:
            for f in self.files:f.flush()
            self.last_flush=rows[-1][1]
    def append_beat(self,b):
        if b["t"]-b["ppi"]/1000<self.start_t-1e-6:return
        self.beats.writerow({"time_sec":round(b["t"]-self.start_t,6),"PPI_ms":round(b["ppi"],4),"HR_bpm":round(b["hr"],4),"PWA":round(b["pwa"],4),"valid":int(b["valid"])})
        self.beat_count+=1;self.valid_beats+=int(b["valid"])
    def append_window(self,t,v,score,r,z):
        rel=round(t-self.start_t,3)
        self.windows.writerow({"time_sec":rel,**v})
        self.relax.writerow({"time_sec":rel,"R":r,"Score":score,**{"normalized_"+k:x for k,x in z.items()}})
        for k,x in {**v,"Score":score}.items():
            if x is not None:self.values[k].append(x)
    def finish(self,t):
        for f in self.files:f.close()
        stats={k:{"mean":float(np.mean(v)),"sd":float(np.std(v,ddof=1)) if len(v)>1 else 0.0,"min":float(np.min(v)),"max":float(np.max(v)),"n":len(v)} for k,v in self.values.items() if v}
        meta={"id":self.id,"source":self.source,"started_at":self.started_at,"ended_at":now(),"duration_sec":round(max(0,t-self.start_t),3),"samples":self.raw_count,"beats":self.beat_count,"valid_beats":self.valid_beats,"stats":stats,"sync_status":"not_synced","algorithm":ALGORITHM_VERSION}
        atomic_json(self.folder/"summary.json",meta);return meta

SYNC_LOCK=threading.Lock()
def sync_session(sid,sheet):
    """専用タブへセッションIDでupsert。生データは送らない。"""
    with SYNC_LOCK:
        folder,meta=get_session(sid)
        if meta["source"]!="serial":raise ValueError("デモ記録は同期しません")
        if not sheet.get("spreadsheet_id") or not sheet.get("credentials"):raise ValueError("スプレッドシートIDとサービスアカウントJSONを設定してください")
        try:
            from google.oauth2 import service_account
            from google.auth.transport.requests import AuthorizedSession
            from urllib.parse import quote
            cred=service_account.Credentials.from_service_account_file(sheet["credentials"],scopes=["https://www.googleapis.com/auth/spreadsheets"])
            http=AuthorizedSession(cred)
            base="https://sheets.googleapis.com/v4/spreadsheets/"+quote(sheet["spreadsheet_id"],safe="")
            def call(method,url,**kw):
                response=http.request(method,url,timeout=25,**kw)
                if not response.ok:raise RuntimeError("Google Sheets: "+str(response.status_code)+" "+response.text[:300])
                return response.json()
            tab=sheet.get("worksheet") or "PPGセッション"
            info=call("GET",base,params={"fields":"sheets(properties(title)" + ")"})
            if tab not in [s["properties"]["title"] for s in info.get("sheets",[])]:
                call("POST",base+":batchUpdate",json={"requests":[{"addSheet":{"properties":{"title":tab}}}]})
            prefix="'"+tab.replace("'","''")+"'!"
            def range_url(r):return base+"/values/"+quote(prefix+r,safe="")
            header=["session_id","started_at","duration_sec","samples","valid_beats",*[k+"_mean" for k in FEATURES],"Score_mean","Score_sd","settings_json"]
            existing=call("GET",range_url("A1:Z1")).get("values",[])
            if not existing:call("PUT",range_url("A1"),params={"valueInputOption":"RAW"},json={"values":[header]})
            elif existing[0]!=header:raise RuntimeError("同期先タブのヘッダーが異なります。空の専用タブ名を指定してください。")
            settings=read_json(folder/"settings.json",{})
            settings.get("config",{}).pop("sheets",None)
            def stat(k,f="mean"):return meta["stats"].get(k,{}).get(f,"")
            row=[sid,meta["started_at"],meta["duration_sec"],meta["samples"],meta["valid_beats"],*[stat(k) for k in FEATURES],stat("Score"),stat("Score","sd"),json.dumps(settings,ensure_ascii=False)]
            ids=call("GET",range_url("A2:A")).get("values",[])
            found=next((i+2 for i,v in enumerate(ids) if v and v[0]==sid),None)
            if found:call("PUT",range_url("A"+str(found)),params={"valueInputOption":"RAW"},json={"values":[row]})
            else:call("POST",range_url("A1")+":append",params={"valueInputOption":"RAW","insertDataOption":"INSERT_ROWS"},json={"values":[row]})
            meta["sync_status"]="synced";meta["synced_at"]=now();meta.pop("sync_error",None)
        except Exception as e:
            meta["sync_status"]="error";meta["sync_error"]=str(e);atomic_json(folder/"summary.json",meta);raise
        atomic_json(folder/"summary.json",meta);return meta
