"""藏品美食的身份与展示命名。食用后仍保留原实例和结算凭据。"""

import re

from .birthdays import BIRTHDAY_FOODS, cake_by_name
from .errors import SelectorValidationError
from .mirrors import ALICE_FOOD_ID
from .sp_desserts import DESSERT_BY_TEMPLATE

ALICE_IMAGE = "mirror_art/alice_dish.png"
ALICE_DURATION_MINUTES = 30
COLLECTIBLE_PREFIX = "藏品·"
ADMIN_FOOD_PREFIX = "猪管·"
COLLECTIBLE_LABEL = "藏品美食 · 已使用"
COLLECTIBLE_TEMPLATES = frozenset((*DESSERT_BY_TEMPLATE, ALICE_FOOD_ID, *BIRTHDAY_FOODS))
BIRTHDAY_ALIAS = "生日蛋糕"
BIRTHDAY_IMAGES = frozenset(f"birthday_art/{spec.identity}.png" for spec in BIRTHDAY_FOODS.values())


def split_birthday_name(name: str) -> tuple[str, str]:
    """展示年款可直接复制回详情、展示或食用指令。"""
    match = re.fullmatch(r"(\d{4})年·(.+生日蛋糕)", name)
    label, year = (match[2], match[1]) if match else (name, "")
    cake = cake_by_name(label)
    return (cake.food_name if cake else label), year


def food_label(template_id: str, name: str, *, admin: bool = False) -> str:
    """只换显示名，存档、赠送凭据和原名校验保持不变。"""
    cake = BIRTHDAY_FOODS.get(template_id)
    if cake and name == cake.food_name:
        name = cake.cake_name
    return ADMIN_FOOD_PREFIX + name if admin else name


def parse_collectible_reference(value: str) -> tuple[str, str | None] | None:
    """仅供详情与展示使用，完整实例号不进入可操作资产的短码解析。"""
    text = value.strip()
    if not text.startswith(COLLECTIBLE_PREFIX):
        return None
    name, mark, code = text.removeprefix(COLLECTIBLE_PREFIX).partition("#")
    if not name or (mark and not re.fullmatch(r"(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{16}|[0-9a-fA-F]{32})", code)):
        raise SelectorValidationError("请按 /美食背包 藏品 中的完整名称和编号查看。")
    return name.strip(), code.upper() or None
