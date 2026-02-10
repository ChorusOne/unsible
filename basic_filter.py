from unsible.errors import Diagnostic


class Validator:
    def should_show(self, diagnostic: Diagnostic):
        return True


def create_filter():
    return Validator()
