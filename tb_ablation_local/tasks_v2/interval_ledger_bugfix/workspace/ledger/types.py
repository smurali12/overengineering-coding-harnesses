from dataclasses import dataclass

@dataclass(frozen=True)
class Interval:
    start: int
    end: int

@dataclass(frozen=True)
class UsageEvent:
    account_id: str
    start: int
    end: int

@dataclass(frozen=True)
class Refund:
    account_id: str
    day: int  # UTC day index: timestamp // 86400
    seconds: int
