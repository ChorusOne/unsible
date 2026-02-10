class LookupBase:
    def __init__(self):
        self._options = {}

    def set_options(self, var_options=None, direct=None):
        if var_options:
            self._options.update(var_options)
        if direct:
            self._options.update(direct)

    def get_option(self, option):
        return self._options.get(option)

    def run(self, terms, variables=None, **kwargs):
        raise NotImplementedError("Subclasses must implement run()")
