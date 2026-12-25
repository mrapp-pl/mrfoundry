"""onlyfiles.py MODULE IDS TESTFILE [K]: run given mutants against selected tests only (fast proof)."""
import sys,os,subprocess
sys.argv,a=[sys.argv[0]],sys.argv[1:]
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import importlib.util
sp=importlib.util.spec_from_file_location("m",os.path.dirname(os.path.abspath(__file__))+"/mut.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
mod,ids,files=a[0],[int(x) for x in a[1].split(",")],a[2].split(","); k=a[3] if len(a)>3 else None
m.preload(); tree,muts=m.gen(mod)
import signal
for x in muts:
    if x["id"] not in ids: continue
    log=m.OUT+"/onlyfiles.log"; pid=os.fork()
    if pid==0:
        os.setsid(); m.quiet(log); signal.alarm(100)
        h=m.Hook(mod,compile(m.build(tree,x),m.src(mod),"exec")); sys.meta_path.insert(0,h)
        import pytest
        rc=pytest.main(m.BASE+["-x","--tb=line"]+files+(["-k",k] if k else [])); sys.stdout.flush(); os._exit(int(rc))
    rc=os.waitstatus_to_exitcode(os.waitpid(pid,0)[1])
    print(x["id"],"L%d"%x["line"],x["old"][:60],"=>",x["new"][:50],"|",{0:"SURVIVED",1:"killed",-14:"timeout"}.get(rc,rc),[l for l in open(log).read().splitlines() if l.startswith("FAILED")][:1],flush=True)
