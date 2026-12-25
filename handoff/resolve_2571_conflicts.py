import re
H=re.compile(r"<<<<<<< [^\n]*\n(.*?)=======\n(.*?)>>>>>>> [^\n]*\n",re.S)
p="docs/user/troubleshooting.md"; s=open(p).read(); m=H.search(s); new=m[2]; s=s[:m.start()]+m[1]+s[m.end():]
i=s.index('- "The voxel volume was not checked against'); j=s.index("\n- ",i)+1; s=s[:i]+new+s[j:]; assert s.count("The voxel volume was not checked against the model: the triangles")==1; open(p,"w").write(s)
p="packages/mrf-geometry/tests/test_shells.py"; s=open(p).read(); s=H.sub(lambda m:m[1]+"\n\n"+m[2],s); open(p,"w").write(s)
p="packages/mrf-mesh/src/mrfoundry/mesh/generate.py"; s=open(p).read(); s=H.sub("from mrfoundry.geometry.shells import (\n    MaterialBoundary,\n    ParitySurface,\n    ShellStructure,\n    find_shells,\n)\n",s,count=1); assert "<<<<" not in s; open(p,"w").write(s)
