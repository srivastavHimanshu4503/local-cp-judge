import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * n: total accounts (1 to n)
     * m: number of follow relationships
     * s: account posting the original story
     * follows: list of pairs [a, b] where account a follows b (story flows b -> a)
     * return: count of other accounts that receive the story (excluding s)
     */
    public static int solve(int n, int m, int s, List<int[]> follows) {
        // TODO: Graph traversal from s along b -> a directed edges
        return 0;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        int s = in.nextInt();
        List<int[]> follows = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            follows.add(new int[]{in.nextInt(), in.nextInt()});
        }
        System.out.println(solve(n, m, s, follows));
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
