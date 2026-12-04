"""Driver table: orders from the last N days."""


def run(sf, days: int = 90, target: str = "analytics.drivers.recent_orders"):
    return {"orders": sf.create_table(target, f"""
        SELECT order_id, customer_id, product_id, order_date, amount
        FROM raw.sales.orders
        WHERE order_date >= DATEADD(day, -{int(days)}, CURRENT_DATE)
    """)}
