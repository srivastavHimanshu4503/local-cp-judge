import sys
from collections import deque


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])
    adj = [[] for _ in range(n + 1)]
    p = 2
    for _ in range(m):
        a = int(data[p])
        b = int(data[p + 1])
        p += 2
        adj[a].append(b)
        adj[b].append(a)

    visited = [False] * (n + 1)
    visited[1] = True
    q = deque([1])
    while q:
        u = q.popleft()
        for v in adj[u]:
            if not visited[v]:
                visited[v] = True
                q.append(v)

    missing = [str(i) for i in range(1, n + 1) if not visited[i]]
    if not missing:
        sys.stdout.write("0\n")
    else:
        sys.stdout.write(f"{len(missing)}\n{' '.join(missing)}\n")


if __name__ == "__main__":
    main()
