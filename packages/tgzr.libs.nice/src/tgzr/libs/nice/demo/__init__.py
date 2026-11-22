"""The tgzr.libs.nice demo app (``tgzr.libs.nice.demo``, needs the ``demo`` extra).

For each element of the package, add a demo module that mirrors its module path:
``tgzr.libs.nice.demo.<module path>`` with a ``demo()`` function (sync or async; ``demo_<ClassName>()``
when the module has several elements), and its developer help
next to it in ``<module name>.md``. For example, ``tgzr.libs.nice.data.sortable`` is shown by
``src/tgzr/libs/nice/demo/data/sortable.py`` and ``src/tgzr/libs/nice/demo/data/sortable.md``.
"""
