# tgzr.libs.services

Typed services for NiceApps, native apps and scripts (V3-D48, from D65). No dependencies:
it runs inside native apps too.

- A **contract** is an abstract subclass of `Service`; an **implementation** subclasses it.
- **Providers:** NiceApps (`app.provide` / `app.require`) and **service packages**: a
  `ServicePackage` given by an entry point of the `tgzr.edge.services` group (no UI toolkit
  import), loaded by the client, scripts (`TGZR_SERVICES=1`) and native apps.
- **One resolution per process** (`resolve`, `ServiceRegistry`): the highest `ServicePriority`
  wins; a tie at the highest refuses the consumers and names both providers; a missing provider
  refuses in cascade; cycles are refused; providers are set up before their consumers.
- **An implementation is built once,** with its provider (`self.provider`). Code meant for every runtime uses only `self.provider.name`,
  `self.provider.context.session` and `self.provider.context.entity`, read at call time.

```python
from tgzr.libs.services import Provide, Service, ServicePackage


class NamingService(Service):
    @abstractmethod
    def shot_name(self, code: str) -> str: ...


class StudioNaming(NamingService):
    def shot_name(self, code: str) -> str:
        return code.lower()


package = ServicePackage("studio_naming", provides=(Provide(NamingService, StudioNaming),))
# pyproject.toml: [project.entry-points."tgzr.edge.services"] studio_naming = "studio_naming:package"
```

`tgzr.edge.nice_client.services` re-exports everything here.
