import heapq
import sys


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    r = int(data[0])
    c = int(data[1])
    conf = int(data[2])
    sr = int(data[3]) - 1
    sc = int(data[4]) - 1

    grid = []
    p = 5
    for _ in range(r):
        grid.append([int(x) for x in data[p:p + c]])
        p += c

    visited = [[False] * c for _ in range(r)]
    visited[sr][sc] = True
    pq: list[tuple[int, int, int]] = []
    dirs = ((-1, 0), (1, 0), (0, -1), (0, 1))

    for dr, dc in dirs:
        nr, nc = sr + dr, sc + dc
        if 0 <= nr < r and 0 <= nc < c and not visited[nr][nc]:
            visited[nr][nc] = True
            heapq.heappush(pq, (grid[nr][nc], nr, nc))

    while pq and pq[0][0] < conf:
        aura, cr, cc = heapq.heappop(pq)
        conf += aura
        for dr, dc in dirs:
            nr, nc = cr + dr, cc + dc
            if 0 <= nr < r and 0 <= nc < c and not visited[nr][nc]:
                visited[nr][nc] = True
                heapq.heappush(pq, (grid[nr][nc], nr, nc))

    sys.stdout.write(f"{conf}\n")


if __name__ == "__main__":
    main()
