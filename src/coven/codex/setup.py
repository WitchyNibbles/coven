"""Install native Codex development content and track ownership for safe undo."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from coven import guard, paths, settings
from coven.codex import hook_state, managed, pinned, runner, store_rules
from coven.codex.content import PACKAGE, ROLES, SKILLS
from coven.codex.hook_state import PLUGIN, HookState
from coven.content import split_frontmatter
from coven.doctor import SETUP_FIX, guard_switch
from coven.errors import CovenError
from coven.text import DETAIL_LIMIT, one_line

MARKET: Final = "coven-native"
MANIFEST: Final = ".codex-plugin/plugin.json"
ROLE_FILES: Final = frozenset(f"coven-{role}.toml" for role in ROLES)
OWNERSHIP: Final = "coven-native-ownership.json"
STAGE: Final = "coven-native-stage-"
STAGE_NAME: Final = re.compile(re.escape(STAGE) + r"[a-z0-9_]{8}")
UNNAMED: Final = re.compile(r"coven-[a-z0-9_]{8}\.tmp")  # what write_atomic renames to the role
VERSION: Final = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
DIGEST: Final = re.compile(r"[0-9a-f]{64}")
MINIMUM: Final = (0, 179, 0)
UNDO: Final = "coven codex setup --undo --yes"
NO_RECORD: Final = "No Coven native Codex ownership record; nothing to undo"
GUARD_EVENT: Final = ":pre_tool_use:"  # in the key of the hook that judges a call
ROLE_HOOK: Final = "codex_session.py"  # the start hook that writes down the role of a session
ROLE_RECORDS: Final = "codex-threads"  # in coven's config folder, as in hooks/codex_thread.py
UNGUARDED: Final = "Guarded production: unsupported"
ROLES_BY_MANAGED: Final = (
    "Session roles: recorded by the managed copy in sessions started from now on, not by the "
    "plugin's hook"
)
BEST_EFFORT: Final = "Guarded production: best effort, see docs/known-gaps.md"
GUARD_SKIPPED_BY: Final = (
    "what skips it: a flag or a profile, a trusted project's config, the plugin removed, a missing "
    "review, text typed into a terminal, a session open since before the review"
)
OPEN_SHELL: Final = (
    "a session may be able to choose or change the shell that starts this hook, and so skip it; see "
    "the lines on the sandbox and the store above"
)
SECRETS_TOO: Final = (
    "The managed copy also refuses reads, copies and patches of `.env` files and of `.ssh` folders, "
    "and reads and copies of the login files of Claude Code (`.credentials.json`) and of Codex "
    "(`auth.json`), with or without a guard set up, for every user of this machine, those who never "
    "installed coven included."
)


class CodexFailure(CovenError):
    """A Codex command that exited nonzero; `stderr` is for matching only, never for printing."""

    def __init__(self, args: tuple[str, ...], result: subprocess.CompletedProcess[str]) -> None:
        super().__init__(f"Codex {' '.join(args[:3])} failed (exit {result.returncode})")
        self.stderr = result.stderr


class CacheSymlinkError(CovenError):
    """A folder above the cached version is a symlink.

    `codex plugin remove` deletes the lowest of these folders, symlink or not. It leaves a symlink
    at any folder above that one in place, so undo would stop there again.
    """


def _home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()


def _run(home: Path, *args: str) -> str:
    try:
        result = runner.run(home, *args)
    except FileNotFoundError as error:
        raise CovenError("Codex CLI not found; install Codex 0.179.0 or later") from error
    except subprocess.TimeoutExpired as error:
        raise CovenError(f"Codex {' '.join(args[:3])} timed out") from error
    if result.returncode:
        raise CodexFailure(args, result)
    return result.stdout


def _version(raw: object) -> str:
    version = runner.as_text(raw, "plugin version")
    if not VERSION.fullmatch(version):
        raise CovenError("invalid plugin version")
    return version


def _minimum(home: Path) -> None:
    raw = _run(home, "--version").strip()
    version = raw.removeprefix("codex-cli ")
    if (
        not raw.startswith("codex-cli ")
        or not VERSION.fullmatch(version)
        or tuple(map(int, version.split("."))) < MINIMUM
    ):
        raise CovenError("Codex 0.179.0 or later is required")


def _one(entries: list[dict[str, object]], field: str, value: str) -> dict[str, object] | None:
    matches = [item for item in entries if runner.as_text(item.get(field), field) == value]
    if len(matches) > 1:
        raise CovenError(f"duplicate Codex {field}: {value}")
    return matches[0] if matches else None


def _local_source(raw: object, field: str, expected: str) -> Path:
    source = runner.as_object(raw, "Codex source")
    if source.get(field) != "local":
        raise CovenError("Coven marketplace/plugin is not a local source")
    path = Path(runner.as_text(source.get(expected), "Codex source path"))
    if not path.is_absolute():
        raise CovenError("Codex source path is not absolute")
    return path.resolve()


@dataclass(frozen=True)
class NativeState:
    market: Path | None
    plugin_version: str | None
    enabled: bool
    plugin_root: Path | None
    others: tuple[str, ...]  # what else the marketplace holds: plugin ids or cache folders

    @classmethod
    def load(cls, home: Path) -> NativeState:
        markets = runner.parse_object(
            _run(home, "plugin", "marketplace", "list", "--json"), "marketplace list"
        )
        market = _one(
            runner.as_objects(markets.get("marketplaces"), "marketplaces"), "name", MARKET
        )
        plugins = runner.parse_object(
            _run(home, "plugin", "list", "--marketplace", MARKET, "--json"), "plugin list"
        )
        installed = runner.as_objects(plugins.get("installed"), "installed")
        plugin = _one(installed, "pluginId", PLUGIN)
        ids = (runner.as_text(item.get("pluginId"), "pluginId") for item in installed)
        others = tuple(sorted(name for name in ids if name != PLUGIN))
        root = None
        if market is not None:
            root = _local_source(market.get("marketplaceSource"), "sourceType", "source")
            if Path(runner.as_text(market.get("root"), "marketplace root")).resolve() != root:
                raise CovenError("Coven marketplace root does not match registered source")
        if plugin is None:
            return cls(root, None, False, None, others)
        if not runner.as_bool(plugin.get("installed"), "installed"):
            raise CovenError("Codex returned an uninstalled plugin in its installed list")
        if root is None:
            raise CovenError("Coven plugin is installed without its marketplace; inspect Codex")
        if _local_source(plugin.get("marketplaceSource"), "sourceType", "source") != root:
            raise CovenError("Coven plugin marketplace source differs")
        return cls(
            root,
            _version(plugin.get("version")),
            runner.as_bool(plugin.get("enabled"), "enabled"),
            _local_source(plugin.get("source"), "source", "path"),
            others,
        )


def _hash(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _file_bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise CovenError(f"{path}: expected a regular file, no symlinks")
    return path.read_bytes()


def _is_bytecode(path: Path) -> bool:
    """Whether `path` is what Python writes beside a hook that ran; Codex's trust skips it too."""
    return path.suffix == ".pyc" and path.parent.name == "__pycache__" and path.is_file()


def _tree_digest(root: Path) -> str:
    if root.is_symlink() or not root.is_dir():
        raise CovenError(f"{root}: expected a package directory, no symlinks")
    entries: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise CovenError(f"{path}: package contains a symlink")
        if path.is_dir() or _is_bytecode(path):
            continue
        entries[path.relative_to(root).as_posix()] = _hash(_file_bytes(path))
    if not entries:
        raise CovenError(f"{root}: empty package")
    return _hash(json.dumps(entries, sort_keys=True).encode())


def _digest(raw: object) -> str:
    value = runner.as_text(raw, "ownership digest")
    if not DIGEST.fullmatch(value):
        raise CovenError("invalid ownership digest")
    return value


def _role_hash(path: Path) -> str:
    payload = _file_bytes(path)
    try:
        role = tomllib.loads(payload.decode())
    except tomllib.TOMLDecodeError as error:
        raise CovenError(f"{path}: invalid native role TOML") from error
    if set(role) != {"name", "description", "developer_instructions"}:
        raise CovenError(f"{path}: unexpected native role metadata")
    if runner.as_text(role["name"], "role name") != path.stem:
        raise CovenError(f"{path}: unexpected native role name")
    for key in ("description", "developer_instructions"):
        runner.as_text(role[key], f"{path}: {key}")
    return _hash(payload)


def _check_skills(package: Path) -> None:
    for name in (*SKILLS, "native-development"):
        path = package / "skills" / name / "SKILL.md"
        try:
            front, body = split_frontmatter(_file_bytes(path).decode())
        except ValueError as error:
            raise CovenError(f"{path}: invalid skill frontmatter") from error
        if f"name: {name}" not in front or not body.strip():
            raise CovenError(f"{path}: invalid native skill metadata")


def _manifest(package: Path) -> dict[str, object]:
    raw = _file_bytes(package / MANIFEST).decode()
    return runner.parse_object(raw, "native plugin manifest")


@dataclass(frozen=True)
class Source:
    root: Path
    version: str
    package: str
    roles: dict[str, str]

    @classmethod
    def load(cls) -> Source:
        root = (paths.root() / "codex/content").resolve()
        if not (root / PACKAGE / MANIFEST).is_file():
            raise CovenError("native Codex package missing; use a full Coven checkout")
        meta = _manifest(root / PACKAGE)
        if meta.get("name") != "coven" or meta.get("skills") != "./skills/":
            raise CovenError("unexpected native plugin manifest")
        market = runner.parse_object(
            _file_bytes(root / ".agents/plugins/marketplace.json").decode(), "native marketplace"
        )
        plugin = _one(runner.as_objects(market.get("plugins"), "plugins"), "name", "coven")
        if (
            market.get("name") != MARKET
            or plugin is None
            or plugin.get("source") != {"source": "local", "path": "./plugins/coven"}
        ):
            raise CovenError("unexpected native marketplace manifest")
        _check_skills(root / PACKAGE)
        return cls(
            root,
            _version(meta.get("version")),
            _tree_digest(root / PACKAGE),
            {name: _role_hash(root / "agents" / name) for name in sorted(ROLE_FILES)},
        )


@dataclass(frozen=True)
class Ownership:
    source: Source
    recorded: Path  # the root as setup wrote it; `source.root` is where it leads now
    market: bool
    plugin: bool
    roles: frozenset[str]

    @classmethod
    def load(cls, home: Path) -> Ownership | None:
        path = home / OWNERSHIP
        if not path.exists() and not path.is_symlink():
            return None
        raw = runner.parse_object(_file_bytes(path).decode(), "Codex ownership record")
        expected = {
            "schema",
            "root",
            "version",
            "package",
            "role_hashes",
            "market",
            "plugin",
            "roles",
        }
        if set(raw) != expected or type(raw.get("schema")) is not int or raw["schema"] != 1:
            raise CovenError("invalid Codex ownership record; inspect it before setup or undo")
        root = Path(runner.as_text(raw["root"], "ownership root"))
        if not root.is_absolute() or ".." in root.parts:
            raise CovenError("invalid ownership root")
        role_hashes = runner.as_object(raw["role_hashes"], "ownership role hashes")
        if set(role_hashes) != ROLE_FILES:
            raise CovenError("invalid ownership role names")
        roles = raw["roles"]
        if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
            raise CovenError("invalid owned roles")
        owned = frozenset(roles)
        if not owned <= ROLE_FILES or len(owned) != len(roles):
            raise CovenError("invalid owned roles")
        source = Source(
            root.resolve(),  # a moved checkout may have left a symlink at its old path
            _version(raw["version"]),
            _digest(raw["package"]),
            {name: _digest(value) for name, value in role_hashes.items()},
        )
        return cls(
            source,
            root,
            runner.as_bool(raw["market"], "market ownership"),
            runner.as_bool(raw["plugin"], "plugin ownership"),
            owned,
        )

    def save(self, home: Path) -> None:
        payload = {
            "schema": 1,
            "root": str(self.recorded),
            "version": self.source.version,
            "package": self.source.package,
            "role_hashes": self.source.roles,
            "market": self.market,
            "plugin": self.plugin,
            "roles": sorted(self.roles),
        }
        write = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
        settings.write_atomic(home / OWNERSHIP, write, mode=0o600, backup=False)


def _cache(home: Path, version: str) -> Path:
    return home / "plugins/cache/coven-native/coven" / version


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _role_dir(home: Path) -> Path:
    folder = home / "agents"
    if _exists(folder) and (folder.is_symlink() or not folder.is_dir()):
        raise CovenError(f"{folder}: expected an agent directory, no symlinks")
    return folder


def _cache_parent_safe(home: Path, cache: Path) -> None:
    for folder in cache.parents:
        if folder == home:
            break
        if folder.is_symlink():
            raise CacheSymlinkError(f"{folder}: Codex plugin cache contains a symlink")


def _verify_cache(home: Path, source: Source) -> None:
    cache = _cache(home, source.version)
    _cache_parent_safe(home, cache)
    if _tree_digest(cache) != source.package:
        raise CovenError(f"{cache}: Coven plugin cache differs from expected content; inspect it")


def _verify_only_version(cache: Path) -> None:
    found = {path.name for path in cache.parent.iterdir()}
    if found == {cache.name}:
        return
    names = ", ".join(sorted(found - {cache.name})) or "nothing"
    if cache.name in found:
        problem = f"has additional versions: {names}"
    else:
        problem = f"holds {names}, not the expected {cache.name}"
    raise CovenError(f"{cache.parent}: plugin cache {problem}; preserved")


def _native_conflicts(home: Path, source: Source, state: NativeState, *, owns_plugin: bool) -> None:
    if state.market is not None and state.market != source.root:
        raise CovenError("Coven marketplace name is registered to another root")
    if state.plugin_version is not None:
        if state.plugin_version != source.version or state.plugin_root != source.root / PACKAGE:
            raise CovenError("Coven plugin source or version differs; inspect it")
        _verify_cache(home, source)
        if not state.enabled:
            raise CovenError("Coven plugin is disabled; enable it in Codex")
    else:
        _orphan_cache(home, source, owned=owns_plugin)


def _orphan_cache(home: Path, source: Source, *, owned: bool) -> Path | None:
    """The cache of an owned plugin Codex no longer lists; any other cached content is refused."""
    cache = _cache(home, source.version)
    _cache_parent_safe(home, cache)
    if not _exists(cache.parent) or not any(cache.parent.iterdir()):
        return None
    if not owned:
        raise CovenError(f"{cache.parent}: Coven plugin has an unowned cache; inspect it")
    _verify_only_version(cache)
    _verify_cache(home, source)
    return cache


def _missing_roles(home: Path, source: Source) -> frozenset[str]:
    folder = _role_dir(home)
    missing = set()
    for name, digest in source.roles.items():
        path = folder / name
        if not _exists(path):
            missing.add(name)
        elif _hash(_file_bytes(path)) != digest:
            raise CovenError(f"{path}: role collision; preserve the existing file")
    return frozenset(missing)


def _create_role(home: Path, source: Source, name: str) -> None:
    folder = _role_dir(home)
    folder.mkdir(exist_ok=True)
    data = _file_bytes(source.root / "agents" / name)
    if _hash(data) != source.roles[name]:
        raise CovenError("native role source changed during setup")
    # Publish a fully written file without replacing an existing role. It is staged outside
    # `agents`, where a killed run would leave a role file that undo does not know.
    with tempfile.TemporaryDirectory(prefix=STAGE, dir=home) as temp:
        stage = Path(temp) / name
        settings.write_atomic(stage, data, mode=0o600, backup=False)
        try:
            os.link(stage, folder / name)
        except FileExistsError as error:
            raise CovenError(f"{folder / name}: role appeared during setup") from error


def _is_staged_role(path: Path, roles: Mapping[str, str]) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    digest = _hash(path.read_bytes())
    if UNNAMED.fullmatch(path.name):
        return digest in {_hash(b""), *roles.values()}
    return digest == roles.get(path.name)


def _staged_roles(folder: Path, roles: Mapping[str, str]) -> list[Path] | None:
    """The at most one recorded role in a folder that a killed `_create_role` left, else None."""
    if not STAGE_NAME.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
        return None
    staged = list(folder.iterdir())
    if len(staged) > 1 or not all(_is_staged_role(path, roles) for path in staged):
        return None
    return staged


def _remove_stages(home: Path, roles: Mapping[str, str]) -> None:
    """Remove the staging folders of killed runs; the lock proves that no run uses one now.

    Only checked files are deleted: one saved there since makes `rmdir` fail, and stays.
    """
    for folder in list(home.glob(f"{STAGE}*")):
        # A leftover is harmless, so one that cannot be read or removed must not stop the run.
        with suppress(OSError):
            staged = _staged_roles(folder, roles)
            if staged is None:
                continue
            for path in staged:
                path.unlink()
            folder.rmdir()


def _lost(prior: Ownership, state: NativeState, missing: frozenset[str]) -> list[str]:
    """What is missing and not recorded as owned, so setup must not claim it."""
    lost = [f"role file {name}" for name in sorted(missing - prior.roles)]
    if state.market is None and not prior.market:
        lost.append(f"marketplace {MARKET}")
    if state.plugin_version is None and not prior.plugin:
        lost.append(f"plugin {PLUGIN}")
    return lost


def _install(home: Path) -> None:
    source = Source.load()
    prior = Ownership.load(home)
    if prior is not None and prior.source != source:
        raise CovenError(
            f"native package changed; run {UNDO} before setup"
            f" (the record belongs to {prior.source.root})"
        )
    missing = _missing_roles(home, source)
    _minimum(home)
    state = NativeState.load(home)
    _native_conflicts(home, source, state, owns_plugin=prior is not None and prior.plugin)
    if prior is None:
        prior = Ownership(
            source, source.root, state.market is None, state.plugin_version is None, missing
        )
        prior.save(home)
    if lost := _lost(prior, state, missing):
        raise CovenError(
            f"a pre-existing resource disappeared or an unfinished undo removed it: {', '.join(lost)};"
            f" run {UNDO} until it reports no conflict, then coven codex setup --yes"
        )
    _remove_stages(home, source.roles)
    if state.market is None:
        _run(home, "plugin", "marketplace", "add", str(source.root))
    if state.plugin_version is None:
        result = runner.parse_object(_run(home, "plugin", "add", PLUGIN, "--json"), "plugin add")
        if (
            result.get("pluginId") != PLUGIN
            or result.get("version") != source.version
            or result.get("installedPath") != str(_cache(home, source.version))
        ):
            raise CovenError("Codex plugin installation returned unexpected identity")
    for role in sorted(missing):
        _create_role(home, source, role)
    _ready(home, source, owns_plugin=prior.plugin)
    print("Coven native Codex local development configured")


def _ready(home: Path, source: Source, *, owns_plugin: bool) -> None:
    state = NativeState.load(home)
    _native_conflicts(home, source, state, owns_plugin=owns_plugin)
    if state.market is None or state.plugin_version is None:
        raise CovenError("Coven native plugin or marketplace missing; run setup")
    if _missing_roles(home, source):
        raise CovenError("Coven native roles missing; run setup")


def _release(home: Path, remaining: Ownership) -> Ownership:
    """Save the narrowed record at once: a later run must not remove what this one already did."""
    remaining.save(home)
    return remaining


def _remove_roles(home: Path, owned: Ownership) -> tuple[Ownership, list[str]]:
    folder = _role_dir(home)
    changed = []
    for name in sorted(owned.roles):
        path = folder / name
        if _exists(path):
            if (
                path.is_symlink()
                or not path.is_file()
                or _hash(path.read_bytes()) != owned.source.roles[name]
            ):
                changed.append(f"changed role preserved: {path}")
                continue
            path.unlink()
        owned = _release(home, replace(owned, roles=owned.roles - {name}))
    return owned, changed


def _undo_state(home: Path, owned: Ownership) -> NativeState:
    """The native state for undo, which also works once the recorded root is gone.

    Codex then refuses to list, and its error names the marketplace and the root it registered:
    the recorded one, also when that is now a symlink, or the one it leads to.
    The plugin is judged by its cache, as one Codex does not list.
    """
    try:
        return NativeState.load(home)
    except CodexFailure as error:
        root = owned.source.root
        gone = tuple(f"- `{MARKET}` at {path}: " for path in (owned.recorded, root))
        if not any(line.startswith(gone) for line in error.stderr.splitlines()):
            raise CovenError(f"{error}; run codex plugin marketplace list to see why") from error
        cached = _cache(home, owned.source.version).parent
        others = set(cached.parent.iterdir()) if cached.parent.is_dir() else set()
        if owned.plugin:
            others.discard(cached)
        return NativeState(root, None, False, None, tuple(sorted(map(str, others))))


def _remove_plugin(home: Path, owned: Ownership, state: NativeState) -> NativeState:
    if not owned.plugin:
        if owned.market and state.plugin_version is not None:
            raise CovenError("marketplace now has a pre-existing plugin; preserved")
        return state
    try:
        cache = _removable_cache(home, owned.source, state)
    except CacheSymlinkError as error:
        raise CovenError(f"{error}; replace it with a real folder, then undo again") from error
    except CovenError as error:
        folder = _cache(home, owned.source.version).parent
        raise CovenError(
            f"{error}; to discard {folder} run codex plugin remove {PLUGIN}, then undo again"
        ) from error
    return state if cache is None else _uninstall_plugin(home, owned, cache)


def _removable_cache(home: Path, source: Source, state: NativeState) -> Path | None:
    if state.plugin_version is None:
        return _orphan_cache(home, source, owned=True)
    package = source.root / PACKAGE
    if state.plugin_root != package:
        raise CovenError(
            f"changed plugin preserved: it comes from {state.plugin_root}, not {package}"
        )
    cache = _cache(home, state.plugin_version)
    _cache_parent_safe(home, cache)
    _verify_only_version(cache)
    found = (state.plugin_version, _tree_digest(cache))
    # `plugin add` refreshes the cache from the recorded root without telling the record.
    if found != (source.version, source.package) and found != _identity(package):
        raise CovenError(
            f"changed plugin preserved: {cache} matches neither the record nor {package}"
        )
    return cache


def _identity(package: Path) -> tuple[str, str]:
    return _version(_manifest(package).get("version")), _tree_digest(package)


def _uninstall_plugin(home: Path, owned: Ownership, cache: Path) -> NativeState:
    result = runner.parse_object(_run(home, "plugin", "remove", PLUGIN, "--json"), "plugin remove")
    if result.get("pluginId") != PLUGIN:
        raise CovenError("Codex plugin removal returned unexpected identity")
    remaining = _undo_state(home, owned)
    if remaining.plugin_version is not None or _exists(cache):
        raise CovenError(f"{cache}: Coven plugin still installed")
    return remaining


def _remove_native(home: Path, owned: Ownership) -> None:
    if not owned.market and not owned.plugin:
        return
    state = _undo_state(home, owned)
    if state.market is not None and state.market != owned.source.root:
        raise CovenError(
            f"changed marketplace preserved: {MARKET} is registered at {state.market}, not at the"
            f" recorded {owned.source.root}; to finish run codex plugin marketplace remove {MARKET},"
            " then undo again"
        )
    state = _remove_plugin(home, owned, state)
    if owned.plugin:
        owned = _release(home, replace(owned, plugin=False))
    if owned.market:
        if state.market is not None:
            _remove_marketplace(home, state)
        _release(home, replace(owned, market=False))


def _remove_marketplace(home: Path, state: NativeState) -> None:
    if state.others:
        raise CovenError(
            "marketplace preserved, it holds content that the ownership record does not own:"
            f" {', '.join(state.others)}"
        )
    result = runner.parse_object(
        _run(home, "plugin", "marketplace", "remove", MARKET, "--json"), "marketplace remove"
    )
    if result.get("marketplaceName") != MARKET or NativeState.load(home).market is not None:
        raise CovenError("Coven marketplace removal could not be verified")


def _undo(home: Path) -> None:
    owned = Ownership.load(home)
    if owned is None:
        print(NO_RECORD)
        return
    _minimum(home)
    _remove_stages(home, owned.source.roles)
    owned, changed = _remove_roles(home, owned)
    try:
        _remove_native(home, owned)
    except CovenError as error:
        changed.append(str(error))
    if changed:
        raise CovenError("; ".join(changed) + "; ownership record retained")
    (home / OWNERSHIP).unlink()
    print("Coven-owned native Codex content removed")


@contextmanager
def _locked(home: Path) -> Iterator[None]:
    home.mkdir(parents=True, exist_ok=True)
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError as error:
        raise CovenError("another Coven Codex setup is running") from error
    finally:
        os.close(fd)


def _native_listing(root: Path, *, market: bool, plugin: bool) -> list[str]:
    lines = [f"  marketplace {MARKET} from {root}"] if market else []
    return [*lines, f"  plugin {PLUGIN}"] if plugin else lines


def _file_listing(home: Path, roles: frozenset[str]) -> list[str]:
    lines = [f"  role file {home / 'agents' / name}" for name in sorted(roles)]
    return [*lines, f"  ownership record {home / OWNERSHIP}"]


def _install_preview(home: Path) -> list[str]:
    root = (paths.root() / "codex/content").resolve()
    return [
        "Would install Coven native Codex development content",
        f"Codex config directory: {home}",
        *_native_listing(root, market=True, plugin=True),
        *_file_listing(home, ROLE_FILES),
        "Identical resources already present are kept and not owned",
    ]


def _undo_preview(home: Path) -> list[str]:
    lines = [
        "Would undo Coven-owned native Codex content",
        f"Codex config directory: {home}",
    ]
    owned = Ownership.load(home)
    if owned is None:
        return [*lines, NO_RECORD]
    return [
        *lines,
        *_native_listing(owned.recorded, market=owned.market, plugin=owned.plugin),
        *_file_listing(home, owned.roles),
        "Changed resources are preserved",
    ]


@dataclass(frozen=True)
class _Sandbox:
    """What gets out of the sandbox of a session here, and whether doctor fails for it."""

    lines: list[str]
    failed: bool
    shell_is_safe: bool  # no session chooses or changes what starts the hooks; False if unknown


def _sandbox_report(home: Path) -> _Sandbox:
    folder = Path.cwd()
    shell, checked = None, False
    try:
        # coven's plugin is installed, so Codex may run its hook, rule or no rule.
        shell = store_rules.shell_problem(home, folder)
        checked = True
        lines, failed = store_rules.report(home, folder, pinned.pinned_coven())
    except CovenError as error:
        lines, failed = [f"Store writes: unknown; {error}"], True
    if shell:
        return _Sandbox([shell, *lines], failed=True, shell_is_safe=False)
    return _Sandbox(lines, failed, shell_is_safe=checked)


@dataclass(frozen=True)
class _Hooks:
    """Why sessions would not get what each hook of the plugin gives, one line per reason."""

    memory: list[str]
    roles: list[str]
    guard: list[str]
    state: HookState | None  # None when Codex did not say


def _plugin_hooks(home: Path, package: Path) -> _Hooks:
    memory, roles, guard = [], [], []
    if python := store_rules.python_problem():  # the hooks start with the pinned PATH
        until = f"until the first one there is {store_rules.PYTHON_NEEDED}"
        memory.append(f"{python}; the hook skips the memory block {until}")
        roles.append(f"{python}; no role is recorded {until}")
        guard.append(f"{python}; the guard hook refuses every call {until}")
    try:
        expected = hook_state.expected_keys(package)
        recorders = hook_state.expected_keys(package, ROLE_HOOK)
        state = hook_state.load(home, (home, Path.cwd()))
    except CovenError as error:
        silent = f"Codex did not say which hooks it runs: {error}"
        return _Hooks([*memory, silent], [*roles, silent], [*guard, silent], None)
    guards = [key for key in expected if GUARD_EVENT in key]
    others = [key for key in expected if key not in guards and key not in recorders]
    memory += hook_state.problems(state, others)
    roles += hook_state.problems(state, recorders)
    guard += hook_state.problems(state, guards)
    return _Hooks(memory, roles, guard, state)


def _records_problem() -> str | None:
    """Why no hook could write the role of a session down; None when one could. The hook makes the
    folder when it needs it, so without one the nearest folder above it counts."""
    folder = paths.config_dir() / ROLE_RECORDS
    nearest = next(place for place in (folder, *folder.parents) if os.path.lexists(place))
    try:
        with tempfile.TemporaryFile(dir=nearest):  # leaves nothing behind
            return None
    except OSError as error:
        return (
            f"coven cannot write in {nearest} ({error.strerror}), where the hook records the roles"
        )


@dataclass(frozen=True)
class _Roles:
    """Whether the role of a session is written down, and whether doctor fails for it."""

    lines: list[str]
    failed: bool


def _roles_report(hooks: _Hooks, *, shell_is_safe: bool, managed_is_right: bool) -> _Roles:
    # What stops the managed copy as it stops the hook of the plugin.
    shared = [*([] if shell_is_safe else [OPEN_SHELL]), *filter(None, [_records_problem()])]
    if not (problems := [*hooks.roles, *shared]):
        return _Roles(["Session roles: recorded in sessions started from now on"], failed=False)
    by_managed = managed_is_right and not shared
    title = ROLES_BY_MANAGED if by_managed else "Session roles: not recorded"
    return _Roles([title, *problems], failed=True)


@dataclass(frozen=True)
class _Guard:
    """What stands between a session and production, and whether doctor fails for it."""

    lines: list[str]
    failed: bool
    managed_is_right: bool


def _guard_report(hooks: _Hooks, package: Path, *, shell_is_safe: bool) -> _Guard:
    shell = [] if shell_is_safe else [OPEN_SHELL]
    if plugin := [*hooks.guard, *shell]:
        lines = ["Guard hook: not active", *plugin]
    else:
        lines = [
            "Guard hook: active in sessions started from now on, but it can be skipped",
            GUARD_SKIPPED_BY,
        ]
    if hooks.state is None:
        copy, changed = _Managed(["Managed guard hook: unknown"], is_right=False, failed=True), []
    else:
        copy = _managed_report(hooks.state.requirements, package, shell)
        changed = _changed_calls(hooks.state)
    off, broken = _guard_off()
    verdict = BEST_EFFORT if copy.is_right and off is None else UNGUARDED
    return _Guard(
        [*lines, *copy.lines, *filter(None, [off]), verdict, *changed],
        failed=bool(plugin) or copy.failed or broken,
        managed_is_right=copy.is_right,
    )


def _guard_off() -> tuple[str | None, bool]:
    """Why the hooks let production calls through, None when they do not; and whether doctor fails
    for it. To have set up no guard is a choice."""
    try:
        hook = guard.load_guard()
        switch = guard.run_with_deadline(lambda: guard_switch(hook))
    except CovenError as error:
        return f"Production guard: unknown; {one_line(str(error), 2 * DETAIL_LIMIT)}", True
    if switch.off is None:
        return None, False
    line = f"Production guard: off ({one_line(switch.off, 2 * DETAIL_LIMIT)})"
    if switch.forgotten:
        return f"{line}, though guard.json is committed; {SETUP_FIX}", True
    return f"{line}, so the hooks let production calls through", False


@dataclass(frozen=True)
class _Managed:
    """What doctor says of the managed copy."""

    lines: list[str]
    is_right: bool
    failed: bool  # a copy that was never installed is not right, and no failure either


def _managed_report(
    requirements: Mapping[str, object] | None, package: Path, shell: list[str]
) -> _Managed:
    try:
        installed = managed.is_installed(requirements) or managed.is_on_disk(managed.ROOT)
    except CovenError as error:
        return _Managed([f"Managed guard hook: unknown; {error}"], is_right=False, failed=True)
    differs = managed.problems(requirements, package, managed.ROOT) if installed else []
    python = managed.python_problem()
    found = [*([python] if python else []), *differs, *(shell if installed else [])]
    if installed and not found:
        active = "Managed guard hook: active in sessions started from now on"
        return _Managed([active], is_right=True, failed=False)
    lines = [f"Managed guard hook: {'has problems' if installed else 'not installed'}", *found]
    if python is None and (differs or not installed):
        lines += _install_managed(package)
    return _Managed(lines, is_right=False, failed=installed)


def _install_managed(package: Path) -> list[str]:
    """How a person installs the managed copy or brings it up to date; coven never runs this."""
    theirs = managed.holds_other_text(managed.ROOT)
    lines = [
        SECRETS_TOO,
        "To install or update it, read this command and run it:",
        managed.install_command(package, write_file=not theirs),
    ]
    if unreadable := managed.unreadable_file(managed.ROOT):
        lines.append(f"The command leaves that file alone. {unreadable}")
    elif theirs:
        lines += [
            f"{managed.ROOT / managed.FILE} holds another text, which that command leaves alone. "
            "After the command, merge this into it:",
            managed.REQUIREMENTS.removesuffix("\n"),
            managed.MERGE_ADVICE,
        ]
    return lines


def _changed_calls(state: HookState) -> list[str]:
    """What can make a call do something else than the call the guard judged."""
    keys = dict.fromkeys(key for keys in state.rewriters.values() for key in keys)
    return [
        *(f"{one_line(key)} can change a call after coven judged it" for key in keys),
        *(
            f"commands in {one_line(str(folder))} get their own {one_line(', '.join(names))}"
            for folder, names in state.variables.items()
            if names
        ),
    ]


def _after_install(home: Path) -> None:
    print(
        "Codex runs coven's hooks only after you review them, so sessions are not guarded until "
        "reviewed: open codex, run /hooks and review coven's hooks. Sessions already open stay as "
        "they are."
    )
    # The install has worked by now: a report that cannot be made must not read as a failed setup.
    try:
        lines = _sandbox_report(home).lines
    except (OSError, UnicodeDecodeError) as error:
        lines = [f"Store writes: unknown; {error}"]
    print("\n".join(lines))


def _after_undo(home: Path) -> None:
    rules = store_rules.rules_file(home)
    if rules.exists():
        print(f"The rules file is yours; to remove it: rm {shlex.quote(str(rules))}")
    # The undo has worked by now, so a folder that is closed to this user is no failure of it.
    try:
        there = managed.is_on_disk(managed.ROOT)
    except CovenError as error:
        print(error)
        return
    if there:
        remove_file, remove_copy = managed.removal_commands()
        if managed.holds_other_text(managed.ROOT):
            remove_file = f"take coven's lines out of {managed.ROOT / managed.FILE}"
        print(
            "The managed guard hook is root's and stays. After this undo doctor no longer checks "
            "it, so an old copy stays in use until you remove it, in this order:"
        )
        print(f"{remove_file}\n{remove_copy}")


def setup(*, yes: bool, undo: bool) -> int:
    home = _home()
    try:
        if not yes:
            preview = _undo_preview(home) if undo else _install_preview(home)
            print("\n".join([*preview, "Use --yes to apply"]))
            return 0
        if undo and not home.exists():
            print(NO_RECORD)
            return 0
        with _locked(home):
            if undo:
                _undo(home)
                _after_undo(home)
            else:
                _install(home)
                _after_install(home)
    except (OSError, UnicodeDecodeError) as error:
        raise CovenError(f"native Codex setup failed: {error}") from error
    return 0


def doctor() -> int:
    home = _home()
    try:
        source = Source.load()
        if not home.is_dir():
            raise CovenError("Codex configuration directory missing; run setup")
        owned = Ownership.load(home)
        if owned is not None and owned.source != source:
            raise CovenError(
                f"native package changed; undo before setup: run {UNDO}"
                f" (the record belongs to {owned.source.root})"
            )
        _minimum(home)
        _ready(home, source, owns_plugin=owned is not None and owned.plugin)
        print("Coven native Codex local development configuration ready")
        package = source.root / PACKAGE
        hooks = _plugin_hooks(home, package)
        if hooks.memory:
            print("\n".join(["Shared memory: not active", *hooks.memory]))
        else:
            print("Shared memory: active in sessions started from now on")
        if not store_rules.has_git():  # the hook still gives the memory, under another name
            print(
                f"no git in {store_rules.SEARCHED}, so the memory block names the project by its "
                "folder"
            )
        sandbox = _sandbox_report(home)
        guarded = _guard_report(hooks, package, shell_is_safe=sandbox.shell_is_safe)
        roles = _roles_report(
            hooks,
            shell_is_safe=sandbox.shell_is_safe,
            managed_is_right=guarded.managed_is_right,
        )
        # The reasons of the roles and of the guard point at the lines of the sandbox above them.
        print("\n".join([*sandbox.lines, *roles.lines, *guarded.lines]))
    except (OSError, UnicodeDecodeError) as error:
        raise CovenError(f"native Codex doctor failed: {error}") from error
    print("Persistent GM/PM: unsupported")
    return 1 if hooks.memory or roles.failed or sandbox.failed or guarded.failed else 0
