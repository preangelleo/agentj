"""`python -m jarvis_host.cli …` (≤ 0.9 service units and scripts): one notice line on stderr, then the agentj CLI."""
from agentj.cli import main_jarvis as main

if __name__ == "__main__":
    raise SystemExit(main())
