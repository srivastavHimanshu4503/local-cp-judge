import java.io.*;
import java.util.*;

class Solution {
    /**
     * n: number of campus buildings (0 to n-1)
     * cables: list of [u, v] bidirectional connections
     * queries: list of [u, v] connectivity questions
     * return: boolean array where ans[i] is true if query i is connected
     */
    public boolean[] canReach(int n, int[][] cables, int[][] queries) {
        // TODO: Implement connectivity check (DSU or BFS/DFS components)
        return new boolean[queries.length];
    }
}

// ===================== DO NOT EDIT BELOW THIS LINE =====================

class Main {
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
        int q = in.nextInt();
        int[][] cables = new int[m][2];
        for (int i = 0; i < m; i++) {
            cables[i][0] = in.nextInt();
            cables[i][1] = in.nextInt();
        }
        int[][] queries = new int[q][2];
        for (int i = 0; i < q; i++) {
            queries[i][0] = in.nextInt();
            queries[i][1] = in.nextInt();
        }
        Solution sol = new Solution();
        boolean[] answers = sol.canReach(n, cables, queries);
        StringBuilder sb = new StringBuilder();
        for (boolean ans : answers) {
            sb.append(ans ? "YES\n" : "NO\n");
        }
        System.out.print(sb.toString());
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
