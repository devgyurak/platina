"""Putting operations in order: deletes that need one statement, then batches of what is ready."""

from collections import defaultdict
from collections.abc import Callable, Container, Hashable, Sequence

from platina.core.planner.edges import Edges


class Unordered(Exception):
    """No order keeps every edge. ``left`` are the positions that could not be placed, among
    them every cycle. Internal: the planner reports it as a ``CommitCycle``."""

    def __init__(self, left: tuple[int, ...], /) -> None:
        super().__init__(left)
        self.left = left


def tangled(nodes: Sequence[int], graph: Edges, /) -> list[tuple[int, ...]]:
    """``nodes`` split into groups that reach each other (strongly connected components), each in
    the given order. Tarjan's algorithm with a stack of its own: a chain of rows can be longer
    than Python's recursion limit."""
    wanted = set(nodes)
    number: dict[int, int] = {}
    low: dict[int, int] = {}
    open_nodes: list[int] = []
    is_open: set[int] = set()
    groups: list[tuple[int, ...]] = []
    for start in nodes:
        if start in number:
            continue
        work = [(start, iter([n for n in graph.following(start) if n in wanted]))]
        number[start] = low[start] = len(number)
        open_nodes.append(start)
        is_open.add(start)
        while work:
            node, following = work[-1]
            for after in following:
                if after not in number:
                    number[after] = low[after] = len(number)
                    open_nodes.append(after)
                    is_open.add(after)
                    work.append((after, iter([n for n in graph.following(after) if n in wanted])))
                    break
                if after in is_open:
                    low[node] = min(low[node], number[after])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == number[node]:
                    group: list[int] = []
                    while not group or group[-1] != node:
                        group.append(open_nodes.pop())
                        is_open.discard(group[-1])
                    groups.append(tuple(sorted(group)))
    return sorted(groups)


def batches(
    units: Sequence[tuple[int, ...]],
    graph: Edges,
    signature: Callable[[tuple[int, ...]], Hashable | None],
    /,
) -> list[list[tuple[int, ...]]]:
    """``units`` in an order that keeps every edge, those that can be one statement together. A
    unit is one operation, or several that run in one statement. An :class:`Unordered` when there is no
    such order."""
    unit_of = {node: at for at, unit in enumerate(units) for node in unit}
    after: list[set[int]] = [
        {unit_of[to] for node in unit for to in graph.following(node)} - {at}
        for at, unit in enumerate(units)
    ]
    waiting = [0] * len(units)
    for targets in after:
        for target in targets:
            waiting[target] += 1
    signatures = [signature(unit) for unit in units]
    blocked: dict[Hashable, int] = defaultdict(int)
    ready: dict[Hashable, list[int]] = {}
    for at, one in enumerate(signatures):
        if waiting[at]:
            blocked[one] += 1
        else:
            ready.setdefault(one, []).append(at)
    result: list[list[tuple[int, ...]]] = []
    done = 0
    while ready:
        # A statement that no later row could join goes first; otherwise the first one written.
        # What is no statement (``None``) holds nothing back.
        chosen = min(ready, key=lambda one: (one is not None, blocked[one] > 0, ready[one][0]))
        batch = sorted(ready.pop(chosen))
        result.append([units[at] for at in batch])
        done += len(batch)
        for at in batch:
            for target in after[at]:
                waiting[target] -= 1
                if not waiting[target]:
                    blocked[signatures[target]] -= 1
                    ready.setdefault(signatures[target], []).append(target)
    if done < len(units):
        raise Unordered(tuple(node for at, n in enumerate(waiting) if n for node in units[at]))
    return result


def cycle(left: Sequence[int], starts: Container[int], graph: Edges, /) -> tuple[int, ...]:
    """A shortest cycle through the first of ``left`` that is in ``starts`` and on one; its first
    position is repeated at the end."""
    for group in tangled(sorted(left), graph):
        start = next((node for node in group if node in starts), None)
        if start is not None and len(group) > 1:
            return _shortest(start, set(group), graph)
    raise AssertionError("operations that cannot be ordered have no cycle")


def _shortest(start: int, group: set[int], graph: Edges) -> tuple[int, ...]:
    came: dict[int, int] = {}
    queue = [start]
    for node in queue:
        for after in graph.following(node):
            if after == start:
                path = [start, node]
                while path[-1] != start:
                    path.append(came[path[-1]])
                return tuple(reversed(path))
            if after in group and after not in came:
                came[after] = node
                queue.append(after)
    raise AssertionError("the group has no cycle through its first operation")
