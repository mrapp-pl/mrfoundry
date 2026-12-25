import subprocess,time
R="WORKTREES/cutface/packages/"
G=R+"mrf-mesh/src/mrfoundry/mesh/shell_gaps.py";C=R+"mrf-analysis/src/mrfoundry/analysis/closed_gaps.py";W=R+"mrf-workflow/src/mrfoundry/workflow/distance_analysis.py";F=R+"mrf-app/src/mrfoundry/app/field_panel.py";L=R+"mrf-app/src/mrfoundry/app/cli_analysis.py"
M=[("no pair join (only closed points)",G,"joined = np.isin(pair, pair[np.concatenate(closed)])","joined = np.concatenate(closed)"),
("all facing count",G,"joined = np.isin(pair, pair[np.concatenate(closed)])","joined = np.ones(len(pair), dtype=bool)"),
("width = diagonal",G,"        edge_m,\n        edge_m,\n","        edge_m * 3**0.5,\n        edge_m,\n"),
("max edge",G,"edge_m = min(grid.spacing_m)","edge_m = max(grid.spacing_m)"),
("pair unordered",G,"np.minimum(own, other) * len(structure.shells) + np.maximum(own, other)","own * len(structure.shells) + other"),
("closed anywhere joins all pairs",G,"joined = np.isin(pair, pair[np.concatenate(closed)])","joined = np.full(len(pair), np.concatenate(closed).any())"),
("centroid gets area",G,"np.concatenate([np.zeros(len(rows)), np.full(count, area_m2 / count)])","np.concatenate([np.full(len(rows), area_m2 / count), np.full(count, area_m2 / count)])"),
("limit x2",C,"if share <= UNRESOLVED_SURFACE_TOLERANCE:","if share <= 2 * UNRESOLVED_SURFACE_TOLERANCE:"),
("half gap",C,"remaining_m2 = modulus.cooling_area_m2 - gap_area_m2","remaining_m2 = modulus.cooling_area_m2 - 0.5 * gap_area_m2"),
("condition dropped to SURFACE",W,"if analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER:\n        gap_area","if True:\n        gap_area"),
("panel swap share",F,"100.0 * (1.0 - given_m / warning.value)","100.0 * (warning.value / given_m - 1.0)"),
("cli hint old",L,"if it is real, give \"","give \""),
]
T="packages/mrf-mesh/tests/test_closed_gap_area.py packages/mrf-workflow/tests/test_closed_gap_modulus.py packages/mrf-app/tests/test_modulus_display.py packages/mrf-app/tests/test_cli_hot_spots.py packages/mrf-app/tests/test_cli.py packages/mrf-app/tests/test_cli_analysis.py".split()
T=T[:3]+["packages/mrf-app/tests/test_cli_hot_spots.py"]
def go(): 
    r=subprocess.run([".venv/bin/pytest","-q","-p","no:cacheprovider",*T,"--deselect","packages/mrf-app/tests/test_modulus_display.py::test_the_field_panel_names_no_volume_method_without_a_voxel"],cwd="WORKTREES/cutface",capture_output=True,text=True); return [l for l in r.stdout.split("\n") if l.startswith("FAILED") or " passed" in l]
print("clean",go(),flush=True)
for n,f,a,b in M[1:]:
    s=open(f).read()
    if s.count(a)!=1: print(n,"PATTERN",s.count(a)); continue
    open(f,"w").write(s.replace(a,b))
    try: o=go()
    finally: open(f,"w").write(s)
    print(n,"->","CAUGHT" if len(o)>1 else "SURVIVED",len(o)-1,o[0][-90:],flush=True)
