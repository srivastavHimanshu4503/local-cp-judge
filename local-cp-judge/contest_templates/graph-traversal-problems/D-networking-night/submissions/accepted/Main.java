import java.io.*;
import java.util.*;

public class Main {
    public static void main(String[] args) throws IOException {
        FastReader in = new FastReader(System.in);
        if (!in.hasNext()) return;
        int r = in.nextInt();
        int c = in.nextInt();
        long conf = in.nextLong();
        int sr = in.nextInt() - 1;
        int sc = in.nextInt() - 1;

        long[][] grid = new long[r][c];
        for (int i = 0; i < r; i++) {
            for (int j = 0; j < c; j++) {
                grid[i][j] = in.nextLong();
            }
        }

        boolean[][] visited = new boolean[r][c];
        visited[sr][sc] = true;
        PriorityQueue<long[]> pq = new PriorityQueue<>(Comparator.comparingLong(a -> a[0]));
        int[] dr = {-1, 1, 0, 0};
        int[] dc = {0, 0, -1, 1};

        for (int k = 0; k < 4; k++) {
            int nr = sr + dr[k];
            int nc = sc + dc[k];
            if (nr >= 0 && nr < r && nc >= 0 && nc < c && !visited[nr][nc]) {
                visited[nr][nc] = true;
                pq.add(new long[]{grid[nr][nc], nr, nc});
            }
        }

        while (!pq.isEmpty() && pq.peek()[0] < conf) {
            long[] top = pq.poll();
            conf += top[0];
            int cr = (int) top[1];
            int cc = (int) top[2];
            for (int k = 0; k < 4; k++) {
                int nr = cr + dr[k];
                int nc = cc + dc[k];
                if (nr >= 0 && nr < r && nc >= 0 && nc < c && !visited[nr][nc]) {
                    visited[nr][nc] = true;
                    pq.add(new long[]{grid[nr][nc], nr, nc});
                }
            }
        }

        System.out.println(conf);
    }

    static class FastReader {
        private final InputStream in;
        private final byte[] buf = new byte[1 << 16];
        private int len = 0, ptr = 0;

        FastReader(InputStream in) { this.in = in; }

        private int read() throws IOException {
            if (ptr == len) {
                len = in.read(buf, 0, buf.length);
                ptr = 0;
                if (len <= 0) return -1;
            }
            return buf[ptr++];
        }

        boolean hasNext() throws IOException {
            int c;
            while ((c = read()) != -1) {
                if (c > ' ') {
                    ptr--;
                    return true;
                }
            }
            return false;
        }

        int nextInt() throws IOException { return (int) nextLong(); }

        long nextLong() throws IOException {
            int c = read();
            while (c != -1 && c <= ' ') c = read();
            boolean neg = false;
            if (c == '-') { neg = true; c = read(); }
            long r = 0;
            while (c >= '0' && c <= '9') {
                r = r * 10 + (c - '0');
                c = read();
            }
            return neg ? -r : r;
        }
    }
}
