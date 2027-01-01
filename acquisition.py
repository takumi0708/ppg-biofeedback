"""センサーの取得。実機とシミュレータは同じサンプル形式。"""
import time, math
import numpy as np
FS=200
class DemoSource:
    def __init__(self):
        self.start=time.monotonic(); self.n=0; self.phase=0.; self.rng=np.random.default_rng(42)
    def read(self):
        target=int((time.monotonic()-self.start)*FS)
        count=min(max(0,target-self.n),200)
        if count==0: time.sleep(.012); return []
        out=[]
        for _ in range(count):
            t=self.n/FS
            hr=70-6*(1-math.exp(-t/45))+3.8*math.sin(2*math.pi*.18*t)
            self.phase=(self.phase+hr/60/FS)%1
            wave=math.exp(-((self.phase-.18)/.075)**2)+.18*math.exp(-((self.phase-.39)/.08)**2)
            amplitude=115+22*(1-math.exp(-t/60))+7*math.sin(2*math.pi*.18*t)
            y=int(np.clip(480+amplitude*wave+3*math.sin(t*.8)+self.rng.normal(0,1.2),0,1023))
            out.append((self.n,t,y)); self.n+=1
        return out
    def close(self): pass
class SerialSource:
    def __init__(self,port):
        import serial
        self.ser=serial.Serial(port,115200,timeout=.05)
        self.ser.reset_input_buffer(); self.origin=None;self.last=None
        self.buffer=b"";self.connected=time.monotonic();self.last_rx=self.connected
    def read(self):
        chunk=self.ser.read(min(max(self.ser.in_waiting,1),4096))
        self.buffer+=chunk
        lines=self.buffer.split(b"\n");self.buffer=lines.pop()
        if len(self.buffer)>1024:self.buffer=b""
        out=[]
        for line in lines:
            try:
                n,adc=map(int,line.strip().split(b","))
                if n<0 or not 0<=adc<=1023:continue
                if self.last is not None and n<=self.last:continue
                if self.origin is None:self.origin=n
                self.last=n; self.last_rx=time.monotonic()
                out.append((n,(n-self.origin)/FS,adc))
            except ValueError:continue
        if time.monotonic()-self.last_rx>8:raise RuntimeError("Arduinoからサンプルを受信できません。スケッチとポートを確認してください。")
        return out
    def close(self):self.ser.close()
def list_ports():
    try:
        from serial.tools.list_ports import comports
        return [{"port":p.device,"description":p.description,"preferred":bool(p.vid in (0x2341,0x2A03,0x1A86,0x10C4,0x0403))} for p in comports()]
    except ImportError:return []
