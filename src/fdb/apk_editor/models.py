from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class APKMetadata:
    app_name: str = ""
    package_name: str = ""
    version_name: str = ""
    version_code: str = ""
    apk_path: str = ""


@dataclass
class URLOccurrence:
    current_url: str
    replace_url: str = ""
    # Map of file path to count of occurrences in that file
    files: Dict[str, int] = field(default_factory=dict)
