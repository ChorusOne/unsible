from ansible.errors import AnsibleError


class FilterModule:
    def filters(self):
        return {
            "safe_divide": self.safe_divide,
            "ensure_list": self.ensure_list,
        }

    def safe_divide(self, value, divisor):
        if divisor == 0:
            raise AnsibleError("Division by zero")
        return value / divisor

    def ensure_list(self, value):
        if isinstance(value, list):
            return value
        return [value]
