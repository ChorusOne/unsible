from dataclasses import dataclass
from typing import Any, Callable

from .assert_mod import AssertArgs, AssertResult
from .command import CommandArgs, CommandResult
from .copy import CopyArgs, CopyResult
from .debug import DebugArgs, DebugResult
from .docker_container_info import DockerContainerInfoArgs, DockerContainerInfoResult
from .fail import FailArgs, FailResult
from .file import FileArgs, FileResult
from .find import FindArgs, FindResult
from .get_url import GetUrlArgs, GetUrlResult
from .hostname import HostnameArgs, HostnameResult
from .include_vars import IncludeVarsArgs, IncludeVarsResult
from .lineinfile import LineinfileArgs, LineinfileResult
from .parted import PartedArgs, PartedResult
from .postgresql_ping import PostgresqlPingArgs, PostgresqlPingResult
from .script import ScriptArgs, ScriptResult
from .service_facts import ServiceFactsArgs
from .set_fact import SetFactArgs
from .shell import ShellArgs, ShellResult
from .slurp import SlurpArgs, SlurpResult
from .stat import StatArgs, StatResult
from .systemd import SystemdArgs, SystemdResult
from .template import TemplateArgs, TemplateResult

__all__ = [
    "AssertArgs",
    "AssertResult",
    "DebugArgs",
    "DebugResult",
    "FailArgs",
    "FailResult",
    "CommandArgs",
    "CommandResult",
    "ShellArgs",
    "ShellResult",
    "CopyArgs",
    "CopyResult",
    "TemplateArgs",
    "TemplateResult",
    "ScriptArgs",
    "ScriptResult",
    "FileArgs",
    "FileResult",
    "FindArgs",
    "FindResult",
    "SetFactArgs",
    "ServiceFactsArgs",
    "IncludeVarsArgs",
    "IncludeVarsResult",
    "StatArgs",
    "StatResult",
    "SlurpArgs",
    "SlurpResult",
    "SystemdArgs",
    "SystemdResult",
    "HostnameArgs",
    "HostnameResult",
    "ModuleInfo",
    "MODULE_REGISTRY",
    "MODULE_RETURN_TYPES",
    "get_module_info",
]


def _field_names(cls: Any) -> set[str]:
    return set(cls.__annotations__.keys())


@dataclass(frozen=True, slots=True)
class ModuleInfo:
    args_type: type
    result_fields: set[str] | None = None
    condition_fields: set[str] | None = None
    string_args: Callable[[str], dict[str, Any]] | None = None
    namespace: str | None = None


def get_module_info(module: str) -> ModuleInfo | None:
    info = MODULE_REGISTRY.get(module)
    if info:
        return info
    for name, info in MODULE_REGISTRY.items():
        if info.namespace and f"{info.namespace}.{name}" == module:
            return info
    return None


MODULE_REGISTRY: dict[str, ModuleInfo] = {
    "assert": ModuleInfo(
        args_type=AssertArgs,
        result_fields=_field_names(AssertResult),
        condition_fields={"that"},
    ),
    "debug": ModuleInfo(
        args_type=DebugArgs,
        result_fields=_field_names(DebugResult),
    ),
    "fail": ModuleInfo(
        args_type=FailArgs,
        result_fields=_field_names(FailResult),
    ),
    "command": ModuleInfo(
        args_type=CommandArgs,
        result_fields=_field_names(CommandResult),
        string_args=lambda s: {"_raw_params": s},
    ),
    "shell": ModuleInfo(
        args_type=ShellArgs,
        result_fields=_field_names(ShellResult),
        string_args=lambda s: {"_raw_params": s},
    ),
    "copy": ModuleInfo(
        args_type=CopyArgs,
        result_fields=_field_names(CopyResult),
    ),
    "template": ModuleInfo(
        args_type=TemplateArgs,
        result_fields=_field_names(TemplateResult),
    ),
    "script": ModuleInfo(
        args_type=ScriptArgs,
        result_fields=_field_names(ScriptResult),
        string_args=lambda s: {"src": s},
    ),
    "file": ModuleInfo(
        args_type=FileArgs,
        result_fields=_field_names(FileResult),
    ),
    "find": ModuleInfo(
        args_type=FindArgs,
        result_fields=_field_names(FindResult),
    ),
    "set_fact": ModuleInfo(
        args_type=SetFactArgs,
        # set_fact is purposely ignored -- it can return anything
    ),
    "service_facts": ModuleInfo(
        args_type=ServiceFactsArgs,
        result_fields={"services"},
    ),
    "include_vars": ModuleInfo(
        args_type=IncludeVarsArgs,
        result_fields=_field_names(IncludeVarsResult),
    ),
    "stat": ModuleInfo(
        args_type=StatArgs,
        result_fields=_field_names(StatResult),
    ),
    "slurp": ModuleInfo(
        args_type=SlurpArgs,
        result_fields=_field_names(SlurpResult),
    ),
    "systemd": ModuleInfo(
        args_type=SystemdArgs,
        result_fields=_field_names(SystemdResult),
    ),
    "hostname": ModuleInfo(
        args_type=HostnameArgs,
        result_fields=_field_names(HostnameResult),
    ),
    "get_url": ModuleInfo(
        args_type=GetUrlArgs,
        result_fields=_field_names(GetUrlResult),
    ),
    "lineinfile": ModuleInfo(
        args_type=LineinfileArgs,
        result_fields=_field_names(LineinfileResult),
    ),
    "parted": ModuleInfo(
        args_type=PartedArgs,
        result_fields=_field_names(PartedResult),
    ),
    "docker_container_info": ModuleInfo(
        args_type=DockerContainerInfoArgs,
        result_fields=_field_names(DockerContainerInfoResult),
    ),
    "postgresql_ping": ModuleInfo(
        args_type=PostgresqlPingArgs,
        result_fields=_field_names(PostgresqlPingResult),
        namespace="community.postgresql",
    ),
}

MODULE_RETURN_TYPES: dict[str, set[str]] = {}
for _name, _info in MODULE_REGISTRY.items():
    if _info.result_fields:
        MODULE_RETURN_TYPES[_name] = _info.result_fields
        if _info.namespace:
            MODULE_RETURN_TYPES[f"{_info.namespace}.{_name}"] = _info.result_fields
MODULE_RETURN_TYPES["uri"] = {"content", "status", "json"}  # TODO
