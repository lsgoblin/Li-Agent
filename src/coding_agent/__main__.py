"""Shared console script and python -m coding_agent entry."""

from .plugin_runtime.installation import verify_installation


def main():
    verify_installation()
    from coding_agent.host.main import main as run
    return run()


if __name__ == "__main__":
    main()
