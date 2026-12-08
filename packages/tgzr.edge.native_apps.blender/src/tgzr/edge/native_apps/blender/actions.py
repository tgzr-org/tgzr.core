"""The "Open in Blender" action (entry point group ``tgzr.edge.actions``): imported by the
client only (it needs ``tgzr.edge.nice_client``)."""

from tgzr.edge.nice_apps.native_apps.actions import actions_for

from . import Blender

package = actions_for(Blender)
