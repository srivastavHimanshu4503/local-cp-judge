import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * n: number of notes (1 to n)
     * m: number of connections
     * edges: list of int pairs [u, v] representing bidirectional connections
     * return: list of note IDs (in ascending order) unreachable from note 1.
     *         Return empty list if all notes are reachable.
     */
    public static List<Integer> solve(int n, int m, List<int[]> edges) {
        // TODO: Implement your graph traversal starting from note 1
        return new ArrayList<>();
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        List<int[]> edges = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            edges.add(new int[]{in.nextInt(), in.nextInt()});
        }
        List<Integer> missing = solve(n, m, edges);
        if (missing == null || missing.isEmpty()) {
            System.out.println(0);
        } else {
            System.out.println(missing.size());
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < missing.size(); i++) {
                if (i > 0) sb.append(' ');
                sb.append(missing.get(i));
            }
            System.out.println(sb.toString());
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
