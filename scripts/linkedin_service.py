"""Console-free LinkedIn entry point for the interactive Windows recovery task."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from mcp_connectors.autostart import LogStream, contain_process_tree
from linkedin_state import prepare


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--chrome-path", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not args.chrome_path.is_file():
        parser.error("Provide a valid port and a browser executable")
    contain_process_tree()
    logs = Path(__file__).resolve().parents[1] / "logs"
    logs.mkdir(exist_ok=True)
    # Keep the driver's file descriptor independent of upstream logging setup.
    with (logs / "linkedin-driver.local.log").open("a", encoding="utf-8", buffering=1) as driver:
        handler = RotatingFileHandler(logs / "linkedin-autostart.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

        class BackendStream(LogStream):
            def fileno(self):
                return driver.fileno()

            def write(self, text):
                if text.strip():
                    handler.handle(logging.LogRecord("linkedin.console", self.level, __file__, 0, text.rstrip(), (), None))
                return len(text)

        with open(os.devnull, encoding="utf-8") as stdin:
            original = (sys.stdin, sys.stdout, sys.stderr, sys.__stdin__, sys.__stdout__, sys.__stderr__)
            try:
                sys.stdin = sys.__stdin__ = stdin
                sys.__stdout__ = sys.__stderr__ = driver
                sys.stdout, sys.stderr = BackendStream(logging.INFO), BackendStream(logging.ERROR)
                state = args.state_root
                prepare(state)
                sys.argv = [sys.argv[0], "--transport", "streamable-http", "--host", "127.0.0.1",
                            "--port", str(args.port), "--path", "/mcp", "--no-auto-import", "--no-headless",
                            "--no-daemon", "--user-data-dir", str(state / "session" / "profile"),
                            "--chrome-path", str(args.chrome_path), "--installer-temp-dir", str(state / "installer")]
                from linkedin_mcp_server.cli_main import main as upstream
                upstream()
            except BaseException:
                sys.stderr.write("LinkedIn backend exited. Check private state and profile configuration.")
                raise
            finally:
                sys.stdin, sys.stdout, sys.stderr, sys.__stdin__, sys.__stdout__, sys.__stderr__ = original
                handler.close()


if __name__ == "__main__":
    main()
