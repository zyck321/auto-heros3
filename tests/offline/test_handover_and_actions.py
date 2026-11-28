# -*- coding: utf-8 -*-
"""Guards for tonight's bridge/action additions: handover+takeover, buy, open_town, guarded.

Three kinds of checks, cheapest first:

1. **Static contract** -- the Python action table and the C++ dispatch table must agree.  This is
   the failure that actually bit us: `open_town` existed in `AgentBridge.cpp` but was never
   registered in `ACTION_SPECS`, so `game_act` answered "unsupported action" and the buy/spellbook
   path was unreachable.  A test that compares the two lists catches that in one second.

2. **Bridge command shape** -- `_bridge_line()` must build the command the C++ side parses.

3. **Behaviour that is provable offline** -- the guard flags in fog_path are covered by
   test_fog_path.py; here we only assert the wiring exists.

Everything that needs a live client (does handover really give the UI back? does buy really spend
gold?) is verified live and recorded in README.md -- these tests only stop the wiring from silently
regressing.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f'{"PASS" if ok else "FAIL"} {name}' + (f'  ({detail})' if detail else ''))


def _bridge_source() -> str:
    return (ROOT / 'platform' / 'vcmi-patch' / 'client' / 'AgentBridge.cpp').read_text(encoding='utf-8')


def _server_source() -> str:
    return (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')


def test_bridge_ops_are_registered() -> None:
    """Every player-facing op the bridge dispatches must be reachable from Python."""
    bridge = _bridge_source()
    # `if (op == ...)` for the first branch, `else if` for the rest -- take both.
    ops = set(re.findall(r'(?:else )?if \(op == "([a-z_0-9]+)"\)', bridge))

    from auto_heros3.domain.action_specs import ACTION_SPECS
    registered = set(ACTION_SPECS)

    # Ops that are served by their own MCP tool or are bridge internals, not game_act actions.
    not_actions = {
        'army_info', 'battle_actions', 'close_window_safe', 'load_game', 'ping', 'probe',
        'reachable', 'save_game', 'town_info', 'ui_tree',
        'handover', 'takeover',           # dedicated bridge commands, tested below
    }
    missing = sorted(ops - registered - not_actions)
    check('actions: no bridge op is unreachable from game_act', not missing, 'missing=' + str(missing))

    # The reverse direction: every registered action must exist in the bridge dispatch
    # (or be one of the two composite entries that map onto a bridge command).
    composite = {'confirm_deployment'}  # maps to 'key return'
    unknown = sorted(a for a in registered
                     if a not in ops and a not in composite
                     and ACTION_SPECS[a][0] not in ops)
    check('actions: no registered action is a dead end', not unknown, 'unknown=' + str(unknown))


def test_new_actions_have_specs() -> None:
    from auto_heros3.domain.action_specs import ACTION_SPECS
    expected = {
        'buy': ('buy', ('hero', 'aid')),
        'open_town': ('open_town', ('town',)),
        'close_top': ('close_top', ()),
        'close_window_safe': ('close_window_safe', ()),
        'castle_gate': ('castle_gate', ('town', 'dest')),
        'battle_click': ('battle_click', ('x', 'y')),
    }
    for action, spec in expected.items():
        check(f'actions: {action} maps to {spec[0]}', ACTION_SPECS.get(action) == spec,
              str(ACTION_SPECS.get(action)))


def test_castle_gate_is_the_player_route() -> None:
    """Castle Gate must go through CCallback::teleportHero, NOT through pathfinding.

    The pathfinder never uses castle gates: PathfinderOptions::useCastleGate is false by default
    and is never set true anywhere in the VCMI tree, so a `move_hero` to a far town cannot reach
    it that way.  The player's route is town screen -> gate -> pick town -> CastleTeleportHero
    (CCastleInterface::castleTeleport -> CCallback::teleportHero).  If someone "fixes" this by
    flipping useCastleGate instead, heroes would start walking through gates the UI never offered
    -- exactly the kind of hidden shortcut the whole project avoids.
    """
    bridge = _bridge_source()
    check('castle_gate: uses teleportHero', 'cb->teleportHero(' in bridge)
    # Only real code lines count: our own comment mentions useCastleGate by name to explain why we
    # do not touch it, so a naive substring search would flag the comment as a violation.
    code_lines = [ln for ln in bridge.splitlines()
                  if not ln.lstrip().startswith(('//', '*', '/*'))]
    code = '\n'.join(code_lines)
    check('castle_gate: never flips useCastleGate', 'useCastleGate' not in code)
    for reason in ('ERR same_town', 'ERR no_visiting_hero', 'ERR no_castle_gate_here',
                   'ERR no_castle_gate_there', 'ERR faction_mismatch',
                   'ERR destination_town_occupied'):
        check(f'castle_gate: refuses with {reason}', reason in bridge)


def test_bridge_line_for_new_actions() -> None:
    from auto_heros3.mcp.server import _bridge_line
    check('bridge line: buy', _bridge_line('buy', {'hero': 0, 'aid': 6}) == 'buy 0 6',
          _bridge_line('buy', {'hero': 0, 'aid': 6}))
    check('bridge line: open_town', _bridge_line('open_town', {'town': 0}) == 'open_town 0',
          _bridge_line('open_town', {'town': 0}))


def test_handover_wiring() -> None:
    """handover/takeover: C++ side, Python side, and the meaning of the reply line."""
    header = (ROOT / 'platform' / 'vcmi-patch' / 'client' / 'AgentBridge.h').read_text(encoding='utf-8')
    bridge = _bridge_source()
    server = _server_source()

    check('handover: header declares holdsControl', 'static bool holdsControl();' in header)
    check('handover: header declares handover/takeover',
          'static std::string handover();' in header and 'static std::string takeover();' in header)
    # `holding` is what a human takeover flips; `started` alone only says the bridge launched.
    check('handover: holding flag exists', re.search(r'std::atomic<bool>\s+holding', bridge) is not None)
    check('handover: busy queries consult holdsControl',
          bridge.count('if (!holdsControl())') >= 5, str(bridge.count('if (!holdsControl())')))
    check('handover: refused while a query is pending',
          'ERR has_pending_query' in bridge)
    check('handover: bridge dispatch has both ops',
          'op == "handover"' in bridge and 'op == "takeover"' in bridge)
    check('handover: MCP tools defined',
          'def game_handover(' in server and 'def game_takeover(' in server)
    check('handover: MCP tools are serialized mutations',
          "@_serialized_mutation('game_handover')" in server
          and "@_serialized_mutation('game_takeover')" in server)
    # The tool must derive `control` from the reply text, not from `ok` alone: a plain OK without
    # `agent=off` would mean the handover was not actually applied.
    check('handover: control derived from the reply line',
          "'agent=off' in line" in server and "'agent=on' in line" in server)


def test_guarded_wiring() -> None:
    bridge = _bridge_source()
    # Compare with whitespace stripped from BOTH sides (the source has spaces around '+=').
    squashed = re.sub(r'\s+', '', bridge)
    check('guarded: probe exports the field',
          'guarded="+std::string(guardPos.isValid()' in squashed)
    check('guarded: uses the engine table',
          'getGuardingCreaturePosition' in bridge)


def test_market_semantics_documented() -> None:
    """`amount` is the SELL amount -- getting this wrong silently returns est_receive=0."""
    bridge = _bridge_source()
    check('market: amount is documented as the sell amount',
          'amount' in bridge and 'est_receive' in bridge)
    check('market: only RESOURCE_RESOURCE is supported',
          'EMarketMode::RESOURCE_RESOURCE' in bridge and 'unsupported_market_mode' in bridge)


def test_learn_skill_is_the_university_route() -> None:
    """Magic University must trade on the university OBJECT with the hero attached.

    A marketplace trade is (townID, mode, sell, buy, amount, nullptr); the university is
    (objID, RESOURCE_SKILL, GOLD, skill, 1, hero) -- the last argument matters because the skill is
    learned by that specific hero (client/windows/GUIClasses.cpp:1194, CUniversityWindow::makeDeal).

    Both shapes exist: a map object (Obj::UNIVERSITY) and a TOWN BUILDING (Conflux's 魔法学院,
    marketModes includes RESOURCE_SKILL).  Skill ids are NOT 0..8 -- the engine reports
    14 火系 / 15 气系 / 16 水系 / 17 土系, and a wrong id comes back as 'That skill is
    unavailable!', which looks like a broken feature.  Hence skill_offers.
    """
    bridge = _bridge_source()
    check('learn_skill: registered in the action table',
          'learn_skill' in __import__('auto_heros3.domain.action_specs', fromlist=['ACTION_SPECS'])
          .ACTION_SPECS)
    check('learn_skill: uses RESOURCE_SKILL mode', 'EMarketMode::RESOURCE_SKILL' in bridge)
    check('learn_skill: passes the hero to trade', 'SecondarySkill(skillId), 1, hero' in bridge)
    # Both market shapes.
    check('learn_skill: tries the map university', 'obj->ID == Obj::UNIVERSITY' in bridge)
    check('learn_skill: falls back to a town building',
          'getMarket(t->id)' in bridge and 'getVisitingHero()' in bridge)
    # The offer list, so callers never guess skill ids again.
    check('learn_skill: exports skill_offers',
          "\\\"skill_offers\\\"" in bridge or '"skill_offers"' in bridge)
    check('learn_skill: offer ids come from the engine',
          'availableItemsIds(EMarketMode::RESOURCE_SKILL)' in bridge)
    for reason in ('ERR no_university_visible', 'ERR bad_skill_id'):
        check(f'learn_skill: refuses with {reason}', reason in bridge)


def test_garrison_hero() -> None:
    """"驻守": park the visiting hero in the town garrison.

    The player drags the hero into the garrison panel; the engine action is
    CCallback::swapGarrisonHero(town) -> GarrisonHeroSwap (lib/callback/CCallback.cpp:249, also
    used by ExchangeSwapTownHeroes.cpp).  With an empty garrison it moves the visiting hero INTO
    the garrison and leaves the town with no visitor -- that is what frees the town for another
    hero, so one-way "put into garrison" would be wrong; it must stay a swap.
    """
    from auto_heros3.domain.action_specs import ACTION_SPECS
    bridge = _bridge_source()
    check('garrison_hero: registered', ACTION_SPECS.get('garrison_hero') == ('garrison_hero', ('town',)),
          str(ACTION_SPECS.get('garrison_hero')))
    check('garrison_hero: uses swapGarrisonHero', 'cb->swapGarrisonHero(' in bridge)
    check('garrison_hero: refuses when the town has no hero',
          'ERR no_hero_in_town' in bridge)
    check('garrison_hero: reports both directions',
          'visiting_to_garrison' in bridge and 'garrison_to_visiting' in bridge)


def test_build_checks_building_mode() -> None:
    """`build` must refuse BUILD_AUTO / BUILD_SPECIAL itself instead of reporting a false OK.

    canBuildStructure returned ALLOWED for 精灵之城's id=19 (mode=1 BUILD_AUTO) and the bridge said
    "OK build 19" while the town stayed unchanged and no gold was spent -- the server had answered
    "This building can not be constructed normally!" (CBuilding.h:57-59 defines the modes).  A
    pre-check on the mode turns that into a readable refusal, and this test keeps it from being
    dropped again.
    """
    bridge = _bridge_source()
    check('build: consults CBuilding::BUILD_NORMAL', 'CBuilding::BUILD_NORMAL' in bridge)
    check('build: refuses BUILD_AUTO readably', 'ERR not_normally_buildable' in bridge)
    check('build: still uses canBuildStructure',
          'canBuildStructure(' in bridge)


def test_recruit_reports_its_destination() -> None:
    """Recruit goes to the town's UPPER army and must say which one it used.

    CGTownInstance::getUpperArmy() is the garrisoned hero when one exists, otherwise the town
    garrison itself.  A *visiting* hero is not the upper army -- live evidence on the test map:
      no hero in town            -> dest=town   (城守军)
      garrisoned hero present    -> dest=hero   (给驻守英雄 小恶魔 3->5)
      only a visiting hero       -> dest=town   (欧灵那次)
    Reporting `dest` keeps the caller from having to guess where the creatures went.
    """
    bridge = _bridge_source()
    check('recruit: uses getUpperArmy', 'getUpperArmy()' in bridge)
    check('recruit: reports dest', '" dest=" + dest' in bridge or 'dest=" + dest' in bridge)
    check('recruit: dest values are hero/town',
          '"town"' in bridge and '"hero"' in bridge)


def test_recruit_refuses_when_the_army_is_full() -> None:
    """Recruiting a NEW creature into a 7-stack army must be refused, not sent.

    Live crash (test map, day 1): five recruits in a row filled the garrisoned hero's army to 7
    stacks, the fifth recruit would have been the 8th -> "Disaster happened" and a 23 MB crash
    dump.  The game's own recruitment window greys the creature out in that case, so the bridge
    has to do the same.  Recruiting a creature the army ALREADY has must still go through (it
    merges into that stack) -- verified live: full army, 小恶魔 1->3, no crash.
    """
    bridge = _bridge_source()
    check('recruit: refuses a full army before sending',
          'ERR recruit_no_free_slot' in bridge)
    check('recruit: full check uses GameConstants::ARMY_SIZE',
          'GameConstants::ARMY_SIZE' in bridge)
    check('recruit: full check allows merging into an existing stack',
          'mergesIntoExisting' in bridge)


def test_recruit_clamps_to_available() -> None:
    """An oversized recruit is clamped and the shortfall is reported, not swallowed.

    CGameHandler clamps an oversized CBuyArmy silently (live: amount=200 -> 10 bought) which leaves
    the caller believing it got 200.  doRecruit now clamps to the dwelling's available count and
    says both numbers: `amount=15 requested=200 available=15`.  Buying out a level reports
    ERR recruit_none_available instead of opening a window that cannot sell anything.
    """
    bridge = _bridge_source()
    check('recruit: clamps to the dwelling count', 'requestedAmount' in bridge)
    check('recruit: reports requested/available', 'requested=" + std::to_string(requestedAmount)' in bridge
          or '" available=" + std::to_string(available)' in bridge)
    check('recruit: empty dwelling is a readable refusal',
          'ERR recruit_none_available' in bridge)


def test_recruit_hero_preflight_distinguishes_garrisoned_from_visiting() -> None:
    """A garrisoned hero also stands on the town tile -- it must not count as "visiting".

    The pre-flight read `hero_visiting` off the towns[] entry, where it does not exist, then fell
    back to comparing hero positions with the town tile.  A garrisoned hero sits on that tile, so
    `recruit_hero` was rejected ("town has a visiting hero") while the server would have allowed
    it.  Live: after garrisoning 斯尔维亚 the second hire was refused; with the flag read from the
    town OBJECT it went through and 德加尔 joined for 2500 gold.
    """
    from auto_heros3.mcp.server import _precondition_error
    town_tile = {'id': 7, 'index': 3, 'name': 'T'}
    hero = {'index': 2, 'tile': [22, 25, 0], 'pos': [23, 25, 0]}
    base = {
        'towns': [town_tile],
        'heroes': [hero],
        'objects': [{'id': 7, 'kind': 'town', 'name': 'T',
                     'hero_visiting': False, 'hero_in_garrison': True}],
    }
    err = _precondition_error('recruit_hero', {'town': 3, 'index': 1}, base)
    check('recruit_hero: garrisoned hero does not block the hire', err is None, str(err))

    visiting = {
        'towns': [town_tile],
        'heroes': [hero],
        'objects': [{'id': 7, 'kind': 'town', 'name': 'T',
                     'hero_visiting': True, 'hero_in_garrison': False}],
    }
    err2 = _precondition_error('recruit_hero', {'town': 3, 'index': 1}, visiting)
    check('recruit_hero: a visiting hero still blocks it', bool(err2), str(err2)[:80])


def test_dismiss_hero() -> None:
    """Dismissing a hero: allowed for one of several, refused for the last one.

    Engine action is CCallback::dismissHero (CCallback.h:56) -- the hero screen's own button.
    Live: dismissed 威尔斯凯 with two heroes, then the second attempt answered ERR last_hero.
    """
    bridge = _bridge_source()
    check('dismiss_hero: uses cb->dismissHero', 'cb->dismissHero(' in bridge)
    check('dismiss_hero: refuses the only hero', 'ERR last_hero' in bridge)
    check('dismiss_hero: registered', 'dismiss_hero' in
          __import__('auto_heros3.domain.action_specs', fromlist=['ACTION_SPECS']).ACTION_SPECS)


def test_move_artifact() -> None:
    """Equip / unequip within one hero works; cross-hero needs the exchange dialog.

    CCallback::swapArtifacts (CCallback.h:57) is what the hero screen uses for every drag.
    ArtifactPosition: 0..18 worn, 19+ backpack (EntityIdentifiers.h:756-761).
    Live: 豺狼人连枷 worn slot 3 -> backpack 19 -> back to slot 3.

    A cross-hero move is legal exactly while the hero-meeting window (CExchangeWindow, whose
    CGarrisonDialogQuery is what isAllowedExchange() looks for) is on screen.  The game opens it by
    itself when one hero steps onto another.  Live, with that window open:
    魔法书 黛瑞丝 s17 -> 艾得力克 backpack s19; after close_top the same move is refused with
    ERR heroes_not_meeting instead of the server's "That heroes cannot make any exchange!".
    """
    bridge = _bridge_source()
    from auto_heros3.domain.action_specs import ACTION_SPECS
    check('move_artifact: uses swapArtifacts', 'cb->swapArtifacts(' in bridge)
    check('move_artifact: registered with pos args',
          ACTION_SPECS.get('move_artifact') == ('move_artifact',
                                               ('src_hero', 'src_pos', 'dst_hero', 'dst_pos')),
          str(ACTION_SPECS.get('move_artifact')))
    check('move_artifact: cross-hero gated on the meeting window',
          'CExchangeWindow' in bridge and 'ERR heroes_not_meeting' in bridge)
    check('move_artifact: reports an empty source slot', 'ERR empty_source' in bridge)


def test_battle_result_comes_from_the_engine() -> None:
    """The battle outcome must be the engine's BattleResult, not an inference.

    Two hooks are needed:
      * CPlayerInterface::battleStart gives us the side we fight on (quick combat never creates a
        battle interface, so battleEnd cannot ask one);
      * CPlayerInterface::battleEnd gives the BattleResult itself (winner / per-side casualties /
        exp).
    Guessing from troop totals was wrong once already, and BattleResult::attacker is *not* the
    field to use -- it is only meaningful for a draw.  Live check after the fix:
      BATTLE_END battle=0 outcome=lost we=attacker our_losses=弓箭手x10
                 their_losses=小恶魔x8,地狱猎犬x1 exp=500
    """
    bridge = _bridge_source()
    apply_src = (ROOT / 'platform' / 'vcmi-patch' / 'apply.py').read_text(encoding='utf-8')
    check('battle: battleEnd hook patched in', 'battle result hook' in apply_src)
    check('battle: battleStart hook records our side', 'battle side hook' in apply_src)
    check('battle: bridge publishes BATTLE_END', 'BATTLE_END' in bridge)
    check('battle: side comes from battleGetMySide', 'battleGetMySide()' in bridge)
    check('battle: quick-combat fallback keeps the recorded side',
          'currentBattleOurSide' in bridge)
    check('battle: state exposes last_battle', '"last_battle":' in bridge.replace('\\"', '"')
          or 'last_battle' in bridge)


def main() -> int:
    sys.path.insert(0, str(ROOT / 'src'))
    test_bridge_ops_are_registered()
    test_new_actions_have_specs()
    test_castle_gate_is_the_player_route()
    test_learn_skill_is_the_university_route()
    test_garrison_hero()
    test_build_checks_building_mode()
    test_recruit_reports_its_destination()
    test_recruit_refuses_when_the_army_is_full()
    test_recruit_clamps_to_available()
    test_recruit_hero_preflight_distinguishes_garrisoned_from_visiting()
    test_dismiss_hero()
    test_move_artifact()
    test_battle_result_comes_from_the_engine()
    test_bridge_line_for_new_actions()
    test_handover_wiring()
    test_guarded_wiring()
    test_market_semantics_documented()
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed')
    if failed:
        print('FAILED: ' + ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
