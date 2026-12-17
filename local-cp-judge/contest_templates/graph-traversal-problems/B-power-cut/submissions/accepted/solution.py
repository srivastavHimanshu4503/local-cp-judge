import sys
from collections import deque


def main() -> None:
    data = sys.stdin.read().split()
    if not data:
        return
    r = int(data[0])
    c = int(data[1])
    grid = data[2:2 + r]

    visited = [[False] * c for _ in range(r)]
    needed = 0
    dirs = ((-1, 0), (1, 0), (0, -1), (0, 1))

    for sr in range(r):
        for sc in range(c):
            if visited[sr][sc] or grid[sr][sc] == "#":
                continue
            has_lab = False
            has_gen = False
            visited[sr][sc] = True
            q = deque([(sr, sc)])
            while q:
                cr, cc = q.popleft()
                cell = grid[cr][cc]
                if cell == "L":
                    has_lab = True
                elif cell == "G":
                    has_gen = True
                for dr, dc in dirs:
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < r and 0 <= nc < c and not visited[nr][nc] and grid[nr][nc] != "#":
                        visited[nr][nc] = True
                        q.append((nr, nc))
            if has_lab and not has_gen:
                needed += 1

    sys.stdout.write(f"{needed}\n")


if __name__ == "__main__":
    main()
