import os
import sys

_ROOT = os.path.dirname(__file__)
for _p in (os.path.join(_ROOT, "src"), _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
