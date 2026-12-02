"""The twin: the allocator written again in Python, behind the same lines as the C core (PLAN D25).

It is the test oracle for the C code and the fallback when a PC has no C compiler.
Run: python -m allocator.twin --stdio   or   python -m allocator.twin --port N
Its tests: python -m pytest tests/test_twin.py tests/test_parity.py
"""
