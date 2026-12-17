import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    public static class Result {
        public String verdict; // "UNIQUE", "MULTIPLE", or "CONTRADICTION"
        public List<Integer> order; // valid ordering when verdict is "UNIQUE"

        public Result(String verdict, List<Integer> order) {
            this.verdict = verdict;
            this.order = order;
        }
    }

    /**
     * n: number of participants (1 to n)
     * m: number of constraints
     * constraints: pairs [a, b] meaning participant a finished ahead of participant b
     * return: Result object with verdict and ordering
     */
    public static Result solve(int n, int m, List<int[]> constraints) {
        // TODO: Implement topological sorting with uniqueness and cycle checks
        return new Result("CONTRADICTION", new ArrayList<>());
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        List<int[]> constraints = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            constraints.add(new int[]{in.nextInt(), in.nextInt()});
        }
        Result res = solve(n, m, constraints);
        if ("UNIQUE".equals(res.verdict) && res.order != null) {
            System.out.println("UNIQUE");
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < res.order.size(); i++) {
                if (i > 0) sb.append(' ');
                sb.append(res.order.get(i));
            }
            System.out.println(sb.toString());
        } else {
            System.out.println(res.verdict);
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
