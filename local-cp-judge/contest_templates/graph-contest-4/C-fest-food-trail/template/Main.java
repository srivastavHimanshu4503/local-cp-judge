import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * n: number of stalls (1 to n)
     * m: number of one-way walkways
     * taste: taste[i] is taste of stall (i + 1)
     * walkways: list of directed walkways [u, v] where u < v (DAG)
     * return: maximum taste sum starting from stall 1
     */
    public static int solve(int n, int m, int[] taste, List<int[]> walkways) {
        // TODO: Dynamic programming on DAG starting from stall 1
        return 0;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        int[] taste = new int[n];
        for (int i = 0; i < n; i++) taste[i] = in.nextInt();
        List<int[]> walkways = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            walkways.add(new int[]{in.nextInt(), in.nextInt()});
        }
        System.out.println(solve(n, m, taste, walkways));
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
