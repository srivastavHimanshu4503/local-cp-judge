import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * n: number of junctions (1 to n)
     * m: number of corridors
     * c: cafeteria junction ID
     * k: number of students
     * corridors: list of directed corridors [u, v, t]
     * students: starting junction IDs of the k students
     * return: time when the last student arrives at cafeteria c
     */
    public static int solve(int n, int m, int c, int k, List<int[]> corridors, int[] students) {
        // TODO: Reverse Dijkstra from cafeteria c
        return 0;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int n = in.nextInt();
        int m = in.nextInt();
        int c = in.nextInt();
        int k = in.nextInt();
        List<int[]> corridors = new ArrayList<>(m);
        for (int i = 0; i < m; i++) {
            corridors.add(new int[]{in.nextInt(), in.nextInt(), in.nextInt()});
        }
        int[] students = new int[k];
        for (int i = 0; i < k; i++) students[i] = in.nextInt();
        System.out.println(solve(n, m, c, k, corridors, students));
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
