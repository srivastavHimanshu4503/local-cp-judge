import sys


# ---------------- your code starts here ----------------
def solve(r: int, c: int, conf: int, sr: int, sc: int, grid: list[list[int]]) -> int:
    """
    r, c: dimensions of the ballroom
    conf: initial confidence
    sr, sc: 1-indexed starting cell of the player
    grid: r x c matrix of aura points for attendees
    return: maximum confidence achieved after talking to all reachable attendees
    """
    # TODO: Expand greedily using a priority queue as confidence increases
    return conf
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    r = int(data[0])
    c = int(data[1])
    conf = int(data[2])
    sr = int(data[3])
    sc = int(data[4])
    grid: list[list[int]] = []
    p = 5
    for _ in range(r):
        grid.append([int(x) for x in data[p:p + c]])
        p += c
    sys.stdout.write(f"{solve(r, c, conf, sr, sc, grid)}\n")


if __name__ == "__main__":
    main()
