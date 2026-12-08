<!-- analysis-graph:start snowflake.graph.json (generated from the graph file; edits inside are overwritten) -->
### [snowflake.graph.json](snowflake.graph.json)

```mermaid
flowchart LR
  s_recent_orders["<b>recent_orders</b><br/><small>recent_orders.py</small>"]
  s_customers["<b>customers</b><br/><small>customer_driver.py</small>"]
  s_products["<b>products</b><br/><small>product_driver.py</small>"]
  s_segment_mix["<b>segment_mix</b><br/><small>segment_mix.py</small>"]
  s_chart["<b>chart</b><br/><small>chart.py</small>"]
  s_recent_orders -- "orders" --> s_customers
  s_recent_orders -- "orders" --> s_products
  s_recent_orders -- "orders" --> s_segment_mix
  s_customers -- "customers" --> s_segment_mix
  s_products -- "products" --> s_segment_mix
  s_segment_mix -- "mix" --> s_chart
  click s_recent_orders "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/snowflake/recent_orders.py" "recent_orders.py"
  click s_customers "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/snowflake/customer_driver.py" "customer_driver.py"
  click s_products "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/snowflake/product_driver.py" "product_driver.py"
  click s_segment_mix "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/snowflake/segment_mix.py" "segment_mix.py"
  click s_chart "https://github.com/prestonsw/analysis-graph/blob/HEAD/examples/snowflake/chart.py" "chart.py"
```

- **recent_orders**: [recent_orders.py](recent_orders.py) - Driver table: orders from the last N days.
- **customers**: [customer_driver.py](customer_driver.py) - Driver table: one row per customer, built on recent_orders.
- **products**: [product_driver.py](product_driver.py) - Driver table: one row per product, built on recent_orders.
- **segment_mix**: [segment_mix.py](segment_mix.py) - Final query: the only step that brings data down (a small summary).
- **chart**: [chart.py](chart.py) - Revenue by segment and category (needs matplotlib).
<!-- analysis-graph:end snowflake.graph.json -->
