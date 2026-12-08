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

Plots and tables from [demo.results/](demo.results/): plots are shown, tables are linked as CSV (never copied in).

**plot** · ran 2026-12-08 02:16

![plot: figure](demo.results/plot/figure.png)
<!-- analysis-graph:end demo.graph.json -->
