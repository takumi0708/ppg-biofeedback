"""デモ波形・ローカルデータの確認。python -m unittest discover -s tests -v"""
import os
import tempfile
TEST_DIR=tempfile.TemporaryDirectory()
os.environ["PPG_DATA_DIR"]=TEST_DIR.name
import unittest, time,csv
from pathlib import Path
import numpy as np
from fastapi.testclient import TestClient
from acquisition import DemoSource,FS
from engine import Engine
from features import calc_rmssd,calc_sdnn,calc_relaxation_index,calc_hr
from storage import default_config,historical_baseline
from main import app

class Tests(unittest.TestCase):
    def test_math(self):
        p=np.array([800,850,750,800])
        self.assertAlmostEqual(calc_rmssd(p),np.sqrt((2500+10000+2500)/3))
        self.assertAlmostEqual(calc_sdnn(p),np.std(p,ddof=1))
        self.assertEqual(calc_hr(800),75)
        c=default_config()
        baseline={k:{"mean":1,"sd":1,"n":10,"sessions":3} for k in ("HR","RMSSD","PWA")}
        score,r,z,_=calc_relaxation_index({"HR":0,"RMSSD":2,"PWA":2},baseline,c)
        self.assertEqual(r,1)
        self.assertAlmostEqual(score,73.10585786)
    def test_record_and_baseline(self):
        e=Engine();e.running=True;e.source="demo";e.cfg=default_config()
        for k in ("HR","RMSSD","PWA"):e.cfg["features"][k]["window"]=10
        e.cfg["update"]=2;e.next_window=2
        device=DemoSource()
        def advance(seconds):
            for _ in range(seconds*5):
                device.start=time.monotonic()-(device.n+40)/FS
                e.ingest(device.read())
        before=set(Path(TEST_DIR.name).glob("sessions/*"))
        advance(6);self.assertTrue(e.latest["valid"])
        self.assertEqual(set(Path(TEST_DIR.name).glob("sessions/*")),before)
        e.start_record();start_time=e.recorder.start_t;advance(26);self.assertIsNone(e.score)
        meta=e.finish_record();folder=Path(TEST_DIR.name)/"sessions"/meta["id"]
        self.assertGreater(meta["samples"],5000)
        self.assertGreaterEqual(e.baseline["HR"]["n"],5)
        self.assertEqual(historical_baseline("serial",e.cfg),{})
        with (folder/"raw_ppg.csv").open() as f:
            rows=list(csv.DictReader(f));self.assertEqual(float(rows[0]["time_sec"]),0.)
        with (folder/"beat_features.csv").open() as f:
            rows=list(csv.DictReader(f));self.assertGreaterEqual(float(rows[0]["time_sec"])+.001,float(rows[0]["PPI_ms"])/1000)
        with (folder/"window_features.csv").open() as f:
            rows=list(csv.DictReader(f));self.assertTrue(all(not r["RMSSD"] for r in rows if float(r["time_sec"])<9.99))
        baseline_before=e.baseline.copy()
        e.change_session(meta["id"])
        self.assertFalse(folder.exists())
        self.assertTrue((Path(TEST_DIR.name)/"trash"/meta["id"]).is_dir())
        self.assertEqual(e.baseline,{})
        self.assertIsNone(e.score)
        e.change_session(meta["id"],restore=True)
        self.assertTrue(folder.exists())
        self.assertEqual(e.baseline,baseline_before)
        old_baseline=e.baseline.copy();e.start_record();advance(14)
        self.assertEqual(e.baseline,old_baseline);self.assertIsNotNone(e.score)
        with self.assertRaises(ValueError):e.change_session(meta["id"])
        e.finish_record()
        c=e.cfg.copy();c["features"]={k:dict(v) for k,v in e.cfg["features"].items()};c["features"]["HR"]["window"]=12
        self.assertTrue(historical_baseline("demo",c)["HR"]["n"]>0)
        e.running=False
    def test_api(self):
        with TestClient(app) as c:
            self.assertEqual(c.get("/").status_code,200)
            self.assertIn("config",c.get("/api/config").json())
            self.assertEqual(c.post("/api/record/start",json={}).status_code,400)
            self.assertEqual(c.post("/api/start",json={"source":"demo"}).status_code,200)
            time.sleep(.4)
            self.assertEqual(c.post("/api/record/start",json={}).status_code,200)
            time.sleep(.3)
            self.assertEqual(c.post("/api/config",json=default_config()).status_code,400)
            with c.websocket_connect("/ws") as ws:self.assertTrue(ws.receive_json()["recording"])
            r=c.post("/api/record/stop",json={});self.assertEqual(r.status_code,200)
            sid=r.json()["id"]
            self.assertEqual(c.get("/api/sessions/"+sid).status_code,200)
            self.assertEqual(c.get("/api/sessions/"+sid+"/zip").status_code,200)
            self.assertEqual(c.post("/api/sessions/"+sid+"/sync",json={}).status_code,400)
            self.assertEqual(c.post("/api/stop",json={}).status_code,200)
            self.assertEqual(c.post("/api/sessions/"+sid+"/trash",json={}).status_code,200)
            self.assertNotIn(sid,[r["id"] for r in c.get("/api/sessions").json()])
            self.assertIn(sid,[r["id"] for r in c.get("/api/trash").json()])
            self.assertEqual(c.get("/api/sessions/"+sid).status_code,400)
            self.assertEqual(c.get("/api/sessions/"+sid+"/zip").status_code,400)
            self.assertEqual(c.post("/api/sessions/"+sid+"/sync",json={}).status_code,400)
            self.assertEqual(c.post("/api/sessions/"+sid+"/trash",json={}).status_code,400)
            self.assertEqual(c.post("/api/trash/"+sid+"/restore",json={}).status_code,200)
            self.assertIn(sid,[r["id"] for r in c.get("/api/sessions").json()])
            self.assertNotIn(sid,[r["id"] for r in c.get("/api/trash").json()])
            self.assertEqual(c.get("/api/sessions/"+sid+"/zip").status_code,200)
            # 不正なセッションIDを拒否
            self.assertEqual(c.post("/api/sessions/bad-id/trash",json={}).status_code,400)

if __name__=="__main__":unittest.main()
