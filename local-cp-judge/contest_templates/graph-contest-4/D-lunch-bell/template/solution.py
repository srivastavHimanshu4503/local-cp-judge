import sys


# ---------------- your code starts here ----------------
def solve(n: int, m: int, c: int, k: int, corridors: list[tuple[int, int, int]], students: list[int]) -> int:
    """
    n: number of junctions (1 to n)
    m: number of corridors
    c: cafeteria junction ID
    k: number of students
    corridors: list of directed corridors (u, v, t) with transit time t
    students: starting junction IDs of the k students
    return: time when the last student arrives at cafeteria c
    """
    # TODO: Reverse Dijkstra from cafeteria c
    return 0
# ----------------- your code ends here -----------------


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    c = int(data[2])
    k = int(data[3])
    corridors: list[tuple[int, int, int]] = []
    p = 4
    for _ in range(m):
        corridors.append((int(data[p]), int(data[p + 1]), int(data[p + 2])))
        p += 3
    students = [int(x) for x in data[p:p + k]]
    sys.stdout.write(f"{solve(n, m, c, k, corridors, students)}\n")


if __name__ == "__main__":
    main()
