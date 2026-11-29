# -*- coding: utf-8 -*-
"""Fog-frontier exploration pathfinding ("walk the border of the black shroud").

Why this exists
---------------
The adventure-map pathfinder that the pinned client uses for BOTH the hover arrows and the
move orders is ``CPlayerInterface::getPathsInfo`` -> ``CPathfinder`` with
``PathfinderUtil::evaluateAccessibility``, whose first rule is::

    if(!fow[pos])
        return EPathAccessibility::BLOCKED;

``fow`` is the player-team ``fogOfWarMap``: 0 = tile was never revealed (black shroud),
1 = revealed (permanently - ``CGameState::initFogOfWar`` / ``GameStatePackVisitor`` only ever
set it to 1).  Consequences that matter for planning:

  * an unrevealed tile is NOT pathable at all -> ``probe`` answers ``reachable=0`` and
    ``move_hero`` refuses with ``ERR no_path``;
  * ``probe`` also answers ``reachable=0`` for the hero's own tile (``CPathsInfo::getPath``
    refuses a node without predecessor), so the hero tile is seeded into the reachable set;
  * therefore ``reachable=0`` for a far target proves **nothing**: the target may simply
    still be behind the shroud, or a guard monster may stand on the only corridor
    (BLOCKVIS tiles can be attacked but never walked through);
  * the only way to open the shroud is to walk the hero to revealed tiles that touch the
    shroud border: the hero's sight (``getSightRadius``) reveals the next ring, the border
    moves, repeat.

That is the "brute force only when stuck" search the player asked for: traverse the tiles
around the black shroud, step on the ones closest to the goal, and let each step reveal the
next ring of shroud until the goal becomes genuinely reachable (or the border is exhausted).

The algorithm
-------------
::

    repeat (move budget / turn budget / battle / stuck)
        region   = probe(whole level, ONE read-only command)   # complete reachable set
        if target in region and reachable:                     # a real path exists now
            move(target) ; done
        else:
            frontier = reachable tiles touching a non-reachable tile
            take the UNVISITED border tile nearest to the target
            move(it)                 # stepping there lets the sight radius reveal the ring
    until target reached / border exhausted / budget used

Two lessons from the live runs are baked in:

  * probe the WHOLE level.  A sliding window can leave the shroud border just outside it,
    and the returned "reachable" set is then only the part of the component inside the window.
  * the visited border set must survive end-of-turn.  A purely distance-ordered walk parks
    in front of a dead end and repeats the same tour every day; the corner tile that opens
    the passage (live: the east corner of the underground pocket) is only reached by
    traversing the border.

The module stays bridge-agnostic: ``probe`` / ``move`` / ``observe`` are injected callables,
so the same code is covered by offline unit tests, used by the MCP tool
``explore_toward`` and by the live CLI ``tools/fog_path_live.py``.
"""
from __future__ import annotations

import json
import os
import re

# 8-neighbourhood: heroes move diagonally on the adventure map, so path distance (and the
# frontier adjacency test) must use it.
ADJ8 = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))

MAX_RADIUS_CAP = 16          # hard cap: (2r+1)^2 probe targets grows quadratically
DEFAULT_RADIUS = 8
DEFAULT_MAX_STEPS = 8
# One probe command can carry the whole level (measured: 1296 tiles in 0.1 s on the pinned
# client).  That makes the `reachable` set *complete*, which is what the border traversal
# needs - a sliding window can hide the shroud border just outside it.
FULL_LEVEL_PROBE_TILES = 8192

_TILE_RE = re.compile(r'(-?\d+),(-?\d+),(-?\d+)=([01])')
_FACT_RE = re.compile(r'(turns|cost|len|teleport|embark|guarded|mon|cross|rev)=(-?\d+)')
_PROBE_FACTS = ('turns', 'cost', 'len', 'teleport', 'embark', 'guarded', 'mon', 'cross', 'rev')
# Facts the bridge may omit entirely.  `rev` stays None when absent (unknown) so frontier
# detection can tell "old bridge" from "everything is still fog".
_OPTIONAL_FACTS = ('teleport', 'embark', 'guarded', 'mon', 'cross')

MOVE_ACCEPTED = ('completed', 'submitted')

# Status values returned by FogExplorer.run(); 'direct'/'frontier' mean "one action accepted,
# re-observe and continue", they are NOT a claim that the target was reached.
STATUS_DIRECT = 'direct'
STATUS_REACHED = 'reached'
STATUS_BATTLE = 'battle'
STATUS_STUCK = 'stuck'
# The target is revealed but sits in another walkable component (water/wall between us and it).
# Without this the explorer keeps touring the shroud border for days -- live: ten turns of walking
# while the blue town was plainly visible across a river.
STATUS_TARGET_UNREACHABLE = 'target_unreachable'
STATUS_NO_PROGRESS = 'no_progress'
STATUS_MAX_STEPS = 'max_steps'
STATUS_NO_STATE = 'no_state'
STATUS_NO_HERO = 'no_hero'
STATUS_MOVE_FAILED = 'move_failed'
STATUS_NEED_TURN = 'need_turn'
STATUS_END_TURN_FAILED = 'end_turn_failed'
STATUS_QUERY = 'query_pending'
STATUS_QUERY_FAILED = 'query_failed'


# ---------------------------------------------------------------------- parsing helpers
def parse_probe_reply(reply: str) -> dict[tuple[int, int, int], dict]:
    """Parse a bridge ``probe`` reply line into ``{tile: {reachable, turns, cost, ...}}``.

    Example reply::

        seq=7 OK probe 11,25,1=1 turns=0 cost=141 len=2 teleport=0 embark=0 12,24,1=0
    """
    text = str(reply or '')
    # Tolerate the "seq=N OK probe" prefix as well as a bare "OK probe ..." body.
    tokens = text.split()
    out: dict[tuple[int, int, int], dict] = {}
    current = None
    for token in tokens:
        tile_match = _TILE_RE.fullmatch(token)
        if tile_match:
            tile = (int(tile_match.group(1)), int(tile_match.group(2)), int(tile_match.group(3)))
            current = {'tile': tile, 'reachable': tile_match.group(4) == '1'}
            for fact in _PROBE_FACTS:
                # `guarded`/`rev` default to 0 when the bridge does not send them: unknown ->
                # treated exactly like before those fields existed.
                current[fact] = 0 if fact in _OPTIONAL_FACTS else None
            out[tile] = current
            continue
        fact_match = _FACT_RE.fullmatch(token)
        if fact_match and current is not None:
            current[fact_match.group(1)] = int(fact_match.group(2))
    return out


def probe_command(hero: int, tiles) -> str:
    """Build ONE single-line bridge command probing every tile (the bridge accepts a list)."""
    parts = [f'probe {int(hero)}']
    for tile in tiles:
        parts.append(f'{int(tile[0])} {int(tile[1])} {int(tile[2])}')
    return ' '.join(parts)


# ---------------------------------------------------------------------- geometry helpers
def score_fields(cand: dict) -> dict:
    """The score block written into every move's trace, with defaults.

    Live 11-29 22:07: the AI-port branch built candidates without `shroud_contact` / `turns`,
    while the trace read them with [] and crashed with KeyError mid-exploration.  Reading with
    defaults means a new branch cannot break the trace again.
    """
    return {'distance': cand.get('distance'),
            'depth': cand.get('depth'),
            'shroud_contact': cand.get('shroud_contact', 0),
            'reveal_score': cand.get('reveal_score', 0),
            'turns': cand.get('turns')}


def manhattan(a, b) -> int:
    return abs(int(a[0]) - int(b[0])) + abs(int(a[1]) - int(b[1]))


def neighbours8(tile):
    x, y, z = int(tile[0]), int(tile[1]), int(tile[2])
    for dx, dy in ADJ8:
        yield (x + dx, y + dy, z)


def observed_bounds(state: dict) -> tuple[int, int, int, int]:
    """Map box ``(minx, miny, maxx, maxy)`` that is safe to probe.

    The pinned engine indexes ``fogOfWarMap`` WITHOUT bounds checks
    (``MapTilesStorage::getTileIndex`` only asserts in debug builds), so probing a tile
    outside the map is undefined behaviour.  Coordinates that the state already reports
    (heroes/towns/objects). 0 is a valid minimum on every H3 map, so the box never extends
    into negative coordinates.  Callers that know the scenario dimensions should pass
    ``map_w``/``map_h`` explicitly instead of relying on this inference.
    """
    xs: list[int] = []
    ys: list[int] = []

    def _take(obj) -> None:
        for key in ('pos', 'visitable', 'tile', 'anchor'):
            value = obj.get(key) if isinstance(obj, dict) else None
            if isinstance(value, (list, tuple)) and len(value) >= 2:
                try:
                    xs.append(int(value[0]))
                    ys.append(int(value[1]))
                except (TypeError, ValueError):
                    continue

    for section in ('heroes', 'towns', 'objects'):
        for obj in state.get(section) or []:
            _take(obj)
    if not xs or not ys:
        # Nothing observed yet: a 1x1 box is the only provably safe answer.
        return (0, 0, 0, 0)
    return (0, 0, max(xs), max(ys))


def bounds_from_map(map_w: int, map_h: int) -> tuple[int, int, int, int]:
    """Explicit map box for a scenario of known dimensions (0-based inclusive)."""
    if int(map_w) <= 0 or int(map_h) <= 0:
        raise ValueError('map_w/map_h must be positive')
    return (0, 0, int(map_w) - 1, int(map_h) - 1)


def window_tiles(center, radius: int, bounds: tuple[int, int, int, int]):
    """All tiles of the hero's layer inside the square window AND inside the safe map box."""
    minx, miny, maxx, maxy = bounds
    cx, cy, cz = int(center[0]), int(center[1]), int(center[2])
    radius = max(0, int(radius))
    tiles = []
    for x in range(cx - radius, cx + radius + 1):
        if x < minx or x > maxx:
            continue
        for y in range(cy - radius, cy + radius + 1):
            if y < miny or y > maxy:
                continue
            tiles.append((x, y, cz))
    return tiles


def bfs_depth(start, walkable) -> dict:
    """Breadth-first step distance inside the reachable set (the BFS of the border search)."""
    depth = {start: 0}
    queue = [start]
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        for neighbour in neighbours8(current):
            if neighbour in walkable and neighbour not in depth:
                depth[neighbour] = depth[current] + 1
                queue.append(neighbour)
    return depth


# ---------------------------------------------------------------------- frontier search
def reachable_tiles(region: dict) -> set:
    return {tile for tile, data in region.items() if data.get('reachable')}


def frontier_candidates(region: dict, hero_tile, target,
                        blocked=frozenset()) -> list[dict]:
    """Rank the shroud-border tiles: closest to the target first, then cheapest, then most fog.

    A candidate is a REACHABLE tile with at least one probed neighbour that is not reachable
    (unrevealed shroud, wall, water, or a monster standing on the corridor).  Neighbours
    outside the probed window are ignored - their state is unknown, not "shroud".
    """
    walkable = reachable_tiles(region)
    # Engine quirk (CGPathNode.cpp:78): getPath() returns false when the node has no
    # predecessor, so `probe` reports reachable=0 for the hero's OWN tile.  The hero is
    # obviously standing there, so it must be part of the reachable graph.
    if hero_tile in region and not region[hero_tile].get('reachable'):
        region[hero_tile]['reachable'] = True
    walkable.add(hero_tile)
    if not walkable:
        return []
    depth = bfs_depth(hero_tile, walkable)
    hero_distance = manhattan(hero_tile, target)
    # Does this probe carry the engine's "revealed" flag?  With it the frontier is exact: a tile
    # of black shroud, not merely a wall.  Without it (older bridge) fall back to "neighbour is
    # not reachable", which cannot tell shroud from mountains and is why a sweep once circled the
    # same band for a dozen turns instead of opening new ground.
    has_rev = any(entry.get('rev') is not None for entry in region.values())
    candidates = []
    guarded_skipped = 0
    for tile in sorted(walkable):
        if tile in blocked:
            continue
        # A tile the BFS could not reach from the hero is NOT a usable frontier candidate, even
        # when the probe marked it reachable: with `reveal_score` as the primary key such a tile
        # scores ~0 and would only win when every real candidate ties at 0 -- which is how an
        # exploration run picked a tile 30 steps away in a dead pocket (observed live
        # 2026-11-29).  Dropping them here is what keeps the score meaningful.
        if tile != hero_tile and depth.get(tile, 1 << 30) >= (1 << 30):
            continue
        # His rule for the ring around a wandering monster: it may be walked THROUGH, but not
        # STOPPED ON.  So a ring tile is never a destination while longer paths crossing the ring
        # stay fine.  `mon`/`cross` are the two cases that would actually start a fight (ending on
        # the stack, or a route that steps over it).
        if (region[tile].get('mon') or region[tile].get('cross')
                or region[tile].get('guarded')):
            guarded_skipped += 1
            continue
        shroud_contact = 0
        for neighbour in neighbours8(tile):
            if neighbour not in region:
                continue
            entry = region[neighbour]
            rev = entry.get('rev')
            if rev is not None:
                # exact: only genuinely unseen tiles count as shroud
                if not rev:
                    shroud_contact += 1
            elif not entry.get('reachable'):
                shroud_contact += 1
        if shroud_contact == 0:
            continue
        candidates.append({
            'tile': tile,
            'distance': manhattan(tile, target),
            'depth': depth.get(tile, 1 << 30),
            'shroud_contact': shroud_contact,
            'turns': region[tile].get('turns'),
            # VCMI AI 的打分（AI/Nullkiller2/Helpers/ExplorationHelper.cpp:162）：
            #     value = tilesDiscovered * tilesDiscovered / movementCost
            # 我们拿不到 sightRadius，就用 8 邻接里未探明的格数当 tilesDiscovered，
            # 用 BFS 深度当移动力代价。平方是因为「一次揭开一大片」比「多走两格」值钱得多。
            'reveal_score': (shroud_contact + 1) ** 2 / max(1, depth.get(tile, 1 << 30)),
            # 方向优先 —— 这一条是必须的，不是保守：AI 的 ExplorationHelper 也是先
            # `scanSector(scanRadius)` 朝目标扫，只在扇区内部挑格子。把 reveal_score 放在
            # 方向之上，会让英雄跑去「更能揭开」的开阔处、绕开目标（实测两套离线测试立刻
            # 失败：目标 (16,5) 走不到）。所以：不倒退的候选先走，方向内才比揭开量。
            'towards_target': manhattan(tile, target) < hero_distance,
        })
    # 同回合能到的先（多回合目标只走第一段，先用「更近目标」排序会白烧移动力）。
    # 主键是 distance —— 这个接口的语义就是「往那边走」，目标是**约束**不是偏好：
    # 把 reveal_score 抬到 distance 上面，英雄会跑去更能揭开的开阔处、绕开目标
    # （实测：目标 (16,5) 走 16 步 zigzag 到 (18,7)，到不了）。
    # reveal_score 只做**同距离段内**的优选：一样近的几格，挑揭开得多的那格。
    # （D42 那个「目标拿到就收工、地下一大片没看过」是**上层不继续摸**的问题，
    #  不是这个排序造成的 —— 那次小刻归错了原因。）
    candidates.sort(key=lambda cand: (cand['turns'] not in (None, 0),
                                      cand['distance'],
                                      -cand['reveal_score'], cand['depth'],
                                      cand['tile']))
    return candidates


def pick_best_frontier(region: dict, hero_tile, *, blocked=frozenset(), visited=frozenset()):
    """Pick the frontier tile worth revealing most, WITHOUT a direction preference.

    This is the VCMI AI's own way of choosing an exploration goal
    (AI/Nullkiller2/Behaviors/ExplorationBehavior.cpp -> ExplorationHelper): it scores every
    candidate border tile and takes the best one; there is no "target coordinate" in the AI's
    exploration at all.  `explore_toward` needs a target, so this returns the tile to aim at.

    Score = (adjacent-unrevealed-tiles + 1)^2 / bfs-depth, i.e. reveal-per-move
    (ExplorationHelper.cpp:162: tilesDiscovered^2 / movementCost).

    Returns (tile, candidates) -- tile is None when nothing is worth walking to.  Skipped:
    guarded tiles (a monster's control ring), unreachable-by-BFS tiles, already-visited tiles,
    and the hero's own tile.
    """
    cs = frontier_candidates(region, hero_tile, hero_tile, blocked=blocked)
    usable = [c for c in cs
              if c['tile'] != hero_tile and c['tile'] not in visited
              and not region.get(c['tile'], {}).get('mon')]
    if not usable:
        return None, []
    usable.sort(key=lambda c: (-c['reveal_score'], c['depth'], c['tile']))
    return usable[0]['tile'], usable


def hero_tile(state: dict, hero: int):
    """Interaction tile of the hero (``tile``/``visitable``; ``pos`` is only the sprite anchor)."""
    heroes = (state or {}).get('heroes') or []
    if not isinstance(hero, int) or hero < 0 or hero >= len(heroes):
        return None
    entry = heroes[hero]
    for key in ('tile', 'visitable', 'pos'):
        value = entry.get(key)
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return (int(value[0]), int(value[1]), int(value[2]))
    return None


def hero_movement(state: dict, hero: int):
    heroes = (state or {}).get('heroes') or []
    if isinstance(hero, int) and 0 <= hero < len(heroes):
        try:
            return int(heroes[hero].get('movement'))
        except (TypeError, ValueError):
            return None
    return None


def battle_active(state: dict) -> bool:
    return bool(((state or {}).get('battle') or {}).get('active'))


def move_accepted(result) -> bool:
    """True when the move command was accepted (completed or at least submitted)."""
    if not isinstance(result, dict):
        return False
    if result.get('ok') is False and result.get('status') not in MOVE_ACCEPTED:
        return False
    return str(result.get('status') or '').lower() in MOVE_ACCEPTED


# ---------------------------------------------------------------------- explorer driver
class FogExplorer:
    """Brute-force shroud-border explorer used only when normal progress is stuck.

    Parameters are injected callables so tests never touch a client:

    ``probe(tiles)``
        send ONE ``probe`` command for every tile and return ``parse_probe_reply``'s dict.
        Read-only.
    ``move(tile)``
        issue exactly ONE movement order and return a dict with a ``status`` field
        (``completed``/``submitted`` = accepted, anything else = not accepted).
    ``observe()``
        return the current bridge state dict (``state.json`` body).
    ``end_turn()`` (optional)
        end the turn so the search can continue on the next day (bounded by ``max_turns``);
        return a dict with a ``status`` field like ``move``.
    """

    def __init__(self, *, probe, move, observe, hero: int, target,
                 bounds: tuple[int, int, int, int] | None = None,
                 radius: int = DEFAULT_RADIUS, max_radius: int = 12,
                 max_steps: int = DEFAULT_MAX_STEPS, log=None,
                 end_turn=None, max_turns: int = 0, answer_query=None,
                 visited_store=None, blocked_tiles=None, sight_radius: int = 2):
        self.probe = probe
        self.move = move
        self.observe = observe
        self.end_turn = end_turn
        self.answer_query = answer_query
        self.max_turns = max(0, int(max_turns))
        self.hero = int(hero)
        self.target = (int(target[0]), int(target[1]),
                       int(target[2]) if len(target) > 2 else 0)
        self.bounds = bounds or (0, 0, 0, 0)
        self.radius = max(1, min(int(radius), MAX_RADIUS_CAP))
        self.max_radius = max(self.radius, min(int(max_radius), MAX_RADIUS_CAP))
        self.max_steps = max(1, int(max_steps))
        self.log = log or (lambda _msg: None)
        # Brute-force bookkeeping: candidates that already failed, tiles the hero already
        # stood on, and the last probe statistics (surfaced in the result for auditing).
        self.failed: set = set()
        # `visited` MUST survive across process invocations: DSH calls this through a fresh
        # python process every time, so an in-memory set is always empty and the "don't walk
        # yesterday's border again" rule never fires -- observed live: two consecutive days
        # walked (7,5)->(12,5)->(11,5) while the reachable region stayed at 144.
        # Optional `visited_store` is a JSON file path to persist it in.
        self.visited_store = visited_store
        # Tiles that must never be chosen as a destination even when the probe calls them
        # reachable: the caller passes the visible monster positions here.  `guardPos == tile`
        # (the `mon` field) misses a stack that stands on a visitable offset, and stepping on such
        # a tile starts a fight - which cost two heroes on 2026-11-29 (both BATTLE_END outcome=lost
        # with their_losses=none).
        self.blocked_tiles = set(blocked_tiles or ())
        # The AI counts newly revealed tiles inside the hero's own sight radius; keep it a field
        # so a hero with a sight bonus stays correct.
        self.sight_radius = max(1, int(sight_radius))
        self.visited: set = self._load_visited()
        self.revealed: set = set()
        self.stats = {'probes': 0, 'probe_tiles': 0, 'region_reachable': 0,
                      'revealed_tiles': 0, 'region_growth': [], 'frontier_seen': 0,
                      'moves_sent': 0}

    # -- persistent bookkeeping -----------------------------------------------------
    def _load_visited(self) -> set:
        """Load the walked-border set from ``visited_store`` (JSON list of [x,y,z])."""
        if not self.visited_store:
            return set()
        try:
            with open(self.visited_store, encoding='utf-8') as handle:
                raw = json.load(handle)
        except (OSError, ValueError):
            return set()
        out = set()
        for item in raw if isinstance(raw, list) else []:
            try:
                out.add((int(item[0]), int(item[1]), int(item[2])))
            except (TypeError, ValueError, IndexError):
                continue
        return out

    def _save_visited(self) -> None:
        if not self.visited_store:
            return
        tmp = str(self.visited_store) + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as handle:
                json.dump(sorted(self.visited), handle)
            os.replace(tmp, self.visited_store)
        except OSError:
            pass

    # -- one probe round ------------------------------------------------------------
    def region_tiles(self, hero_tile, full: bool = False):
        """Tiles to probe: a local window by default, the whole level only on request.

        Probing the whole level costs ~1700-5200 getPath calls per step and dominated the runtime
        of one exploration step (0.88 s live).  Exploration only needs the fog border around the
        hero, so the window is enough; run() escalates to the full level when the window shows no
        candidate at all.
        """
        minx, miny, maxx, maxy = self.bounds
        area = max(0, maxx - minx + 1) * max(0, maxy - miny + 1)
        if full and area <= FULL_LEVEL_PROBE_TILES:
            minz = maxz = int(hero_tile[2])
            return [(x, y, minz) for x in range(minx, maxx + 1)
                    for y in range(miny, maxy + 1)]
        return window_tiles(hero_tile, max(self.radius, 10), self.bounds)

    def _probe_region(self, hero_tile, full: bool = False) -> dict:
        region = self.probe(self.region_tiles(hero_tile, full=full))
        self.stats['probes'] += 1
        self.stats['probe_tiles'] += len(region)
        reachable = reachable_tiles(region)
        self.stats['region_reachable'] = len(reachable)
        self.revealed |= reachable
        return region

    # -- main loop -------------------------------------------------------------------
    def run(self, max_moves: int | None = None, max_turns: int | None = None) -> dict:
        """Walk the shroud border until the target is reachable, the border is exhausted or
        the move/turn budget runs out.  ``max_turns`` > 0 (and an ``end_turn`` callable) lets
        the search continue on later days when the hero's movement points are spent."""
        move_budget = self.max_steps if max_moves is None else max(1, int(max_moves))
        turn_budget = self.max_turns if max_turns is None else max(0, int(max_turns))
        trace: list[dict] = []
        recent: list = []
        moves = 0
        turns = 0
        last_region_size = None
        while moves < move_budget:
            state = self.observe()
            if not isinstance(state, dict) or not state.get('heroes'):
                return {'ok': False, 'status': STATUS_NO_STATE, 'trace': trace,
                        'stats': dict(self.stats)}
            if battle_active(state):
                battle = state.get('battle') or {}
                return {'ok': False, 'status': STATUS_BATTLE, 'trace': trace,
                        'battle_round': battle.get('round'), 'stats': dict(self.stats),
                        'hint': 'battle started; decide the fight before exploring again'}
            query = state.get('query')
            if isinstance(query, dict) and query.get('id') is not None:
                # A UI query (chest/quest/monster prompt) blocks every movement order: the
                # live run froze exactly here with a 宝箱 "gold or experience" dialog.
                if self.answer_query is None:
                    return {'ok': False, 'status': STATUS_QUERY, 'trace': trace,
                            'query': query, 'turns': turns, 'stats': dict(self.stats),
                            'hint': 'answer the open query (game_act answer) before exploring'}
                result = self.answer_query(query)
                trace.append({'step': len(trace), 'kind': 'answer_query',
                              'query_id': query.get('id'), 'move': result})
                if not move_accepted(result):
                    return {'ok': False, 'status': STATUS_QUERY_FAILED,
                            'query': query, 'move': result, 'trace': trace,
                            'turns': turns, 'stats': dict(self.stats)}
                continue
            current = hero_tile(state, self.hero)
            if current is None:
                return {'ok': False, 'status': STATUS_NO_HERO, 'trace': trace,
                        'stats': dict(self.stats)}
            if current == self.target:
                return {'ok': True, 'status': STATUS_REACHED, 'hero_tile': current,
                        'turns': turns, 'trace': trace, 'stats': dict(self.stats)}

            movement = hero_movement(state, self.hero)
            if movement == 0:
                # No movement points left: the border cannot be walked any further today.
                if self.end_turn is None or turns >= turn_budget:
                    return {'ok': False, 'status': STATUS_NEED_TURN, 'hero_tile': current,
                            'turns': turns, 'movement': movement, 'trace': trace,
                            'stats': dict(self.stats),
                            'hint': 'movement exhausted; end the turn (or pass max_turns) '
                                    'to keep walking the shroud border'}
                result = self.end_turn()
                turns += 1
                trace.append({'step': len(trace), 'kind': 'end_turn', 'turn': turns,
                              'move': result})
                if not move_accepted(result):
                    return {'ok': False, 'status': STATUS_END_TURN_FAILED,
                            'hero_tile': current, 'turns': turns, 'move': result,
                            'trace': trace, 'stats': dict(self.stats)}
                recent = []                   # a new day; keep `visited` - the border walked
                continue                      # yesterday must not be walked again

            region = self._probe_region(current)
            # Growth is measured on the accumulated REACHABLE set, not on this probe's window:
            # with windowed probing the window size does not grow even while new ground opens, and
            # comparing window sizes made the explorer declare "no_progress" immediately.
            size = len(self.revealed)
            growth = None if last_region_size is None else size - last_region_size
            self.stats['region_growth'].append(growth)
            self.stats['revealed_tiles'] = len(self.revealed)
            last_region_size = size
            # Give up when stepping along the border stops opening anything: continuing only burns
            # days circling obstacles that will never become walkable.
            if growth is not None and growth <= 0:
                stalled += 1
            else:
                stalled = 0
            if stalled >= 3:
                return {'ok': False, 'status': STATUS_NO_PROGRESS, 'hero_tile': current,
                        'target': self.target,
                        'reason': 'the walkable region has not grown for %d probes' % stalled,
                        'turns': turns, 'trace': trace, 'stats': dict(self.stats),
                        'hint': 'this direction is walled off; try another hero, a boat or a gate'}
            target_probe = region.get(self.target)
            if target_probe and target_probe.get('reachable'):
                result = self.move(self.target)
                self.stats['moves_sent'] += 1
                trace.append({'step': len(trace), 'kind': 'direct', 'from': current,
                              'to': self.target, 'move': result})
                if move_accepted(result):
                    # Record the step.  Without this the `direct` path -- by far the most common
                    # one when the chosen target is a single step away -- left `visited` untouched,
                    # so the next call picked the very same tile again.  Observed live: six days
                    # ping-ponging between (13,12) and (14,11).
                    self.visited.add(current)
                    self.visited.add(self.target)
                    self._save_visited()
                    return {'ok': True, 'status': STATUS_DIRECT, 'hero_tile': current,
                            'target': self.target, 'move': result, 'turns': turns,
                            'trace': trace, 'stats': dict(self.stats)}
                self.failed.add(self.target)
                return {'ok': False, 'status': STATUS_MOVE_FAILED, 'hero_tile': current,
                        'target': self.target, 'move': result, 'turns': turns,
                        'trace': trace, 'stats': dict(self.stats)}

            if target_probe is not None and not target_probe.get('reachable') and target_probe.get('rev'):
                # The probe covers the whole level, so this is conclusive: the target has been
                # seen but lies in another walkable component (water / wall).  Touring the shroud
                # border cannot connect us to it -- say so instead of walking for days.
                return {'ok': False, 'status': STATUS_TARGET_UNREACHABLE, 'hero_tile': current,
                        'target': self.target,
                        'reason': 'target tile is revealed but not reachable from this hero '
                                  '(water, wall or another walkable component)',
                        'turns': turns, 'trace': trace, 'stats': dict(self.stats),
                        'hint': 'needs another route: a boat, a teleport/subterranean gate, or a '
                                'hero on the other side'}


            candidates = frontier_candidates(region, current, self.target, blocked=self.failed)
            candidates = [cand for cand in candidates if cand['tile'] not in self.blocked_tiles]
            if not candidates:
                # The local window is exhausted - widen to the whole level before concluding that
                # the border is done.  Costs one expensive probe, only when the cheap one finds
                # nothing (the window probe is ~6x cheaper).
                region = self._probe_region(current, full=True)
                candidates = frontier_candidates(region, current, self.target, blocked=self.failed)
            self.stats['frontier_seen'] = len(candidates)
            # Never "step on" the tile the hero is already standing on: the sight ring is
            # already revealed from there, so it cannot open anything new.
            candidates = [cand for cand in candidates if cand['tile'] != current]
            # Border traversal: every border tile has to be stepped on once - a greedy
            # "closest to the target" walk alone can park in front of a dead end and never
            # try the corner that actually opens a passage (observed live: the north border
            # of the underground pocket was exhausted while the east corner (9,33) was what
            # revealed the next corridor).  So: unvisited border tiles first, target
            # direction as the ordering inside that set, and the visited set survives
            # end-of-turn so a new day does not replay the same tour.
            pool = [cand for cand in candidates if cand['tile'] not in self.visited]
            if not pool:
                # Say WHY the border is exhausted.  "every tile was visited" and "every tile is
                # inside a monster's control ring" need completely different next actions
                # (look elsewhere vs. come back with an army), so do not blur them.
                guarded_total = sum(1 for data in region.values() if data.get('guarded'))
                exhausted_by_monsters = guarded_total > 0 and not candidates
                return {'ok': False, 'status': STATUS_STUCK, 'hero_tile': current,
                        'reason': ('every shroud-border tile here is inside a monster\'s control '
                                   'ring (%d guarded tiles probed)' % guarded_total)
                                  if exhausted_by_monsters else
                                  'every shroud-border tile in the probed area was visited',
                        'guarded_tiles': guarded_total,
                        'turns': turns, 'trace': trace, 'stats': dict(self.stats),
                        'hint': ('monsters own the whole border here; bring an army or probe '
                                 'another direction') if exhausted_by_monsters else
                                ('the border is exhausted (walls/void) or the target is in '
                                 'another walkable component; try another hero or entrance')}
            target_known = target_probe is not None and bool(target_probe.get('rev'))
            if target_known:
                local_radius = max(12, int(getattr(self, 'radius', 12)))
                local_pool = [cand for cand in pool
                              if manhattan(cand['tile'], current) <= local_radius]
                if local_pool:
                    pool = local_pool
                pool.sort(key=lambda cand: (cand['tile'] in recent,
                                            cand['distance'], -cand.get('reveal_score', 0),
                                            cand['depth'], cand['tile']))
            else:
                # Faithful port of the AI's exploration pick.
                #   ExplorationBehavior.cpp:75/81/89  -> scanSector(1), scanSector(30), scanMap()
                #   ExplorationHelper.cpp:140 scanTile -> skip unreachable / 0 discovered / cost<=0
                #   ExplorationHelper.cpp:162        -> value = discovered*discovered / movementCost
                #   ExplorationHelper.cpp:186        -> discovered = hidden tiles in circular sight
                #   ExplorationHelper.cpp:201        -> allowDeadEndCancellation: a hidden tile only
                #                                       counts if it has a reachable neighbour
                # Candidates are ALL visible walkable tiles (not just the shroud edge) - standing
                # two tiles short of the fog still reveals, and the AI scores that properly.
                sight = max(1, int(getattr(self, 'sight_radius', 2)))
                walkable = reachable_tiles(region)
                walkable.add(tuple(current))
                hidden = {tile for tile, data in region.items() if not data.get('rev')}

                def reachable_neighbour(tile):
                    for nb in neighbours8(tile):
                        if nb in walkable:
                            return True
                    return False

                def discovered_at(tile):
                    total = 0
                    for dx in range(-sight, sight + 1):
                        for dy in range(-sight, sight + 1):
                            if (dx * dx + dy * dy) ** 0.5 - 0.5 >= sight:
                                continue                    # circular sight radius
                            nb = (tile[0] + dx, tile[1] + dy, tile[2])
                            if nb in hidden and reachable_neighbour(nb):
                                total += 1
                    return total

                ai_candidates = []
                for tile in walkable:
                    if tile == tuple(current) or tile in self.failed or tile in self.visited:
                        continue
                    data = region.get(tile)
                    if not data or not data.get('rev'):
                        continue                                # not currently visible
                    if data.get('mon') or data.get('cross') or data.get('guarded'):
                        continue                                # fight / no stopping allowed
                    cost = data.get('cost')
                    if not cost or cost <= 0:
                        continue                                # AI skips these as well
                    discovered = discovered_at(tile)
                    if not discovered:
                        continue
                    shroud_contact = 0
                    for nb in neighbours8(tile):
                        entry = region.get(nb)
                        if entry is None:
                            continue
                        rev = entry.get('rev')
                        if (rev is not None and not rev) or (rev is None and not entry.get('reachable')):
                            shroud_contact += 1
                    ai_candidates.append({'tile': tile, 'value': (discovered * discovered) / float(cost),
                                          'discovered': discovered, 'distance': manhattan(tile, current),
                                          'depth': 0, 'cost': cost,
                                          # kept for the trace/score fields, which every move
                                          # records (it used to KeyError here when the AI branch
                                          # produced candidates without them - live 11-29 22:07)
                                          'shroud_contact': shroud_contact,
                                          'reveal_score': (shroud_contact + 1) ** 2})
                # scanSector(1) -> scanSector(30) -> whole map, exactly the AI's escalation.
                chosen = []
                for limit in (1, 30, None):
                    if limit is None:
                        chosen = ai_candidates
                    else:
                        chosen = [c for c in ai_candidates if c['distance'] <= limit]
                    if chosen:
                        break
                pool = chosen if chosen else pool
                pool.sort(key=lambda cand: (-cand.get('value', 0), cand['tile']))

            moved = None
            interrupted = False
            for cand in pool[:4]:
                result = self.move(cand['tile'])
                self.stats['moves_sent'] += 1
                accepted = move_accepted(result)
                trace.append({'step': len(trace), 'kind': 'frontier', 'from': current,
                              'to': cand['tile'],
                              'score': score_fields(cand),
                              'move': result})
                if accepted:
                    moved = cand
                    break
                self.failed.add(cand['tile'])
                # A chest/quest dialog or a battle can appear *during* the move.  While a
                # query is open every further move_hero is silently swallowed (live: 3x12 s
                # wasted on "reply received but effect not observed"), so stop here and let
                # the outer loop answer it / report the battle.
                fresh = self.observe()
                if battle_active(fresh) or (isinstance(fresh, dict) and fresh.get('query')):
                    interrupted = True
                    break
            if moved is None and interrupted:
                continue
            if moved is None:
                return {'ok': False, 'status': STATUS_STUCK, 'hero_tile': current,
                        'reason': 'every shroud-border move was refused',
                        'turns': turns, 'trace': trace, 'stats': dict(self.stats)}

            moves += 1
            recent = ([current] + recent)[:2]
            self.visited.add(current)
            self.visited.add(moved['tile'])
            self._save_visited()
            # The loop re-observes and re-probes: stepping on the border made the hero's
            # sight reveal the next ring of shroud, so the window content changes.

        state = self.observe()
        return {'ok': False, 'status': STATUS_MAX_STEPS,
                'hero_tile': hero_tile(state, self.hero) if isinstance(state, dict) else None,
                'turns': turns, 'moves': moves, 'trace': trace, 'stats': dict(self.stats)}
