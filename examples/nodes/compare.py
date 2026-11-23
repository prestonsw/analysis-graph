"""How far apart are two series on average?"""


def run(a, b):
    diffs = [abs(x - y) for x, y in zip(a, b)]
    return {"mean_abs_diff": sum(diffs) / len(diffs)}
