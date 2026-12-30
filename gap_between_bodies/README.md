# Gaps between separate bodies (#3156)

Invented castings only.

- `study.py OUT PART/OF [GAPS]` runs 8 shapes x gaps x 3 poses. `ten.py` does the same with a threshold of 10 million cells.
- `old.jsonl` is variant C (a88c325c). `new.jsonl` is the rule from 1 million cells (74137e21); e51d0ea5 changes nothing for these castings, whose triangles are consistently oriented, but they were not run again. `ten.jsonl` is e51d0ea5 with 10 million cells.
- `sum.py` compares `old` and `new` (rename the files without `.jsonl`). `gb` is the peak of the whole process so far, not of one casting. The gap of 0 of the shape `pad1` fails: that mesh is not closed.
- `hide.py -1` builds castings whose joint hides a thin wall. `f1.py` has triangles that are not consistently oriented.
- `fuzz.py` and `lib.py` are the random models of the reviewer.
