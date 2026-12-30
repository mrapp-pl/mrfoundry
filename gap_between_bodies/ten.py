import sys,mrfoundry.mesh.generate as G
G.BODY_GAP_SEARCH_CELLS=10_000_000
exec(open('study.py').read())
