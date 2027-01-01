"""ローカルWebアプリのAPI（127.0.0.1専用）。"""
import asyncio,math,os,threading,webbrowser,zipfile,io
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI,HTTPException,WebSocket,WebSocketDisconnect,Request
from fastapi.responses import FileResponse,StreamingResponse
from fastapi.staticfiles import StaticFiles
from engine import Engine
from acquisition import list_ports
from features import FEATURES
from storage import ROOT,default_config,session_paths,get_session,read_csv,read_json,sync_session

engine=Engine()
@asynccontextmanager
async def lifespan(app):
    yield
    engine.stop()
app=FastAPI(lifespan=lifespan)
WEB=Path(__file__).parent/"web"
app.mount("/static",StaticFiles(directory=WEB),name="static")
@app.middleware("http")
async def local_only(request:Request,call_next):
    # 他サイトからlocalhostへの状態変更を防止するため、Host/Originを検証
    host=request.headers.get("host","").split(":")[0]
    if host not in ("127.0.0.1","localhost","testserver"):
        return __import__("fastapi").responses.JSONResponse({"detail":"Local access only"},status_code=403)
    origin=request.headers.get("origin")
    if origin and origin not in ("http://127.0.0.1:8000","http://localhost:8000"):
        return __import__("fastapi").responses.JSONResponse({"detail":"Origin not allowed"},status_code=403)
    return await call_next(request)
@app.get("/")
def index():return FileResponse(WEB/"index.html")
@app.get("/api/config")
def get_config():return {"config":engine.cfg,"features":FEATURES,"data_dir":str(ROOT),"build_commit":os.environ.get("PPG_BUILD_COMMIT","bundled")}
def validate(data):
    d=default_config()
    if not isinstance(data,dict):raise ValueError("設定はオブジェクトにしてください")
    d.update({k:v for k,v in data.items() if k in d and k not in ("features","sheets")})
    if not isinstance(d["update"],int) or not 1<=d["update"]<=60:raise ValueError("更新間隔は1〜60秒")
    if d["normalization"] not in ("zscore","relative") or d["transform"] not in ("sigmoid","raw") or d["polarity"] not in ("positive","negative") or d["baseline_period"] not in ("all","7","30","fixed"):raise ValueError("不正な設定")
    for key,v in data.get("features",{}).items():
        if key not in FEATURES:continue
        w=int(v["window"]);weight=float(v["weight"])
        minimum=300 if key in ("LF","HF","LF/HF") else 30 if key=="RR" else 10
        if not minimum<=w<=600:raise ValueError(f"{key} の窓長は{minimum}〜600秒")
        if not math.isfinite(weight) or abs(weight)>100:raise ValueError("重みは-100〜100")
        d["features"][key]={"window":w,"weight":weight,"show":bool(v["show"]),"include":bool(v["include"])}
    for k in ("fixed_from","fixed_to"):
        if d[k]:
            from datetime import date
            date.fromisoformat(d[k])
    if d["fixed_from"] and d["fixed_to"] and d["fixed_from"]>d["fixed_to"]:raise ValueError("基準の終了日は開始日以降")
    d["sheets"].update(data.get("sheets",{}))
    for k in ("spreadsheet_id","worksheet","credentials"):
        d["sheets"][k]=str(d["sheets"][k]).strip()
    # URLも許容
    if "/spreadsheets/d/" in d["sheets"]["spreadsheet_id"]:
        d["sheets"]["spreadsheet_id"]=d["sheets"]["spreadsheet_id"].split("/spreadsheets/d/")[1].split("/")[0]
    d["sheets"]["auto"]=bool(d["sheets"]["auto"])
    return d
def fail(e):raise HTTPException(400,str(e))
@app.post("/api/config")
def update_config(data:dict):
    try:engine.set_config(validate(data));return {"ok":True,"config":engine.cfg}
    except Exception as e:fail(e)
@app.get("/api/ports")
def ports():return list_ports()
@app.post("/api/start")
def start(data:dict):
    try:
        mode=data.get("source","demo");port=data.get("port","")
        if mode not in ("demo","serial"):raise ValueError("不正な入力")
        if mode=="serial" and not port:raise ValueError("Arduinoのポートを選択してください")
        engine.start(mode,port);return {"ok":True}
    except Exception as e:fail(e)
@app.post("/api/stop")
def stop():
    try:engine.stop();return {"ok":True}
    except Exception as e:fail(e)
@app.post("/api/record/start")
def record_start():
    try:engine.start_record();return {"ok":True}
    except Exception as e:fail(e)
@app.post("/api/record/stop")
def record_stop():
    try:return engine.finish_record()
    except Exception as e:fail(e)
@app.get("/api/state")
def state():return engine.snapshot()
@app.websocket("/ws")
async def websocket(ws:WebSocket):
    if ws.headers.get("origin") not in (None,"http://127.0.0.1:8000","http://localhost:8000"):
        await ws.close(code=1008);return
    await ws.accept()
    try:
        while True:
            d=await asyncio.to_thread(engine.snapshot)
            if len(d["history"])>600:d["history"]=d["history"][::math.ceil(len(d["history"])/600)]+[d["history"][-1]]
            await ws.send_json(d);await asyncio.sleep(.15)
    except (WebSocketDisconnect,RuntimeError):pass
@app.get("/api/sessions")
def sessions():return [meta for _,meta in session_paths()]
@app.get("/api/trash")
def trash():return [meta for _,meta in session_paths(trashed=True)]
@app.post("/api/sessions/{sid}/trash")
def delete_session(sid:str):
    try:return engine.change_session(sid)
    except Exception as e:fail(e)
@app.post("/api/trash/{sid}/restore")
def restore_session(sid:str):
    try:return engine.change_session(sid,restore=True)
    except Exception as e:fail(e)
@app.get("/api/sessions/{sid}")
def detail(sid:str):
    try:
        folder,meta=get_session(sid)
        rows=read_csv(folder/"window_features.csv")
        scores=read_csv(folder/"relaxation.csv")
        plot=[]
        def num(s):
            try:return float(s)
            except (ValueError,TypeError):return None
        for i,r in enumerate(rows):
            plot.append({"t":num(r["time_sec"]),**{k:num(r.get(k)) for k in FEATURES},"score":num(scores[i].get("Score")) if i<len(scores) else None})
        return {"summary":meta,"settings":read_json(folder/"settings.json"),"history":plot[::max(1,math.ceil(len(plot)/1000))]}
    except Exception as e:fail(e)
@app.get("/api/sessions/{sid}/zip")
def download(sid:str):
    try:
        folder,_=get_session(sid)
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
            for p in folder.iterdir():
                if p.is_file():z.write(p,p.name)
        b.seek(0)
        return StreamingResponse(b,media_type="application/zip",headers={"Content-Disposition":f'attachment; filename="{sid}.zip"'})
    except Exception as e:fail(e)
@app.post("/api/sessions/{sid}/sync")
def sync(sid:str):
    try:return sync_session(sid,engine.cfg["sheets"])
    except Exception as e:fail(e)
if __name__=="__main__":
    import uvicorn
    if "--no-browser" not in __import__("sys").argv:
        def open_browser():webbrowser.open("http://127.0.0.1:8000/")
        threading.Timer(1.3,open_browser).start()
    uvicorn.run(app,host="127.0.0.1",port=8000,log_level="info")
