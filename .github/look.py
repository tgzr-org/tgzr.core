import importlib.util,sys,threading,time,http.server,json,pathlib
def mod(n,p):
    s=importlib.util.spec_from_file_location(n,p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
P=mod("program","packages/tgzr.edge.desktop_rust/src/tgzr/edge/desktop_rust/program.py"); I=mod("real_input","packages/tgzr.edge.desktop_rust/tests/real_input.py")
seen=[]
PAGE=b"<!doctype html><body style='margin:0;height:100vh;background:#246'><script>const say=(k)=>fetch('/'+k,{method:'POST'});document.onclick=()=>{document.onfullscreenchange=()=>setTimeout(()=>say(document.fullscreenElement?'full':'back'),700);document.documentElement.requestFullscreen()};say('ready')</script>"
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s): s.send_response(200); s.send_header("content-length",str(len(PAGE))); s.send_header("content-type","text/html"); s.end_headers(); s.wfile.write(PAGE)
    def do_POST(s): seen.append(s.path); s.send_response(200); s.send_header("content-length","0"); s.end_headers()
    def log_message(*a): pass
srv=http.server.ThreadingHTTPServer(("127.0.0.1",0),H); threading.Thread(target=srv.serve_forever,daemon=True).start()
o=f"http://127.0.0.1:{srv.server_address[1]}"; ev=[]
p=P.Program(pathlib.Path(sys.argv[1]),ev.append,downloads=pathlib.Path("/tmp/d"))
def wait(f,n=8):
    e=time.time()+n
    while time.time()<e and not f(): time.sleep(.05)
    return f()
wait(lambda:any(e["event"]=="started" for e in ev)); p.send({"do":"window","window":"main","width":900,"height":600}); p.send({"do":"show","window":"main"})
p.send({"do":"page","page":"page-a","window":"main","url":o+"/","origin":o,"profile":"/tmp/prof"}); p.send({"do":"layout","window":"main","panel":"rail","page":"page-a"})
print("ready",wait(lambda:"/ready" in seen)); time.sleep(.5); I.click_centre(); print("full",wait(lambda:"/full" in seen)); I.press("escape"); print("back",wait(lambda:"/back" in seen)); p.close(); print("code",p.process.returncode)
