import sys


# ---------------- your code starts here ----------------
def solve(n: int, m: int, cables: list[tuple[int, int]]) -> int:
    """
    n: number of routers (1 to n)
    m: number of cables added in chronological order
    cables: list of (u, v) cables in chronological order (1-indexed cable 1 to m)
    return: 1-indexed timestamp of the first cable that creates a cycle, or -1 if no cycle
    """
    # TODO: Disjoint Set Union (DSU) or cycle detection
    return -1
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    cables: list[tuple[int, int]] = []
    p = 2
    for _ in range(m):
        cables.append((int(data[p]), int(data[p + 1])))
        p += 2
    sys.stdout.write(f"{solve(n, m, cables)}\n")


if __name__ == "__main__":
    main()
