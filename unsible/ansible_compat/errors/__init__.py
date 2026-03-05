class AnsibleError(Exception):
    pass


class AnsibleFilterError(AnsibleError):
    pass


class AnsibleActionFail(AnsibleError):
    pass
