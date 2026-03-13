from dataclasses import dataclass
from typing import List


@dataclass
class Sheet:
    name: str
    rows: List[List[str]]