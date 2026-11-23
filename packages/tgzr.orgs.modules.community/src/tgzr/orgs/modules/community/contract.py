"""The community module's contract (V3-D10).

The module has no commands, queries or events: it only asks members' desktops
for NiceApps through its edge requirements (D48). The list is public here so
tools can show it without the org.
"""

NICE_CLIENT = "tgzr.edge.nice_client"

# NiceApps installed in every member's tgzr.edge.nice_client. Released in
# lockstep with tgzr.core (V3-D3): the floors are the first V3 versions.
NICE_APPS: tuple[str, ...] = (
    "tgzr.edge.nice_apps.example_motd_widget>=3.0.0.dev0",
    "tgzr.edge.nice_apps.home_screen>=3.0.0.dev0",
    "tgzr.edge.nice_apps.orgs_connections>=3.0.0.dev0",
    "tgzr.edge.nice_apps.hub>=3.0.0.dev0",
)

__all__ = ["NICE_APPS", "NICE_CLIENT"]
