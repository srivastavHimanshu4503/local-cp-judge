import sys
from collections import deque


def main() -> None:
    data = sys.stdin.buffer.read().split()
    if not data:
        return
    n = int(data[0])
    m = int(data[1])

    adj = [set() for _ in range(n + 1)]
    indeg = [0] * (n + 1)
    p = 2
    for _ in range(m):
        a = int(data[p])
        b = int(data[p + 1])
        p += 2
        if b not in adj[a]:
            adj[a].add(b)
            indeg[b] += 1

    q = deque(i for i in range(1, n + 1) if indeg[i] == 0)
    order: list[int] = []
    ambiguous = False

    while q:
        if len(q) > 1:
            ambiguous = True
        u = q.popleft()
        order.append(u)
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    if len(order) < n:
        sys.stdout.write("CONTRADICTION\n")
    elif ambiguous:
        sys.stdout.write("MULTIPLE\n")
    else:
        sys.stdout.write("UNIQUE\n" + " ".join(map(str, order)) + "\n")


if __name__ == "__main__":
    main()
