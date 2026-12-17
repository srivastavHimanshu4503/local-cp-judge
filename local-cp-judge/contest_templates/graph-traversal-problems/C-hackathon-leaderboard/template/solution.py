import sys


# ---------------- your code starts here ----------------
def solve(n: int, m: int, constraints: list[tuple[int, int]]) -> tuple[str, list[int]]:
    """
    n: number of participants (1 to n)
    m: number of constraints
    constraints: pairs (a, b) meaning participant a finished ahead of participant b
    return: ("CONTRADICTION", []) if cyclic / contradictory,
            ("MULTIPLE", []) if more than one valid topological ranking exists,
            ("UNIQUE", [ranking]) if exactly one unique ranking exists
    """
    # TODO: Implement topological sorting with uniqueness and cycle checks
    return ("CONTRADICTION", [])
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    constraints: list[tuple[int, int]] = []
    p = 2
    for _ in range(m):
        constraints.append((int(data[p]), int(data[p + 1])))
        p += 2
    verdict, order = solve(n, m, constraints)
    if verdict == "UNIQUE":
        sys.stdout.write("UNIQUE\n" + " ".join(map(str, order)) + "\n")
    else:
        sys.stdout.write(f"{verdict}\n")


if __name__ == "__main__":
    main()
