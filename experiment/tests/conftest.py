import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os

# Tests never send owner notifications.
os.environ["CPPH_NTFY"] = "0"
