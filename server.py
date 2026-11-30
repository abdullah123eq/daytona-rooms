"""Small-room driving server. Run python server.py (Python 3.8+)."""
import json
import math
import os
import secrets
import string
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

rooms = {}
lock = threading.Lock()
alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

def dispatch(action, data):
    now = time.monotonic()
    for code, members in list(rooms.items()):
        for key in list(members):
            if now - members[key]["seen"] > 45:
                del members[key]
        if not members:
            del rooms[code]
    code = str(data.get("code", "")).upper().strip()
    if action in ("create", "join"):
        if action == "create":
            if len(rooms) >= 200:
                raise ValueError("Server is full")
            while True:
                code = "".join(secrets.choice(alphabet) for _ in range(6))
                if code not in rooms:
                    break
            rooms[code] = {}
        members = rooms.get(code)
        if members is None:
            raise ValueError("Room not found")
        if len(members) >= 4:
            raise ValueError("Room is full")
        key = secrets.token_urlsafe(24)
        slot = next(i for i in range(4) if all(p["slot"] != i for p in members.values()))
        members[key] = dict(seen=now, slot=slot, state=None)
        return dict(code=code, token=key, slot=slot)
    key = data.get("token")
    members = rooms.get(code, {})
    if not isinstance(key,str) or key not in members:
        raise ValueError("Session expired")
    if action == "leave":
        del members[key]
        return {}
    if action != "tick":
        raise ValueError("Unknown request")
    state = data.get("state")
    if not isinstance(state,dict):
        raise ValueError("Missing car")
    checked = {"slot": members[key]["slot"], "car": str(state.get("car",""))[:100]}
    for field,limit in (("pos",100000),("rot",1.01)):
        keys = "xyz" if field=="pos" else "xyzw"
        obj = state.get(field)
        if not isinstance(obj,dict) or any(type(obj.get(k)) not in (int,float) or not math.isfinite(obj[k]) or abs(obj[k])>limit for k in keys):
            raise ValueError("Invalid pose")
        checked[field]={k:obj[k] for k in keys}
    checked["lights"]=int(state.get("lights",0)) & 31
    members[key].update(state=checked, seen=now)
    return {"peers":[p["state"] for other,p in members.items() if other!=key and p["state"] is not None]}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,status,payload):
        raw=json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Access-Control-Allow-Methods","POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers","Content-Type")
        self.end_headers()
        self.wfile.write(raw)
    def do_OPTIONS(self): self.reply(200,{})
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=4096: raise ValueError("Invalid message size")
            data=json.loads(self.rfile.read(n))
            if not isinstance(data,dict): raise ValueError("Invalid message")
            with lock: result=dispatch(self.path.strip("/"),data)
            self.reply(200,result)
        except (ValueError,TypeError,ArithmeticError) as exc:
            self.reply(400,{"error":str(exc)})
if __name__=="__main__":
    port=int(os.environ.get("PORT","8787"))
    print("Driving rooms listening on port",port,flush=True)
    ThreadingHTTPServer(("0.0.0.0",port),Handler).serve_forever()