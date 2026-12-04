"""Revenue by segment and category (needs matplotlib)."""


def run(mix):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    table = mix.pivot_table(index="SEGMENT", columns="CATEGORY", values="REVENUE", fill_value=0)
    fig, ax = plt.subplots(figsize=(6, 3))
    table.plot.barh(stacked=True, ax=ax)
    ax.set_xlabel("revenue")
    ax.legend(frameon=False, fontsize=8)
    plt.close(fig)
    return {"figure": fig}
