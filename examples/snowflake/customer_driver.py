"""Driver table: one row per customer, built on recent_orders."""


def run(sf, orders, target: str = "analytics.drivers.customers"):
    return {"customers": sf.create_table(target, f"""
        SELECT o.customer_id, c.segment, COUNT(*) AS orders, SUM(o.amount) AS revenue
        FROM {orders} o
        JOIN raw.crm.customers c USING (customer_id)
        GROUP BY 1, 2
    """)}
