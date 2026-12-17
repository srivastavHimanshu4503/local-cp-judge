import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * n: number of routers (1 to n)
     * m: number of cables added in chronological order
     * cables: list of [u, v] cables
     * return: 1-indexed timestamp of the first cable that creates a cycle, or -1 if no cycle
     */
    public static int solve(int n, int m, List<int[]> cables) {
        // TODO: Disjoint Set Union (DSU) or cycle detection
        return -1;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        List<int[]> cables = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            cables.add(new int[]{in.nextInt(), in.nextInt()});
        }
        System.out.println(solve(n, m, cables));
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
