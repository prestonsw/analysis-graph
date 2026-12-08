<!-- analysis-graph:start snowflake.graph.json (generated from the graph file; edits inside are overwritten) -->
### [snowflake.graph.json](snowflake.graph.json)

```mermaid
flowchart LR
  s_recent_orders["recent_orders<br/>recent_orders.py"]
  s_customers["customers<br/>customer_driver.py"]
  s_products["products<br/>product_driver.py"]
  s_segment_mix["segment_mix<br/>segment_mix.py"]
  s_chart["chart<br/>chart.py"]
  s_recent_orders -- "orders" --> s_customers
  s_recent_orders -- "orders" --> s_products
  s_recent_orders -- "orders" --> s_segment_mix
  s_customers -- "customers" --> s_segment_mix
  s_products -- "products" --> s_segment_mix
  s_segment_mix -- "mix" --> s_chart
```

| Step | Code | Inputs | Outputs | What it does |
| --- | --- | --- | --- | --- |
| **recent_orders** | [recent_orders.py](recent_orders.py) |  | `orders` | Driver table: orders from the last N days. |
| **customers** | [customer_driver.py](customer_driver.py) | `orders` ← recent_orders | `customers` | Driver table: one row per customer, built on recent_orders. |
| **products** | [product_driver.py](product_driver.py) | `orders` ← recent_orders | `products` | Driver table: one row per product, built on recent_orders. |
| **segment_mix** | [segment_mix.py](segment_mix.py) | `customers` ← customers<br>`products` ← products<br>`orders` ← recent_orders | `mix` | Final query: the only step that brings data down (a small summary). |
| **chart** | [chart.py](chart.py) | `mix` ← segment_mix | `figure` | Revenue by segment and category (needs matplotlib). |
<!-- analysis-graph:end snowflake.graph.json -->
