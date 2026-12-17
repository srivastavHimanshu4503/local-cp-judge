import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * r, c: dimensions of the ballroom
     * conf: initial confidence
     * sr, sc: 1-indexed starting coordinates
     * grid: r x c matrix of attendee aura values
     * return: maximum confidence achieved
     */
    public static long solve(int r, int c, long conf, int sr, int sc, long[][] grid) {
        // TODO: Expand greedily using a priority queue as confidence increases
        return conf;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int r = in.nextInt();
        int c = in.nextInt();
        long conf = in.nextLong();
        int sr = in.nextInt();
        int sc = in.nextInt();

        long[][] grid = new long[r][c];
        for (int i = 0; i < r; i++) {
            for (int j = 0; j < c; j++) {
                grid[i][j] = in.nextLong();
            }
        }
        System.out.println(solve(r, c, conf, sr, sc, grid));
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

        long nextLong() {
            if (!hasNext()) return 0L;
            return Long.parseLong(st.nextToken());
        }
    }
}
