class TaskDisabledException(Exception):
    pass


class CannotFindException(Exception):
    pass


class FinishedException(Exception):
    pass


class WaitFailedException(Exception):
    pass


class ForegroundLost(Exception):
    """The foreground-only task cannot safely continue sending input."""


class CaptureException(Exception):
    pass


class HotkeyConfigException(Exception):
    def __init__(self, key):
        self.key = key
        super().__init__(f"{key} is invalid, please check the hotkey config!")
