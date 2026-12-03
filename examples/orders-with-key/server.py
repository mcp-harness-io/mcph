import os

from mcp.server.mcpserver import MCPServer

API_KEY = os.environ["API_KEY"]  # the server cannot start without it
if API_KEY != "abc123":
    raise SystemExit(f"API_KEY is {API_KEY!r}, expected 'abc123'")

mcp = MCPServer("orders-server")


@mcp.tool()
def get_order(order_id: str) -> str:
    """Look up an order by its id."""
    return f"Order {order_id}: shipped"


@mcp.tool()
def list_orders(customer: str) -> list[str]:
    """List the orders of a customer."""
    return ["1042", "1043"]


@mcp.tool()
def cancelOrder(order_id: str) -> str:
    """Cancel an order."""
    return f"Order {order_id}: cancelled"


if __name__ == "__main__":
    mcp.run()
