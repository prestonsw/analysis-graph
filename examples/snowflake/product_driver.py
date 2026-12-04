"""Driver table: one row per product, built on recent_orders."""


def run(sf, orders, target: str = "analytics.drivers.products"):
    return {"products": sf.create_table(target, f"""
        SELECT o.product_id, p.category, SUM(o.amount) AS revenue
        FROM {orders} o
        JOIN raw.catalog.products p USING (product_id)
        GROUP BY 1, 2
    """)}
