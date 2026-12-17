import java.io.*;
import java.util.*;

public class Main {
    public static void main(String[] args) throws IOException {
        BufferedReader br = new BufferedReader(new InputStreamReader(System.in));
        String first = br.readLine();
        while (first != null && first.trim().isEmpty()) first = br.readLine();
        if (first == null) return;
        StringTokenizer st = new StringTokenizer(first);
        int r = Integer.parseInt(st.nextToken());
        int c = Integer.parseInt(st.nextToken());

        char[][] grid = new char[r][];
        for (int i = 0; i < r; i++) {
            String row = br.readLine();
            while (row != null && row.trim().isEmpty()) row = br.readLine();
            grid[i] = row.trim().toCharArray();
        }

        boolean[][] visited = new boolean[r][c];
        int[] dr = {-1, 1, 0, 0};
        int[] dc = {0, 0, -1, 1};
        int needed = 0;

        for (int sr = 0; sr < r; sr++) {
            for (int sc = 0; sc < c; sc++) {
                if (visited[sr][sc] || grid[sr][sc] == '#') continue;
                boolean hasLab = false;
                boolean hasGen = false;
                ArrayDeque<Integer> qr = new ArrayDeque<>();
                ArrayDeque<Integer> qc = new ArrayDeque<>();
                visited[sr][sc] = true;
                qr.add(sr);
                qc.add(sc);
                while (!qr.isEmpty()) {
                    int cr = qr.poll();
                    int cc = qc.poll();
                    char ch = grid[cr][cc];
                    if (ch == 'L') hasLab = true;
                    else if (ch == 'G') hasGen = true;
                    for (int k = 0; k < 4; k++) {
                        int nr = cr + dr[k];
                        int nc = cc + dc[k];
                        if (nr >= 0 && nr < r && nc >= 0 && nc < c && !visited[nr][nc] && grid[nr][nc] != '#') {
                            visited[nr][nc] = true;
                            qr.add(nr);
                            qc.add(nc);
                        }
                    }
                }
                if (hasLab && !hasGen) needed++;
            }
        }

        System.out.println(needed);
    }
}
