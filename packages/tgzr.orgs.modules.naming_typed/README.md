# tgzr.orgs.modules.naming_typed

The example naming scheme `typed` (V3-D64): each entity's folder is `<type>_<code>`
(`PX/episode_EP01/shot_SH010`), so siblings of different types may share a code. Files and
scenes are named as by `default`.

How to write a scheme module: require `naming`, contribute a `SchemeProvider` to
`naming.schemes`, and install the scheme's client package (`tgzr.edge.naming.typed`) with
`edge_requirements`.
