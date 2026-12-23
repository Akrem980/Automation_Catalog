"""grid-pulse entry point: wires the registry, the menu and the console together."""

from checks import CORE_GROUPS
from menu import run_menu
from ui import Console


def main() -> None:
    console = Console()
    try:
        console.banner()
        console.description()
        run_menu(CORE_GROUPS, console)
    except KeyboardInterrupt:
        console.say()
        console.say(">> Interrupted.")
        return
    console.say(">> Goodbye.")


if __name__ == "__main__":
    main()