<!-- analysis-graph:start demo.graph.json (generated from the graph file; edits inside are overwritten) -->
### [demo.graph.json](demo.graph.json)

```mermaid
flowchart LR
  s_generate["generate<br/>generate.py"]
  s_smooth_short["smooth_short<br/>smooth.py"]
  s_smooth_long["smooth_long<br/>smooth.py"]
  s_summarize["summarize<br/>summarize.py"]
  s_compare["compare<br/>compare.py"]
  s_plot["plot<br/>plot.py"]
  s_generate -- "values" --> s_smooth_short
  s_generate -- "values" --> s_smooth_long
  s_generate -- "values" --> s_summarize
  s_smooth_short -- "smoothed" --> s_compare
  s_smooth_long -- "smoothed" --> s_compare
  s_generate -- "values" --> s_plot
  s_smooth_short -- "smoothed" --> s_plot
  s_smooth_long -- "smoothed" --> s_plot
```

| Step | Code | Inputs | Outputs | What it does |
| --- | --- | --- | --- | --- |
| **generate** | [generate.py](nodes/generate.py) |  | `values` | Simulate a noisy random-walk signal. |
| **smooth_short** | [smooth.py](nodes/smooth.py) | `values` ← generate<br>`window = 5` | `smoothed` | Moving-average smoothing. Drop it on the grid twice to compare window sizes. |
| **smooth_long** | [smooth.py](nodes/smooth.py) | `values` ← generate<br>`window = 30` | `smoothed` | Moving-average smoothing. Drop it on the grid twice to compare window sizes. |
| **summarize** | [summarize.py](nodes/summarize.py) | `values` ← generate | `stats` | Basic descriptive statistics. |
| **compare** | [compare.py](nodes/compare.py) | `a` ← smooth_short.smoothed<br>`b` ← smooth_long.smoothed | `mean_abs_diff` | How far apart are two series on average? |
| **plot** | [plot.py](nodes/plot.py) | `raw` ← generate.values<br>`short` ← smooth_short.smoothed<br>`long` ← smooth_long.smoothed | `figure` | Plot the raw signal against its smoothed versions (needs matplotlib). |

#### Results

Saved in [demo.results/](demo.results/). Plots are shown; data files are linked, never copied in.

**generate** · ran 2026-12-08 02:13 · 0.0 s

- `values`: [values.json](demo.results/generate/values.json) · list, 200 items

**smooth_short** · ran 2026-12-08 02:13 · 0.0 s

- `smoothed`: [smoothed.json](demo.results/smooth_short/smoothed.json) · list, 200 items

**smooth_long** · ran 2026-12-08 02:13 · 0.0 s

- `smoothed`: [smoothed.json](demo.results/smooth_long/smoothed.json) · list, 200 items

**summarize** · ran 2026-12-08 02:13 · 0.7 s · [printed output](demo.results/summarize/stdout.txt)

- `stats`: [stats.json](demo.results/summarize/stats.json) · dict, 5 items

**compare** · ran 2026-12-08 02:13 · 0.7 s

- `mean_abs_diff`: [mean_abs_diff.json](demo.results/compare/mean_abs_diff.json) · 0.841909

**plot** · ran 2026-12-08 02:13 · 0.6 s

![plot: figure](demo.results/plot/figure.png)
<!-- analysis-graph:end demo.graph.json -->
