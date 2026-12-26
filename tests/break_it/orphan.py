"""Ends this process when the run that started it is gone, however it ended."""

import os
import threading
import time


def stop_with_parent() -> None:
    # Told by the parent. Asking here would be too late if the parent is already gone.
    parent = int(os.environ["BREAK_IT_PARENT"])

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(0.5)
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()
