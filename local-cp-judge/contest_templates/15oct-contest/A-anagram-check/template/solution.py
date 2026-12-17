from __future__ import annotations

import sys
import threading


def is_anagram(s: str, t: str) -> bool:
    # TODO: Return True if s and t are anagrams, False otherwise
    return False


# ===================== DO NOT EDIT BELOW THIS LINE =====================

def _main() -> None:
    data = sys.stdin.buffer.read().split()
    if len(data) < 2:
        return
    s = data[0].decode()
    t = data[1].decode()
    print("YES" if is_anagram(s, t) else "NO")


def _run() -> None:
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    failed = []

    def target() -> None:
        try:
            _main()
        except BaseException:
            import traceback
            traceback.print_exc()
            failed.append(True)

    worker = threading.Thread(target=target)
    worker.start()
    worker.join()
    sys.stdout.flush()
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    _run()
