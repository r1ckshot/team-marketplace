files: src/MODULE.py
context: tests/test_MODULE.py
verify: python -m unittest tests.test_MODULE.CLASS.test_NAME
suite: python -m unittest discover
kind: bug-test
tier: A
---
The test tests/test_MODULE.py::CLASS.test_NAME fails. Fix the bug in src/MODULE.py so it passes.
Change only src/MODULE.py; do not edit the test. Keep the function signatures. The docstring of the function
is the contract: if the code and the docstring disagree, the docstring wins.
