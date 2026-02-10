from ansible.plugins.lookup import LookupBase


class LookupModule(LookupBase):
    """
    Global lookup plugin for testing playbook-level plugin discovery.
    """

    def run(self, terms, variables=None, **kwargs):
        return [f"global:{term}" for term in terms]
