#!/usr/bin/env python3
"""向后兼容入口：已升级为标准 MCP Streamable HTTP Hub（详见 mcp_hub.py）。"""

from mcp_hub import (  # noqa: F401
    DEFAULT_DELAY_SECONDS,
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HOST,
    DEFAULT_PORT,
    HttpMcpUpstream,
    LanDiscoveryResponder,
    McpAggregator,
    PowerController,
    StdioMcpUpstream,
    clamp_delay,
    create_hub_server as create_server,
    detect_lan_ip,
    is_lan_or_loopback_ip,
    load_config,
    main,
    platform,
)

if __name__ == "__main__":
    raise SystemExit(main())
