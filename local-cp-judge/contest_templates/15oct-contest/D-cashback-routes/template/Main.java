import java.io.*;
import java.util.*;

class Solution {
    static final long INF = 1_000_000_000_000_000_000L;

    /**
     * n: number of stops (0 to n-1)
     * routes: list of [u, v, w] directed routes with transit cost w
     * s: starting stop
     * return: array of minimum costs to each stop 0..n-1 (INF for unreachable stops),
     *         or null if a negative cycle is reachable from s.
     */
    public long[] shortestCosts(int n, int[][] routes, int s) {
        // TODO: Bellman-Ford or SPFA shortest paths with negative cycle detection
        return null;
    }
}

// ===================== DO NOT EDIT BELOW THIS LINE =====================

class Main {
    static final long INF = 1_000_000_000_000_000_000L;

    public static void main(String[] args) throws Exception {
        final Throwable[] error = new Throwable[1];
        Thread worker = new Thread(null, () -> {
            try {
                run();
            } catch (Throwable e) {
                error[0] = e;
            }
        }, "solver", 1L << 28);
        worker.start();
        worker.join();
        if (error[0] != null) throw new RuntimeException(error[0]);
    }

    static void run() throws Exception {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        int s = in.nextInt();
        int[][] routes = new int[m][3];
        for (int i = 0; i < m; i++) {
            routes[i][0] = in.nextInt();
            routes[i][1] = in.nextInt();
            routes[i][2] = in.nextInt();
        }
        Solution sol = new Solution();
        long[] result = sol.shortestCosts(n, routes, s);
        if (result == null) {
            System.out.println("NEGATIVE CYCLE");
        } else {
            StringBuilder sb = new StringBuilder();
            for (long cost : result) {
                if (cost >= INF) sb.append("INF\n");
                else sb.append(cost).append('\n');
            }
            System.out.print(sb.toString());
        }
    }

    static class FastReader {
        private final BufferedReader br;
        private StringTokenizer st;

        FastReader(InputStream is) {
            br = new BufferedReader(new InputStreamReader(is));
        }

        boolean hasNext() {
            while (st == null || !st.hasMoreTokens()) {
                try {
                    String line = br.readLine();
                    if (line == null) return false;
                    st = new StringTokenizer(line);
                } catch (IOException e) {
                    return false;
                }
            }
            return true;
        }

        int nextInt() {
            if (!hasNext()) return 0;
            return Integer.parseInt(st.nextToken());
        }
    }
}
