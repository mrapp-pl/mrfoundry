"""Mutation runner.  mut.py map MODULE.. | run MODULE.. [-j N] [--lines a-b] | list MODULE
MODULE like mesh.fill_check. Run from a worktree root with its own .venv python.
Mutants exist only in memory (import hook); files on disk are never changed."""
import ast, copy, importlib.abc, importlib.util, json, os, resource, signal, sys, time
os.environ.setdefault("OMP_NUM_THREADS","1"); os.environ.setdefault("OPENBLAS_NUM_THREADS","1")
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.dont_write_bytecode=False; sys.pycache_prefix=os.path.dirname(os.path.abspath(__file__))+"/pyc"
ROOT=os.getcwd(); OUT=os.environ.get("MUT_OUT", os.path.dirname(os.path.abspath(__file__))+"/out"); os.makedirs(OUT,exist_ok=True)
def src(mod): 
    p,n=mod.split(".",1); return f"{ROOT}/packages/mrf-{p}/src/mrfoundry/{p}/{n.replace('.','/')}.py"
def tdir(mod): return f"packages/mrf-{mod.split('.')[0]}/tests"
BASE=["-q","-p","no:cacheprovider","-m","not slow","--hypothesis-seed=0","--no-header","--rootdir",ROOT]
SWAPCMP={ast.Lt:ast.LtE,ast.LtE:ast.Lt,ast.Gt:ast.GtE,ast.GtE:ast.Gt,ast.Eq:ast.NotEq,ast.NotEq:ast.Eq,ast.Is:ast.IsNot,ast.IsNot:ast.Is,ast.In:ast.NotIn,ast.NotIn:ast.In}
SWAPBIN={ast.Add:ast.Sub,ast.Sub:ast.Add,ast.Mult:ast.Div,ast.Div:ast.Mult,ast.FloorDiv:ast.Mult,ast.Mod:ast.Mult,ast.Pow:ast.Mult,ast.BitAnd:ast.BitOr,ast.BitOr:ast.BitAnd,ast.LShift:ast.RShift,ast.RShift:ast.LShift}
NAMES={}
for a,b in [("min","max"),("minimum","maximum"),("floor","ceil"),("any","all"),("argmin","argmax"),("sin","cos"),("amin","amax"),("fmin","fmax"),("nanmin","nanmax"),("logical_and","logical_or"),("cumsum","cumprod"),("rint","floor"),("nextafter","maximum"),("binary_erosion","binary_dilation"),("append","insert0")]:
    NAMES.setdefault(a,b); NAMES.setdefault(b,a)
for k in ("append","insert0"): NAMES.pop(k)
def variants(n,ctx):
    """yield (kind, new node)"""
    C=copy.deepcopy
    if isinstance(n,ast.Compare):
        for i,o in enumerate(n.ops):
            m=C(n); m.ops[i]=SWAPCMP[type(o)](); yield "cmp",m
            if type(o) in (ast.Lt,ast.LtE,ast.Gt,ast.GtE) and not ctx.get("test"):
                m=C(n); m.ops[i]={ast.Lt:ast.GtE,ast.LtE:ast.Gt,ast.Gt:ast.LtE,ast.GtE:ast.Lt}[type(o)](); yield "cmpneg",m
    elif isinstance(n,ast.BinOp):
        if isinstance(n.op,ast.Mod) and isinstance(n.left,(ast.Constant,ast.JoinedStr)): return
        def isstr(x): return isinstance(x,ast.JoinedStr) or isinstance(x,ast.Constant) and isinstance(x.value,str) or isinstance(x,ast.BinOp) and (isstr(x.left) or isstr(x.right))
        if isstr(n): return
        m=C(n); m.op=SWAPBIN.get(type(n.op),ast.Add)(); yield "bin",m
        yield "dropR",C(n.left)
        if isinstance(n.op,(ast.Add,ast.Mult)): yield "dropL",C(n.right)
    elif isinstance(n,ast.UnaryOp):
        if isinstance(n.op,(ast.USub,ast.Invert)) : yield "unary",C(n.operand)
        elif isinstance(n.op,ast.Not) and not ctx.get("test"): yield "not",C(n.operand)
    elif isinstance(n,ast.BoolOp):
        for i in range(len(n.values)):
            m=C(n); del m.values[i]; yield "dropcond", m if len(m.values)>1 else m.values[0]
    elif isinstance(n,ast.Constant):
        v=n.value
        if isinstance(v,bool): yield "bool",ast.Constant(not v)
        elif isinstance(v,int): yield "const",ast.Constant(v+1)
        elif isinstance(v,float): yield "const",ast.Constant(v*1.1 if v else 1.0)
    elif isinstance(n,ast.Call):
        f=n.func; nm=f.attr if isinstance(f,ast.Attribute) else getattr(f,"id",None)
        if nm in NAMES:
            m=C(n)
            if isinstance(f,ast.Attribute): m.func.attr=NAMES[nm]
            else: m.func.id=NAMES[nm]
            yield "func",m
        if nm=="abs" and n.args: yield "abs",C(n.args[0])
        if len(n.args)>=2 and nm not in ("isinstance","getattr","min","max","zip","range","minimum","maximum","cast","TypeVar","NewType","hypot","allclose","isclose","array_equal","logical_and","logical_or","setattr","hasattr","append") and not any(isinstance(a,ast.Starred) for a in n.args[:2]) and ast.dump(n.args[0])!=ast.dump(n.args[1]):
            m=C(n); m.args[0],m.args[1]=m.args[1],m.args[0]; yield "swapargs",m
    if ctx.get("test") and not (isinstance(n,ast.Constant)):
        yield "true",ast.Constant(True); yield "false",ast.Constant(False)
def gen(mod):
    tree=ast.parse(open(src(mod)).read()); out=[]
    def add(path,kind,new,old,fn): 
        out.append(dict(id=len(out),line=old.lineno,end=old.end_lineno,fn=fn,kind=kind,old=ast.unparse(old)[:160],new=("<deleted>" if new is None else ast.unparse(new)[:160]),path=path,node=new))
    def walk(n,path,ctx,fn):
        if isinstance(n,(ast.JoinedStr,ast.Raise,ast.Assert,ast.Import,ast.ImportFrom)):
            if isinstance(n,ast.Raise): add(path,"noraise",ast.Pass(),n,fn)
            return
        if isinstance(n,(ast.FunctionDef,ast.ClassDef)): fn=(fn+"." if fn else "")+n.name
        if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="__all__" for t in n.targets): return
        if isinstance(n,ast.If) and ast.unparse(n.test)=="TYPE_CHECKING": return
        if isinstance(n,ast.Expr):
            if isinstance(n.value,ast.Constant): return
            if isinstance(n.value,ast.Call): add(path,"delstmt",ast.Pass(),n,fn)
        if isinstance(n,ast.AugAssign):
            add(path,"delstmt",ast.Pass(),n,fn); m=copy.deepcopy(n); m.op=SWAPBIN.get(type(n.op),ast.Add)(); add(path,"aug",m,n,fn)
        if isinstance(n,(ast.Continue,ast.Break)): add(path,"nojump",ast.Pass(),n,fn)
        if isinstance(n,ast.expr):
            for k,m in variants(n,ctx): add(path,k,m,n,fn)
        for f,v in ast.iter_fields(n):
            if f in ("annotation","returns","type_params","decorator_list","ctx","op","ops","bases"): continue
            c={"test":True} if f=="test" and isinstance(n,(ast.If,ast.While,ast.IfExp)) else {}
            if f=="ifs": c={"test":True}
            if isinstance(v,ast.AST): walk(v,path+[(f,None)],c,fn)
            elif isinstance(v,list):
                for i,x in enumerate(v):
                    if isinstance(x,ast.AST): walk(x,path+[(f,i)],c,fn)
    walk(tree,[],{},"")
    codes=["OUT_OF_RANGE","MISSING_SOURCE"]
    def walk2(n,path,fn):
        if isinstance(n,(ast.JoinedStr,ast.Raise,ast.Assert,ast.Import,ast.ImportFrom)): return
        if isinstance(n,(ast.FunctionDef,ast.ClassDef)): fn=(fn+"." if fn else "")+n.name
        if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id=="WarningCode":
            m=copy.deepcopy(n); m.attr=codes[0] if n.attr!=codes[0] else codes[1]; add(path,"code",m,n,fn)
        if isinstance(n,ast.Call):
            for i,k in enumerate(n.keywords):
                if k.arg is None: continue
                m=copy.deepcopy(n)
                if k.arg in("unit","x_unit","y_unit") and isinstance(k.value,ast.Constant): m.keywords[i].value=ast.Constant("mm" if k.value.value!="mm" else "m"); add(path,"unit",m,n,fn)
                elif k.arg in("warnings","source_keys") and ast.unparse(k.value)!="()": m.keywords[i].value=ast.Tuple([],ast.Load()); add(path,"emptykw",m,n,fn)
                elif k.arg not in("name","message","strict","description","init","frozen","slots","extra","default"): del m.keywords[i]; add(path,"dropkw",m,n,fn); out[-1]["old"]=k.arg+"= in "+out[-1]["old"]
        if isinstance(n,ast.Return) and isinstance(n.value,ast.Tuple) and len(n.value.elts)==2:
            m=copy.deepcopy(n); m.value.elts.reverse(); add(path,"swapret",m,n,fn)
        for f,v in ast.iter_fields(n):
            if f in ("annotation","returns","type_params","decorator_list","bases"): continue
            if isinstance(v,ast.AST): walk2(v,path+[(f,None)],fn)
            elif isinstance(v,list):
                for i,x in enumerate(v):
                    if isinstance(x,ast.AST): walk2(x,path+[(f,i)],fn)
    walk2(tree,[],"")
    import difflib
    def names(f):
        a=f.args; r={x.arg for x in a.args+a.kwonlyargs+a.posonlyargs}
        for x in ast.walk(f):
            if isinstance(x,ast.Name) and isinstance(x.ctx,ast.Store): r.add(x.id)
        return r-{"self","cls","_","warnings"}
    def walk3(n,path,fn,loc,inn):
        if isinstance(n,(ast.JoinedStr,ast.Raise,ast.Assert,ast.Import,ast.ImportFrom)): return
        if isinstance(n,(ast.FunctionDef,ast.ClassDef)):
            fn=(fn+"." if fn else "")+n.name
            if isinstance(n,ast.FunctionDef): loc=loc|names(n); inn=True
        if inn and isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id in loc and len(loc)>1:
            c=sorted(loc-{n.id}); suf=[x for x in c if "_" in n.id and x.endswith(n.id[n.id.rindex("_"):])]
            b=max(suf or c,key=lambda x:(difflib.SequenceMatcher(None,x,n.id).ratio(),x)); add(path,"var",ast.Name(b,ast.Load()),n,fn)
        for f,v in ast.iter_fields(n):
            if f in ("annotation","returns","type_params","decorator_list","bases"): continue
            if isinstance(v,ast.AST): walk3(v,path+[(f,None)],fn,loc,inn)
            elif isinstance(v,list):
                for i,x in enumerate(v):
                    if isinstance(x,ast.AST): walk3(x,path+[(f,i)],fn,loc,inn)
    walk3(tree,[],"",set(),False); return tree,out
def build(tree,m):
    t=copy.deepcopy(tree); n=t
    for f,i in m["path"][:-1]: n=getattr(n,f) if i is None else getattr(n,f)[i]
    f,i=m["path"][-1]; old=getattr(n,f) if i is None else getattr(n,f)[i]
    new=copy.deepcopy(m["node"]); ast.copy_location(new,old); ast.fix_missing_locations(new)
    if i is None: setattr(n,f,new)
    else: getattr(n,f)[i]=new
    return t
class Hook(importlib.abc.MetaPathFinder,importlib.abc.InspectLoader):
    def __init__(s,mod,code): s.name="mrfoundry."+mod; s.file=src(mod); s.code=code
    def find_spec(s,name,path=None,target=None):
        if name==s.name:
            sp=importlib.util.spec_from_file_location(name,s.file,loader=s); return sp
    def get_filename(s,n): return s.file
    def get_source(s,n): return open(s.file).read()
    def get_code(s,n): return s.code
    def exec_module(s,m): s.used=True; exec(s.code,m.__dict__)
def preload():
    import pytest,hypothesis,numpy,scipy.ndimage,scipy.spatial,scipy.sparse.csgraph,scipy.optimize,scipy.interpolate,scipy.special,_pytest.assertion.rewrite  # noqa
    for x in ("edt","h5py","hypothesis.extra.numpy","jsonschema","trimesh","scipy.sparse.linalg","scipy.integrate","scipy.stats","hypothesis.strategies","numpy.testing"):
        try: importlib.import_module(x)
        except Exception: pass
def quiet(path):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC); os.dup2(fd,1); os.dup2(fd,2)
class Rec:
    def __init__(s,files): s.files=files; s.cov={}; s.imp={f:set() for f in files}; s.cur=None; s.dur={}; s.fail=[]
    def start(s):
        M=sys.monitoring; M.use_tool_id(3,"mut"); 
        def line(code,ln):
            if code.co_filename in s.files:
                (s.cov[s.cur][code.co_filename] if s.cur else s.imp[code.co_filename]).add(ln)
            return M.DISABLE
        M.register_callback(3,M.events.LINE,line); M.set_events(3,M.events.LINE)
    import pytest as _p
    @_p.hookimpl(wrapper=True)
    def pytest_runtest_protocol(s,item,nextitem):
        s.cur=item.nodeid; s.cov[s.cur]={f:set() for f in s.files}; sys.monitoring.restart_events(); t=time.time()
        try: return (yield)
        finally: s.dur[s.cur]=time.time()-t; s.cur=None
    def pytest_runtest_logreport(s,report):
        if report.failed: s.fail.append(report.nodeid)
def domap(mods):
    import pytest
    byp={}
    for m in mods: byp.setdefault(m.split(".")[0],[]).append(m)
    pids=[]
    for p,ms in byp.items():
        pid=os.fork()
        if pid==0:
            quiet(f"{OUT}/map_{p}.log"); r=Rec({src(m) for m in ms}); r.start(); t=time.time()
            rc=pytest.main(BASE+[f"packages/mrf-{p}/tests"],plugins=[r])
            for m in ms:
                f=src(m); json.dump(dict(cov={k:sorted(v[f]) for k,v in r.cov.items() if v[f]},imp=sorted(r.imp[f]),dur=r.dur,fail=r.fail,secs=time.time()-t),open(f"{OUT}/{m}.map.json","w"))
            os._exit(int(rc))
        pids.append((pid,p))
    for pid,p in pids: print(p,"rc",os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),open(f"{OUT}/map_{p}.log").read()[-300:],flush=True)
def child(mod,tree,m,tests,log,limit):
    os.setsid(); quiet(log); resource.setrlimit(resource.RLIMIT_AS,(8<<30,8<<30))
    try: code=compile(build(tree,m),src(mod),"exec")
    except Exception as e: print(e); os._exit(99)
    h=Hook(mod,code); sys.meta_path.insert(0,h)
    import pytest
    signal.alarm(limit)
    class Keep:  # run in the given order (shortest first)
        def pytest_collection_modifyitems(s,items):
            o={t:i for i,t in enumerate(tests)}; items.sort(key=lambda i:o.get(i.nodeid,1e9))
    own="test_"+mod.split(".")[1]; A=[t for t in tests if own in t]; B=[t for t in tests if own not in t]
    rc=0
    for part in (A,B):
        if not part or rc not in (0,5): continue
        files=[]; [files.append(t.split("::")[0]) for t in part if t.split("::")[0] not in files]
        sel=set(part)
        class Sel:
            def pytest_collection_modifyitems(s,config,items): items[:]=[i for i in items if i.nodeid in sel]
        rc=pytest.main(BASE+["-x","--tb=line","-p","no:randomly"]+[f"{ROOT}/{f}" for f in files],plugins=[Sel(),Keep()])
    if rc==0 and not getattr(h,"used",False): rc=98
    sys.stdout.flush(); os._exit(int(rc))
def dorun(mods,j,lines=None,ids=None):
    preload(); jobs=[]; res={m:[] for m in mods}
    for mod in mods:
        mp=json.load(open(f"{OUT}/{mod}.map.json")); bad=set(mp["fail"]); tree,muts=gen(mod); dur=mp["dur"]
        cov={t:set(l) for t,l in mp["cov"].items() if t not in bad}; imp=set(mp["imp"])
        for m in muts:
            if lines and not lines[0]<=m["line"]<=lines[1]: continue
            if KINDS and m["kind"] not in KINDS: continue
            if m["kind"]=="var" and not (KINDS and "var" in KINDS) and ids is None: continue
            if ids is not None and m["id"] not in ids: continue
            rng=set(range(m["line"],m["end"]+1)) if m["kind"] not in("noraise",) else {m["line"]}
            ts=[t for t,l in cov.items() if l&rng]
            if not ts and rng&imp: ts=list(cov)
            own="test_"+mod.split(".")[1]; ts.sort(key=lambda t:dur[t]+(0 if own in t else 0.5)); m["capped"]=0
            if CAP and sum(dur[t] for t in ts)>CAP:
                acc=0; k=[]
                for t in ts:
                    acc+=dur[t]
                    if acc>CAP: break
                    k.append(t)
                m["capped"]=len(ts)-len(k); ts=k or ts[:1]
            jobs.append((mod,tree,m,ts,sum(dur[t] for t in ts)))
    if RESUME:
        import hashlib
        for mod in mods:
            h=hashlib.sha1(open(src(mod),"rb").read()).hexdigest(); hf=f"{OUT}/{mod}.src"; rf=f"{OUT}/{mod}.res.jsonl"
            if os.path.exists(hf) and open(hf).read()==h and os.path.exists(rf): dn={json.loads(l)["id"] for l in open(rf)}
            else: dn=set(); open(rf,"w").close(); open(hf,"w").write(h)
            jobs=[x for x in jobs if x[0]!=mod or x[2]["id"] not in dn]
    print(len(jobs),"mutants",flush=True); run={}; t0=time.time(); n=0; it=iter(jobs)
    def done(mod,m,st,nt): 
        r={k:v for k,v in m.items() if k not in("node","path")}; r.update(status=st,ntests=nt); res[mod].append(r)
        with open(f"{OUT}/{mod}.res.jsonl","a") as f: f.write(json.dumps(r)+"\n")
    for mod in mods: 
        if ids is None and lines is None and not KINDS and not RESUME: open(f"{OUT}/{mod}.res.jsonl","w").close()
    exhausted=False
    while run or not exhausted:
        try: jj=min(j,int(open(os.path.dirname(os.path.abspath(__file__))+'/jobs').read()))
        except Exception: jj=j
        while len(run)<max(jj,1) and not exhausted:
            try: mod,tree,m,ts,d=next(it)
            except StopIteration: exhausted=True; break
            if not ts: done(mod,m,"uncovered",0); continue
            log=f"{OUT}/log_{os.getpid()}_{len(jobs)}_{mod}_{m['id']}.txt"; lim=int(20+5*d); pid=os.fork()
            if pid==0:
                try: child(mod,tree,m,ts,log,lim)
                except BaseException as e: print(repr(e)); os._exit(97)
            run[pid]=(mod,m,ts,log)
        if not run: continue
        pid,st=os.waitpid(-1,0)
        if pid not in run: continue
        mod,m,ts,log=run.pop(pid); rc=os.waitstatus_to_exitcode(st)
        s={0:"SURVIVED",1:"killed",2:"killed",-14:"timeout",99:"invalid",98:"unused"}.get(rc,f"killed" if rc in(3,4,-6,-9,-11) else f"rc{rc}")
        try: os.killpg(pid,9)
        except Exception: pass
        if s!="killed" and s!="SURVIVED": pass
        os.unlink(log) if rc in(0,1,2) else None
        done(mod,m,s,len(ts)); n+=1
        if n%200==0: print(n,f"{time.time()-t0:.0f}s",flush=True)
    for mod in mods:
        c={}
        for r in res[mod]: c[r["status"]]=c.get(r["status"],0)+1
        print(mod,c,f"{time.time()-t0:.0f}s",flush=True)
if __name__=="__main__":
    a=sys.argv[2:]; j=4; lines=ids=None
    if "-j" in a: i=a.index("-j"); j=int(a[i+1]); del a[i:i+2]
    if "--lines" in a: i=a.index("--lines"); lines=[int(x) for x in a[i+1].split("-")]; del a[i:i+2]
    if "--ids" in a: i=a.index("--ids"); ids={int(x) for x in a[i+1].split(",")}; del a[i:i+2]
    KINDS=None; CAP=None; RESUME='--resume' in a
    if RESUME: a.remove('--resume')
    if '--cap' in a: i=a.index('--cap'); CAP=float(a[i+1]); del a[i:i+2]
    if "--kinds" in a: i=a.index("--kinds"); KINDS=a[i+1].split(","); del a[i:i+2]
    if sys.argv[1]=="map": preload(); domap(a)
    elif sys.argv[1]=="run": dorun(a,j,lines,ids)
    elif sys.argv[1]=="list":
        for mod in a: print(mod,len(gen(mod)[1]))
