"""Range validation and approval scoping, independent of Telegram."""
import re
from dataclasses import dataclass
from time import monotonic
MAX_WIDTH = 1000
MAX_END = 10000
DEFAULT = (1, 100)

def parse_range(value):
    value = value.strip()
    if not value:
        return DEFAULT
    m = re.fullmatch(r'(\d{1,5})(?:\s*[-–]\s*(\d{1,5}))?', value)
    if not m:
        raise ValueError('Use /scan 100 or /scan 501-1000')
    a,b = (int(m[1]), int(m[2])) if m[2] else (1,int(m[1]))
    if not 1 <= a <= b <= MAX_END or b-a+1 > MAX_WIDTH:
        raise ValueError(f'Range: 1–{MAX_END}; max {MAX_WIDTH} per scan')
    return a,b

@dataclass
class Approval:
    owner: int
    channel: int
    code: str
    expires: float
    candidates: list
    bounds: tuple

    def valid(self, owner, channel, code=None, now=None):
        return (self.owner == owner and self.channel == channel and
                (code is None or self.code == code) and
                (monotonic() if now is None else now) < self.expires)
