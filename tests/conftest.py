import sys
from pathlib import Path

# make tests/fake_llm.py and sibling helpers importable
sys.path.insert(0, str(Path(__file__).parent))
