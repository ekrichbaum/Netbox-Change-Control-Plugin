from contextlib import contextmanager


@contextmanager
def deactivate_branch():
    yield
