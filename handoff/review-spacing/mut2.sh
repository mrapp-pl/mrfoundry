R=SCRATCH/revw; W=WORKTREES/wedge
python3 - <<'P'
R='SCRATCH/revw/mut/packages/mrf-mesh/src/mrfoundry/mesh/'
s=open(R+'generate.py').read(); a='if not fill.gaps_resolved and resolved and sections_known and enough:'; assert a in s
s=s.replace(a,'if not fill.gaps_resolved and not lost:'); b='spacing = max(layout.spacing_m) / UNRESOLVED_REFINEMENT_RATIO'; assert b in s; open(R+'generate.py','w').write(s.replace(b,'spacing = max(layout.spacing_m) / 1.5'))
s=open(R+'fill_check.py').read(); a='if np.count_nonzero(~narrow) > allowed:'; assert a in s; s=s.replace(a,'if np.count_nonzero(~narrow) > 0:'); a='= opposite & (distance_m'; assert a in s; open(R+'fill_check.py','w').write(s.replace(a,'= (distance_m'))
P
cd $R/mut; PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$R/mut/packages/mrf-mesh/src:$R/mut/packages/mrf-geometry/src timeout 1500 $W/.venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib packages/mrf-mesh/tests -m "not slow" 2>&1 | tail -15
