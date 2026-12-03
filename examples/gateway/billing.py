import os

import uvicorn
from mcp.server.mcpserver import MCPServer

PORT = int(os.environ.get("PORT", "8081"))

mcp = MCPServer("billing")


@mcp.tool()
def get_order(order_id: str) -> str:
    """Look up the invoice of an order."""
    return f"Invoice of order {order_id}: 40.00, unpaid"


@mcp.tool()
def pay(amount: int) -> str:
    """Pay an amount."""
    return f"paid {amount}"


if __name__ == "__main__":
    uvicorn.run(mcp.streamable_http_app(), host="127.0.0.1", port=PORT, log_level="warning")
