import android.app.Instrumentation;
import android.os.Looper;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;

/** Run with app_process under adb shell, with the game in the foreground. */
public final class LookoutRoute {
    private static final int WALK = KeyEvent.KEYCODE_W;
    private static final int TURN = KeyEvent.KEYCODE_NUMPAD_6;
    private static final long PHASE_MS = 5000;
    private final Instrumentation input = new Instrumentation();

    private void key(int code, int action, long downTime) {
        KeyEvent event = new KeyEvent(downTime, SystemClock.uptimeMillis(), action, code,
            0, KeyEvent.META_NUM_LOCK_ON, -1, 0, 0, InputDevice.SOURCE_KEYBOARD);
        input.sendKeySync(event);
    }

    private void waitUntil(long deadline) {
        long remaining = deadline - SystemClock.uptimeMillis();
        if (remaining > 0) SystemClock.sleep(remaining);
    }

    private void run() {
        long start = SystemClock.uptimeMillis();
        long turnStart = start;
        boolean walking = false, turning = false;
        try {
            walking = true;
            key(WALK, KeyEvent.ACTION_DOWN, start);
            waitUntil(start + PHASE_MS);
            long walkEnd = SystemClock.uptimeMillis();
            key(WALK, KeyEvent.ACTION_UP, start);
            walking = false;
            turnStart = SystemClock.uptimeMillis();
            turning = true;
            key(TURN, KeyEvent.ACTION_DOWN, turnStart);
            waitUntil(turnStart + PHASE_MS);
            long end = SystemClock.uptimeMillis();
            key(TURN, KeyEvent.ACTION_UP, turnStart);
            turning = false;
            System.out.println("route_ms " + start + " " + walkEnd + " " + turnStart + " " + end);
        } finally {
            if (turning) key(TURN, KeyEvent.ACTION_UP, turnStart);
            if (walking) key(WALK, KeyEvent.ACTION_UP, start);
        }
    }

    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        java.util.concurrent.FutureTask<Void> task = new java.util.concurrent.FutureTask<>(() -> {
            new LookoutRoute().run();
            return null;
        });
        new Thread(task, "lookout-route").start();
        task.get();
    }
}
