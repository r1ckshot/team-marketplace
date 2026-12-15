files: src/NEW.py
context: tests/test_NEW.py
verify: python -m unittest tests.test_NEW
suite: python -m unittest discover
kind: new-file
tier: A
---
Create src/NEW.py so that the committed tests in tests/test_NEW.py pass (the test file is the spec: read it first).
Standard library only. Exact signatures:

    def NAME(arg: type) -> type: ...

State the exact output format, one example input and its exact output, and what to do on bad input.
Change only src/NEW.py.
