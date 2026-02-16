from unsible.errors import Diagnostic


class Validator:
    def should_show(self, diagnostic: Diagnostic):
        return True

    def should_promote_to_error(self, diagnostic: Diagnostic):
        return False


def create_filter():
    return Validator()
