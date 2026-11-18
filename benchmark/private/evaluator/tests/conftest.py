import sys
from pathlib import Path

EVALUATOR = Path(__file__).resolve().parents[1]
PRIVATE = EVALUATOR.parent
sys.path.insert(0, str(EVALUATOR))
sys.path.insert(0, str(PRIVATE))
