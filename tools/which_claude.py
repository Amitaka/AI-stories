"""Print the claude.exe the player's chat box uses (same lookup as app/server/chat.py)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app' / 'server'))

from chat import find_claude  # noqa: E402

config = ROOT / 'app' / 'config.json'
cfg = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {}
print(find_claude(cfg.get('claude_path')) or '')
