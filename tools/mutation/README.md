# Mutation script (work in progress, not for merging)

Throwaway script of the mutation testing described in `docs/notes/mutation_testing.md` on the
branch `claude/a13-mutation-mesh`. It is not formatted, typed or tested. Run it from the root of a
worktree with its own virtual environment:

    python tools/mutation/mut.py map mesh.voxelization
    python tools/mutation/mut.py run mesh.voxelization -j 3 --cap 8 --resume
    python tools/mutation/surv.py mesh.voxelization

`map` records which tests run each line, `run` tries the changes, `surv.py` lists the unnoticed
ones. Changes are held in memory; no source file is written. Results go to the directory `out`
next to the script, or to `MUT_OUT`; do not commit them. `onlyfiles.py` runs chosen changes
against chosen test files again.
