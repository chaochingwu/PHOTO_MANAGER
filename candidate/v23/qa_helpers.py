import os


def move_without_overwrite(a, b):
    # Non-Windows test double for the native Windows rename contract.
    if b.exists():
        raise FileExistsError(b)
    os.rename(a, b)
