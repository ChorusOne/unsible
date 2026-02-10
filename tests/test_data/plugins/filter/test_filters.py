class FilterModule:
    def filters(self):
        return {
            "custom_upper": lambda x: str(x).upper(),
            "custom_prefix": lambda x, prefix="test": f"{prefix}:{x}",
            "custom_join": lambda items, sep=",": sep.join(str(i) for i in items),
        }
