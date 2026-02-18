from unsible.rule import Rule, Severity

# Internal system warnings
NOT_IMPLEMENTED = Rule(
    id="not-implemented",
    severity=Severity.WARNING,
    description="Feature not yet implemented in Unsible",
)

# Template/variable errors
TEMPLATE_SYNTAX_ERROR = Rule(
    id="template-syntax-error",
    severity=Severity.ERROR,
    description="Jinja2 template syntax error",
)

UNDEFINED_VARIABLE = Rule(
    id="undefined-variable",
    severity=Severity.ERROR,
    description="Referenced variable is not defined",
)

# File/path errors
FILE_NOT_FOUND = Rule(
    id="file-not-found",
    severity=Severity.ERROR,
    description="Required file does not exist",
)

# Task configuration errors
INVALID_TASK = Rule(
    id="invalid-task",
    severity=Severity.ERROR,
    description="Task configuration is invalid",
)

INVALID_FIELD = Rule(
    id="invalid-field",
    severity=Severity.ERROR,
    description="Accessing a non-existent field on a variable",
)

STATIC_FAILURE = Rule(
    id="static-failure",
    severity=Severity.ERROR,
    description="Task will always fail with current configuration",
)

# Module/parameter validation
UNKNOWN_MODULE = Rule(
    id="unknown-module",
    severity=Severity.WARNING,
    description="Module is not recognized by Unsible",
)

UNKNOWN_PARAMETER = Rule(
    id="unknown-parameter",
    severity=Severity.WARNING,
    description="Parameter is not recognized for this module",
)

PARSE_ERROR = Rule(
    id="parse-error",
    severity=Severity.ERROR,
    description="Failed to parse YAML or task definition",
)

HANDLER_CONFLICT = Rule(
    id="handler-conflict",
    severity=Severity.WARNING,
    description="Handler name conflict or misuse",
)

UNKNOWN_HANDLER = Rule(
    id="unknown-handler",
    severity=Severity.ERROR,
    description="Notified handler name does not match any defined handler or listen topic",
)

UNNOTIFIED_HANDLER = Rule(
    id="unnotified-handler",
    severity=Severity.WARNING,
    description="Handler is defined but never notified",
)

HANDLER_NOTIFIES = Rule(
    id="handler-notifies",
    severity=Severity.WARNING,
    description="Handler uses notify to chain to another handler",
)

HANDLER_WHEN = Rule(
    id="handler-when",
    severity=Severity.WARNING,
    description="Handler has a 'when' condition that silently skips execution",
)

LOOP_VAR_SHADOWS = Rule(
    id="loop-var-shadows",
    severity=Severity.WARNING,
    description="Loop variable shadows an existing variable in scope",
)

UNUSED_REGISTERED_VAR = Rule(
    id="unused-registered-var",
    severity=Severity.WARNING,
    description="Registered variable is never referenced",
)
