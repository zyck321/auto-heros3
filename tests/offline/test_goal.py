# -*- coding: utf-8 -*-
"""Tests for goal.py -- the "where should I go today" planner.

Three things can silently go wrong in a planner like this, so each gets its own test:

1. **Worst-case guard estimates.** A monster's hover text is a tier ("20-49 半人马").  Using the
   low bound under-estimates the enemy and would send the hero into a fight it loses.  The skill
   rule is: always use the upper bound.
2. **Exact guards vs guesses.** Rewardable objects carry their guard army in the engine data
   (CRewardableObject : CArmedInstance).  The crypt that was wrongly recommended as "safe" earlier
   tonight is the regression case.
3. **Safety ordering.** Anything unsafe must sort behind everything safe, no matter how valuable.
   A 5000-value town behind a guard ring is still a "no" when you cannot win.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]          # .../heroes3 (goal.py lives beside auto-heros3/)
GOAL_PY = ROOT / 'goal.py'
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f'{"PASS" if ok else "FAIL"} {name}' + (f'  ({detail})' if detail else ''))


def _load():
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location('goal_under_test', GOAL_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_enemy_strength_uses_upper_bound() -> None:
    g = _load()
    strength, note = g.enemy_strength('20-49 半人马')
    price = g.UNIT_PRICE['半人马']
    check('enemy: upper bound of the tier', strength == 49 * price, f'{strength} (49x{price})')
    check('enemy: note keeps the tier', '20-49' in note, note)
    # A single-number hover must work too.
    single, _ = g.enemy_strength('12 娜迦')
    check('enemy: single number parses', single == 12 * g.UNIT_PRICE['娜迦'], str(single))
    # Unknown creature -> default price, never zero (zero would mean "free to kill").
    unknown, _ = g.enemy_strength('30 从没见过的兵')
    check('enemy: unknown creature is not free', unknown == 30 * g.DEFAULT_UNIT_PRICE, str(unknown))
    empty, _ = g.enemy_strength('')
    check('enemy: empty hover is zero', empty == 0, str(empty))


def test_guard_strength_from_engine_data() -> None:
    g = _load()
    crypt = {'guarded': True, 'guards': [
        {'creature_name': '骷髅兵', 'count': 13},
        {'creature_name': '行尸', 'count': 10},
        {'creature_name': '幽灵', 'count': 5},
    ]}
    total, note = g.rewardable_guard_strength(crypt)
    expected = (13 * g.UNIT_PRICE['骷髅兵'] + 10 * g.UNIT_PRICE['行尸']
                + 5 * g.UNIT_PRICE['幽灵'])
    check('guards: summed from the engine stacks', total == expected, f'{total} vs {expected}')
    check('guards: note lists the stacks', '骷髅兵x13' in note, note)
    unguarded = {'guarded': False, 'guards': []}
    check('guards: unguarded object is zero', g.rewardable_guard_strength(unguarded)[0] == 0)


def test_guarded_tiles_are_the_3x3_ring() -> None:
    g = _load()
    st = {'objects': [{'type': 'monster', 'visitable': [10, 10, 0]}]}
    ring = g.guarded_tiles(st)
    check('ring: 9 tiles around the monster', len(ring) == 9, str(len(ring)))
    check('ring: includes the monster tile', (10, 10, 0) in ring)
    check('ring: includes a diagonal', (11, 11, 0) in ring)
    check('ring: excludes two tiles away', (12, 10, 0) not in ring)


def test_candidates_order_and_safety() -> None:
    g = _load()
    st = {
        'heroes': [{'tile': [5, 5, 0], 'army': [{'creature_name': '小恶魔', 'count': 10}],
                    'primary': {'attack': 0, 'defence': 0}}],
        'objects': [
            # valuable but behind a guard ring -> must NOT be recommended
            {'type': 'town', 'name': '敌城', 'visitable': [15, 5, 0]},
            {'type': 'monster', 'visitable': [14, 5, 0], 'hover': '10-19 娜迦'},
            # cheap and close and free -> should be the recommendation
            {'type': 'resource', 'name': '木材', 'visitable': [6, 5, 0]},
            # expensive but unaffordable: a guarded crypt
            {'type': 'crypt', 'name': '墓室', 'visitable': [9, 9, 0], 'kind': 'rewardable',
             'guarded': True, 'guards': [{'creature_name': '骷髅兵', 'count': 100}]},
        ],
    }
    rows, mine, _ = g.candidates(st)
    by_type = {r['type']: r for r in rows}
    check('candidates: our strength computed', mine > 0, str(mine))
    check('candidates: the guarded crypt is unsafe', by_type['crypt']['safe'] is False,
          str(by_type['crypt']))
    check('candidates: the town in a guard ring is unsafe', by_type['town']['safe'] is False,
          str(by_type['town']))
    check('candidates: the free resource is safe', by_type['resource']['safe'] is True)
    check('candidates: unsafe sorts behind safe',
          max(i for i, r in enumerate(rows) if r['safe'])
          < min(i for i, r in enumerate(rows) if not r['safe'])
          if any(r['safe'] for r in rows) and any(not r['safe'] for r in rows) else False,
          str([(r['type'], r['safe']) for r in rows]))
    safe = [r for r in rows if r['safe']]
    check('candidates: something is recommended', bool(safe), str(safe[:1]))


def test_unreachable_when_nothing_safe() -> None:
    g = _load()
    st = {
        'heroes': [{'tile': [5, 5, 0], 'army': [{'creature_name': '小恶魔', 'count': 1}],
                    'primary': {'attack': 0, 'defence': 0}}],
        'objects': [
            {'type': 'crypt', 'name': '墓室', 'visitable': [9, 9, 0], 'kind': 'rewardable',
             'guarded': True, 'guards': [{'creature_name': '骷髅兵', 'count': 500}]},
        ],
    }
    rows, _, _ = g.candidates(st)
    check('candidates: all unsafe when we cannot win',
          all(not r['safe'] for r in rows), str([(r['type'], r['safe']) for r in rows]))


def test_candidates_ignore_our_own_towns_and_pick_the_able_hero() -> None:
    """Own towns/mines are not goals, and distances come from the hero that can actually move.

    Live on the test map: every town belongs to us, and the first version recommended "walk 1 step
    to your own town, value 5000" for all ten of them.  It also measured everything from
    heroes[0], which recommended a 3-step pickup to a hero who was 11 tiles away while another
    hero stood 3 tiles off.
    """
    g = _load()
    st = {
        'player': 0,
        'heroes': [
            {'tile': [5, 5, 0], 'movement': 100, 'army': [{'creature_name': '小恶魔', 'count': 1}],
             'primary': {'attack': 0, 'defence': 0}},
            {'tile': [20, 20, 0], 'movement': 1000, 'army': [{'creature_name': '小恶魔', 'count': 1}],
             'primary': {'attack': 0, 'defence': 0}},
        ],
        'objects': [
            {'type': 'town', 'name': '自己的城', 'kind': 'town', 'owner': 0, 'visitable': [8, 8, 0]},
            {'type': 'mine', 'name': '自己的矿', 'kind': 'mine', 'owner': 0, 'visitable': [6, 6, 0]},
            {'type': 'town', 'name': '敌人的城', 'kind': 'town', 'owner': 1, 'visitable': [30, 30, 0]},
            {'type': 'artifact', 'name': '宝物', 'kind': 'object', 'visitable': [22, 20, 0]},
        ],
    }
    rows, _, _ = g.candidates(st)
    names = {r['name'] for r in rows}
    check('candidates: own town is not a target', '自己的城' not in names, str(names))
    check('candidates: own mine is not a target', '自己的矿' not in names, str(names))
    check('candidates: an enemy town still is', '敌人的城' in names, str(names))
    art = [r for r in rows if r['name'] == '宝物'][0]
    # From the 1000-movement hero at (20,20) the artifact is 2 steps away, not 15.
    check('candidates: distance uses the hero with the most movement', art['dist'] == 2,
          f"dist={art['dist']}")


def main() -> int:
    test_enemy_strength_uses_upper_bound()
    test_guard_strength_from_engine_data()
    test_guarded_tiles_are_the_3x3_ring()
    test_candidates_order_and_safety()
    test_unreachable_when_nothing_safe()
    test_candidates_ignore_our_own_towns_and_pick_the_able_hero()
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed')
    if failed:
        print('FAILED: ' + ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
