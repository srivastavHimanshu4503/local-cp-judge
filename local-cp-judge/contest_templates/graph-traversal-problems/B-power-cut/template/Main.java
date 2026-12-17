import java.io.*;
import java.util.*;

public class Main {
    // ---------------- your code starts here ----------------
    /**
     * r, c: dimensions of the floor grid
     * grid: array of r strings, each of length c ('.', '#', 'L', 'G')
     * return: minimum number of portable generators needed so that every
     *         connected component containing a lab ('L') has at least one generator ('G').
     */
    public static int solve(int r, int c, String[] grid) {
        // TODO: Traverse connected components of open cells ('.', 'L', 'G')
        return 0;
    }
    // ----------------- your code ends here -----------------

    public static void main(String[] args) throws IOException {
        BufferedReader br = new BufferedReader(new InputStreamReader(System.in));
        String first = br.readLine();
        while (first != null && first.trim().isEmpty()) first = br.readLine();
        if (first == null) return;
        StringTokenizer st = new StringTokenizer(first);
        int r = Integer.parseInt(st.nextToken());
        int c = Integer.parseInt(st.nextToken());

        String[] grid = new String[r];
        for (int i = 0; i < r; i++) {
            String row = br.readLine();
            while (row != null && row.trim().isEmpty()) row = br.readLine();
            grid[i] = (row == null) ? "" : row.trim();
        }
        System.out.println(solve(r, c, grid));
    }
}
