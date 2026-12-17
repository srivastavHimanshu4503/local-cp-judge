import java.io.*;
import java.util.*;

class Solution {
    public boolean isAnagram(String s, String t) {
        // TODO: Return true if s and t are anagrams, false otherwise
        return false;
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
        BufferedReader br = new BufferedReader(new InputStreamReader(System.in));
        String line1 = br.readLine();
        String line2 = br.readLine();
        if (line1 == null || line2 == null) return;
        Solution sol = new Solution();
        boolean ans = sol.isAnagram(line1.trim(), line2.trim());
        System.out.println(ans ? "YES" : "NO");
    }
}
