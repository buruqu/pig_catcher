"""背景偏好只切换已显示的装扮，不改变边框、奖励或展示物。"""

THEME_COMMAND_NAME = "pig-catcher.theme"
THEME_LABELS = {"classic": "经典", "stage": "舞台", "auto": "自动"}


def theme_mode(value: object) -> str:
    return value if isinstance(value, str) and value in THEME_LABELS else "stage"
