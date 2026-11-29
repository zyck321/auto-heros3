# -*- coding: utf-8 -*-
"""Bridge action table: action verb -> (bridge command, ordered argument names).

B0.3: moved verbatim out of ``src/auto_heros3/mcp/server.py`` (pure data, no module
state).  Tool arguments arrive as a JSON object, so the bridge command line is built
from this table instead of relying on dict insertion order.
"""
from __future__ import annotations

# action -> (bridge command, ordered argument names).  Tool args arrive as a JSON object, so the
# command line must be built from this spec instead of relying on dict insertion order.
ACTION_SPECS = {
    'move': ('move_hero', ('hero', 'x', 'y', 'z')),
    'move_hero': ('move_hero', ('hero', 'x', 'y', 'z')),
    'build': ('build', ('town', 'id')),
    # 买宝物：魔法书(0) 和战争机器 攻城车(3)/弩车(4)/弹药车(5)/医疗帐篷(6)
    'buy': ('buy', ('hero', 'aid')),
    # 地狱城特色建筑：城堡大门（玩家从城里点它传送到另一座自己的城）
    'castle_gate': ('castle_gate', ('town', 'dest')),
    # 魔法学院（元素城的特色）：花金学一个副技能
    'learn_skill': ('learn_skill', ('hero', 'skill')),
    # 驻守：把访问英雄放进城防（或把城防英雄换出来）
    'garrison_hero': ('garrison_hero', ('town',)),
    # 解雇英雄 / 移动宝物（装备、卸下、送人）
    'dismiss_hero': ('dismiss_hero', ('hero',)),
    'move_artifact': ('move_artifact', ('src_hero', 'src_pos', 'dst_hero', 'dst_pos')),
    'recruit': ('recruit', ('town', 'level', 'amount')),
    'recruit_hero': ('recruit_hero', ('town', 'index')),
    # T40/C11: open the real hero screen (CPlayerInterface::openHeroWindow -> CHeroWindow).  The
    # window is left OPEN so a demo can show the equipment/paper-doll; close it with close_window
    # (the bridge accepts CHeroWindow in its close_window_safe list).
    'open_hero': ('open_hero', ('hero',)),
    'transfer': ('transfer', ('src', 'src_index', 'src_slot', 'dst', 'dst_index', 'dst_slot')),
    'merge': ('merge', ('src', 'src_index', 'src_slot', 'dst', 'dst_index', 'dst_slot')),
    'swap_stacks': ('swap_stacks', ('owner', 'index', 'slot_a', 'slot_b')),
    'split': ('split', ('owner', 'index', 'slot', 'amount')),
    'upgrade': ('upgrade', ('owner', 'index', 'slot', 'creature')),
    'market_trade': ('market_trade', ('town', 'trade_mode', 'sell', 'buy', 'amount')),
    'answer': ('answer', ('value',)),
    # Read-only probe for one enemy hero's army (bridge dispatch `enemy_army <objectId>`).
    # Added with objectsJson's army block; the contract test caught that the dispatch existed
    # without an ACTION_SPECS row, so game_act could not reach it.
    'enemy_army': ('enemy_army', ('id',)),
    'end_turn': ('end_turn', ()),
    # T35: hero magic.  cast_spell is the adventure-map spellbook request (optional x,y,z target);
    # battle_cast_spell is the battle spellbook request (optional unit stack or hex target).
    'cast_spell': ('cast_spell', ('hero', 'spell')),
    'battle_cast_spell': ('battle_cast_spell', ('spell',)),
    'battle_attack': ('battle_attack', ('stack',)),
    # Explicit move-towards-without-attacking (the old battle_attack silently did this).
    'battle_approach': ('battle_approach', ('target',)),
    'battle_move': ('battle_move', ('x', 'y')),
    'battle_defend': ('battle_defend', ()),
    'battle_wait': ('battle_wait', ()),
    'battle_result_ok': ('battle_result_ok', ()),
    'confirm_deployment': ('key return', ()),
    'close_window': ('close_window_safe', ()),
    'center_hero': ('center_hero', ()),
    # UI clicks for client-side dialogs the bridge does not expose as server queries
    # (shipyard, quest windows, battle dialogs).  Coordinates are the same event-dispatcher
    # coordinates the ui_tree dump uses.  It is a plain single action with no verifier.
    'click': ('click', ('x', 'y')),
    # These five existed in the bridge (AgentBridge.cpp dispatch) but were never registered here,
    # so `game_act` answered "unsupported action" for them.  They are plain player actions:
    #   open_town           open the town screen (and thereby actually VISIT the town -- a hero
    #                       merely standing on the town tile has hero->getVisitedTown() == null,
    #                       which makes buy/spellbook/war-machine requests fail server-side)
    'open_town': ('open_town', ('town',)),
    'close_top': ('close_top', ()),
    'close_window_safe': ('close_window_safe', ()),
    # a single key press (e.g. 'return'); the bridge takes the key name as one token
    'key': ('key', ('name',)),
    'battle_click': ('battle_click', ('x', 'y')),
}
ACTIONS = set(ACTION_SPECS)
