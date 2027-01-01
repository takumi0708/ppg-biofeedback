"""独立した特徴量関数。入力の時間は秒、PPI は ms、振幅は ADC counts。"""
import numpy as np
from scipy.signal import welch

ALGORITHM_VERSION = "1"
FEATURES = {
    "HR": {"label":"平均心拍数", "unit":"bpm", "window":60,"weight":-1},
    "RMSSD":{"label":"短期脈拍変動","unit":"ms","window":60,"weight":1},
    "PWA":{"label":"平均脈波振幅","unit":"ADC","window":60,"weight":1},
    "SDNN":{"label":"脈拍間隔の標準偏差","unit":"ms","window":300,"weight":0},
    "pNN50":{"label":"隣接間隔差 > 50ms","unit":"%","window":300,"weight":0},
    "LF":{"label":"低周波パワー","unit":"ms²","window":300,"weight":0},
    "HF":{"label":"高周波パワー","unit":"ms²","window":300,"weight":0},
    "LF/HF":{"label":"低高周波比","unit":"比","window":300,"weight":0},
    "RR":{"label":"推定呼吸数","unit":"回/分","window":60,"weight":0},
    "SD1":{"label":"短期変動（ポアンカレ）","unit":"ms","window":60,"weight":0},
    "SD2":{"label":"長期変動（ポアンカレ）","unit":"ms","window":300,"weight":0},
}
def calc_ppi(t1,t2): return (t2-t1)*1000
def calc_hr(ppi): return 60000/ppi if ppi>0 else None
def calc_pwa(peak,valley): return abs(peak-valley)
def calc_mean_hr(p): return float(np.mean(60000/np.asarray(p)))
def calc_mean_pwa(a): return float(np.mean(a))
def calc_rmssd(p, diffs=None):
    d=np.diff(p) if diffs is None else diffs
    return float(np.sqrt(np.mean(d*d))) if len(d) else None
def calc_sdnn(p): return float(np.std(p,ddof=1)) if len(p)>1 else None
def calc_pnn50(d): return float(np.mean(np.abs(d)>50)*100) if len(d) else None
def calc_sd1(d): return float(np.std(d,ddof=1)/np.sqrt(2)) if len(d)>1 else None
def calc_sd2(p,d):
    s1=calc_sd1(d)
    return float(np.sqrt(max(0,2*np.var(p,ddof=1)-s1*s1))) if s1 is not None and len(p)>1 else None
def calc_psd(t,p):
    """不等間隔PPIを4Hzに補間。欠損の多い窓では呼び出さない。"""
    if len(t)<10 or t[-1]-t[0]<25 or np.max(np.diff(t))>3: return None
    ti=np.arange(t[0],t[-1],.25)
    if len(ti)<100: return None
    y=np.interp(ti,t,p)
    f,s=welch(y,fs=4,nperseg=min(len(y),512),detrend="linear")
    return f,s
def band_power(psd,lo,hi):
    if psd is None: return None
    f,s=psd
    inside=(f>lo)&(f<hi)
    fx=np.r_[lo,f[inside],hi]
    sx=np.interp(fx,f,s)
    return float(np.trapezoid(sx,fx) if hasattr(np,"trapezoid") else np.trapz(sx,fx))
def calc_lf(psd): return band_power(psd,.04,.15)
def calc_hf(psd): return band_power(psd,.15,.4)
def calc_lf_hf(psd):
    l,h=calc_lf(psd),calc_hf(psd)
    return l/h if l is not None and h is not None and h>1e-9 else None
def estimate_rr(psd):
    """PPIの周期から推定する参考値。呼吸を直接計測しない。"""
    if psd is None: return None
    f,s=psd
    mask=(f>=.067)&(f<=.5)
    if not np.any(mask): return None
    a=s[mask]; total=np.sum(a)
    if total<=0 or np.max(a)/total<.18: return None
    return float(f[mask][np.argmax(a)]*60)
def window_data(beats,start,end):
    rows=[b for b in beats if start<=b["t"]<=end and b["t"]-b["ppi"]/1000>=start-1e-6]
    if len(rows)<6: return None
    valid=np.array([bool(b["valid"]) for b in rows])
    t=np.array([b["t"] for b in rows]); p=np.array([b["ppi"] for b in rows]); a=np.array([b["pwa"] for b in rows])
    # 連続した有効拍同士だけを差分に使用。欠損をまたいで差分を作らない。
    d=np.diff(p)[valid[1:]&valid[:-1]]
    coverage=np.sum(p[valid])/1000/max(end-start,1)
    if valid.mean()<.8 or coverage<.75 or len(d)<3: return None
    return t[valid],p[valid],a[valid],d
def calculate_window(beats,start,end,keys):
    data=window_data(beats,start,end)
    result={k:None for k in keys}
    if data is None: return result,None
    t,p,a,d=data
    psd=calc_psd(t,p) if any(k in keys for k in ("LF","HF","LF/HF","RR")) else None
    funcs={"HR":lambda:calc_mean_hr(p),"PWA":lambda:calc_mean_pwa(a),"RMSSD":lambda:calc_rmssd(p,d),
        "SDNN":lambda:calc_sdnn(p),"pNN50":lambda:calc_pnn50(d),"SD1":lambda:calc_sd1(d),
        "SD2":lambda:calc_sd2(p,d),"LF":lambda:calc_lf(psd),"HF":lambda:calc_hf(psd),
        "LF/HF":lambda:calc_lf_hf(psd),"RR":lambda:estimate_rr(psd)}
    for k in keys:
        v=funcs[k]()
        result[k]=float(v) if v is not None and np.isfinite(v) else None
    return result,psd
def calc_zscore(value,mean,sd):
    return (value-mean)/sd if sd>1e-9 else None
def calc_relative_change(value,mean):
    return (value-mean)/abs(mean) if abs(mean)>1e-9 else None
def calc_relaxation_index(values,baseline,config):
    active=[(k,v) for k,v in config["features"].items() if v["include"] and v["weight"]!=0]
    if not active:return None,None,{},"使用指標を選択してください"
    z={}
    for k,v in active:
        b=baseline.get(k)
        if not b or b["n"]<5 or values.get(k) is None:
            return None,None,z,"基準データ不足 / 窓の蓄積待ち"
        x=values[k]
        s=calc_zscore(x,b["mean"],b["sd"]) if config["normalization"]=="zscore" else calc_relative_change(x,b["mean"])
        if s is None: return None,None,z,"基準の分散または平均がゼロ"
        z[k]=s
    r=sum(z[k]*v["weight"] for k,v in active)/sum(abs(v["weight"]) for k,v in active)
    score=100/(1+np.exp(-np.clip(r,-50,50))) if config["transform"]=="sigmoid" else r
    return float(score),float(r),z,"参考値（過去3セッション未満）" if min(baseline[k]["sessions"] for k,_ in active)<3 else "個人基準との相対比較"
