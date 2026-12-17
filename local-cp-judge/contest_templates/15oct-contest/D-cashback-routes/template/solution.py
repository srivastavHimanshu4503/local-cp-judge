from __future__ import annotations

import sys
import threading

INF = 10**18


def shortest_costs(n: int, routes: list[list[int]], s: int) -> list[int] | None:
    """
    n: number of stops (0 to n-1)
    routes: list of [u, v, w] directed routes with transit cost w
    s: starting stop
    return: list of minimum costs to each stop 0..n-1.
            Unreachable stops should have cost INF.
            Return None if a negative-cost cycle is reachable from s.
    """
    # TODO: Bellman-Ford or SPFA shortest paths with negative cycle detection
    return None


# ===================== DO NOT EDIT BELOW THIS LINE =====================

def _show(x) -> str:
    if x == INF or x == float("inf"):
        return "INF"
    return str(int(x))


def _main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n, m, s = int(data[0]), int(data[1]), int(data[2])
    routes = [[int(data[3 + 3 * i]), int(data[4 + 3 * i]), int(data[5 + 3 * i])] for i in range(m)]
    result = shortest_costs(n, routes, s)
    if result is None:
        print("NEGATIVE CYCLE")
    else:
        sys.stdout.write("\n".join(_show(x) for x in result) + "\n")


def _run() -> None:
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    failed = []

    def target() -> None:
        try:
            _main()
        except BaseException:
            import traceback
            traceback.print_exc()
            failed.append(True)

    worker = threading.Thread(target=target)
    worker.start()
    worker.join()
    sys.stdout.flush()
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    _run()
