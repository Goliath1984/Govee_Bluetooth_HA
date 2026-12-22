"""The app's scenes for the H6125."""

import base64
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path


@dataclass(frozen=True)
class Scene:
    name: str
    category: str
    code: int
    kind: int  # upload type; 0 for scenes stored in the controller
    param: bytes


@cache
def load_scenes() -> dict[str, Scene]:
    """Scenes by name. Reads a file, so call it first in the executor."""
    raw = json.loads(Path(__file__).with_name("scenes.json").read_text(encoding="utf-8"))
    return {
        item["name"]: Scene(item["name"], item["category"], item["code"], item["type"], base64.b64decode(item["param"]))
        for item in raw
    }
