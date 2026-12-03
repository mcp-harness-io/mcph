from mcp.server.mcpserver import MCPServer

mcp = MCPServer("orders")


@mcp.tool()
def get_order(order_id: str) -> str:
    """Look up an order by its id."""
    return f"Order {order_id}: shipped"


@mcp.tool()
def list_orders(customer: str) -> list[str]:
    """List the orders of a customer."""
    return ["1042", "1043"]


if __name__ == "__main__":
    mcp.run()
