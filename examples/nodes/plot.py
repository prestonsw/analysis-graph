"""Plot the raw signal against its smoothed versions (needs matplotlib)."""


def run(raw, short, long):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6, 3))
    ax.plot(raw, color="#bbb", lw=1, label="raw")
    ax.plot(short, lw=1.5, label="short window")
    ax.plot(long, lw=2, label="long window")
    ax.legend(frameon=False)
    ax.grid(alpha=0.3)
    plt.close(fig)
    return {"figure": fig}
