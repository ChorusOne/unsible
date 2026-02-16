import configparser
import functools
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from unsible.inventory import HashBehaviour


@dataclass(frozen=True, slots=True)
class AnsibleConfig:
    hash_behaviour: HashBehaviour
    raw: dict[str, str]

    @staticmethod
    def from_playbook_dir(playbook_dir: str) -> "AnsibleConfig":
        cfg_path = find_ansible_cfg(playbook_dir)
        if not cfg_path:
            return AnsibleConfig(hash_behaviour=HashBehaviour.REPLACE, raw={})
        raw = parse_ansible_cfg(cfg_path)
        hb = HashBehaviour.MERGE if raw.get("hash_behaviour") == "merge" else HashBehaviour.REPLACE
        return AnsibleConfig(hash_behaviour=hb, raw=raw)


def find_ansible_cfg(start_path: str) -> Optional[Path]:
    current = Path(start_path).resolve()

    while current != current.parent:
        cfg_path = current / "ansible.cfg"
        if cfg_path.exists():
            return cfg_path
        current = current.parent

    home_cfg = Path.home() / ".ansible.cfg"
    if home_cfg.exists():
        return home_cfg

    return None


def parse_ansible_cfg(cfg_path: Path) -> dict[str, str]:
    config = configparser.ConfigParser()
    config.read(cfg_path)

    result = {}
    if "defaults" in config:
        for key in ["filter_plugins", "lookup_plugins", "action_plugins", "callback_plugins", "hash_behaviour"]:
            if key in config["defaults"]:
                result[key] = config["defaults"][key]

    return result


@functools.cache
def resolve_plugin_paths(playbook_dir: str, plugin_type: str = "filter") -> list[Path]:
    search_paths = []

    cfg_path = find_ansible_cfg(playbook_dir)
    if cfg_path:
        cfg_dir = cfg_path.parent
        config = parse_ansible_cfg(cfg_path)
        plugin_key = f"{plugin_type}_plugins"

        if plugin_key in config:
            plugin_path = config[plugin_key]
            if plugin_path.startswith("./") or plugin_path.startswith("../"):
                resolved = (cfg_dir / plugin_path).resolve()
            else:
                resolved = Path(plugin_path).expanduser()

            if resolved.exists():
                search_paths.append(resolved)

    current = Path(playbook_dir).resolve()
    while current != current.parent:
        plugins_dir = current / "plugins" / plugin_type
        if plugins_dir.exists() and plugins_dir not in search_paths:
            search_paths.append(plugins_dir)
            break
        current = current.parent

    alt_name = f"{plugin_type}_plugins"
    alt_dir = Path(playbook_dir) / alt_name
    if alt_dir.exists() and alt_dir not in search_paths:
        search_paths.append(alt_dir)

    home_plugins = Path.home() / ".ansible" / "plugins" / plugin_type
    if home_plugins.exists() and home_plugins not in search_paths:
        search_paths.append(home_plugins)

    return search_paths
