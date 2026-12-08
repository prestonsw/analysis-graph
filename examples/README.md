<!-- analysis-graph:start demo.graph.json (generated from the graph file; edits inside are overwritten) -->
### [demo.graph.json](demo.graph.json)

```mermaid
flowchart LR
  s_generate["<b>generate</b><br/><small>generate.py</small>"]
  s_smooth_short["<b>smooth_short</b><br/><small>smooth.py</small>"]
  s_smooth_long["<b>smooth_long</b><br/><small>smooth.py</small>"]
  s_summarize["<b>summarize</b><br/><small>summarize.py</small>"]
  s_compare["<b>compare</b><br/><small>compare.py</small>"]
  s_plot["<b>plot</b><br/><small>plot.py</small>"]
  s_generate -- "values" --> s_smooth_short
  s_generate -- "values" --> s_smooth_long
  s_generate -- "values" --> s_summarize
  s_smooth_short -- "smoothed → a" --> s_compare
  s_smooth_long -- "smoothed → b" --> s_compare
  s_generate -- "values → raw" --> s_plot
  s_smooth_short -- "smoothed → short" --> s_plot
  s_smooth_long -- "smoothed → long" --> s_plot
  click s_generate "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/generate.py" "nodes/generate.py"
  click s_smooth_short "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/smooth.py" "nodes/smooth.py"
  click s_smooth_long "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/smooth.py" "nodes/smooth.py"
  click s_summarize "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/summarize.py" "nodes/summarize.py"
  click s_compare "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/compare.py" "nodes/compare.py"
  click s_plot "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/nodes/plot.py" "nodes/plot.py"
```

- **generate**: [nodes/generate.py](nodes/generate.py) - Simulate a noisy random-walk signal.
- **smooth_short**: [nodes/smooth.py](nodes/smooth.py) - Moving-average smoothing. Drop it on the grid twice to compare window sizes.
- **smooth_long**: [nodes/smooth.py](nodes/smooth.py) - Moving-average smoothing. Drop it on the grid twice to compare window sizes.
- **summarize**: [nodes/summarize.py](nodes/summarize.py) - Basic descriptive statistics.
- **compare**: [nodes/compare.py](nodes/compare.py) - How far apart are two series on average?
- **plot**: [nodes/plot.py](nodes/plot.py) - Plot the raw signal against its smoothed versions (needs matplotlib).
<!-- analysis-graph:end demo.graph.json -->
