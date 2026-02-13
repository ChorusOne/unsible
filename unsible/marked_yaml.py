import functools
from pathlib import Path
from typing import Any, TypeAlias

import jmespath
import jmespath.functions
import yaml as pyyaml
import yaml.parser


class MarkedStr(str):
    mark: pyyaml.Mark
    end_mark: pyyaml.Mark

    def __new__(cls, value, mark, end_mark):
        obj = str.__new__(cls, value)
        obj.mark = mark
        obj.end_mark = end_mark
        return obj

    def __copy__(self):
        return MarkedStr(str(self), self.mark, self.end_mark)

    def __deepcopy__(self, memo):
        return MarkedStr(str(self), self.mark, self.end_mark)

    def __reduce__(self):
        return (MarkedStr, (str(self), self.mark, self.end_mark))


class MarkedInt(int):
    mark: pyyaml.Mark
    raw: str

    def __new__(cls, value, mark, raw):
        obj = int.__new__(cls, value)
        obj.mark = mark
        obj.raw = raw
        return obj

    def __copy__(self):
        return MarkedInt(int(self), self.mark, self.raw)

    def __deepcopy__(self, memo):
        return MarkedInt(int(self), self.mark, self.raw)

    def __reduce__(self):
        return (MarkedInt, (int(self), self.mark, self.raw))


class MarkedFloat(float):
    mark: pyyaml.Mark
    raw: str

    def __new__(cls, value, mark, raw):
        obj = float.__new__(cls, value)
        obj.mark = mark
        obj.raw = raw
        return obj

    def __copy__(self):
        return MarkedFloat(float(self), self.mark, self.raw)

    def __deepcopy__(self, memo):
        return MarkedFloat(float(self), self.mark, self.raw)

    def __reduce__(self):
        return (MarkedFloat, (float(self), self.mark, self.raw))


MarkedKey: TypeAlias = MarkedStr | MarkedInt | MarkedFloat
MarkedValue: TypeAlias = "MarkedStr | MarkedInt | MarkedFloat | MarkedDict | bool | list | None"


class MarkedDict(dict):
    mark: pyyaml.Mark
    end_mark: pyyaml.Mark
    source_lines: tuple[str, ...]

    def __init__(self, value, mark, end_mark, source_lines):
        super().__init__(value)
        self.mark = mark
        self.end_mark = end_mark
        self.source_lines = source_lines

    # TODO: this str is because we inject data into the
    # MarkedDict with the task, which has more downstream hacky effects
    # it should be removed
    def __getitem__(self, key: str | MarkedKey) -> Any:
        return super().__getitem__(key)

    def __setitem__(self, key: str | MarkedKey, value: Any) -> None:
        super().__setitem__(key, value)

    def get(self, key: str | MarkedKey, default: Any = None) -> Any:
        return super().get(key, default)

    def __copy__(self):
        return MarkedDict(dict(self), self.mark, self.end_mark, self.source_lines)

    def __deepcopy__(self, memo):
        import copy

        return MarkedDict(
            {copy.deepcopy(k, memo): copy.deepcopy(v, memo) for k, v in self.items()},
            self.mark,
            self.end_mark,
            self.source_lines,
        )

    def __reduce__(self):
        return (MarkedDict, (dict(self), self.mark, self.source_lines))


jmespath.functions.TYPES_MAP["MarkedStr"] = "string"
jmespath.functions.TYPES_MAP["MarkedInt"] = "number"
jmespath.functions.TYPES_MAP["MarkedFloat"] = "number"
jmespath.functions.TYPES_MAP["MarkedDict"] = "object"
jmespath.functions.REVERSE_TYPES_MAP["string"] += ("MarkedStr",)
jmespath.functions.REVERSE_TYPES_MAP["number"] += ("MarkedInt", "MarkedFloat")
jmespath.functions.REVERSE_TYPES_MAP["object"] += ("MarkedDict",)


class UnsibleLoader(pyyaml.CSafeLoader):
    _source_lines: tuple[str, ...]

    def __init__(self, stream):
        if hasattr(stream, "read"):
            content = stream.read()
            stream.seek(0)
            self._source_lines = tuple(content.splitlines())
        elif isinstance(stream, str):
            self._source_lines = tuple(stream.splitlines())
        else:
            self._source_lines = ()
        super().__init__(stream)
        self.add_constructor("tag:yaml.org,2002:map", type(self).construct_yaml_map)

    def construct_object(self, node: pyyaml.Node, deep: bool = False) -> Any:
        obj = super().construct_object(node, deep=deep)
        mark: pyyaml.Mark = node.start_mark
        match obj:
            case bool():
                return obj
            case str():
                return MarkedStr(obj, mark, node.end_mark)
            case int():
                return MarkedInt(obj, mark, node.value)
            case float():
                return MarkedFloat(obj, mark, node.value)
        return obj

    def construct_yaml_map(self, node: pyyaml.MappingNode) -> Any:
        from unsible.errors import YamlParseError

        for key_node, _ in node.value:
            if isinstance(key_node, pyyaml.MappingNode) and key_node.flow_style:
                error_msg = _format_unquoted_template_error(
                    key_node.start_mark.name,
                    key_node.start_mark.line,
                    key_node.start_mark.column,
                    self._source_lines,
                )
                if error_msg:
                    raise YamlParseError(error_msg)
            elif not isinstance(key_node, pyyaml.ScalarNode):
                raise YamlParseError(
                    f"YAML parsing error in {key_node.start_mark.name}:"
                    f"{key_node.start_mark.line + 1}:{key_node.start_mark.column + 1}\n"
                    f"Found unhashable key of type {type(key_node).__name__}"
                )

        end_line = node.end_mark.line if node.end_mark else (node.start_mark.line + 1)
        source_lines = self._source_lines[node.start_mark.line : end_line]
        data = MarkedDict({}, node.start_mark, node.end_mark, source_lines)
        yield data
        data.update(self.construct_mapping(node))


def _format_unquoted_template_error(
    filepath: str, line_idx: int, col: int, source_lines: tuple[str, ...]
) -> str | None:
    if line_idx >= len(source_lines):
        return None

    full_line = source_lines[line_idx].strip()
    if "{{" not in full_line or "}}" not in full_line:
        return None

    if ":" in full_line:
        parts = full_line.split(":", 1)
        if len(parts) == 2:
            key_part = parts[0].strip()
            value_part = parts[1].strip()
            good_example = f'{key_part}: "{value_part}"'
        else:
            good_example = f'"{full_line}"'
    else:
        good_example = f'"{full_line}"'

    return (
        f"YAML parsing error in {filepath}:{line_idx + 1}:{col + 1}\n"
        f"Found unquoted Jinja2 template: {full_line}\n\n"
        f"Hint: Template values must be quoted in YAML.\n"
        f"  Bad:  {full_line}\n"
        f"  Good: {good_example}"
    )


@functools.cache
def read_source_lines(filepath: str) -> tuple[str, ...]:
    with open(filepath) as f:
        return tuple(f.read().splitlines())


@functools.cache
def load_yaml_all(file_path: Path) -> list[Any]:
    from unsible.errors import YamlParseError

    try:
        with open(file_path) as f:
            return list(pyyaml.load_all(f, Loader=UnsibleLoader))
    except YamlParseError:
        raise
    except pyyaml.parser.ParserError as e:
        if e.context == "while parsing a block mapping" and e.problem_mark:
            source_lines = read_source_lines(str(file_path))
            error_msg = _format_unquoted_template_error(
                str(file_path), e.problem_mark.line, e.problem_mark.column, source_lines
            )
            if error_msg:
                raise YamlParseError(error_msg) from e
        raise YamlParseError(f"YAML parsing error in {file_path}: {e}") from e
    except pyyaml.YAMLError as e:
        raise YamlParseError(f"YAML parsing error in {file_path}: {e}") from e


@functools.cache
def load_yaml_vars_file_normalized(file_path: Path) -> Any:
    with file_path.open() as f:
        return pyyaml.load(f, Loader=pyyaml.CSafeLoader)


@functools.cache
def load_yaml_vars_file(file_path: str | Path) -> Any:
    return load_yaml_vars_file_normalized(Path(file_path).resolve())


@functools.cache
def load_yaml_file(file_path: str | Path) -> Any:
    path = Path(file_path).resolve()
    l = load_yaml_all(path)
    if len(l):
        return l[0]
    return None


@functools.cache
def load_yaml_file_all(file_path: str | Path) -> list:
    path = Path(file_path).resolve()
    return load_yaml_all(path)
