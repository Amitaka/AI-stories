"""Writing a file so a crash or a failed write leaves the previous one in place."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=path.stem + '-', suffix='.tmp', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(text.encode('utf-8'))
            file.close()
            temporary.replace(path)
        finally:
            file.close()
            temporary.unlink(missing_ok=True)


def atomic_json(path: Path, data, indent: int | None = None) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=indent))
