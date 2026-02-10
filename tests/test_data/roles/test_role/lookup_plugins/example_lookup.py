from ansible.plugins.lookup import LookupBase


class LookupModule(LookupBase):
    """
    Example lookup plugin for testing Unsible's plugin loading system.
    Returns transformed terms with access to variables.
    """

    def run(self, terms, variables=None, **kwargs):
        if variables is None:
            variables = {}

        results = []
        for term in terms:
            prefix = variables.get("lookup_prefix", "default")
            suffix = variables.get("lookup_suffix", "value")
            result = {
                "term": term,
                "prefix": prefix,
                "suffix": suffix,
                "transformed": f"{prefix}_{term}_{suffix}",
            }
            results.append(result)

        return results
