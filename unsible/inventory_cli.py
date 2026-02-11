#!/usr/bin/env python3
import argparse
import json
import os
import sys

from unsible.ansible_config import find_ansible_cfg, parse_ansible_cfg
from unsible.inventory import (
    HashBehaviour,
    get_merged_host_vars,
    load_inventory_with_limit,
)


def main():
    parser = argparse.ArgumentParser(
        description="Show Ansible inventory information", formatter_class=argparse.RawDescriptionHelpFormatter
    )

    parser.add_argument(
        "-i", "--inventory", default="inventory.ini", help="Inventory file or directory (default: inventory.ini)"
    )
    parser.add_argument("--list", action="store_true", help="Output all hosts info in JSON format")
    parser.add_argument("-l", "--limit", help="Limit results to specific host")

    args = parser.parse_args()

    inventory_path = args.inventory

    if not (os.path.exists(inventory_path) and (os.path.isfile(inventory_path) or os.path.isdir(inventory_path))):
        print(f"Error: Inventory not found: {inventory_path}", file=sys.stderr)
        sys.exit(1)

    if args.list:
        limit_host = args.limit

        hash_behaviour = HashBehaviour.REPLACE
        cfg_path = find_ansible_cfg(inventory_path)
        if cfg_path:
            cfg = parse_ansible_cfg(cfg_path)
            if cfg.get("hash_behaviour") == "merge":
                hash_behaviour = HashBehaviour.MERGE

        inv = load_inventory_with_limit(inventory_path, limit=limit_host, hash_behaviour=hash_behaviour)

        if limit_host and limit_host not in inv.hosts:
            if not inv.hosts:
                print(f"Error: Limit '{limit_host}' matched no hosts", file=sys.stderr)
                sys.exit(1)
            else:
                print(f"Error: Host '{limit_host}' not found in inventory", file=sys.stderr)
                sys.exit(1)

        output = {}

        for group_name, hosts in inv.groups.items():
            if limit_host:
                if limit_host not in hosts:
                    continue
                filtered_hosts = [limit_host]
            else:
                filtered_hosts = hosts if hosts else []

            output[group_name] = {"hosts": filtered_hosts}
            if group_name in inv.group_vars:
                output[group_name]["vars"] = inv.group_vars[group_name]

        merged_hostvars = {}
        hosts_to_process = [limit_host] if limit_host else inv.hosts

        for host in hosts_to_process:
            merged_hostvars[host] = get_merged_host_vars(inv, host)

        output["_meta"] = {"hostvars": merged_hostvars, "groupvars": inv.group_vars}

        print(json.dumps(output, indent=True))
    else:
        parser.print_help()
        sys.exit(1)


def cli():
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nInterrupted by user", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    cli()
