import java.io.*;
import java.util.*;

class Solution {
    public int floorIndex(int[] arr, int key) {
        // TODO: Return largest index i such that arr[i] <= key, or -1 if no such element exists
        return -1;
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
        int q = in.nextInt();
        int[] arr = new int[n];
        for (int i = 0; i < n; i++) arr[i] = in.nextInt();
        Solution sol = new Solution();
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < q; i++) {
            int key = in.nextInt();
            sb.append(sol.floorIndex(arr, key)).append('\n');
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
