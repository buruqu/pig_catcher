"""数据库迁移注册表。"""

from .model import Migration
from .v0001_initial import MIGRATION_0001
from .v0002_asset_media_and_collections import MIGRATION_0002
from .v0003_catching_query_indexes import MIGRATION_0003
from .v0004_cooking_and_economy_indexes import MIGRATION_0004
from .v0005_social_ranking_and_global_records import MIGRATION_0005
from .v0006_food_effect_queue import MIGRATION_0006
from .v0007_paired_six_star_recipes import MIGRATION_0007
from .v0008_catch_quota_bonuses import MIGRATION_0008
from .v0009_player_restrictions import MIGRATION_0009
from .v0010_split_social_blacklists import MIGRATION_0010
from .v0011_pig_alternate_image import MIGRATION_0011
from .v0012_pig_display_variant import MIGRATION_0012
from .v0013_quota_window_boosts import MIGRATION_0013
from .v0014_batch_keep_highest import MIGRATION_0014
from .v0015_admin_commands import MIGRATION_0015
from .v0016_alphanumeric_short_codes import MIGRATION_0016
from .v0017_automatic_regulation import MIGRATION_0017
from .v0018_food_effect_rebalance import MIGRATION_0018
from .v0019_six_ways_effect_repair import MIGRATION_0019
from .v0020_food_effect_expansion import MIGRATION_0020
from .v0021_pig_cookie_effect_repair import MIGRATION_0021
from .v0022_group_food_effects import MIGRATION_0022
from .v0023_six_star_food_guarantees import MIGRATION_0023
from .v0024_quick_eat_and_item_queue import MIGRATION_0024
from .v0025_armed_item_last_use import MIGRATION_0025
from .v0026_six_star_progress import MIGRATION_0026
from .v0027_transfer_events_system_gift import MIGRATION_0027
from .v0028_pig_nose_extra_catch import MIGRATION_0028
from .v0029_asamu_auto_gift_rebalance import MIGRATION_0029
from .v0030_catch_quota_covering_index import MIGRATION_0030
from .v0031_asset_favorites import MIGRATION_0031
from .v0032_group_techniques import MIGRATION_0032
from .v0033_food_roulette_rebalance import MIGRATION_0033
from .v0034_player_food_effect_source_repair import MIGRATION_0034
from .v0035_achievement_system import MIGRATION_0035
from .v0036_weekly_competitions import MIGRATION_0036
from .v0037_dispatch import MIGRATION_0037
from .v0038_tours import MIGRATION_0038
from .v0039_battles import MIGRATION_0039
from .v0040_activity_achievements import MIGRATION_0040
from .v0041_pig_display_tags import MIGRATION_0041
from .v0042_asset_code_lifecycle import MIGRATION_0042
from .v0043_reward_coupon_bag import MIGRATION_0043
from .v0044_round9_food_effects import MIGRATION_0044
from .v0045_economy_template_balance import MIGRATION_0045
from .v0046_achievement_badge_showcase import MIGRATION_0046
from .v0047_upgrade_level_10 import MIGRATION_0047
from .v0048_feature_tool_store_ledger import MIGRATION_0048
from .v0049_battle_quota_reset import MIGRATION_0049
from .v0050_battle_loot_total import MIGRATION_0050
from .v0051_battle_rule_v3 import MIGRATION_0051
from .v0052_battle_rule_v4 import MIGRATION_0052
from .v0053_battle_rule_v5 import MIGRATION_0053
from .v0054_battle_rule_v6 import MIGRATION_0054
from .v0055_battle_rule_v7 import MIGRATION_0055
from .v0056_launch_campaign_and_social_limits import MIGRATION_0056
from .v0057_battle_rule_v8 import MIGRATION_0057
from .v0058_battle_rule_v9 import MIGRATION_0058
from .v0059_battle_rule_v10 import MIGRATION_0059
from .v0060_battle_rule_v11 import MIGRATION_0060
from .v0061_window_mechanics_battle_v12 import MIGRATION_0061
from .v0062_battle_rule_v13 import MIGRATION_0062
from .v0063_battle_rule_v14 import MIGRATION_0063
from .v0064_battle_rule_v15 import MIGRATION_0064
from .v0065_red_packets_campaigns import MIGRATION_0065
from .v0066_weekly_transition import MIGRATION_0066
from .v0067_food_quota_social_balance import MIGRATION_0067
from .v0068_mirror_foods import MIGRATION_0068
from .v0069_mirror_battle_v17 import MIGRATION_0069
from .v0070_feast_chains import MIGRATION_0070
from .v0071_firefly_battle_v18 import MIGRATION_0071
from .v0072_feast_balance import MIGRATION_0072
from .v0073_battle_v19 import MIGRATION_0073
from .v0074_battle_v20 import MIGRATION_0074
from .v0075_battle_v21 import MIGRATION_0075
from .v0076_battle_v22 import MIGRATION_0076
from .v0077_battle_v23 import MIGRATION_0077
from .v0078_battle_v24 import MIGRATION_0078
from .v0079_battle_v25 import MIGRATION_0079
from .v0080_retire_materials import MIGRATION_0080
from .v0081_battle_v26 import MIGRATION_0081
from .v0082_battle_v27 import MIGRATION_0082
from .v0083_battle_v28 import MIGRATION_0083
from .v0084_battle_v29 import MIGRATION_0084
from .v0085_sp_tour import MIGRATION_0085
from .v0086_tour_tickets import MIGRATION_0086
from .v0087_sp_desserts import MIGRATION_0087
from .v0088_admin_sp import MIGRATION_0088
from .v0089_pig_editions import MIGRATION_0089
from .v0090_mirrors import MIGRATION_0090
from .v0091_mini_mirror import MIGRATION_0091
from .v0092_band_birthdays import MIGRATION_0092

MIGRATIONS: tuple[Migration, ...] = (
    MIGRATION_0001,
    MIGRATION_0002,
    MIGRATION_0003,
    MIGRATION_0004,
    MIGRATION_0005,
    MIGRATION_0006,
    MIGRATION_0007,
    MIGRATION_0008,
    MIGRATION_0009,
    MIGRATION_0010,
    MIGRATION_0011,
    MIGRATION_0012,
    MIGRATION_0013,
    MIGRATION_0014,
    MIGRATION_0015,
    MIGRATION_0016,
    MIGRATION_0017,
    MIGRATION_0018,
    MIGRATION_0019,
    MIGRATION_0020,
    MIGRATION_0021,
    MIGRATION_0022,
    MIGRATION_0023,
    MIGRATION_0024,
    MIGRATION_0025,
    MIGRATION_0026,
    MIGRATION_0027,
    MIGRATION_0028,
    MIGRATION_0029,
    MIGRATION_0030,
    MIGRATION_0031,
    MIGRATION_0032,
    MIGRATION_0033,
    MIGRATION_0034,
    MIGRATION_0035,
    MIGRATION_0036,
    MIGRATION_0037,
    MIGRATION_0038,
    MIGRATION_0039,
    MIGRATION_0040,
    MIGRATION_0041,
    MIGRATION_0042,
    MIGRATION_0043,
    MIGRATION_0044,
    MIGRATION_0045,
    MIGRATION_0046,
    MIGRATION_0047,
    MIGRATION_0048,
    MIGRATION_0049,
    MIGRATION_0050,
    MIGRATION_0051,
    MIGRATION_0052,
    MIGRATION_0053,
    MIGRATION_0054,
    MIGRATION_0055,
    MIGRATION_0056,
    MIGRATION_0057,
    MIGRATION_0058,
    MIGRATION_0059,
    MIGRATION_0060,
    MIGRATION_0061,
    MIGRATION_0062,
    MIGRATION_0063,
    MIGRATION_0064,
    MIGRATION_0065,
    MIGRATION_0066,
    MIGRATION_0067,
    MIGRATION_0068,
    MIGRATION_0069,
    MIGRATION_0070,
    MIGRATION_0071,
    MIGRATION_0072,
    MIGRATION_0073,
    MIGRATION_0074,
    MIGRATION_0075,
    MIGRATION_0076,
    MIGRATION_0077,
    MIGRATION_0078,
    MIGRATION_0079,
    MIGRATION_0080,
    MIGRATION_0081,
    MIGRATION_0082,
    MIGRATION_0083,
    MIGRATION_0084,
    MIGRATION_0085,
    MIGRATION_0086,
    MIGRATION_0087,
    MIGRATION_0088,
    MIGRATION_0089,
    MIGRATION_0090,
    MIGRATION_0091,
    MIGRATION_0092,
)

__all__ = ["MIGRATIONS", "Migration"]
