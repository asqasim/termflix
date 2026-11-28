from __future__ import annotations

import sys

from termflix.terminal import CLEAR, SHOW_CUR
from termflix.tui.intro_anim import run_intro
from termflix.tui.menu import run_browse, run_home, run_path_input
from termflix.tui.viewer import play_file


def main() -> None:
    run_intro()

    while True:
        action = run_home()

        if action == "quit" or action is None:
            sys.stdout.write(CLEAR + SHOW_CUR)
            break

        elif action == "browse":
            path = run_browse()
            if path:
                play_file(path)

        elif action == "path":
            path = run_path_input()
            if path:
                play_file(path)


if __name__ == "__main__":
    main()
