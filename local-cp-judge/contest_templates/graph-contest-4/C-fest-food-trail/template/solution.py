import sys


# ---------------- your code starts here ----------------
def solve(n: int, m: int, taste: list[int], walkways: list[tuple[int, int]]) -> int:
    """
    n: number of stalls (1 to n)
    m: number of one-way walkways
    taste: list of n integers, taste[i] is the taste score of stall (i + 1)
    walkways: list of directed walkways (u, v) where u < v (DAG)
    return: maximum taste sum starting from stall 1
    """
    # TODO: Dynamic programming on DAG starting from stall 1
    return 0
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    taste = [int(x) for x in data[2:2 + n]]
    walkways: list[tuple[int, int]] = []
    p = 2 + n
    for _ in range(m):
        walkways.append((int(data[p]), int(data[p + 1])))
        p += 2
    sys.stdout.write(f"{solve(n, m, taste, walkways)}\n")


if __name__ == "__main__":
    main()
