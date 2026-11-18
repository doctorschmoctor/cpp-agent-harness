"""Run order from a recorded seed.

Repeat r is completed for every task before repeat r+1 starts, so a stopped batch still has
whole repeats. Within a repeat, the task order is shuffled, and each task is one block whose
conditions run in parallel (decision log 2026-11-18). A slot's `position` is its launch order
within the block: one random base permutation rotated by the block number (a cyclic Latin
square), which only orders the thread starts. Scoring order within a block is shuffled
separately by the runner from the batch seed.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Slot:
    index: int
    task: str
    condition: str
    repeat: int
    block: int
    position: int

    @property
    def slot_id(self) -> str:
        return f"{self.task}-{self.condition}-r{self.repeat}"

    def to_dict(self) -> dict:
        return {**asdict(self), "slot_id": self.slot_id}


def build(tasks: list[str], conditions: list[str], repeats: int, seed: int) -> list[Slot]:
    rng = random.Random(seed)
    slots: list[Slot] = []
    block = 0
    base = list(conditions)
    rng.shuffle(base)
    for rep in range(1, repeats + 1):
        order = list(tasks)
        rng.shuffle(order)
        for task in order:
            k = block % len(base)
            conds = base[k:] + base[:k]
            for pos, cond in enumerate(conds):
                slots.append(Slot(len(slots), task, cond, rep, block, pos))
            block += 1
    return slots


def position_balance(slots: list[Slot]) -> dict:
    """Counts of each condition at each within-block position (for the manifest)."""
    out: dict[str, list[int]] = {}
    width = max(s.position for s in slots) + 1 if slots else 0
    for s in slots:
        out.setdefault(s.condition, [0] * width)[s.position] += 1
    return out


def blocks(slots: list[Slot]) -> list[list[Slot]]:
    """Slots grouped by block, in schedule order."""
    out: dict[int, list[Slot]] = {}
    for s in slots:
        out.setdefault(s.block, []).append(s)
    return [out[b] for b in sorted(out)]
