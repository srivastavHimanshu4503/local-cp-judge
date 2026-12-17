import sys


# ---------------- your code starts here ----------------
def solve(r: int, c: int, grid: list[str]) -> int:
    """
    r, c: dimensions of the floor grid
    grid: list of r strings, each of length c ('.', '#', 'L', 'G')
    return: minimum number of portable generators needed so that every
            connected component containing a lab ('L') has at least one generator ('G').
    """
    # TODO: Traverse connected components of open cells ('.', 'L', 'G')
    return 0
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.read().split()
    if not data:
        return
    r = int(data[0])
    c = int(data[1])
    grid = data[2:2 + r]
    sys.stdout.write(f"{solve(r, c, grid)}\n")


if __name__ == "__main__":
    main()
