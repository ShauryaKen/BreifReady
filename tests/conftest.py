import os
import sys

HERE = os.path.dirname(__file__)
for p in (HERE, os.path.join(HERE, "..")):
    p = os.path.abspath(p)
    if p not in sys.path:
        sys.path.insert(0, p)
