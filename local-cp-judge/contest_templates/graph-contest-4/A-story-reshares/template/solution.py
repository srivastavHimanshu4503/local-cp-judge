import sys


# ---------------- your code starts here ----------------
def solve(n: int, m: int, s: int, follows: list[tuple[int, int]]) -> int:
    """
    n: total accounts (1 to n)
    m: number of follow relationships
    s: account posting the original story
    follows: list of pairs (a, b) where account a follows account b (story flows b -> a)
    return: count of other accounts that receive the story (excluding s)
    """
    # TODO: Graph traversal from s along b -> a directed edges
    return 0
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    s = int(data[2])
    follows: list[tuple[int, int]] = []
    p = 3
    for _ in range(m):
        follows.append((int(data[p]), int(data[p + 1])))
        p += 2
    sys.stdout.write(f"{solve(n, m, s, follows)}\n")


if __name__ == "__main__":
    main()
