class LookupModule:
    def set_options(self, var_options=None, direct=None):
        pass

    def run(self, terms, variables=None, **kwargs):
        return [{"server1": {"vendor": "vendor1", "location": "datacenter1"}}]
