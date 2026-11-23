"""Simulate a noisy random-walk signal."""
import random


def run(n: int = 200, seed: int = 7, noise: float = 1.0):
    rng = random.Random(seed)
    level, values = 0.0, []
    for _ in range(n):
        level += rng.gauss(0, 0.3)
        values.append(level + rng.gauss(0, noise))
    return {"values": values}
