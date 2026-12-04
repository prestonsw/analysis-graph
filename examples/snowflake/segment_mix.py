"""Final query: the only step that brings data down (a small summary)."""


def run(sf, customers, products, orders):
    return {"mix": sf.query(f"""
        SELECT c.segment, p.category, SUM(o.amount) AS revenue
        FROM {orders} o
        JOIN {customers} c USING (customer_id)
        JOIN {products} p USING (product_id)
        GROUP BY 1, 2
        ORDER BY 3 DESC
    """)}
