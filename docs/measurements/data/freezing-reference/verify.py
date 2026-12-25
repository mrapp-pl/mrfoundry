import sympy as sp, mpmath as mp
mp.mp.dps=40
# (a) symbolic: T(eta) of (4) with free C, K satisfies (1)
x,t,s,F0,T0=sp.symbols('x t s F0 T0',positive=True); C=sp.Function('C'); K=sp.Function('K')
e=sp.Symbol('e',positive=True); P=sp.Integral(s*C(s)/(2*K(s)),(s,0,e)); F=F0*sp.exp(-P); dT=F/K(e)
eta=x/sp.sqrt(t)
Tt=dT.subs(e,eta)*sp.diff(eta,t); flux=F.subs(e,eta)*sp.diff(eta,x)   # k dT/dx
print('symbolic residual', sp.simplify((C(eta)*Tt-sp.diff(flux,x)).doit()))
# (b) numeric, 40 digits: metal against sand, piecewise and smooth
def case(name,C,K,brk,Tp=1000,Tm=300,ks=2,cs=1e5):
    brk=[mp.mpf(b) for b in brk]
    def pts(z): return [0]+[b for b in brk if 0<b<z]+[z]
    P=lambda z: mp.quad(lambda q:q*C(q)/(2*K(q)),pts(z)) if z else mp.mpf(0)
    far=60*mp.sqrt(mp.mpf(1)*max(K(q)/C(q) for q in [mp.mpf(0),*brk]))/6
    J=lambda z: mp.quad(lambda q:mp.e**-P(q)/K(q),pts(z)) if z else mp.mpf(0)
    Jm=J(far); Js=mp.sqrt(mp.pi/(mp.mpf(ks)*cs)); Tc=(Tp*Js+Tm*Jm)/(Js+Jm); F0=(Tp-Tc)/Jm
    dT=lambda z:F0*mp.e**-P(z)/K(z); H=lambda z: mp.quad(lambda q:C(q)*dT(q),pts(z))
    # integral balance of a slice (0,X) between two times, done without (2)
    X=mp.mpf('0.03'); 
    stored=lambda tt: mp.sqrt(tt)*mp.quad(lambda q:H(q),pts(X/mp.sqrt(tt)))
    t1,t2=mp.mpf(100),mp.mpf(200)
    inflow=mp.quad(lambda tt:(F0*mp.e**-P(X/mp.sqrt(tt))-F0)/mp.sqrt(tt),[t1]+sorted(tb for b in brk if t1<(tb:=(X/b)**2)<t2)+[t2])
    d=stored(t2)-stored(t1)
    es,el=brk[0],brk[-1]; Ts,Tl=Tc+F0*J(es),Tc+F0*J(el)
    print(name,'Tc',mp.nstr(Tc,8),'Ts',mp.nstr(Ts,8),'Tl',mp.nstr(Tl,8),'slice balance rel. error',mp.nstr((d-inflow)/inflow,3))
c,k=mp.mpf(1e5),mp.mpf(30)
mp.mp.dps=20
case('piecewise',lambda q:c+(10*c if mp.mpf('.01')<=q<mp.mpf('.015') else 0),lambda q:k,['.01','.015'])
def bump(q):
    z=(q-mp.mpf('.0125'))/mp.mpf('.0025'); return (1-z*z)**4 if abs(z)<1 else mp.mpf(0)
case('smooth',lambda q:c+20*c*bump(q),lambda q:k*(1+mp.mpf('.3')*mp.e**(-(q/mp.mpf('.02'))**2)),['.01','.015'])
