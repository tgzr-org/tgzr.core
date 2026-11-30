"""Action packages for the tests (entry point targets)."""

from tgzr.edge.nice_client.actions import ActionPackage, action


@action("hello", title="Hello", contexts="host.*")
def hello(ctx):
    return None


good = ActionPackage("good", actions=[hello])
future = ActionPackage("future", actions=[hello], client_api=">=4,<5")
not_a_package = object()
