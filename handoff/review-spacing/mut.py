import subprocess,os,shutil
R='SCRATCH/revw'; W='WORKTREES/wedge'
FC='mrf-mesh/src/mrfoundry/mesh/fill_check.py'; G='mrf-mesh/src/mrfoundry/mesh/generate.py'; S='mrf-geometry/src/mrfoundry/geometry/shells.py'
M=[('none',FC,'',''),
('no width test',FC,'    if np.count_nonzero(~narrow) > allowed:\n        return True\n',''),
('no layout test',FC,'    return any(_opens_gaps(triangles_m, points, sides, layout, allowed) for layout in finer)','    return False'),
('no sample shift',FC,' + _sample_shift_m(triangles_m, spacing)\n    voxel','\n    voxel'),
('ball twice as wide',FC,'radius_m = 0.5 * width_m','radius_m = width_m'),
('no opposite test',FC,'narrow: NDArray[np.bool_] = opposite & (','narrow: NDArray[np.bool_] = ('),
('width counts boundary >0',FC,'if np.count_nonzero(~narrow) > allowed:','if np.count_nonzero(~narrow) > 0:'),
('parity outward flipped',S,'np.where(front, -1.0, 1.0)','np.where(front, 1.0, -1.0)'),
('stop without enough',G,' and sections_known and enough:',' and sections_known:'),
('stop without sections_known',G,'resolved and sections_known and enough:','resolved and enough:'),
('stop although sections unresolved',G,'if not fill.gaps_resolved and resolved and','if not fill.gaps_resolved and not lost and'),
('sequence one step only',G,'search_for_gaps(if_lost, MAX_ESTIMATE_PASSES - index - 1)','search_for_gaps(if_lost, 1)'),
('sequence off by a factor',G,'spacing = max(layout.spacing_m) / UNRESOLVED_REFINEMENT_RATIO','spacing = max(layout.spacing_m) / 1.5'),
('normal next spacing when closed',G,'if lost or not fill.gaps_resolved:','if lost:'),
('finest edge x2',G,'return min(layout.spacing_m)\n\n    def search','return 2*min(layout.spacing_m)\n\n    def search'),
('warning not suppressed',G,'if not refinement.stable and not refinement.stopped_at_gaps:','if not refinement.stable:'),
]
pp=':'.join(f'{R}/mut/packages/{p}/src' for p in('mrf-mesh','mrf-geometry'))
for n,f,a,b in M:
    src=open(f'{W}/packages/{f}').read(); assert n=='none' or src.count(a)==1,(n,src.count(a))
    open(f'{R}/mut/packages/{f}','w').write(src.replace(a,b) if a else src)
    r=subprocess.run([f'{W}/.venv/bin/python','-m','pytest','-q','-x','-p','no:cacheprovider','--import-mode=importlib',f'{R}/mut/packages/mrf-mesh/tests/test_unresolvable_gaps.py',f'{R}/mut/packages/mrf-mesh/tests/test_unknown_orientation.py',f'{R}/mut/packages/mrf-geometry/tests/test_shells.py','-m','not slow'],env={**os.environ,'PYTHONPATH':pp,'PYTHONDONTWRITEBYTECODE':'1'},capture_output=True,text=True,cwd=f'{R}/mut')
    open(f'{R}/mut/packages/{f}','w').write(src)
    L=[l for l in r.stdout.splitlines() if l.startswith('FAILED')]; print(n,'=>','CAUGHT' if r.returncode else 'SURVIVED',L[:1],r.stdout.splitlines()[-1] if r.stdout else r.stderr[-300:],flush=True)
