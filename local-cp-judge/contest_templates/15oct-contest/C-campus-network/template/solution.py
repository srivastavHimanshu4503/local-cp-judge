from __future__ import annotations

import sys
import threading


def can_reach(n: int, cables: list[list[int]], queries: list[list[int]]) -> list[bool]:
    """
    n: number of campus buildings (0 to n-1)
    cables: list of [u, v] bidirectional network connections
    queries: list of [u, v] connectivity questions
    return: list of booleans, True if u and v are connected, False otherwise
    """
    # TODO: Implement connectivity check (DSU or BFS/DFS components)
    return [False] * len(queries)


# ===================== DO NOT EDIT BELOW THIS LINE =====================

def _main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n, m, q = int(data[0]), int(data[1]), int(data[2])
    cables = [[int(data[3 + 2 * i]), int(data[4 + 2 * i])] for i in range(m)]
    p = 3 + 2 * m
    queries = [[int(data[p + 2 * i]), int(data[p + 2 * i + 1])] for i in range(q)]
    answers = can_reach(n, cables, queries)
    sys.stdout.write("\n".join("YES" if a else "NO" for a in answers) + "\n")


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
