files: tests/test_MODULE.py
context: src/MODULE.py
verify: python -m unittest tests.test_MODULE
suite: python -m unittest discover
kind: tests
mutants: src/MODULE.py :: return a + b :: return a - b ;; src/MODULE.py :: if x < 0 :: if x <= 0
tier: A
---
Write unit tests for src/MODULE.py in tests/test_MODULE.py (unittest, no network, no new dependencies).
Cover: every public function, one normal case, one edge case (empty, zero, boundary), one error case.
Do not change src/MODULE.py. Every test must assert a concrete value, not just that the call works.

(Replace MODULE, and give 3-5 mutants: exact text that exists once in the source, plus a wrong version of it.
Relay plants each one and rejects the job if the new tests still pass.)
