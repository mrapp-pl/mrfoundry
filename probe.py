import sys, gc
from mrfoundry.native import _native as n
def raises(exc, f, *a):
    try: f(*a)
    except exc as e: return str(e)
    raise SystemExit(f"no {exc}")
for i in range(20000):
    assert raises(RuntimeError, n.raise_runtime, "x" * 500) == "x" * 500
    assert raises(ValueError, n.raise_value, "v") == "v"
    raises(MemoryError, n.raise_alloc)
    raises(ZeroDivisionError, n.call_through, lambda: 1 / 0)
    assert "ZeroDivisionError" in n.call(lambda: 1 / 0)
    assert n.twice(["a" * 100, "b"]) == ["a" * 100, "b"] * 2
for i in range(200):
    assert n.make(1_000_000).size() == 1_000_000
assert n.threads(16) == 16
gc.collect()
print("probe OK", n.__file__, sys.platform)
