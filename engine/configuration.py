"""Read a private runtime configuration or the credential-free example."""
from pathlib import Path
import json

def config_path(root):
    root = Path(root)
    configured = root / 'config.json'
    return configured if configured.is_file() else root / 'config.example.json'

def load(root):
    with config_path(root).open(encoding='utf-8') as stream:
        return json.load(stream)
