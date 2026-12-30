Scripts behind the measurements for issue #3143. Replace `PINS_DIR` (this folder) and `WORKTREES`.

- `shapes.py`, `rot.py`: write 240 ordinary shapes (letters, pips, pads, bosses, low pins), straight and turned.
- `real.py PKL OUT PART/PARTS CELLS`: automatic grid with the code of the worktree it runs in; `cmp.py` compares two outputs.
- `m18.py`: random blocks with two voids. `t18.py`: running time and memory (`prof.py` writes its plate with 70 bores).
- `dfuzz.py`, `dfuzzb.py`, `par.py`, `cmp2.py`: hot spot convergence on 620 random castings with a low pin.
- `first87.py`, `repro.py`, `gen.py`: single cases. All shapes are made up.
