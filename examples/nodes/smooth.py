"""Moving-average smoothing. Drop it on the grid twice to compare window sizes."""


def run(values, window: int = 10):
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1): i + 1]
        out.append(sum(chunk) / len(chunk))
    return {"smoothed": out}
