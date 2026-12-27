"""The community module's contract (V3-D10).

The module has no commands, queries or events: it only asks members' desktops
for NiceApps through its edge requirements (D48). The list is public here so
tools can show it without the org.
"""

NICE_CLIENT = "tgzr.edge.nice_client"

# NiceApps installed in every member's tgzr.edge.nice_client. They are released in
# lockstep with the client (V3-D3), so each is asked at the asking client's exact
# version (server.edge_requirements): no version is written here.
NICE_APPS: tuple[str, ...] = (
    "tgzr.edge.nice_apps.apps_drawer",
    "tgzr.edge.nice_apps.example_motd_widget",
    "tgzr.edge.nice_apps.home_screen",
    "tgzr.edge.nice_apps.orgs_connections",
    "tgzr.edge.nice_apps.hub",
)

__all__ = ["NICE_APPS", "NICE_CLIENT"]
