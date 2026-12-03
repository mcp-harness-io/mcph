"""The orders server with a fault: the lookup fails, as if its database were down."""
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("orders-server")


@mcp.tool()
def get_order(order_id: str) -> str:
    """Look up an order by its id."""
    raise RuntimeError("the orders database is unavailable")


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
