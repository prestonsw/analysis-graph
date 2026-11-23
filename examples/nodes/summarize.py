"""Basic descriptive statistics."""
import statistics

OUTPUTS = ["stats"]


def run(values):
    print(f"summarizing {len(values)} points")
    return {
        "stats": {
            "count": len(values),
            "mean": round(statistics.fmean(values), 3),
            "stdev": round(statistics.stdev(values), 3),
            "min": round(min(values), 3),
            "max": round(max(values), 3),
        }
    }
