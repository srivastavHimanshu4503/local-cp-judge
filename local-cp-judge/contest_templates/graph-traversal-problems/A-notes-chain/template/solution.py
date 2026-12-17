import sys
from collections import deque


# ---------------- your code starts here ----------------
def solve(n: int, m: int, edges: list[tuple[int, int]]) -> list[int]:
    """
    n: number of notes (1 to n)
    m: number of connections
    edges: list of pairs (u, v) representing bidirectional connections
    return: list of note IDs (in ascending order) that cannot be reached from note 1.
            Return empty list [] if all notes are reachable.
    """
    # TODO: Implement your graph traversal starting from note 1
    return []
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    edges: list[tuple[int, int]] = []
    p = 2
    for _ in range(m):
        edges.append((int(data[p]), int(data[p + 1])))
        p += 2
    missing = solve(n, m, edges)
    if not missing:
        sys.stdout.write("0\n")
    else:
        sys.stdout.write(f"{len(missing)}\n{' '.join(map(str, missing))}\n")


if __name__ == "__main__":
    main()
