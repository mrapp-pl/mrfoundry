#!/bin/bash
# run.sh old|new script args
W=WORKTREES/wedge; R=SCRATCH/revw
if [ $1 = old ]; then B=$R/old; elif [ $1 = var ]; then B=$R/var; else B=$W; fi
P=$R; for p in $W/packages/mrf-none/src $B/packages/*/src; do P=$P:$p; done
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH=$P exec $W/.venv/bin/python "${@:2}"
