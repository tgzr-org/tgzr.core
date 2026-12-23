"""The tgzr.orgs.org Docker image, built on a developer's machine (docs/deployment.md, V3-D46).

Two ways, both from a tgzr.core checkout:

- **released** (``--version X``): ``deploy/Dockerfile`` installs ``tgzr.orgs.org==X`` from the
  package index, like the release workflow (``image.yml``), with its tags and labels;
  ``--push`` pushes them (``docker login ghcr.io`` first);
- **local** (``--local``): wheels of ``tgzr.orgs.org`` and the workspace packages it needs
  are built from the checkout into ``deploy/build/docker-wheels``, and
  ``deploy/docker/Dockerfile.wheels`` installs them (unreleased code).

:func:`smoke` checks an image: init, install a module, migrate, run, ``/health``, in a
fresh volume.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tgzr.tools.devops.ci import CiError, which

__all__ = [
    "DEFAULT_INDEX",
    "IMAGE",
    "LOCAL_IMAGE",
    "ImageBuild",
    "build_image",
    "local_closure",
    "on_index",
    "plan_build",
    "smoke",
]

DEFAULT_INDEX = "https://pi.public.tgzr.net/tgzr/beta"
IMAGE = "ghcr.io/tgzr-org/tgzr-org"  # what image.yml publishes
LOCAL_IMAGE = "tgzr.orgs.org:dev"
ORG = "tgzr.orgs.org"
SMOKE_MODULE = "tgzr.orgs.modules.directory"
_VERSION = re.compile(r"^[0-9]+(\.[0-9]+)*((a|b|rc)[0-9]+)?(\.dev[0-9]+)?$")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _members(repo: Path) -> dict[str, Path]:
    """The workspace members: normalized distribution name -> package folder."""
    found = {}
    for pyproject in sorted((repo / "packages").glob("*/pyproject.toml")):
        name = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"]
        found[_norm(name)] = pyproject.parent
    return found


def local_closure(repo: Path, root: str = ORG) -> list[Path]:
    """``root`` and every workspace package it depends on (its required dependencies, not its
    extras): the wheels a local image needs, since the index has no dev versions of them."""
    members = _members(repo)
    todo, seen = [_norm(root)], []
    while todo:
        name = todo.pop()
        if name in seen or name not in members:
            continue
        seen.append(name)
        data = tomllib.loads((members[name] / "pyproject.toml").read_text(encoding="utf-8"))
        for requirement in data["project"].get("dependencies", []):
            match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
            if match and _norm(match.group()) in members:
                todo.append(_norm(match.group()))
    return [members[name] for name in sorted(seen)]


def on_index(index: str, version: str, distribution: str = ORG) -> bool:
    """Whether ``distribution`` ``version`` has a wheel on the index (its simple page)."""
    url = f"{index.rstrip('/')}/+simple/{_norm(distribution)}/"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:  # noqa: S310 - the index URL given
            page = r.read().decode()
    except urllib.error.URLError as e:
        raise CiError(f"cannot read {url}: {e}") from e
    return f"{distribution.replace('.', '_')}-{version}-" in page


@dataclass
class ImageBuild:
    """What :func:`build_image` does: the docker commands, ready to run (or to show)."""

    tags: list[str]
    commands: list[list[str]]  # the docker build (then pushes)
    wheels: list[Path]  # local: the packages to build first


def plan_build(
    repo: Path,
    *,
    version: str = "",
    local: bool = False,
    tags: Sequence[str] = (),
    latest: bool = False,
    push: bool = False,
    index: str = DEFAULT_INDEX,
    platform: str = "linux/amd64",
) -> ImageBuild:
    """The commands for a released (``version``) or a local image, without running them."""
    deploy = repo / "deploy"
    if local == bool(version):
        raise CiError("give --version X (a released tgzr.orgs.org) or --local (the checkout's code)")
    if version and not _VERSION.match(version):
        raise CiError(f"{version!r} is not a version (for example 0.327)")
    if local:
        names = list(tags) or [LOCAL_IMAGE]
        build = ["docker", "build", "--platform", platform, "-f", str(deploy / "docker" / "Dockerfile.wheels")]
        wheels = local_closure(repo)
        labels = {"org.opencontainers.image.title": ORG, "org.opencontainers.image.version": "local"}
    else:
        names = list(tags) or [f"{IMAGE}:{version}"] + ([f"{IMAGE}:latest"] if latest else [])
        build = ["docker", "build", "--platform", platform, "-f", str(deploy / "Dockerfile")]
        build += ["--build-arg", f"TGZR_ORG_INDEX={index}", "--build-arg", f"TGZR_ORG_VERSION={version}"]
        wheels = []
        labels = {
            "org.opencontainers.image.title": ORG,
            "org.opencontainers.image.version": version,
            "org.opencontainers.image.source": "https://github.com/tgzr-org/tgzr.core",
            "org.opencontainers.image.description": f"A tgzr org ({ORG} {version}), installed from {index}",
        }
    for name in names:
        build += ["-t", name]
    for key, value in labels.items():
        build += ["--label", f"{key}={value}"]
    build.append(str(deploy))
    commands = [build] + ([["docker", "push", name] for name in names] if push else [])
    return ImageBuild(names, commands, wheels)


def build_image(repo: Path, plan: ImageBuild, *, index: str = DEFAULT_INDEX, version: str = "") -> list[str]:
    """Run ``plan``: check the version is on the index (released), build the wheels (local),
    then the docker commands. Returns the image tags."""
    which("docker")
    if version and not on_index(index, version):
        raise CiError(
            f'{ORG} {version} is not on {index}: upload the packages first (WORKLOG "Releases", in tgzr.pm.claude)'
        )
    if plan.wheels:
        out = repo / "deploy" / "build" / "docker-wheels"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        for package in plan.wheels:
            _run(["uv", "build", "--quiet", "--wheel", "--out-dir", str(out), str(package)], repo)
    for argv in plan.commands:
        if argv[:2] == ["docker", "push"]:
            print("(docker push needs `docker login ghcr.io` with a token that may write packages)")
        _run(argv, repo)
    return plan.tags


def _run(argv: Sequence[str], cwd: Path) -> None:
    print("$ " + " ".join(argv), flush=True)
    if subprocess.run(list(argv), cwd=cwd).returncode != 0:
        raise CiError(f"{argv[0]} failed: {' '.join(argv[:3])}...")


def smoke(repo: Path, image: str, *, port: int = 18080, module_from_index: bool = False) -> dict:
    """Init an org in a fresh volume, install a module, migrate, run, and check ``/health``
    and ``/info``. ``module_from_index``: install the module by name (a released image);
    otherwise from a wheel built here (a local image). Returns ``/info``."""
    docker = which("docker")
    tag = f"tgzr-smoke-{int(time.time())}"
    # Under the home folder, not /tmp: Docker Desktop only shares some host paths.
    cache = Path.home() / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    wheels = Path(tempfile.mkdtemp(prefix="tgzr-smoke-", dir=cache))
    mount: list[str] = []
    try:
        if module_from_index:
            module = SMOKE_MODULE
            init_args: list[str] = []
        else:
            _run(["uv", "build", "--quiet", "--wheel", "--out-dir", str(wheels), f"packages/{SMOKE_MODULE}"], repo)
            module = "/wheels/" + next(wheels.glob("*.whl")).name
            mount = ["-v", f"{wheels}:/wheels:ro"]
            init_args = ["--allow-local-modules"]
        _run([docker, "volume", "create", tag], repo)
        volume = ["-v", f"{tag}:/org"]
        _run([docker, "run", "--rm", *volume, image, "init", "--organization", "Smoke Test", *init_args], repo)
        _run([docker, "run", "--rm", *volume, *mount, image, "modules", "install", module], repo)
        _run([docker, "run", "--rm", *volume, *mount, image, "migrate"], repo)
        _run(
            [
                docker,
                "run",
                "-d",
                "--name",
                tag,
                "-p",
                f"127.0.0.1:{port}:8080",
                *volume,
                *mount,
                "-e",
                "TGZR_ORG_ADMIN_EMAIL=smoke-admin@example.com",
                image,
                "run",
            ],
            repo,
        )
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=2):  # noqa: S310 - localhost
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(1)
        else:
            logs = subprocess.run([docker, "logs", tag], capture_output=True, text=True)
            print((logs.stdout + logs.stderr)[-4000:])
            raise CiError(f"{base}/health never answered (the container's logs are above)")
        with urllib.request.urlopen(f"{base}/info", timeout=10) as r:  # noqa: S310 - localhost
            info = json.load(r)
        namespaces = [m["namespace"] for m in info.get("modules", [])]
        if "directory" not in namespaces:
            raise CiError(f"the org runs, but without the directory module: {namespaces}")
        print(f"ok: {image} runs tgzr.orgs.org {info.get('version')} with modules {namespaces}")
        return info
    finally:
        subprocess.run([docker, "rm", "-f", tag], capture_output=True)
        subprocess.run([docker, "volume", "rm", tag], capture_output=True)
        shutil.rmtree(wheels, ignore_errors=True)
