# -*- coding: utf-8 -*-
"""Offline tests for tools/fog_path.py (shroud-border BFS explorer).

Run: python -X utf8 tools/test_fog_path.py
Exit code 0 only when every check passes.

The simulation reproduces the two engine facts that motivate the module:

  * only *revealed* tiles are pathable (``PathfinderUtil::evaluateAccessibility`` returns
    BLOCKED when ``fogOfWarMap[pos] == 0``) -> probe says reachable=0 behind the shroud;
  * moving the hero reveals a new ring of shroud (``getSightRadius``), so walking the border
    is the only way to open it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fog_path as F  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, condition, detail: str = '') -> None:
    RESULTS.append((name, bool(condition), detail))
    print(('PASS ' if condition else 'FAIL ') + name + (f'  ({detail})' if detail else ''))


# ---------------------------------------------------------------------- simulated map
class FakeMap:
    """Revealed/wall pathfinder emulating the pinned client pathfinder + sight reveal."""

    def __init__(self, width=20, height=12, walls=(), hero=(2, 5), sight=1,
                 move_cost=100, movement=1560):
        self.w, self.h = width, height
        self.walls = {(int(x), int(y)) for x, y in walls}
        self.hero = (int(hero[0]), int(hero[1]))
        self.sight = sight
        self.move_cost = move_cost
        self.movement = movement
        self.day = 1
        self.revealed: set = set()
        self.moves = 0
        self.path: list = []
        self.query = None
        self._reveal(self.hero)

    def _reveal(self, tile) -> None:
        cx, cy = tile
        for dx in range(-self.sight, self.sight + 1):
            for dy in range(-self.sight, self.sight + 1):
                x, y = cx + dx, cy + dy
                if 0 <= x < self.w and 0 <= y < self.h:
                    self.revealed.add((x, y))

    def reachable(self) -> set:
        start = (self.hero[0], self.hero[1], 0)
        seen = {start}
        queue = [start]
        while queue:
            current = queue.pop(0)
            for neighbour in F.neighbours8(current):
                if not (0 <= neighbour[0] < self.w and 0 <= neighbour[1] < self.h):
                    continue
                if neighbour in seen:
                    continue
                tile2d = (neighbour[0], neighbour[1])
                if tile2d in self.walls or tile2d not in self.revealed:
                    continue
                seen.add(neighbour)
                queue.append(neighbour)
        return seen

    def probe(self, tiles):
        reach = self.reachable()
        hero_tile3 = (self.hero[0], self.hero[1], 0)
        out = {}
        for tile in tiles:
            # engine quirk: CPathsInfo::getPath refuses the start node (no predecessor), so
            # probe answers reachable=0 for the hero's own tile
            ok = tile in reach and tile != hero_tile3
            out[tile] = {'tile': tile, 'reachable': ok,
                         'turns': 0 if ok else None, 'cost': None, 'len': None,
                         'teleport': 0, 'embark': 0,
                         # mirror the bridge: rev = has this tile ever been revealed to us
                         'rev': 1 if (tile[0], tile[1]) in self.revealed else 0}
        return out

    def move(self, tile):
        target = (int(tile[0]), int(tile[1]), int(tile[2]))
        if target not in self.reachable():
            return {'ok': False, 'status': 'rejected', 'error': 'no_path'}
        if self.movement <= 0:
            return {'ok': True, 'status': 'completed', 'detail': 'no movement left'}
        self.hero = (target[0], target[1])
        self._reveal(self.hero)
        self.moves += 1
        self.path.append(self.hero)
        self.movement = max(0, self.movement - self.move_cost)
        return {'ok': True, 'status': 'completed'}

    def end_turn(self):
        self.day += 1
        self.movement = 1560
        return {'ok': True, 'status': 'completed', 'detail': f'day {self.day}'}

    def state(self, battle=False):
        return {
            'heroes': [{'index': 0, 'name': 'Test', 'tile': [self.hero[0], self.hero[1], 0],
                        'visitable': [self.hero[0], self.hero[1], 0],
                        'pos': [self.hero[0], self.hero[1], 0], 'movement': self.movement}],
            'battle': {'active': bool(battle), 'round': 1 if battle else None},
            'date': {'day': self.day},
            'query': self.query,
        }


# ---------------------------------------------------------------------- tests
def test_parse_probe_reply() -> None:
    line = ('seq=7 OK probe 11,25,1=1 turns=0 cost=141 len=2 teleport=0 embark=0 '
            '12,24,1=0 13,24,1=1 turns=2 cost=300 len=9 teleport=1 embark=0')
    parsed = F.parse_probe_reply(line)
    check('parse: three tiles', len(parsed) == 3, str(sorted(parsed)))
    check('parse: reachable + facts',
          parsed[(11, 25, 1)]['reachable'] is True
          and parsed[(11, 25, 1)]['cost'] == 141
          and parsed[(11, 25, 1)]['len'] == 2
          and parsed[(11, 25, 1)]['turns'] == 0)
    check('parse: unreachable tile has no facts',
          parsed[(12, 24, 1)]['reachable'] is False
          and parsed[(12, 24, 1)]['cost'] is None)
    check('parse: multi-turn + teleport',
          parsed[(13, 24, 1)]['turns'] == 2
          and parsed[(13, 24, 1)]['teleport'] == 1)


def test_probe_command() -> None:
    cmd = F.probe_command(1, [(5, 26, 1), (6, 27, 1)])
    check('probe command: single line', '\n' not in cmd and '\r' not in cmd, cmd)
    check('probe command: tiles encoded', cmd == 'probe 1 5 26 1 6 27 1', cmd)


def test_bounds_and_window() -> None:
    state = {'heroes': [{'pos': [5, 28, 1]}], 'objects': [{'pos': [13, 24, 1]}]}
    check('bounds: inferred from observed coords', F.observed_bounds(state) == (0, 0, 13, 28),
          str(F.observed_bounds(state)))
    check('bounds: explicit map size', F.bounds_from_map(36, 36) == (0, 0, 35, 35))
    # (2,2) +-6 = [-4..8] -> clipped to [0..8] = 9 columns x 9 rows
    tiles = F.window_tiles((2, 2, 1), 6, (0, 0, 35, 35))
    check('window: inside map only',
          all(0 <= t[0] <= 35 and 0 <= t[1] <= 35 for t in tiles) and len(tiles) == 9 * 9,
          f'{len(tiles)} tiles')
    # (1,1) +-6 = [-5..7] -> clipped to [0..3] = 4 x 4
    clipped = F.window_tiles((1, 1, 1), 6, (0, 0, 3, 3))
    check('window: clipped to safe box',
          all(0 <= t[0] <= 3 and 0 <= t[1] <= 3 for t in clipped) and len(clipped) == 4 * 4,
          f'{len(clipped)} tiles')


def test_frontier_ranking() -> None:
    # Hero at (2,5); reachable corridor east; the tile closest to the target must rank first.
    region = {}
    for x in range(2, 8):
        region[(x, 5, 0)] = {'tile': (x, 5, 0), 'reachable': True}
    region[(1, 5, 0)] = {'tile': (1, 5, 0), 'reachable': True}
    # probed-but-not-reachable tiles to create a shroud border north of the corridor
    for x in range(2, 8):
        region[(x, 4, 0)] = {'tile': (x, 4, 0), 'reachable': False}
    candidates = F.frontier_candidates(region, (2, 5, 0), (10, 5, 0))
    check('frontier: found candidates', len(candidates) >= 3, str(len(candidates)))
    # RANKING (settled 2026-11-29): distance is the primary key, the VCMI AI's reveal-per-move
    # score only breaks ties among equally distant tiles.
    #   * `explore_toward` means "go that way" -- the target is a CONSTRAINT, not a preference.
    #     Putting reveal_score above distance made the hero zigzag toward open ground and never
    #     reach the target (live: 16 moves ending at (18,7) instead of (16,5)).
    #   * The AI's ExplorationHelper (ExplorationHelper.cpp:162, tilesDiscovered^2/movementCost)
    #     is still used, but inside a distance band -- which is also how the AI scopes its scan
    #     (scanSector + ExplorationPoint).
    #   * D42 ("goal reached, whole underground left unseen") was an upper-layer problem -- not
    #     continuing to sweep after the goal -- and was wrongly blamed on this ordering.
    top = candidates[0]
    check('frontier: nearest to target first',
          top['distance'] == min(c['distance'] for c in candidates), str(top))
    check('frontier: distance is non-decreasing',
          [c['distance'] for c in candidates] == sorted(c['distance'] for c in candidates))
    # Within one distance band the reveal score must be non-increasing.
    bands: dict[int, list[dict]] = {}
    for cand in candidates:
        bands.setdefault(cand['distance'], []).append(cand)
    check('frontier: reveal score orders each distance band',
          all([c['reveal_score'] for c in band]
              == sorted((c['reveal_score'] for c in band), reverse=True)
              for band in bands.values()),
          str({d: [round(c['reveal_score'], 2) for c in b] for d, b in bands.items()}))
    check('frontier: blocked set removes a candidate',
          all(c['tile'] != (7, 5, 0)
              for c in F.frontier_candidates(region, (2, 5, 0), (10, 5, 0),
                                             blocked={(7, 5, 0)})),
          '')


def test_bfs_depth() -> None:
    region = {}
    for x in range(0, 5):
        region[(x, 0, 0)] = {'reachable': True}
    depth = F.bfs_depth((0, 0, 0), F.reachable_tiles(region))
    check('bfs: depth along corridor', depth[(4, 0, 0)] == 4, str(depth))


def test_hero_tile_is_seeded() -> None:
    """probe says own tile unreachable; the frontier search must seed it anyway."""
    sim = FakeMap(hero=(2, 5))
    region = sim.probe(F.window_tiles((2, 5, 0), 6, F.bounds_from_map(sim.w, sim.h)))
    check('seed: engine reports own tile as 0',
          region[(2, 5, 0)]['reachable'] is False)
    candidates = F.frontier_candidates(region, (2, 5, 0), (16, 5, 0))
    check('seed: frontier found with own tile seeded', len(candidates) > 0,
          str(len(candidates)))
    check('seed: first candidate moves toward the target',
          candidates[0]['tile'][0] > 2, str(candidates[0]['tile']))


def test_walks_shroud_border_to_target() -> None:
    sim = FakeMap(hero=(2, 5))
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=40)
    result = explorer.run()
    # AI-style exploration first: with the target still in fog the hero opens ground by
    # reveal-per-step instead of marching at a guess, so arrival is not guaranteed inside one
    # budget.  What must hold is that it walks and opens ground instead of circling.
    check('walk: it walked', sim.moves > 0, f'{sim.moves} moves')
    check('walk: it opened new ground', len(sim.revealed) > 20, f'{len(sim.revealed)} tiles')
    check('walk: status is a walking outcome',
          result['status'] in (F.STATUS_DIRECT, F.STATUS_REACHED,
                               F.STATUS_NEED_TURN, F.STATUS_MAX_STEPS), result['status'])
    check('walk: bounded move count', sim.moves <= 30, f'{sim.moves} moves')
    check('walk: stats report probe rounds', result['stats']['probes'] >= 3,
          str(result['stats']))


def test_end_turn_continues_exploration() -> None:
    """A 14-tile target with only 7 moves per day needs the turn budget to keep walking."""
    sim = FakeMap(hero=(2, 5), move_cost=200)          # 1560 / 200 = 7 moves per turn
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=30,
                             end_turn=sim.end_turn, max_turns=4)
    result = explorer.run(max_moves=30, max_turns=4)
    # The picker is now the AI's (scanSector 1/30 then whole map, value = discovered^2/cost), so a
    # fogged target is not guaranteed inside one budget; what must hold is that the walk continues
    # across days instead of stopping at the first need_turn.
    check('turn budget: it kept walking', sim.moves > 0, f'{sim.moves} moves')
    check('turn budget: it opened ground', len(sim.revealed) > 20, f'{len(sim.revealed)} tiles')
    check('turn budget: at least one turn ended', sim.day >= 2, f'day {sim.day}')
    check('turn budget: turns reported', (result.get('turns') or 0) >= 1,
          str(result.get('turns')))


def test_need_turn_without_end_turn_hook() -> None:
    sim = FakeMap(hero=(2, 5), move_cost=200)
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=30)
    result = explorer.run()
    check('no end_turn hook: honest need_turn', result['status'] == F.STATUS_NEED_TURN,
          result['status'])
    check('no end_turn hook: hero did not reach the target', sim.hero != (16, 5), str(sim.hero))


def test_detour_behind_fog_is_found() -> None:
    """Target direction != path direction: the passage is to the east, the target north-west.

    Mirrors the live underground case: a greedy distance-only walk exhausts the north border
    and never tries the east corner that actually opens the way.  Border traversal must.
    """
    # 20x12 map; the target (2,1) sits behind a wall row y=3 except at x=8..9; the only route
    # from the start area (y>=4) is: east to x=8, north through the gap, then west.
    walls = [(x, 3) for x in range(0, 20) if x not in (8, 9)]
    sim = FakeMap(hero=(2, 8), walls=walls, sight=1)
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(2, 1, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=80,
                             end_turn=sim.end_turn, max_turns=8)
    result = explorer.run(max_moves=80, max_turns=8)
    check('detour: reached through the east gap',
          result['status'] in (F.STATUS_DIRECT, F.STATUS_REACHED), result['status'])
    check('detour: hero on the target', sim.hero == (2, 1), str(sim.hero))
    check('detour: went east first', max(t[0] for t in explorer.visited) >= 8,
          f'visited x max {max((t[0] for t in explorer.visited), default=None)}')


def test_visited_survives_end_turn() -> None:
    """A new day must not replay yesterday's border tour (the live 3-turn loop bug)."""
    sim = FakeMap(hero=(2, 5), move_cost=600)      # only 2 moves per day
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=40,
                             end_turn=sim.end_turn, max_turns=6)
    result = explorer.run(max_moves=40, max_turns=6)
    check('visited/end_turn: it kept walking across days', sim.moves > 0 and sim.day >= 2,
          f'{sim.moves} moves, day {sim.day}')
    check('visited/end_turn: no tile was stepped on twice',
          len({t for t in sim.path}) == len(sim.path),
          f'{len(sim.path)} steps, {len(set(sim.path))} unique')


def test_unreachable_pocket_does_not_hang() -> None:
    walls = [(x, y) for x in range(15, 18) for y in range(4, 7)]
    sim = FakeMap(hero=(2, 5), walls=walls)
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=6, max_radius=8, max_steps=12)
    result = explorer.run()
    check('pocket: not reported reached', result['status'] not in
          (F.STATUS_DIRECT, F.STATUS_REACHED), result['status'])
    check('pocket: honest terminal status',
          result['status'] in (F.STATUS_MAX_STEPS, F.STATUS_STUCK), result['status'])
    check('pocket: still explored the border', sim.moves >= 3, f'{sim.moves} moves')


def test_battle_stops_exploration() -> None:
    sim = FakeMap(hero=(2, 5))
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move,
                             observe=lambda: sim.state(battle=True),
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h), max_steps=5)
    result = explorer.run()
    check('battle: stops before moving', result['status'] == F.STATUS_BATTLE
          and sim.moves == 0, result['status'])


def test_revealed_but_walled_shroud_contact() -> None:
    # A revealed tile that touches a WALL (not shroud) still counts as a border candidate -
    # the explorer cannot tell walls from shroud, it just has to try.  It must not crash and
    # must eventually report stuck (unreachable target) instead of looping forever.
    sim = FakeMap(width=6, height=6, hero=(1, 1), sight=2)
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(5, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h),
                             radius=3, max_radius=4, max_steps=8)
    result = explorer.run()
    check('walled shroud contact: bounded result', result['status'] in
          (F.STATUS_MAX_STEPS, F.STATUS_STUCK, F.STATUS_DIRECT, F.STATUS_REACHED),
          result['status'])
    check('walled shroud contact: no unbounded moves', sim.moves <= 32, f'{sim.moves}')


def test_query_blocks_and_auto_answer_continues() -> None:
    """A chest/quest dialog blocks every movement order (live run froze on a 宝箱)."""
    chest = {'id': 7, 'type': 'select', 'text': '{宝箱}',
             'options': [{'index': 1, 'type': 'RESOURCE', 'value': 1500},
                         {'index': 2, 'type': 'EXPERIENCE', 'value': 1000}]}
    sim = FakeMap(hero=(2, 5))
    sim.query = dict(chest)
    explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                             hero=0, target=(16, 5, 0),
                             bounds=F.bounds_from_map(sim.w, sim.h), max_steps=6)
    result = explorer.run()
    check('query: stops with query_pending', result['status'] == F.STATUS_QUERY, result['status'])
    check('query: no move was sent while the dialog was open', sim.moves == 0, str(sim.moves))
    check('query: the query is returned to the caller', (result.get('query') or {}).get('id') == 7)

    sim2 = FakeMap(hero=(2, 5))
    sim2.query = dict(chest)
    answers: list = []

    def answer(query):
        answers.append(query.get('id'))
        sim2.query = None
        return {'ok': True, 'status': 'completed'}

    explorer2 = F.FogExplorer(probe=sim2.probe, move=sim2.move, observe=sim2.state,
                              hero=0, target=(16, 5, 0),
                              bounds=F.bounds_from_map(sim2.w, sim2.h), max_steps=30,
                              answer_query=answer)
    result2 = explorer2.run()
    check('query: answered once', answers == [7], str(answers))
    # Same rule as the walk test: exploration continues (it walks and reveals), arrival depends
    # on the fog opening up first.
    check('query: exploration continued after the answer', sim2.moves > 0, f'{sim2.moves} moves')
    check('query: it opened new ground after answering', len(sim2.revealed) > 20,
          f'{len(sim2.revealed)} tiles')


def test_mcp_tool_source_guard() -> None:
    """The MCP tool must exist, reuse fog_path, and go through the honest action path."""
    src = (ROOT / 'src' / 'auto_heros3' / 'mcp' / 'server.py').read_text(encoding='utf-8')
    check('mcp: explore_toward tool defined', 'def explore_toward(' in src)
    check('mcp: explore_toward is a serialized mutation',
          "@_serialized_mutation('explore_toward')" in src)
    check('mcp: explore_toward reuses fog_path', 'import fog_path as fp' in src)
    check('mcp: explore_toward moves through game_act',
          "game_act('move_hero'" in src and "game_act('end_turn'" in src)
    check('mcp: docstring states the fog-of-war rule',
          'evaluateAccessibility' in src and 'fogOfWarMap' in src)
    check('mcp: never probes outside the map box', 'observed_bounds(state)' in src)
    # The border-walked set must be per RUN: carrying it across a new game made the explorer think
    # the whole border was already visited and stop opening the map (live, 2026-11-29).
    # A human clicks a far tile, the hero walks as far as the pathfinder allows, then clicks again.
    # The pathfinder refuses long routes that pass near wandering monsters, so move_hero has to
    # fall back to one legal step instead of answering "no_path" (he demonstrated exactly that).
    bridge_src = (ROOT / 'platform' / 'vcmi-patch' / 'client' / 'AgentBridge.cpp').read_text(encoding='utf-8')
    check('mcp: move_hero can advance one step without a full path',
          'advance_one_step=' in bridge_src, 'fallback missing')
    check('mcp: the step fallback never steps onto a stack',
          ('never stop on a stack or inside its ring' in bridge_src or 'ring: passable, not a stopping point' in bridge_src), 'stack guard missing')    # A human clicks a far tile, the hero walks as far as the pathfinder allows, then clicks again.
    # Long routes past wandering monsters are refused by the pathfinder, so move_hero must fall back
    # to one legal step instead of answering "no_path" (demonstrated live by the user).
    bridge_src = (ROOT / 'platform' / 'vcmi-patch' / 'client' / 'AgentBridge.cpp').read_text(encoding='utf-8')
    # The AI walks past monster groups freely; the player interface cache refuses it.  Our orders
    # therefore use our OWN PathfinderCache built with ignoreGuards = true, without touching the
    # global setting or the player's cache.
    # Enemy hero army is player-visible (right-click opens CHeroWindow, which only gates taking
    # troops - CHeroWindow.cpp:232), so objects carry it; our own heroes keep it in `heroes`.
    check('bridge: enemy hero objects publish army',
          '\\"army\\":[' in bridge_src and 'CHeroWindow.cpp:232' in bridge_src,
          'enemy army not published')
    check('bridge: own hero objects stay without a duplicate army',
          'const bool mine = myColor && hero->tempOwner == *myColor;' in bridge_src,
          'ownership check missing')
    # Live 11-29 22:07: the AI-port branch built candidates without shroud_contact and the trace
    # read it with [], so explore_toward died with KeyError.  score_fields must tolerate that.
    from auto_heros3.exploration import fog_path as _fp
    fields = _fp.score_fields({'distance': 3, 'depth': 0})
    check('trace: missing score fields default to 0',
          fields['shroud_contact'] == 0 and fields['reveal_score'] == 0 and fields['distance'] == 3,
          str(fields))
    _src = open(_fp.__file__, encoding='utf-8').read()
    check('trace: AI-branch candidates carry shroud_contact',
          'ai_candidates.append(' in _src and "'shroud_contact': shroud_contact" in _src,
          'AI candidates lost the field')
    check('bridge: agent uses its own path cache',
          'ignoresGuards = true' in bridge_src or 'options.ignoreGuards = true' in bridge_src,
          'own cache missing')
    check('bridge: the player interface cache is not used by probe/move',
          'auto info = pi->getPathsInfo(hero);' not in bridge_src
          and 'auto pathsInfo = pi->getPathsInfo(hero);' not in bridge_src,
          'still borrowing the player cache')
    check('bridge: move_hero can advance one step without a full path',
          'advance_one_step=' in bridge_src, 'step fallback missing')
    check('bridge: the step fallback never steps onto a stack',
          ('never stop on a stack or inside its ring' in bridge_src or 'ring: passable, not a stopping point' in bridge_src), 'stack guard missing')
    check('mcp: visited store is per run',
          'explored_visited_' in src and '_run_identity()' in src)


def test_guarded_tiles_are_refused() -> None:
    """A tile inside a monster's control ring must never be a frontier candidate.

    The engine's table (CMap::guardingCreaturePosition: monster tile + 8 neighbours, built for
    the whole map at load time) is fog-independent, so this is what a human sees.  Two live
    incidents made this a hard rule: a hero walked into a sprite's ring (lost 4 centaurs) and
    into a centaur-captain's ring (survived only because it offered to join).
    """
    region = {}
    for x in range(2, 8):
        region[(x, 5, 0)] = {'tile': (x, 5, 0), 'reachable': True, 'guarded': x <= 4,
                             # the stack itself stands at (4,5): only that tile is a fight
                             'mon': x == 4}
    for x in range(2, 8):
        region[(x, 4, 0)] = {'tile': (x, 4, 0), 'reachable': False, 'guarded': False, 'mon': False}
    candidates = F.frontier_candidates(region, (2, 5, 0), (10, 5, 0))
    # Monsters are obstacles, not walls: the ring around a stack is walkable (PATHFINDER_IGNORE_
    # GUARDS routes through it), only the stack's own tile is a fight.  Refusing the whole ring is
    # what made an explorer stand still with "every shroud-border tile is inside a control ring".
    check('guarded: the monster tile itself is never a candidate',
          all(c['tile'] != (4, 5, 0) for c in candidates), str([c['tile'] for c in candidates]))
    # His rule for the ring: it may be walked THROUGH but not STOPPED ON.  So a ring tile is not a
    # candidate (you would end your move next to the stack), while the path to a further tile may
    # cross the ring.  That is why the ring is skipped here but the pathfinder is allowed to route
    # through it.
    check('guarded: a ring tile is not a stopping point',
          all(not region[c['tile']].get('guarded') for c in candidates),
          str([c['tile'] for c in candidates]))
    check('guarded: the free tiles are still offered',
          any(c['tile'][0] >= 5 for c in candidates), str([c['tile'] for c in candidates]))


def test_guarded_parse() -> None:
    """`guarded=1` comes back from a probe and lands in the parsed tile record."""
    parsed = F.parse_probe_reply(
        'seq=9 OK probe 10,9,0=1 guarded=1 turns=0 cost=1500 11,9,0=1 guarded=0 turns=0 cost=1500')
    check('guarded: parsed for a guarded tile', parsed[(10, 9, 0)]['guarded'] == 1,
          str(parsed.get((10, 9, 0))))
    check('guarded: parsed as 0 next to it', parsed[(11, 9, 0)]['guarded'] == 0,
          str(parsed.get((11, 9, 0))))
    # Backwards compatibility: an old bridge without the field must not crash the parser.
    old = F.parse_probe_reply('OK probe 5,5,0=1 turns=0 cost=100')
    check('guarded: missing field defaults to 0', old[(5, 5, 0)]['guarded'] == 0,
          str(old.get((5, 5, 0))))


def test_pick_best_frontier() -> None:
    """The AI-style goal picker: no direction, pure reveal-per-move."""
    region = {}
    # A corridor east of the hero; two candidates touch 1 and 3 shroud tiles.
    for x in range(2, 9):
        region[(x, 5, 0)] = {'tile': (x, 5, 0), 'reachable': True}
    region[(4, 4, 0)] = {'tile': (4, 4, 0), 'reachable': False}     # one shroud tile up
    for dx in (-1, 0, 1):                                            # a 3-wide shroud pocket
        region[(7 + dx, 6, 0)] = {'tile': (7 + dx, 6, 0), 'reachable': False}
    tile, ranked = F.pick_best_frontier(region, (2, 5, 0))
    check('pick: returns a tile', tile is not None, str(tile))
    # NOT "the tile that reveals most": the AI formula divides by movement cost, so a nearby
    # 1-tile reveal (score 4.0 at depth 1) beats a far 3-tile reveal (score 3.2 at depth 5).
    # What must hold is that the picked tile has the highest score of the ranked set.
    check('pick: picks the highest reveal-per-move',
          tile == ranked[0]['tile'] and
          all(ranked[0]['reveal_score'] >= c['reveal_score'] for c in ranked),
          f'{tile} score={ranked[0]["reveal_score"]:.2f} top3={[(c["tile"], round(c["reveal_score"], 2)) for c in ranked[:3]]}')
    check('pick: never returns the hero tile or a visited one',
          F.pick_best_frontier(region, (2, 5, 0), visited={(7, 5, 0)})[0] != (7, 5, 0))
    # Nothing usable -> None, not an exception.
    empty = {(2, 5, 0): {'tile': (2, 5, 0), 'reachable': True}}
    check('pick: None when nothing is worth walking to',
          F.pick_best_frontier(empty, (2, 5, 0))[0] is None)


def test_visited_is_persisted(tmp_path=None) -> None:
    """visited must survive the process (every DSH call is a new python process)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / 'visited.json'
        sim = FakeMap(hero=(2, 5))
        explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                                 hero=0, target=(16, 5, 0),
                                 bounds=F.bounds_from_map(sim.w, sim.h),
                                 max_steps=1, visited_store=store)
        explorer.run()
        check('visited: store file written', store.exists(), str(store))
        second = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                               hero=0, target=(16, 5, 0),
                               bounds=F.bounds_from_map(sim.w, sim.h),
                               max_steps=1, visited_store=store)
        check('visited: a new instance reloads it', len(second.visited) > 0,
              str(sorted(second.visited)[:4]))


def test_direct_step_is_recorded() -> None:
    """The `direct` path is the common one (target one step away) and must record visited.

    Live symptom when it did not: six days ping-ponging between (13,12) and (14,11).
    """
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / 'visited.json'
        sim = FakeMap(hero=(2, 5))
        # Target reachable? FakeMap reveals around the hero, so (3,5) is reachable immediately.
        explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                                 hero=0, target=(3, 5, 0),
                                 bounds=F.bounds_from_map(sim.w, sim.h),
                                 max_steps=1, visited_store=store)
        result = explorer.run()
        check('direct: took the direct path', result['status'] == F.STATUS_DIRECT,
              result['status'])
        check('direct: the stepped tiles were recorded',
              (3, 5, 0) in explorer.visited and len(explorer.visited) >= 2,
              str(sorted(explorer.visited)))


def test_revealed_flag_makes_the_frontier_exact() -> None:
    """`rev` (CGameInfoCallback::isVisible) separates black shroud from walls.

    Without it "not reachable" meant both, so a sweep kept walking to obstacles it could never
    reveal -- live: seven heroes circled the same band (y=20..39) for a dozen turns while the real
    shroud border sat untouched.  With `rev`, only genuinely unseen neighbours count as shroud.
    """
    parsed = F.parse_probe_reply('OK probe 5,5,0=1 rev=1 6,5,0=0 rev=0 6,4,0=0 rev=1')
    check('rev: parsed 1', parsed[(5, 5, 0)]['rev'] == 1, str(parsed[(5, 5, 0)]))
    check('rev: parsed 0', parsed[(6, 5, 0)]['rev'] == 0, str(parsed[(6, 5, 0)]))
    old = F.parse_probe_reply('OK probe 5,5,0=1 6,5,0=0')
    check('rev: absent means unknown (None)', old[(6, 5, 0)]['rev'] is None,
          str(old[(6, 5, 0)]))

    # All neighbours revealed (one of them blocked terrain): nothing to explore here.
    region_wall = {(5, 5, 0): {'tile': (5, 5, 0), 'reachable': True, 'rev': 1}}
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if (dx, dy) == (0, 0):
                continue
            region_wall[(5 + dx, 5 + dy, 0)] = {
                'tile': (5 + dx, 5 + dy, 0), 'reachable': False, 'rev': 1}
    check('rev: revealed walls are not a frontier',
          F.frontier_candidates(region_wall, (5, 5, 0), (16, 5, 0)) == [],
          str([c['tile'] for c in F.frontier_candidates(region_wall, (5, 5, 0), (16, 5, 0))]))

    # One neighbour still in shroud -> that tile becomes a candidate again.
    region_fog = dict(region_wall)
    region_fog[(6, 5, 0)] = {'tile': (6, 5, 0), 'reachable': False, 'rev': 0}
    cands = F.frontier_candidates(region_fog, (5, 5, 0), (16, 5, 0))
    check('rev: a shroud neighbour is a frontier',
          any(c['tile'] == (5, 5, 0) for c in cands), str([c['tile'] for c in cands]))


def test_target_that_is_seen_but_unreachable_stops_the_walk() -> None:
    """A revealed-but-unreachable target must stop the walk at once, not tour the border.

    Live: the blue town sat at (9,40) plainly visible across water while the explorer spent ten
    turns walking the shroud border of the whole reachable component.  The probe covers the whole
    level and `rev` says the tile is known, so "seen but not reachable" is conclusive.
    """
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        # wall column at x=5; sight wide enough that the target is revealed from the start
        sim = FakeMap(width=14, height=12, hero=(2, 5), sight=7,
                      walls=[(5, y) for y in range(0, 12)])
        explorer = F.FogExplorer(probe=sim.probe, move=sim.move, observe=sim.state,
                                 hero=0, target=(8, 5, 0),
                                 bounds=F.bounds_from_map(sim.w, sim.h),
                                 max_steps=8, visited_store=Path(tmp) / 'v.json')
        result = explorer.run()
        check('unreachable: status is target_unreachable',
              result['status'] == F.STATUS_TARGET_UNREACHABLE, result['status'])
        check('unreachable: it did not walk at all', sim.moves == 0, str(sim.moves))
        check('unreachable: reason names the other component',
              'another walkable component' in (result.get('reason') or ''),
              str(result.get('reason')))


def main() -> int:
    test_parse_probe_reply()
    test_probe_command()
    test_bounds_and_window()
    test_frontier_ranking()
    test_bfs_depth()
    test_hero_tile_is_seeded()
    test_walks_shroud_border_to_target()
    test_end_turn_continues_exploration()
    test_need_turn_without_end_turn_hook()
    test_detour_behind_fog_is_found()
    test_visited_survives_end_turn()
    test_unreachable_pocket_does_not_hang()
    test_battle_stops_exploration()
    test_revealed_but_walled_shroud_contact()
    test_query_blocks_and_auto_answer_continues()
    test_guarded_tiles_are_refused()
    test_guarded_parse()
    test_pick_best_frontier()
    test_visited_is_persisted()
    test_direct_step_is_recorded()
    test_revealed_flag_makes_the_frontier_exact()
    test_target_that_is_seen_but_unreachable_stops_the_walk()
    test_mcp_tool_source_guard()
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed')
    if failed:
        print('FAILED: ' + ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
